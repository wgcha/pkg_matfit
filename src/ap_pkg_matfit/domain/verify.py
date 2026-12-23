"""가상검증(단계 19 V1) 설계 사양: 설계안(PKG + 재료카드 덮어쓰기) × 3단계 케이스. 계약 docs/contracts/stage19-virtual-verify.md.

이 모듈은 저장 형식(`verify/study.json` = `canonical_json(VerifyStudy)`)과 구조 검사·지표 규칙만 둔다(디스크 IO 없음).
프로젝트 대조(PKG·케이스·재료 모델·프로필)·칸 계획·실행은 응용 계층(`application/verify_*`)이 한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import units as U
from .errors import ErrorCode, Issue, MatfitError
from .hashing import OMIT_DEFAULT, content_hash
from .material_cards import check_card_id, check_material_key
from .test_kinds import TEST_KINDS

MAX_CELLS = 200                      # 설계안 수 × 케이스 수 한도
LABEL_MAX = 40                       # 설계안 표시 이름 길이 한도(앞뒤 공백 뺀 글자 수)
DEFAULT_MATERIAL_MODEL = "plastic_erosion@1"
DEFAULT_MESH = "aligned_hexa_v1"
SCHEMA = 1
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")   # 사용자 ID(설계안·케이스 ID, '.' 없음 → job_id를 나눌 수 있다)
_OMIT = {OMIT_DEFAULT: True}

# 시험 종류 x축별 지표(사용자: 지표는 시험 종류별 자동, 고르는 칸 없음). 첫 지표 = 격자 머리 값.
DISPLACEMENT_METRICS = ("max_load", "stiffness", "failure_displacement")
TIME_METRICS = ("peak_force", "impulse")
METRIC_UNITS: dict[str, str] = {
    "max_load": U.FORCE, "stiffness": U.STIFFNESS, "failure_displacement": U.LENGTH,
    "peak_force": U.FORCE, "impulse": U.IMPULSE,
}


@dataclass(frozen=True, slots=True)
class CardOverride:
    """설계안의 재료 키 → 전역 라이브러리 카드(그 키의 PKG 기본 카드·직접 입력 값을 대신한다)."""
    material: str
    card_id: str


@dataclass(frozen=True, slots=True)
class VerifyVariant:
    """설계안 하나: PKG + 재료카드 덮어쓰기(재료 키 정렬·중복 금지). label = 표시 이름(예 "기본", "EMC_A로")."""
    variant_id: str
    label: str
    package_id: str
    overrides: tuple[CardOverride, ...] = field(default=(), metadata=_OMIT)


@dataclass(frozen=True, slots=True)
class VerifyStudy:
    """가상검증 작업 설정(프로젝트에 하나, `verify/study.json`). 칸을 더하면 OMIT_DEFAULT로 둔다(예전 파일·해시 불변)."""
    variants: tuple[VerifyVariant, ...]
    case_ids: tuple[str, ...]
    profile_id: str | None = field(default=None, metadata=_OMIT)
    material_model: str = field(default=DEFAULT_MATERIAL_MODEL, metadata=_OMIT)
    mesh_id: str = field(default=DEFAULT_MESH, metadata=_OMIT)
    schema: int = SCHEMA


def study_hash(study: VerifyStudy) -> str:
    return content_hash(study)


def normalized(study: VerifyStudy) -> VerifyStudy:
    """저장 형태: label 앞뒤 공백 제거, 덮어쓰기 재료 키 정렬(내용은 그대로)."""
    from dataclasses import replace

    return replace(study, variants=tuple(
        replace(v, label=v.label.strip() if isinstance(v.label, str) else v.label,
                overrides=tuple(sorted(v.overrides, key=lambda o: str(o.material))))
        for v in study.variants))


def label_problem(label: object) -> str | None:
    """설계안 표시 이름 형식 검사(앞뒤 공백 뺀 1..40자, 제어 문자 금지). 문제가 없으면 None, 있으면 사유 글."""
    if not isinstance(label, str):
        return "표시 이름이 문자열이 아니다"
    s = label.strip()
    if not s or len(s) > LABEL_MAX:
        return f"표시 이름은 1~{LABEL_MAX}자: {label!r}"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in s):
        return f"표시 이름에 제어 문자: {label!r}"
    return None


def study_issues(study: VerifyStudy) -> tuple[Issue, ...]:
    """구조 검사(IO 없음): 설계안·케이스 없음, variant_id 형식·중복, label 형식·중복, 케이스 형식·중복, 덮어쓰기 형식·
    재료 키 중복, 설계안 수 × 케이스 수 > MAX_CELLS. path = `variants.<id>.…` | `case_ids` | `schema`."""
    out: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    if study.schema != SCHEMA:
        bad("schema", f"알 수 없는 가상검증 설정 스키마: {study.schema}")
    if not study.variants:
        bad("variants", "설계안이 없다")
    if not study.case_ids:
        bad("case_ids", "케이스가 없다")
    ids: set[str] = set()
    labels: set[str] = set()
    for v in study.variants:
        vid = v.variant_id
        path = f"variants.{vid}"
        if not isinstance(vid, str) or not _ID_RE.fullmatch(vid):
            bad(path, f"설계안 ID 형식 오류: {vid!r} — 영문 소문자·숫자·_·-(첫 글자 소문자나 숫자, 64자 이하)")
        elif vid in ids:
            bad(path, f"설계안 ID 중복: {vid}")
        ids.add(vid)
        why = label_problem(v.label)
        if why is not None:
            bad(f"{path}.label", why)
        else:
            s = v.label.strip()
            if s in labels:
                bad(f"{path}.label", f"표시 이름 중복: {s}")
            labels.add(s)
        if not isinstance(v.package_id, str) or not v.package_id:
            bad(f"{path}.package_id", "설계안 PKG가 없다")
        seen_m: set[str] = set()
        for o in v.overrides:
            opath = f"{path}.overrides.{o.material}"
            try:
                check_material_key(o.material)
                check_card_id(o.card_id)
            except MatfitError as e:
                bad(opath, e.message)
                continue
            if o.material in seen_m:
                bad(opath, f"덮어쓰기 재료 이름 중복: {o.material}")
            seen_m.add(o.material)
    seen_c: set[str] = set()
    for cid in study.case_ids:
        if not isinstance(cid, str) or not _ID_RE.fullmatch(cid):
            bad("case_ids", f"케이스 ID 형식 오류: {cid!r}")
        elif cid in seen_c:
            bad("case_ids", f"케이스 중복: {cid}")
        seen_c.add(cid)
    n = len(study.variants) * len(study.case_ids)
    if n > MAX_CELLS:
        bad("case_ids", f"설계안 {len(study.variants)} × 케이스 {len(study.case_ids)} = {n}칸 — {MAX_CELLS}칸 이하로 줄이세요")
    return tuple(out)


def default_metrics(test_id: str) -> tuple[str, ...]:
    """시험 종류 x축으로 정한 지표: 변위(굽힘) → 최대 하중·강성·파손 변위, 시간(충격) → 최대 힘·충격량.
    모르는 시험 → NOT_FOUND."""
    kind = TEST_KINDS.match(test_id)
    if kind is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"등록되지 않은 시험 종류: {test_id!r}")
    return DISPLACEMENT_METRICS if kind.x_axis == "displacement" else TIME_METRICS


def diff_pct(sim: float | None, obs: float | None) -> float | None:
    """(sim − obs)/|obs| × 100. obs가 None·0이거나 sim이 None이면 None."""
    if sim is None or obs is None or obs == 0:
        return None
    return (float(sim) - float(obs)) / abs(float(obs)) * 100.0


__all__ = [
    "DEFAULT_MATERIAL_MODEL",
    "DEFAULT_MESH",
    "DISPLACEMENT_METRICS",
    "LABEL_MAX",
    "MAX_CELLS",
    "METRIC_UNITS",
    "TIME_METRICS",
    "CardOverride",
    "VerifyStudy",
    "VerifyVariant",
    "default_metrics",
    "diff_pct",
    "label_problem",
    "normalized",
    "study_hash",
    "study_issues",
]
