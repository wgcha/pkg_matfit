"""프로젝트 매니페스트·데이터셋 등록·관측 조회."""
from __future__ import annotations

import math
import re
import shutil
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, BALL_ONLY
from ap_pkg_matfit.domain.cohesive import COHESIVE, uses_param
from ap_pkg_matfit.domain.curves import (
    AxisKind, BandSpec, CurveBand, CurveSeries, FailureRule, InstrumentQC, build_band,
    compute_instrument_qc, detect_failure,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import is_compression, is_specimen
from ap_pkg_matfit.domain.geometry import (
    PackageSpec, is_tape, material_modes, package_test_issue, tape_material_of, validate_package, validate_setup,
)
from ap_pkg_matfit.domain.hardening import RATE_KEYS
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash, sha256_bytes, to_jsonable
from ap_pkg_matfit.domain.impact_record import first_impact, from_first_load, record_notes
from ap_pkg_matfit.domain.material_cards import (
    MaterialCardLink, check_card_id, check_material_key, effective_material_modes, link_of,
)
from ap_pkg_matfit.domain.material_modes import BRITTLE, BRITTLE_UNUSED, MODE_KO, is_static_strength, mode_uses, unsearchable
from ap_pkg_matfit.domain.materials import ParameterSet, ParameterSpec
from ap_pkg_matfit.domain.knowledge.catalog import BoundOrigin, MaterialFamily
from ap_pkg_matfit.domain.search_bounds import KeyBounds, Limit, key_bounds
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.specimen_library import SpecimenLink, specimen_kind
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec, ObservationSet, Specimen
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind
from ap_pkg_matfit.domain.tests import DT2MS_KEY, JigProfile, apply_jig_overrides, auto_end_time_s

from . import curve_table
from ._codec import decode
from .material_card_library import (
    CARD_FILE, LIBRARY_DAMAGED, META_FILE, PROJECT_CARDS_DIR, CardEntry, MaterialCardLibrary, card_rel,
    read_project_card, values_match,
)
from .ports import (
    CurveImporter, ImportSpec, NullProjectLock, ProfileCatalog, ProjectFiles, ProjectLock, command_target,
    watch_profile_issues,
)
from .recipe_links import RECIPE_LINKS, link_for
from .registry import Registry

PROJECT_FILE = "project.json"
LOCK_TIMEOUT_S = 5.0               # 프로젝트 잠금 대기 상한(단계 20 A2 §9.6): GUI·CLI·에이전트의 모든 저장 공통
PROJECT_SCHEMA = 2                 # 이 버전이 읽고 쓰는 프로젝트 스키마(단계 18 D3: 시험 레시피 = 방법 × PKG 조합)
V1_SCHEMA = 1                      # 예전 프로젝트(v1): 열기 전에 v2 복사본으로 변환한다(`application/migrate_v1.py`)
MIGRATION_REQUIRED_MSG = "예전 버전 프로젝트 — 새 형식 사본으로 변환해야 엽니다"
NORMALIZED_DIR = "inputs/normalized"
EXECUTION_OVERRIDE_DIR = "config/profiles/execution"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.@-]{0,63}$")
_PARAM_KEY_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
MAX_NEW_PACKAGE_ID = 21           # 새 PKG ID 최대 글자 수(조합 ID 규칙, 단계 17). 기존 PKG는 그대로
_STANDARD_GAP_MM = 0.01          # 표준 지그 초기 간극(덮어쓰기 불가)
# plastic_erosion 침식 파라미터 이름(재료 키 `<mat>.<name>`의 name). plastic 모드 재료에서는 카드에 쓰이지 않는다.
EROSION_PARAMS = ("tens_stress", "tens_strain", "comp_pressure", "comp_strain")


_SWIFT = ("swift_k", "swift_e0", "swift_n")
_HS = ("hs_sat", "hs_m", "hs_p")
# 속도 항(cs_c·cs_p, 계약 stage29 §17)은 `*MAT_024`에만 쓰인다: 항복 값이 없는 재료는 탄성 카드(`*MAT_001`)라 효과가 없다
NO_YIELD_RATE = "항복 응력이 없는 재료는 탄성 카드라 속도 항이 쓰이지 않음(재료 값에 sigma_y나 경화식 계수를 넣으세요)"


def law_key_conflict(name: str, mat: str, baseline: Mapping[str, float], mode: str) -> str:
    """후보 목록용 규칙 검사(키 하나): 기준값의 경화식 계수·재료 모드와 함께 쓸 수 없는 키면 이유, 아니면 "".
    (여러 키 조합 판정은 컴파일러가 `fit_key_conflicts`로 한다.)"""
    if mode == BRITTLE and not mode_uses(mode, name):
        return BRITTLE_UNUSED
    if mode == "plastic" and name in EROSION_PARAMS:
        return "plastic 모드 재료는 침식 키가 카드에 쓰이지 않음(PKG 재료 모드를 plastic_erosion으로)"
    sw = any(f"{mat}.{n}" in baseline for n in _SWIFT)
    hs = any(f"{mat}.{n}" in baseline for n in _HS)
    if name == "etan" and (sw or hs):
        return "경화식 계수가 있는 재료는 etan을 쓸 수 없음(이선형 또는 경화 곡선 중 하나)"
    if name == "sigma_y" and sw and not hs:
        return "Swift 경화식 재료의 초기 항복은 K·ε0^n이라 sigma_y를 탐색할 수 없음"
    if name in RATE_KEYS and mode != COHESIVE and not (sw or hs or f"{mat}.sigma_y" in baseline):
        return NO_YIELD_RATE
    return ""


def fit_key_conflicts(model: object, baseline: ParameterSet, modes: Mapping[str, str], keys: Sequence[str],
                      probe: Mapping[str, float]) -> dict[str, str]:
    """탐색해도 소용없거나 실행에서 실패할 피팅 키 → 이유. 탐색 범위 계산과 무관한 판정 전용 검사다.

    - plastic 모드 재료의 침식 키, brittle(취성) 모드 재료의 항복·경화·파단변형률 키, 그 모드가 쓰지 않는 점착 요소
      키(`uses_param`), 항복 값이 없는 재료의 속도 항 키:
      카드에 쓰이지 않는다(규칙 검사).
    - 기준값에 후보 값(`probe`: 기준값 또는 범위 가운데)을 넣어 재료 모델로 한 번 해석해, 그 키 자체가 원인인
      오류(예: 경화식 재료의 sigma_y·etan)가 나면 그 메시지. 기준값만으로도 나는 오류는 키 탓으로 보지 않는다.
      `probe`에는 `keys` 밖의 함께 탐색할 키 값을 넣어도 된다(판정은 `keys`만)."""
    out: dict[str, str] = {}
    for k in keys:
        mat, _, name = k.partition(".")
        if not uses_param(modes.get(mat, "auto"), name):
            out[k] = ("점착 요소(cohesive) 재료의 카드에 쓰이지 않는 값" if modes.get(mat) == COHESIVE
                      else f"{MODE_KO[BALL_LAYER]} 재료의 카드에 쓰이지 않는 값" if modes.get(mat) == BALL_LAYER
                      else f"{MODE_KO[BALL_LAYER]} 재료에만 쓰는 값" if name in BALL_ONLY
                      else "점착 요소(cohesive) 재료에만 쓰는 값")
        elif why := unsearchable(modes.get(mat, "auto"), name):
            out[k] = why
        elif modes.get(mat) == BRITTLE and not mode_uses(BRITTLE, name):
            out[k] = BRITTLE_UNUSED
        elif modes.get(mat) == "plastic" and name in EROSION_PARAMS:
            out[k] = "plastic 모드 재료는 침식 키가 카드에 쓰이지 않음(PKG 재료 모드를 plastic_erosion으로)"
        elif name in RATE_KEYS and modes.get(mat) != "elastic":     # elastic 모드는 컴파일러가 따로 막는다
            values = {**baseline.as_dict(), **probe}
            if law_key_conflict(name, mat, values, modes.get(mat, "auto")) == NO_YIELD_RATE:
                out[k] = NO_YIELD_RATE
    rest = [k for k in keys if k not in out and k in probe]
    resolve = getattr(model, "resolve", None)
    if resolve is None or not rest:
        return out
    mode_pairs = tuple(sorted(modes.items()))

    def paths(values: ParameterSet) -> dict[str, str]:
        try:
            resolve(values, mode_pairs)
        except MatfitError as e:
            return {i.path: i.message for i in e.issues}
        return {}
    base = paths(baseline)
    got = paths(baseline.merged(ParameterSet.of({k: float(v) for k, v in probe.items()})))
    for k in rest:
        if k in got and k not in base:
            out[k] = got[k]
    return out


RAW_CARD_EDIT_MSG = "원본 카드 적용 재료: 값 편집 불가, 연결 해제 후 입력"


def _check_raw_writes(m: "ProjectManifest", values: Mapping[str, float]) -> None:
    """원본 카드가 적용된 재료 키에 값을 쓰면 INVALID_INPUT."""
    raw = {lk.material for lk in m.material_cards if lk.kind == "raw"}
    bad = sorted(str(k) for k in values if str(k).partition(".")[0] in raw)
    if bad:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{RAW_CARD_EDIT_MSG}: {', '.join(bad)}",
                          issues=tuple(Issue(ErrorCode.INVALID_INPUT, f"baseline.{k}", RAW_CARD_EDIT_MSG)
                                       for k in bad))


def _materials_of(p: PackageSpec) -> set[str]:
    """PKG·시편 하나의 재료 키(층 + 가져온 모델 연결)."""
    out = {la.material for la in p.layers if la.material}
    imp = getattr(p, "imported", None)
    if imp is not None:
        out |= {lk.material for lk in imp.links if getattr(lk, "material", None)}
    return out


def _package_materials(m: "ProjectManifest") -> set[str]:
    """PKG 재료 키(적층 층 + 가져온 모델 연결)."""
    return set().union(*(_materials_of(p) for p in m.packages))


def material_modes_in_use(m: "ProjectManifest") -> dict[str, set[str]]:
    """재료 이름 → 저장된 PKG·시편들이 그 재료에 쓰는 모델들(연결한 카드가 정한 모델 포함, 정하지 않았으면 "auto"). 재료 값과
    탐색 범위는 이름으로 하나라, 한 화면에서 저장할 때 다른 PKG·시편이 쓰는 계수를 지우지 않으려고 본다."""
    out: dict[str, set[str]] = {}
    for p in m.packages:
        try:
            modes = dict(effective_material_modes(p, m.material_cards))
        except MatfitError:                 # 층마다 모델이 다른 손상 파일: 어느 계수를 쓰는지 몰라 "auto"로 본다
            modes = {}
        for mat in _materials_of(p):
            out.setdefault(mat, set()).add(modes.get(mat, "auto"))
    return out


def check_package_slot(old: PackageSpec | None, package: PackageSpec, *, allow_drop_blocks: bool = False) -> None:
    """`old`(그 ID로 저장된 PKG·시편, 없으면 None) 자리에 `package`를 저장할 수 없으면 INVALID_INPUT(`update_package`의 규칙).
    저장 전에 파일을 먼저 쓰는 쪽(`package_import`)은 쓰기 전에 부른다."""
    if not package.package_id.strip():
        what = "시편" if is_specimen(package) else "PKG"
        raise _invalid(f"{what} ID가 비어 있습니다 — ID를 정한 뒤 저장하세요", "package.package_id")
    if old is not None and (is_tape(old), is_compression(old)) != (is_tape(package), is_compression(package)):
        who = "테이프 시편이" if is_tape(old) else "압축 시편이" if is_compression(old) else "PKG가"
        raise _invalid(f"{package.package_id}는 이미 {who} 쓰는 ID입니다 — 다른 ID를 쓰세요", "package.package_id")
    if old is not None and old.blocks and not package.blocks and not allow_drop_blocks and not is_specimen(package):
        # 블록 정보가 몰래 사라지지 않게 막는다(블록을 지우는 것은 PKG 탭 편집기의 블록 수 1 저장만). 시편에는 블록이 없어
        # 파일에 섞여 있던 블록 정보는 저장할 때 지운다
        raise _invalid(f"블록 적층 PKG {package.package_id}는 블록 정보 없이 저장할 수 없다(블록 "
                       f"{len(old.blocks)}개가 사라진다) — 시편 설계 탭에서 복합재(블록) 수를 1로 줄여 저장한다",
                       "package.blocks")
    if old is None and len(package.package_id) > MAX_NEW_PACKAGE_ID:
        raise _invalid(f"새 {'시편' if is_specimen(package) else 'PKG'} ID {package.package_id!r}는 {MAX_NEW_PACKAGE_ID}자 "
                       f"이하여야 한다({len(package.package_id)}자) — 시험 모델 이름 규칙", "package.package_id")


def coupon_card_issue(package: PackageSpec, material: str, card_kind: str) -> str:
    """테이프 시편 `package`의 재료 `material`에 그 종류(value|raw)의 카드를 쓸 수 없는 이유. 쓸 수 있거나 시편에 없는 재료, 테이프
    시편이 아닌 PKG면 "". 카드가 재료 모델을 정하므로 테이프는 점착 요소가 아니게 되고, 원본 카드 판은 E·밀도를 읽을 수 없다."""
    tape = tape_material_of(package)
    if tape is None:
        return ""
    if material == tape:
        return "테이프 재료에는 재료카드를 쓸 수 없습니다 — 값을 직접 넣으세요"
    if card_kind == "raw" and any(la.material == material for la in package.layers):
        return "시편의 판에는 원본 카드를 쓸 수 없습니다 — 값 카드를 고르거나 값을 직접 넣으세요"
    return ""


def check_package(package: PackageSpec) -> None:
    """PKG·시편 하나만 보고 하는 저장 검사(치수·재료 이름·재료 모델). 어기면 INVALID_INPUT."""
    issues: list[Issue] = list(validate_package(package))
    try:
        material_modes(package)
    except MatfitError as e:
        issues.extend(e.issues or (Issue(e.code, "package", e.message),))
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{'시편' if is_specimen(package) else '패키지'} 검사 실패: "
                          + "; ".join(i.message for i in issues), issues=tuple(issues))


def place_package(m: "ProjectManifest", package: PackageSpec, *, allow_drop_blocks: bool = False,
                  names_blank: bool = False) -> "ProjectManifest":
    """매니페스트에 PKG·시편을 넣은 것(순수, `ProjectService.update_package`의 규칙). 다른 종류로 바꾸면 라이브러리 연결을 뗀다."""
    old = m.package(package.package_id)
    check_package_slot(old, package, allow_drop_blocks=allow_drop_blocks)
    for lk in m.material_cards:
        if coupon_card_issue(package, lk.material, lk.kind):
            part, metal = ("tape", "arm") if package.frame is None else ("frame", "panel")
            name = "tape" if lk.material == tape_material_of(package) else metal
            raise _invalid(f"재료 {lk.material}에 재료카드가 연결돼 있습니다 — 다른 재료 이름을 쓰세요",
                           f"package.{part}.{name}_material")
    if names_blank and m.package("") is not None:
        if old is not None:
            raise _invalid(f"이미 있는 PKG ID입니다: {package.package_id}", "package.package_id")
        return replace(m, packages=tuple(p if p.package_id else package for p in m.packages),
                       specimens=tuple(s if s.package_id else replace(s, package_id=package.package_id)
                                       for s in m.specimens))
    if old is None:
        return replace(m, packages=m.packages + (package,))
    if m.library_specimens and specimen_kind(old) != specimen_kind(package):
        m = replace(m, library_specimens=tuple(k for k in m.library_specimens if k.package_id != package.package_id))
    return replace(m, packages=tuple(package if p.package_id == package.package_id else p for p in m.packages))


@dataclass(frozen=True, slots=True)
class MaterialWrite:
    """라이브러리 시편과 함께 넣는 재료 하나: 이 이름의 기준값과 재료카드 연결을 이것으로 바꾼다(재료 종류는 있을 때만)."""
    material: str
    values: tuple[tuple[str, float], ...] = ()
    family: str = ""
    card: CardEntry | None = None


def with_library_package(m: "ProjectManifest", package: PackageSpec, link: SpecimenLink,
                         writes: Sequence[MaterialWrite] = ()) -> "ProjectManifest":
    """매니페스트에 라이브러리 시편(단계 40)과 그 재료를 넣고 참조를 적은 것(순수). 저장할 수 없으면 INVALID_INPUT."""
    check_package(package)
    names, fams = {w.material for w in writes}, {w.material: w.family for w in writes if w.family}
    base = {k: v for k, v in m.baseline.as_dict().items() if k.partition(".")[0] not in names}
    base.update({f"{w.material}.{k}": float(v) for w in writes for k, v in w.values})
    cards = [lk for lk in m.material_cards if lk.material not in names]
    cards += [MaterialCardLink(w.material, w.card.card_id, w.card.sha256, w.card.kind,
                               "card" if w.card.kind == "raw" else str(w.card.mode)) for w in writes if w.card is not None]
    families = [f for f in m.material_families if f.material not in fams]
    families += [MaterialFamily(mat, fid, "user") for mat, fid in fams.items()]
    m = replace(m, baseline=ParameterSet.of(base), material_cards=tuple(sorted(cards, key=lambda lk: lk.material)),
                material_families=tuple(sorted(families, key=lambda f: f.material)))
    m = place_package(m, package, allow_drop_blocks=True)
    for w in writes:                         # 함께 쓰는 다른 시편에도 연결할 수 있는 카드여야 한다(`apply_material_card`와 같은 규칙)
        for p in m.packages:
            if w.card is not None and (why := coupon_card_issue(p, w.material, w.card.kind)):
                raise _invalid(f"{p.package_id}의 재료 {w.material}: {why}", "material")
    links = [k for k in m.library_specimens if k.package_id != link.package_id]
    return replace(m, library_specimens=tuple(sorted([*links, link], key=lambda k: k.package_id)))


def check_schema(schema: object) -> None:
    """프로젝트 스키마로 열 수 있는가(decode 전): v1 → MIGRATION_REQUIRED, 2가 아니면 INVALID_INPUT."""
    if schema == PROJECT_SCHEMA and not isinstance(schema, bool):
        return
    if schema == V1_SCHEMA and not isinstance(schema, bool):
        raise MatfitError(ErrorCode.MIGRATION_REQUIRED, MIGRATION_REQUIRED_MSG)
    raise MatfitError(ErrorCode.INVALID_INPUT,
                      f"알 수 없는 프로젝트 파일 형식 버전: {schema}(이 버전은 {PROJECT_SCHEMA}까지 읽음)")


def _invalid(msg: str, path: str = "") -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, path or "project", msg),))


def _check_id(value: str, what: str) -> None:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise _invalid(f"{what} ID 형식 오류: {value!r}", what)


def _test_kind(test_id: str) -> TestKind:
    k = TEST_KINDS.get(test_id)
    if k is None:
        raise _invalid(f"알 수 없는 시험 종류: {test_id!r}", "test_id")
    return k


TOE_UNCLEAR = ("곧게 오르는 구간이 뚜렷하지 않아 처음 휜 구간을 보정하지 않고 그대로 등록했습니다 — 끝점이 파손보다 너무 앞에 있거나, "
               "끝까지 휘는 곡선이거나, 잡음이 큰지 확인하세요")
TOE_MIXED = ("먼저 등록한 곡선과 새 곡선 가운데 한쪽만 처음 휜 구간을 보정했습니다. 0점이 서로 달라 평균이 어긋나니, [교체...]로 모든 "
             "파일을 같은 설정으로 다시 등록하세요")


def _toe_rows(info: object) -> list[tuple[str, float]]:
    """등록 기록(`meta.json`의 `import`)에 남은 곡선마다의 (휜 구간을 찾은 결과, 옮긴 폭 mm). 덧붙이기 전 기록까지 따라간다."""
    out: list[tuple[str, float]] = []
    while isinstance(info, Mapping):
        out += [(str(t.get("toe", "")), float(t.get("toe_mm", 0.0))) for t in info.get("trim") or ()]
        info = info.get("previous_import")
    return out


def _toe_mixed(before: object, new: Sequence[curve_table.TrimInfo]) -> bool:
    """덧붙이는 등록에서 한쪽에는 휜 구간을 없앤 곡선이, 다른 쪽에는 찾아 보지 않은 곡선이 있는가. `before` = 앞선 등록의 기록."""
    old, now = _toe_rows(before), [(t.toe, t.toe_mm) for t in new]

    def cut(rows: list[tuple[str, float]]) -> bool:
        return any(status == "found" for status, _ in rows)

    def unseen(rows: list[tuple[str, float]]) -> bool:
        return not rows or any(status == "" for status, _ in rows)
    return cut(old) and unseen(now) or cut(now) and unseen(old)


def _impact_record(case: CaseSpec) -> bool:
    """데이터를 충격 기록으로 정리하고 검사하는 시험인가(`domain/impact_record`)."""
    kind = TEST_KINDS.get(case.test_id)
    return kind is not None and kind.impact_record


def _lowpass_hz(case: CaseSpec) -> float:
    """이 시험이 데이터를 거른 뒤 견주는 주파수(0 = 거르지 않음)."""
    kind = TEST_KINDS.get(case.test_id)
    return 0.0 if kind is None else kind.lowpass_hz


def _load_fixed(case: CaseSpec) -> bool:
    """데이터를 넣어도 다시 계산할 하중 칸이 없는 케이스인가(종료 시간을 직접 정했고 속도를 데이터에서 정하지 않는 시험)."""
    link = link_for(case)
    return case.end_time_manual and "end_time" in dict(case.load) and not (link is not None and link.auto_velocity)


_X_KIND_KO = {"displacement": "변위", "time": "시간"}


def _check_x_kind(case: CaseSpec, x_kind: str) -> None:
    want = _test_kind(case.test_id).x_axis
    if x_kind != want:
        raise _invalid(f"케이스 {case.case_id}: 이 시험의 데이터는 가로축이 {_X_KIND_KO.get(want, want)}여야 합니다"
                       f"(지금 {_X_KIND_KO.get(x_kind, x_kind)})", "dataset")


def _is_dynamic(test_id: str) -> bool:
    """충격(동적) 시험인가(같은 계열의 설명서로 판단)."""
    k = TEST_KINDS.match(test_id)
    return k is not None and k.rate == "dynamic"


def _retargeted(m: "ProjectManifest", case_id: str, test_id: str) -> CaseSpec | None:
    """케이스 방식 바꾸기의 판정(순수, 저장 안 함): 바꾼 케이스, 같은 시험이면 None. 없는 케이스 → NOT_FOUND, 바꿀 수 없음
    (연결 없음·`RecipeLink.retarget` 거절) → INVALID_INPUT. `set_case_test`(잠금 안)와 `check_case_test`(미리 보기)가 같이 쓴다."""
    case = m.case(case_id)
    if case is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
    if case.test_id == test_id:
        return None
    link = link_for(case)
    if link is None:
        raise _invalid(f"케이스 {case_id}는 시험 방식을 바꿀 수 없습니다(시험 레시피를 쓰지 않는 시험)", "test_id")
    return link.retarget(case, test_id)


def _first_fit(m: "ProjectManifest", test_id: str) -> PackageSpec:
    """그 시험에 쓸 수 있는 첫 PKG·시편(없으면 첫 PKG — 맞지 않는 까닭은 컴파일이 알린다)."""
    return next((p for p in m.packages if package_test_issue(p, test_id) is None), m.packages[0])


@dataclass(frozen=True, slots=True)
class FitKeyOption:
    """4번 피팅 키 후보 한 개."""
    key: str                # <재료>.<파라미터>
    unit: str
    lower: float
    upper: float
    description: str
    has_baseline: bool      # PKG 재료 물성 표에 기준값이 있다
    role: str = "static"    # 재료 모델 파라미터 role(fixed|static|dynamic)
    reason: str = ""        # 이 단계에서 탐색할 수 없는 이유(빈 문자열 = 탐색 가능)
    bounds_source: str = "model"   # 범위 출처 auto(초기값 기준)|manual(사용자 지정)|model(모델 한계)

    @property
    def enabled(self) -> bool:
        return not self.reason


@dataclass(frozen=True, slots=True)
class ProjectManifest:
    schema_version: int
    project_id: str
    name: str
    unit_system: str
    packages: tuple[PackageSpec, ...]
    specimens: tuple[Specimen, ...]
    cases: tuple[CaseSpec, ...]
    baseline: ParameterSet
    search_bounds: tuple[tuple[str, float, float], ...]
    default_profile: str
    # [+ 시험]으로 켠 2. 모델 하위 탭(TestKind.model_tab 키). 케이스·레시피에서 읽히는 시험은 따로 저장하지 않는다.
    enabled_tests: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # True = `search_bounds`는 사용자가 고친 탐색 범위(나머지 키는 초기값 기준 자동, stage14).
    # False = 예전 프로젝트: `search_bounds`는 템플릿 고정 범위였으므로 무시하고 자동 범위를 쓴다([PKG 저장] 때 비운다).
    bounds_auto: bool = field(default=False, metadata={OMIT_DEFAULT: True})
    # 사용자 절대 한계(stage17): (키, 하한|None, 상한|None). 최적화기가 범위를 옮겨도 넘지 않는 선. 비면 모델 한계만.
    search_limits: tuple[tuple[str, float | None, float | None], ...] = field(
        default=(), metadata={OMIT_DEFAULT: True})
    # PKG 재료에 적용한 재료카드(단계 18, 재료 키 정렬). 비면 JSON·해시에서 빠진다(예전 프로젝트 바이트 불변).
    material_cards: tuple[MaterialCardLink, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 재료 분류(단계 22 K1, 재료 키 정렬): 재료 키 → 재료 계열(family). 비면 JSON·해시에서 빠진다.
    material_families: tuple[MaterialFamily, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 탐색 범위 출처 표시(단계 22 K1, 키 정렬): 카탈로그·이력 기반 제안을 적용한 키. 비면 JSON·해시에서 빠진다.
    bound_origins: tuple[BoundOrigin, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 라이브러리에서 불러왔거나 등록한 PKG·시편(단계 40): ID → 라이브러리 버전. 비면 JSON·해시에서 빠진다.
    library_specimens: tuple[SpecimenLink, ...] = field(default=(), metadata={OMIT_DEFAULT: True})

    def library_link(self, package_id: str) -> SpecimenLink | None:
        return next((k for k in self.library_specimens if k.package_id == package_id), None)

    def family_of(self, material: str) -> str | None:
        return next((f.family_id for f in self.material_families if f.material == material), None)

    def origins(self) -> dict[str, str]:
        return {o.key: o.origin for o in self.bound_origins}

    def card_link(self, material: str) -> MaterialCardLink | None:
        return link_of(self.material_cards, material)

    def manual_bounds(self) -> dict[str, tuple[float, float]]:
        """사용자 지정 탐색 범위 {키: (하한, 상한)}. 예전 프로젝트(템플릿 고정 범위)는 비어 있다."""
        return {k: (lo, hi) for k, lo, hi in self.search_bounds} if self.bounds_auto else {}

    def limits(self) -> dict[str, Limit]:
        """사용자 절대 한계 {키: (하한|None, 상한|None)}."""
        return {k: (lo, hi) for k, lo, hi in self.search_limits}

    def key_bounds(self, key: str, spec: "ParameterSpec", default_limit: Limit | None = None) -> KeyBounds:
        """한 계수의 실제 탐색 범위: 사용자 지정 > 초기값(기준값) 기준 자동 > 모델 범위(절대 한계가 있으면 유효 한계).
        초기값 = 기준값, 없으면 모델이 대신 쓰는 값(`initial_from`, 예: 동적 E ← 정적 E), 그것도 없으면 모델 기본값.
        `default_limit`(단계 22 K1): 사용자 한계가 없는 쪽의 절대 한계 기본값(재료 분류의 카탈로그 물리 한계)."""
        base = self.baseline.as_dict()
        x0 = base.get(key)
        if x0 is None and spec.initial_from:
            x0 = base.get(f"{key.partition('.')[0]}.{spec.initial_from}")
        return key_bounds(spec, spec.default if x0 is None else x0, self.manual_bounds().get(key),
                          self.limits().get(key), default_limit)

    def case(self, case_id: str) -> CaseSpec | None:
        return next((c for c in self.cases if c.case_id == case_id), None)

    def package(self, package_id: str) -> PackageSpec | None:
        return next((p for p in self.packages if p.package_id == package_id), None)


# ---------------------------------------------------------------- 2. 모델 하위 탭 = 프로젝트에 든 시험

# 탭 키·이름과 시험 → 탭 대응은 시험 종류 설명서(TEST_KINDS)가 정한다(예: 소형충격 탭 = CHIT + 예전 소형 충격).
_RECIPE_TEST_RE = re.compile(r"^\s*test:\s*['\"]?([A-Za-z0-9_.@-]+)", re.M)


def infer_tests(m: ProjectManifest, recipe_texts: Sequence[str] = (), recipe_tabs: Sequence[str] = ()) -> tuple[str, ...]:
    """프로젝트에 든 시험(2. 모델 하위 탭 키, 등록 순서) = 케이스 test_id ∪ 계획 단계 test ∪ `enabled_tests` ∪ `recipe_tabs`(시험
    레시피가 있는 탭). 새 프로젝트는 빈 튜플이다: 화면이 어떤 시험을 할지 묻는다. 모르는 시험의 케이스·단계만 있으면 전부(예전
    시험만 쓰는 탭은 빼고) — 탭이 사라져 막히지 않게 한다."""
    ids = [c.test_id for c in m.cases]
    for t in recipe_texts:
        ids += _RECIPE_TEST_RE.findall(t)
    tabs = tuple(key for key, _label in TEST_KINDS.model_tabs(include_legacy=True))
    found = {TEST_KINDS.model_tab_of(i) for i in ids} - {None}
    found |= {*m.enabled_tests, *recipe_tabs} & set(tabs)
    if ids and not found:
        return tuple(key for key, _label in TEST_KINDS.model_tabs())
    return tuple(k for k in tabs if k in found)


# ---------------------------------------------------------------- 정규화 데이터셋 IO (내부)

def _fmt(v: float) -> str:
    return repr(float(v))


def _csv(header: Sequence[str], cols: Sequence[np.ndarray]) -> bytes:
    lines = [",".join(header)]
    for row in zip(*cols):
        lines.append(",".join(_fmt(v) for v in row))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _parse_csv(data: bytes) -> tuple[list[str], list[list[str]]]:
    rows = [ln.split(",") for ln in data.decode("utf-8").splitlines() if ln.strip()]
    return rows[0], rows[1:]


def dataset_meta_path(dataset_id: str) -> str:
    return f"{NORMALIZED_DIR}/{dataset_id}/meta.json"


def load_observation(files: ProjectFiles, meta_rel: str, expect_sha256: str | None = None) -> ObservationSet:
    """정규화 데이터셋 `meta.json`(과 target.csv·band.csv)을 ObservationSet으로 읽는다."""
    import json

    meta = json.loads(files.read_bytes(meta_rel, expect_sha256))
    base = meta_rel.rsplit("/", 1)[0]
    x_kind = AxisKind(meta["x_kind"])
    _, rows = _parse_csv(files.read_bytes(f"{base}/target.csv", meta["target_sha256"]))
    arr = np.array([[float(v) for v in r] for r in rows])
    target = CurveSeries(arr[:, 0], arr[:, 1], x_kind, AxisKind.FORCE, meta["x_unit"], meta["y_unit"],
                         source_sha256=meta["target_sha256"], synthetic=bool(meta["synthetic"]),
                         label=f"{meta['dataset_id']}:target", history=tuple(meta["history"]))
    band = None
    if meta.get("band_sha256"):
        _, brows = _parse_csv(files.read_bytes(f"{base}/band.csv", meta["band_sha256"]))
        b = np.array([[float(v) for v in r] for r in brows]) if brows else np.zeros((0, 6))
        band = CurveBand(x=b[:, 0], mean=b[:, 1], min=b[:, 2], max=b[:, 3], std=b[:, 4], cov_pct=b[:, 5],
                         n_curves=int(meta["n_curves"]), x_kind=x_kind, x_unit=meta["x_unit"],
                         y_unit=meta["y_unit"], status=meta["band_status"],
                         source_hashes=tuple(meta["source_hashes"]))
    qc = decode(InstrumentQC | None, meta.get("qc"))
    return ObservationSet(
        dataset_id=meta["dataset_id"], case_id=meta["case_id"], role=meta["role"], target=target,
        band=band, replicates=tuple(meta["replicates"]), failure_observed=meta["failure_observed"],
        qc=qc, target_choice=meta["target_choice"],
    )


def load_replicates(files: ProjectFiles, meta_rel: str, expect_sha256: str | None = None) -> tuple[CurveSeries, ...]:
    """정규화 데이터셋의 반복 곡선(curves.csv)을 등록한 순서대로. `load_observation`이 주는 곡선은 이것들의 평균이다."""
    import json

    meta = json.loads(files.read_bytes(meta_rel, expect_sha256))
    base = meta_rel.rsplit("/", 1)[0]
    _, rows = _parse_csv(files.read_bytes(f"{base}/curves.csv", meta["curves_sha256"]))
    groups: dict[str, list[tuple[float, float]]] = {}
    for r in rows:
        groups.setdefault(r[0], []).append((float(r[1]), float(r[2])))
    x_kind = AxisKind(meta["x_kind"])
    out = []
    for name in meta["replicates"]:
        pts = np.array(groups.get(name, ()), dtype=float).reshape(-1, 2)
        out.append(CurveSeries(pts[:, 0], pts[:, 1], x_kind, AxisKind.FORCE, meta["x_unit"], meta["y_unit"],
                               source_sha256=meta["curves_sha256"], synthetic=bool(meta["synthetic"]),
                               label=name))
    return tuple(out)


class ProjectService:
    def __init__(self, files: ProjectFiles, importer: CurveImporter, catalog: ProfileCatalog,
                 registry: Registry, *, lock: ProjectLock | None = None) -> None:
        self._files = files
        self._importer = importer
        self._catalog = catalog
        self._registry = registry
        # project.json 읽기-바꾸기-저장(`_mutate`)을 한 번에 하나씩: 배경 작업 스레드의 쓰기가 화면의 바로 저장과 겹쳐도
        # 한쪽 편집을 잃지 않게 한다(같은 스레드 안의 겹친 호출은 허용 — RLock). 프로세스 사이는 `_project_lock`(OS 잠금,
        # 단계 20 A2 §9.6): 잡는 순서는 언제나 이 RLock → 프로젝트 잠금(`hold_lock`).
        self._lock = threading.RLock()
        self._project_lock: ProjectLock = lock if lock is not None else NullProjectLock()
        self.last_saved_hash: str | None = None    # 이 서비스가 마지막으로 쓴 project.json 해시(GUI 외부 변경 감지)
        self._chit: tuple[object, object, Path | None] | None = None
        self._prune_recipes: object | None = None      # (files, case_id) → 정리 내역, bootstrap이 붙인다
        self.last_recipe_refs: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = ()
        self._join_recipes: object | None = None       # (files, case_id, test_id) → 넣은 내역, bootstrap이 붙인다
        self.last_recipe_joins: tuple[tuple[str, tuple[str, ...]], ...] = ()
        self._retarget_profiles: object | None = None  # (files, old, new) → 바꾼 레시피 경로, bootstrap이 붙인다
        self.last_end_time_kept: tuple[str, ...] = ()   # 마지막 시험 레시피 연결에서 직접 정한 종료 시간을 지킨 케이스
        self.last_data_notes: tuple[str, ...] = ()     # 마지막 표 등록에서 사용자가 고쳐야 할 데이터 문제(파일마다)
        self.last_load_gap = ""         # 마지막 데이터 등록에서 하중을 데이터에 맞추지 못한 이유(맞췄으면 빈 글)
        self.last_profile_retargets: tuple[str, ...] = ()
        self._cards: MaterialCardLibrary | None = None   # 전역 재료카드 라이브러리(단계 18), bootstrap이 붙인다
        self._methods_for: object | None = None        # 시편 → 대상으로 켠 시험 레시피(시편 삭제 거절), bootstrap이 붙인다
        self._method_tabs: object | None = None        # 시편 → 그 시험 레시피가 있는 탭의 이름
        self._recipe_tabs: Callable[[], Sequence[str]] | None = None     # 시험 레시피가 있는 탭 키, bootstrap이 붙인다
        self._method_friction: object | None = None    # 조건 케이스 마찰 → 방법(단계 18 D2), bootstrap이 붙인다
        self.last_friction_methods: tuple[str, ...] = ()     # 마지막 set_friction이 같은 값을 쓴 방법
        self.last_friction_warnings: tuple[Issue, ...] = ()  # 마지막 set_friction이 방법에 쓰지 못한 경고

    # -------------------------------------------------------------- 매니페스트

    def init_project(self, project_id: str, name: str, profile: str = "local_dyna") -> ProjectManifest:
        """시편·시험·계획이 없는 빈 프로젝트. `profile` = 처음 쓸 솔버 실행 설정."""
        if self._files.exists(PROJECT_FILE):
            raise MatfitError(ErrorCode.INVALID_STATE, "이미 프로젝트가 있다")
        m = ProjectManifest(PROJECT_SCHEMA, project_id, name, U.REQUIRED_UNIT_SYSTEM, (), (), (),
                            ParameterSet(()), (), profile, bounds_auto=True)
        for d in ("config", "recipes", "inputs", "library", ".runtime"):
            self._files.write_bytes_atomic(f"{d}/.keep", b"", kind="placeholder")
        self._files.write_json_atomic("config/project_defaults.json", {}, kind="project_defaults")
        self.save(m)
        return m

    # -------------------------------------------------------------- 잠금·기대 해시(단계 20 A2 §9.6)

    def _root_text(self) -> str:
        root = getattr(self._files, "root", None)
        return "" if root is None else str(Path(root).resolve())

    def _with_root(self, e: MatfitError) -> MatfitError:
        """CONFLICT `detail`에 `project_root`(이 프로젝트 절대 경로)를 더한 오류(이미 있으면 그대로)."""
        if any(k == "project_root" for k, _ in e.detail):
            return e
        return MatfitError(e.code, e.message, retryable=e.retryable, issues=e.issues,
                           detail=(*e.detail, ("project_root", self._root_text())))

    @contextmanager
    def hold_lock(self) -> Iterator[None]:
        """프로젝트 잠금(같은 프로세스 스레드 잠금 → OS 잠금, 최대 `LOCK_TIMEOUT_S`). 재진입 가능. 못 잡으면 CONFLICT
        `lock_timeout`(retryable, detail `waited_s`·`lock_path`·`holder`·`project_root`)."""
        start = time.monotonic()
        if not self._lock.acquire(timeout=LOCK_TIMEOUT_S):
            waited = f"{time.monotonic() - start:.1f}"
            raise MatfitError(ErrorCode.CONFLICT, f"프로젝트 잠금 대기 {waited} s 초과(같은 프로그램의 다른 작업)",
                              retryable=True,
                              detail=(("reason", "lock_timeout"), ("waited_s", waited),
                                      ("lock_path", self._project_lock.path), ("holder", ""),
                                      ("project_root", self._root_text())))
        try:
            with ExitStack() as stack:
                try:
                    stack.enter_context(self._project_lock.hold(max(LOCK_TIMEOUT_S - (time.monotonic() - start), 0.0)))
                except MatfitError as e:
                    raise (self._with_root(e) if e.code == ErrorCode.CONFLICT else e) from None
                yield
        finally:
            self._lock.release()

    def _current_hash(self) -> str:
        """지금 project.json 해시(없으면 "")."""
        return self.manifest_hash() if self._files.exists(PROJECT_FILE) else ""

    def _check_hash(self, expected_hash: str) -> None:
        current = self._current_hash()
        if current != expected_hash:
            raise MatfitError(ErrorCode.CONFLICT,
                              "그사이 GUI 등에서 프로젝트가 바뀌었습니다. 다시 읽은 뒤 하세요(project.json이 기대한 것과 다름)",
                              retryable=False,
                              detail=(("reason", "hash_mismatch"), ("expected_hash", str(expected_hash)),
                                      ("current_hash", current), ("path", PROJECT_FILE),
                                      ("project_root", self._root_text())))

    @contextmanager
    def guard(self, expected_hash: str | None) -> Iterator[None]:
        """잠금을 잡고 해시를 확인한 채로 블록을 실행한다(에이전트 쓰기 도구가 핸들러 전체를 감싼다). 블록 안의
        `save`·`_mutate`는 재진입. `expected_hash`가 None이면 확인 없이 잠금만."""
        with self.hold_lock():
            if expected_hash is not None:
                self._check_hash(expected_hash)
            yield

    def save(self, manifest: ProjectManifest, expected_hash: str | None = None) -> ArtifactRef:
        """매니페스트 저장(잠금 안에서 원자적 쓰기). `expected_hash`를 주면 지금 project.json 해시와 같을 때만 쓴다
        (다르면 CONFLICT `hash_mismatch`, 파일이 없으면 지금 해시 ""). 스키마가 `PROJECT_SCHEMA`가 아니면 INVALID_STATE
        (코드 버그 방지 — v1은 변환기만 쓴다)."""
        if manifest.schema_version != PROJECT_SCHEMA:
            raise MatfitError(ErrorCode.INVALID_STATE,
                              f"프로젝트 파일 형식 버전 {manifest.schema_version}로 저장할 수 없다(이 버전은 {PROJECT_SCHEMA})")
        with self.hold_lock():
            if expected_hash is not None:
                self._check_hash(expected_hash)
            ref = self._files.write_json_atomic(PROJECT_FILE, manifest, kind="project")
            self.last_saved_hash = content_hash(manifest)
        return ref

    def load(self) -> ProjectManifest:
        """매니페스트 판독. 없음 → NOT_FOUND, 스키마를 decode보다 먼저 본다(v1 → MIGRATION_REQUIRED, 모르는 값 →
        INVALID_INPUT)."""
        if not self._files.exists(PROJECT_FILE):
            raise MatfitError(ErrorCode.NOT_FOUND, "project.json 없음")
        raw = self._files.read_json(PROJECT_FILE)
        check_schema(raw.get("schema_version") if isinstance(raw, Mapping) else None)
        m: ProjectManifest = decode(ProjectManifest, raw)
        U.require_unit_system(m.unit_system)
        return m

    def manifest_hash(self) -> str:
        """`project.json` 정규 JSON SHA-256(`content_hash`, 단계 20 에이전트 도구가 변경 감지에 쓴다). 없으면 NOT_FOUND."""
        if not self._files.exists(PROJECT_FILE):
            raise MatfitError(ErrorCode.NOT_FOUND, "project.json 없음")
        return content_hash(self._files.read_json(PROJECT_FILE))

    # -------------------------------------------------------------- 레시피

    def save_recipe(self, rel: str, text: str) -> ArtifactRef:
        """레시피 텍스트를 `recipes/` 아래에 원자적으로 저장한다(수동 피팅 UI의 `recipes/_fit_<stage>.yaml` 등).

        내용 검증은 하지 않는다 — 저장 뒤 `RunService.validate_recipe`로 검증한다.
        """
        parts = rel.replace("\\", "/").split("/")
        if (len(parts) < 2 or parts[0] != "recipes" or any(p in ("", ".", "..") for p in parts)
                or ":" in rel or not parts[-1].lower().endswith((".yaml", ".yml", ".json"))):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"계획 파일은 recipes/ 아래 .yaml/.yml/.json으로만 저장한다: {rel}")
        return self._files.write_bytes_atomic("/".join(parts), text.encode("utf-8"), kind="recipe")

    # -------------------------------------------------------------- 데이터셋

    def import_dataset(self, sources: Sequence[Path], mapping: ImportSpec, case_id: str,
                       band: BandSpec = BandSpec(), qc_group: str | None = None,
                       qc_values: Sequence[float] = ()) -> ObservationSet:
        """열 설정(`ImportSpec`)으로 읽은 파일을 케이스 데이터셋으로 등록한다(CLI). 충격 기록(`TestKind.impact_record`)은
        `import_table`처럼 첫 충격까지만 남기고 고칠 것을 `last_data_notes`에 적고 하중을 데이터에 맞춘다."""
        self.last_load_gap, self.last_data_notes = "", ()
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if not sources:
            raise MatfitError(ErrorCode.INVALID_INPUT, "원본 파일이 없다")
        curves: list[CurveSeries] = []
        raw_refs: list[ArtifactRef] = []
        for i, src in enumerate(sources):
            data = Path(src).read_bytes()
            sha = sha256_bytes(data)
            input_id = "in-" + sha[:12]
            ref = self._files.write_bytes_atomic(f"inputs/raw/{input_id}/{Path(src).name}", data,
                                                 kind="raw_curve")
            raw_refs.append(ref)
            rep = mapping.replicate_id or f"r{i + 1:02d}"
            curve = self._importer.read(ref, replace(mapping, replicate_id=rep))
            if _impact_record(case) and curve.x_kind == AxisKind.TIME:
                curve = first_impact(curve)
                self._note_record(curve, Path(src), len(sources), case)
            curves.append(curve)
        qc = None
        if qc_group is not None:
            qc = compute_instrument_qc(qc_group, "max_load", U.FORCE, list(qc_values),
                                       [r.sha256 for r in raw_refs])
        obs = self._register_dataset(case_id, curves, band, tuple(raw_refs), qc)
        if _impact_record(case):
            self._fit_load(case_id)
        return obs

    def _note_record(self, curve: CurveSeries, source: Path, files: int, case: CaseSpec, rows: np.ndarray | None = None) -> None:
        """충격 기록에서 사용자가 고쳐야 할 것을 `last_data_notes`에 더한다(파일이 여럿이면 파일 이름과 함께)."""
        name = f"{source.name}: " if files > 1 else ""
        self.last_data_notes += tuple(name + n for n in record_notes(curve.x, curve.y, _lowpass_hz(case), rows))

    def _fit_load(self, case_id: str) -> None:
        """등록한 데이터에 하중(종료 시간·속도)을 맞춘다. 못 맞추면(판 재료 값·확정 전 등) 하중은 예전 값 그대로 두고 이유를
        `last_load_gap`에 남긴다: 값이 갖춰지면 다시 계산한다."""
        try:
            self.apply_auto_end_time(case_id)
        except MatfitError as e:
            self.last_load_gap = e.message

    def add_example_curves(self, case_id: str, curves: Sequence[CurveSeries],
                           import_meta: Mapping[str, object] | None = None) -> ObservationSet:
        """예시 곡선(계산으로 만든 것, `synthetic=True`)을 데이터로 등록하고 하중을 맞춘다. 가상 표시가 없는 곡선은
        받지 않는다: 이 데이터로 얻은 결과에는 예제 표시가 붙어야 한다(`example_mark`)."""
        if not curves or not all(c.synthetic for c in curves):
            raise _invalid("예시 곡선에는 가상 데이터 표시(synthetic)가 있어야 합니다", "curves")
        obs = self._register_dataset(case_id, curves, BandSpec(), import_meta=import_meta)
        self.apply_auto_end_time(case_id)
        return obs

    def _register_dataset(self, case_id: str, curves: Sequence[CurveSeries], band_spec: BandSpec,
                          raw_refs: tuple[ArtifactRef, ...] = (),
                          qc: InstrumentQC | None = None,
                          import_meta: Mapping[str, object] | None = None) -> ObservationSet:
        """정규화 곡선을 밴드·타깃으로 정리해 `inputs/normalized/<dataset_id>/`에 등록하고 케이스에 연결."""
        manifest = self.load()
        case = manifest.case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        for c in curves:
            if c.y_unit != U.FORCE:
                raise MatfitError(ErrorCode.INVALID_INPUT, "힘 단위는 N이어야 한다")
        starts: list[float] = []
        if _impact_record(case) and curves[0].x_kind == AxisKind.TIME:
            tidy = [from_first_load(c) for c in curves]
            curves, starts = [c for c, _ in tidy], [s for _, s in tidy]
            band_spec = replace(band_spec, n_points=max(band_spec.n_points, *(c.x.size for c in curves)))
        band = build_band(curves, band_spec)
        target = band.target_curve(band_spec.target)
        first = curves[0]
        reps = tuple(c.label or f"r{i + 1:02d}" for i, c in enumerate(curves))
        rep_col: list[str] = []
        xs: list[float] = []
        ys: list[float] = []
        for name, c in zip(reps, curves):
            rep_col += [name] * c.x.size
            xs += c.x.tolist()
            ys += c.y.tolist()
        curves_csv = ("replicate,x,y\n" + "".join(
            f"{r},{_fmt(x)},{_fmt(y)}\n" for r, x, y in zip(rep_col, xs, ys))).encode("utf-8")
        band_csv = _csv(("x", "mean", "min", "max", "std", "cov_pct"),
                        (band.x, band.mean, band.min, band.max, band.std, band.cov_pct))
        target_csv = _csv(("x", "y"), (target.x, target.y))
        failed, _ = detect_failure(target, FailureRule())
        meta = {
            "case_id": case_id, "role": case.role, "x_kind": first.x_kind.value,
            "x_unit": first.x_unit, "y_unit": first.y_unit,
            "synthetic": any(c.synthetic for c in curves), "replicates": list(reps),
            "failure_observed": failed, "qc": to_jsonable(qc), "target_choice": band_spec.target,
            "band_status": band.status, "n_curves": band.n_curves,
            "source_hashes": list(band.source_hashes),
            "history": list(target.history),
            "raw": to_jsonable(raw_refs),
            "curves_sha256": sha256_bytes(curves_csv), "band_sha256": sha256_bytes(band_csv),
            "target_sha256": sha256_bytes(target_csv),
        }
        if starts:                                    # 정리하기 전 기록에서 하중이 걸리기 시작한 시각
            meta["first_load_s"] = starts
        if import_meta is not None:
            meta["import"] = to_jsonable(dict(import_meta))
        dataset_id = "ds-" + content_hash(meta)[:12]
        meta["dataset_id"] = dataset_id
        base = f"{NORMALIZED_DIR}/{dataset_id}"
        self._files.write_bytes_atomic(f"{base}/curves.csv", curves_csv, kind="curves_csv")
        self._files.write_bytes_atomic(f"{base}/band.csv", band_csv, kind="band_csv")
        self._files.write_bytes_atomic(f"{base}/target.csv", target_csv, kind="target_csv")
        self._files.write_json_atomic(f"{base}/meta.json", meta, kind="dataset_meta")
        def link(mm: ProjectManifest) -> ProjectManifest:     # 그사이 다른 편집이 저장됐을 수 있다: 다시 읽어 그 케이스만
            if mm.case(case_id) is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
            return replace(mm, cases=tuple(replace(c, dataset_id=dataset_id) if c.case_id == case_id else c
                                           for c in mm.cases))
        self._mutate(link)
        return load_observation(self._files, f"{base}/meta.json")

    def register_curves(self, case_id: str, curves: Sequence[CurveSeries], band: BandSpec = BandSpec(),
                        import_meta: Mapping[str, object] | None = None) -> ObservationSet:
        """이미 정규화된 곡선(예: 산포 분석 대표 커브)을 원본 파일 없이 케이스 데이터셋으로 등록한다."""
        if not curves:
            raise _invalid("곡선이 없다", "curves")
        return self._register_dataset(case_id, curves, band, (), None, import_meta=import_meta)

    def dataset_curves(self, case_id: str) -> tuple[CurveSeries, ...]:
        """케이스 데이터셋의 반복 곡선(curves.csv)을 replicate 순서대로 돌려준다."""
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            raise MatfitError(ErrorCode.NOT_FOUND, f"케이스 {case_id}의 관측 시험 데이터 없음")
        return load_replicates(self._files, dataset_meta_path(case.dataset_id))

    def toe_shifts(self, case_id: str) -> tuple[float, ...]:
        """등록할 때 처음 휜 구간을 없앤 곡선마다 0점을 옮긴 폭 [mm]. 없으면 빈 튜플."""
        import json

        case = self.load().case(case_id)
        if case is None or case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            return ()
        meta = json.loads(self._files.read_bytes(dataset_meta_path(case.dataset_id)))
        return tuple(mm for status, mm in _toe_rows(meta.get("import")) if status == "found")

    def dataset_shared_from(self, case_id: str) -> str | None:
        """케이스 데이터셋이 다른 케이스에 등록된 것(케이스 복제로 공유)이면 그 케이스 ID, 아니면 None."""
        import json

        case = self.load().case(case_id)
        if case is None or case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            return None
        try:
            owner = json.loads(self._files.read_bytes(dataset_meta_path(case.dataset_id))).get("case_id")
        except (MatfitError, ValueError, AttributeError):
            return None
        return str(owner) if owner and owner != case_id else None

    def observation(self, case_id: str) -> ObservationSet:
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            raise MatfitError(ErrorCode.NOT_FOUND, f"케이스 {case_id}의 관측 시험 데이터 없음")
        return load_observation(self._files, dataset_meta_path(case.dataset_id))

    # -------------------------------------------------------------- 케이스·편집

    def _mutate(self, fn, expected_hash: str | None = None) -> ProjectManifest:
        """매니페스트를 다시 읽어 `fn(manifest) -> manifest`로 바꾸고 저장한다. 읽기부터 저장까지 프로젝트 잠금 안에서
        한다(다른 스레드·프로세스의 쓰기는 기다린다 — 그사이 저장된 편집을 옛 매니페스트로 덮어쓰지 않게).
        `expected_hash`를 주면 읽기 전 project.json 해시가 같아야 한다(CONFLICT `hash_mismatch`)."""
        with self.hold_lock():
            if expected_hash is not None:
                self._check_hash(expected_hash)
            m = fn(self.load())
            self.save(m)
        return m

    def add_case(self, case: CaseSpec, join_stages: bool = True) -> ProjectManifest:
        """케이스 추가. 피팅 케이스는 같은 시험의 레시피 단계 `cases`에도 넣는다(`join_stages`, 내역 =
        `last_recipe_joins`)."""
        _check_id(case.case_id, "case")
        _check_id(case.specimen_id, "specimen")

        def fn(m: ProjectManifest) -> ProjectManifest:
            if m.case(case.case_id) is not None:
                raise _invalid(f"이미 있는 케이스: {case.case_id}", "case_id")
            specimens = m.specimens
            if not any(s.specimen_id == case.specimen_id for s in specimens):
                if not m.packages:
                    raise MatfitError(ErrorCode.NOT_FOUND, "패키지가 없어 시편을 만들 수 없다")
                specimens = specimens + (Specimen(case.specimen_id, _first_fit(m, case.test_id).package_id),)
            return replace(m, specimens=specimens, cases=m.cases + (case,))
        m = self._mutate(fn)
        self._join(case, join_stages)
        return m

    def _join(self, case: CaseSpec, join_stages: bool) -> None:
        ok = join_stages and case.role == "fit" and callable(self._join_recipes)
        self.last_recipe_joins = self._join_recipes(self._files, case.case_id, case.test_id) if ok else ()  # type: ignore[misc]

    def join_stages(self, case_id: str) -> str:
        """저장된 케이스를 같은 시험의 레시피 단계에 넣는다(`add_case(join_stages=False)`로 먼저 추가한 뒤, 조건 적용 등이
        끝나고 넣을 때 — 되돌릴 때 레시피 파일을 다시 쓰지 않게). 반환 = 안내 글(`recipe_joins_note`)."""
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        self._join(case, True)
        return self.recipe_joins_note()

    def attach_recipe_joiner(self, fn: object) -> None:
        self._join_recipes = fn

    def recipe_joins_note(self) -> str:
        """마지막 케이스 추가·복제가 레시피 단계에 넣은 내역(화면 안내용, 없으면 빈 문자열)."""
        if not self.last_recipe_joins:
            return ""
        parts = [f"{rel.split('/')[-1]}: {', '.join(st)}" for rel, st in self.last_recipe_joins]
        return " 피팅 단계에도 넣었습니다(" + "; ".join(parts) + ")."

    def copy_case(self, source_id: str, new_id: str, join_stages: bool = False) -> ProjectManifest:
        """케이스 복제(데이터셋 공유). `join_stages`면 피팅 케이스를 같은 시험의 레시피 단계에도 넣는다."""
        _check_id(new_id, "case")

        def fn(m: ProjectManifest) -> ProjectManifest:
            src = m.case(source_id)
            if src is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {source_id}")
            if m.case(new_id) is not None:
                raise _invalid(f"이미 있는 케이스: {new_id}", "case_id")
            return replace(m, cases=m.cases + (replace(src, case_id=new_id),))
        m = self._mutate(fn)
        new = m.case(new_id)
        if new is not None:
            self._join(new, join_stages)
        return m

    def delete_case(self, case_id: str) -> ProjectManifest:
        """케이스 삭제. 레시피 단계가 그 케이스를 참조하면 함께 뺀다(내역 = `last_recipe_refs`)."""
        def fn(m: ProjectManifest) -> ProjectManifest:
            if m.case(case_id) is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
            return replace(m, cases=tuple(c for c in m.cases if c.case_id != case_id))
        m = self._mutate(fn)
        self.last_recipe_refs = self._prune_recipes(self._files, case_id) if callable(self._prune_recipes) else ()
        return m

    def attach_recipe_pruner(self, fn: object) -> None:
        self._prune_recipes = fn

    def recipe_refs_note(self) -> str:
        """마지막 케이스 삭제가 레시피에서 뺀 내역(화면 안내용, 없으면 빈 문자열)."""
        if not self.last_recipe_refs:
            return ""
        parts = [f"{rel.split('/')[-1]}: {', '.join(st)}" for rel, st, _ in self.last_recipe_refs]
        empty = [s for _, _, e in self.last_recipe_refs for s in e]
        note = " 계획 파일의 단계에서도 뺐습니다(" + "; ".join(parts) + ")."
        if empty:
            note += f" 단계 {', '.join(empty)}에는 케이스가 없으니 실행 전에 케이스를 넣으세요."
        return note

    def specimen_for(self, package_id: str) -> str:
        """PKG의 시편 ID: 그 PKG를 쓰는 첫 시편, 없으면 `spec_<p>`(겹치면 `_2`, `_3` …)를 만들어 저장한다(단계 18 E B4).
        없는 PKG → NOT_FOUND."""
        m = self.load()
        if m.package(package_id) is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 패키지: {package_id}")
        sp = next((s for s in m.specimens if s.package_id == package_id), None)
        if sp is not None:
            return sp.specimen_id
        taken = {s.specimen_id for s in m.specimens}
        stem = f"spec_{package_id}"[:60]
        sid, n = stem, 2
        while sid in taken:
            sid, n = f"{stem}_{n}", n + 1
        _check_id(sid, "specimen")

        def fn(mm: ProjectManifest) -> ProjectManifest:
            if any(s.specimen_id == sid for s in mm.specimens):
                return mm
            return replace(mm, specimens=mm.specimens + (Specimen(sid, package_id),))
        self._mutate(fn)
        return sid

    def drop_unused_specimens(self, specimen_ids: Iterable[str]) -> tuple[str, ...]:
        """주어진 시편 중 어느 케이스도 쓰지 않는 것을 지운다(`specimen_for`로 만든 뒤 케이스 추가를 되돌릴 때). 지울 것이
        없으면 저장하지 않는다. 반환 = 지운 시편."""
        ids = set(specimen_ids)
        if not ids:
            return ()
        with self.hold_lock():
            m = self.load()
            used = {c.specimen_id for c in m.cases}
            drop = tuple(s.specimen_id for s in m.specimens if s.specimen_id in ids and s.specimen_id not in used)
            if drop:
                self.save(replace(m, specimens=tuple(s for s in m.specimens if s.specimen_id not in drop)))
        return drop

    def update_case(self, case: CaseSpec) -> ProjectManifest:
        def fn(m: ProjectManifest) -> ProjectManifest:
            if m.case(case.case_id) is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case.case_id}")
            return replace(m, cases=tuple(case if c.case_id == case.case_id else c for c in m.cases))
        return self._mutate(fn)

    def set_case_test(self, case_id: str, test_id: str) -> ProjectManifest:
        """케이스의 시험 방식 바꾸기(단계 29 C1b, 예: 준정적 ↔ 충격 압축): 케이스마다 시험을 고르는 연결
        (`RecipeLink.per_case_test`)에서 같은 연결·같은 탭의 시험으로만, 시험 데이터가 없을 때만 바꾼다(`RecipeLink.retarget`).
        바꾼 뒤 옛 시험의 레시피 단계에서 빼고(내역 = `last_recipe_refs`) 피팅 케이스면 새 시험의 단계에 넣는다(`last_recipe_joins`,
        `add_case`와 같은 규칙). 같은 시험이면 아무것도 쓰지 않는다. 없는 케이스 → NOT_FOUND, 바꿀 수 없음 → INVALID_INPUT.
        읽기·검사(데이터 붙은 케이스 거절)·`retarget`·교체를 한 프로젝트 잠금 안에서 한다(`_mutate`와 같은 까닭: 잠금 밖에서
        읽은 케이스로 갈아 끼우면 그사이 다른 쓰기가 붙인 데이터 연결을 덮는다). 같은 시험이면 저장하지 않으려고 `_mutate`
        대신 잠금을 직접 잡는다."""
        with self.hold_lock():
            m = self.load()
            new = _retargeted(m, case_id, test_id)
            if new is None:
                self.last_recipe_refs, self.last_recipe_joins = (), ()
                return m
            m = replace(m, cases=tuple(new if c.case_id == case_id else c for c in m.cases))
            self.save(m)
        self.last_recipe_refs = self._prune_recipes(self._files, case_id) if callable(self._prune_recipes) else ()
        self._join(new, True)
        return m

    def check_case_test(self, case_id: str, test_id: str) -> None:
        """`set_case_test`가 받을지 저장값으로 미리 본다(읽기만, 잠금·쓰기 없음). 거절할 것이면 `set_case_test`와 같은 오류
        (NOT_FOUND·INVALID_INPUT — 데이터 붙은 케이스·다른 탭·방식을 고르지 않는 연결)를 낸다. 화면이 저장 안 한 하중 편집을
        먼저 저장하기 전에 불러, 거절될 바꾸기에서는 아무것도 쓰지 않게 한다."""
        _retargeted(self.load(), case_id, test_id)

    def case_geometry_issues(self, case_id: str) -> tuple[Issue, ...]:
        """케이스 시험 설정(지그·span·스팬 이동)이 그 PKG에 맞는지 메쉬 없이 검사한다(저장 때 바로 알림용).
        PKG = 케이스 시편의 패키지(없으면 그 시험에 쓸 수 있는 첫 패키지)."""
        m = self.load()
        c = m.case(case_id)
        if c is None or not m.packages:
            return ()
        sp = next((s for s in m.specimens if s.specimen_id == c.specimen_id), None)
        pkg = (m.package(sp.package_id) if sp is not None else None) or _first_fit(m, c.test_id)
        try:
            setup = self._registry.get("test", c.test_id).setup(c)  # type: ignore[attr-defined]
        except MatfitError as e:
            return tuple(e.issues) or (Issue(e.code, "case", e.message),)
        return tuple(validate_setup(pkg, setup))

    def update_package(self, package: PackageSpec, *, allow_drop_blocks: bool = False,
                       names_blank: bool = False) -> ProjectManifest:
        """PKG 저장(같은 ID면 교체). 블록 PKG를 블록 없이 덮는 것은 기본 거절이고 PKG 탭 편집기만
        `allow_drop_blocks=True`로 허용한다(블록 수를 1로 줄인 뒤 저장, 단계 16 PR C). 새 PKG ID는
        `MAX_NEW_PACKAGE_ID`자 이하(조합 ID 규칙, 단계 17) — 이미 있는 PKG는 그대로 허용. 테이프 시편(단계 27 T2-1)도
        여기로 저장한다: 재료카드를 쓸 수 없는 재료 이름과, PKG와 테이프 시편이 서로의 ID를 덮는 저장은 거절한다. 빈 ID는
        거절한다. `names_blank` = 예전에 ID 없이 저장된 PKG에 ID를 정하는 저장: 그 PKG를 대신하고 시편 연결도 옮긴다."""
        check_package(package)
        return self._mutate(lambda m: place_package(m, package, allow_drop_blocks=allow_drop_blocks,
                                                    names_blank=names_blank))

    def put_library_package(self, package: PackageSpec, link: SpecimenLink, writes: Sequence[MaterialWrite] = ()
                            ) -> ProjectManifest:
        """라이브러리 시편 저장(단계 40): 형상·재료 값·재료 종류·카드 연결·라이브러리 참조를 저장 한 번으로 쓴다. 카드 사본은 먼저
        쓴다(저장이 거절되면 쓰지 않는 사본만 남는다)."""
        with self.hold_lock():
            with_library_package(self.load(), package, link, writes)         # 거절될 것이면 카드 사본도 남기지 않는다
            for w in writes:
                if w.card is not None and self._cards is not None:
                    self._copy_card(*self._cards.card_files(w.card.card_id))
            return self._mutate(lambda m: self._relink(with_library_package(m, package, link, writes)))

    def set_library_link(self, link: SpecimenLink) -> ProjectManifest:
        """PKG·시편의 라이브러리 참조만 바꿔 적는다(등록한 뒤). 없는 PKG·시편이면 NOT_FOUND."""
        def fn(m: ProjectManifest) -> ProjectManifest:
            if m.package(link.package_id) is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 패키지: {link.package_id}")
            links = [k for k in m.library_specimens if k.package_id != link.package_id]
            return replace(m, library_specimens=tuple(sorted([*links, link], key=lambda k: k.package_id)))
        return self._mutate(fn)

    def delete_package(self, package_id: str) -> ProjectManifest:
        """테이프·압축 시편 삭제(단계 27 T2-1, 단계 29). PKG는 지우지 않는다(INVALID_INPUT). 케이스가 쓰는 시편이면 케이스 이름과 함께
        거절하고, 대상으로 켠 시험 레시피가 있어도 그 이름과 함께 거절한다(지우면 레시피가 없는 시편을 가리킨다) — `_delete_refusal`.
        케이스가 쓰지 않는 시편 연결(`specimens`)은 함께 지우고, 재료 기준값·탐색 범위·카드 연결은 남긴다."""
        def fn(m: ProjectManifest) -> ProjectManifest:
            refusal = self._delete_refusal(m, package_id)
            if refusal is not None:
                raise refusal
            linked = {s.specimen_id for s in m.specimens if s.package_id == package_id}
            return replace(m, packages=tuple(p for p in m.packages if p.package_id != package_id),
                           specimens=tuple(s for s in m.specimens if s.specimen_id not in linked),
                           library_specimens=tuple(k for k in m.library_specimens if k.package_id != package_id))
        return self._mutate(fn)

    def check_delete_package(self, package_id: str) -> None:
        """`delete_package`가 거절할 시편이면 같은 오류를 지금 낸다(아무것도 쓰지 않는다). 화면이 '삭제할까요?'를 묻기 전에 부른다."""
        refusal = self._delete_refusal(self.load(), package_id)
        if refusal is not None:
            raise refusal

    def _delete_refusal(self, m: ProjectManifest, package_id: str) -> MatfitError | None:
        """시편을 지울 수 없는 까닭(없으면 None): 없는 시편 · PKG · 케이스가 씀 · 대상으로 켠 시험 레시피가 있음."""
        pkg = m.package(package_id)
        if pkg is None:
            return MatfitError(ErrorCode.NOT_FOUND, f"시편을 찾을 수 없습니다: {package_id}")
        if not is_specimen(pkg):
            return _invalid(f"{package_id}는 테이프 시편이 아니어서 지울 수 없습니다", "package_id")
        linked = {s.specimen_id for s in m.specimens if s.package_id == package_id}
        used = [c.case_id for c in m.cases if c.specimen_id in linked]
        if used:
            return _invalid(f"시편 {package_id}를 쓰는 케이스가 있어 지울 수 없습니다: {', '.join(used)}", "package_id")
        methods = self._methods_for(pkg) if callable(self._methods_for) else ()
        if not methods:
            return None
        tabs = self._method_tabs(pkg) if callable(self._method_tabs) else ()
        tab = ", ".join(tabs) or ("압축" if is_compression(pkg) else "테이프 정적" if pkg.frame is None else "테이프 고속")
        return _invalid(f"시편 {package_id}를 대상으로 켠 시험 레시피가 있어 지울 수 없습니다: {', '.join(methods)}. "
                        f"{tab} 탭의 대상 시편에서 먼저 끄세요", "package_id")

    def set_jig_overrides(self, case_ids: Sequence[str], overrides: Mapping[str, float]) -> ProjectManifest:
        probe = JigProfile("probe", "three_point", 1.0, 1.0, 1.0)
        pairs = tuple(sorted((str(k), v) for k, v in overrides.items()))
        _, issues = apply_jig_overrides(probe, pairs)   # type: ignore[arg-type]
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, "지그 덮어쓰기 오류: " + "; ".join(i.message for i in issues),
                              issues=tuple(issues))
        clean = tuple((k, float(v)) for k, v in pairs)

        def fn(m: ProjectManifest) -> ProjectManifest:
            ids = set(case_ids)
            missing = sorted(ids - {c.case_id for c in m.cases})
            if missing:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {missing}")
            return replace(m, cases=tuple(replace(c, jig_overrides=clean) if c.case_id in ids else c
                                          for c in m.cases))
        return self._mutate(fn)

    def set_impactor(self, case_ids: Sequence[str], impactor: ImpactorSpec | None) -> ProjectManifest:
        def fn(m: ProjectManifest) -> ProjectManifest:
            ids = set(case_ids)
            missing = sorted(ids - {c.case_id for c in m.cases})
            if missing:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {missing}")
            if impactor is not None:
                bad = [c.case_id for c in m.cases if c.case_id in ids and not _is_dynamic(c.test_id)]
                if bad:
                    raise _invalid(f"충격 시험이 아닌 케이스에는 충격체를 지정할 수 없다: {bad}", "impactor")
            return replace(m, cases=tuple(replace(c, impactor=impactor) if c.case_id in ids else c
                                          for c in m.cases))
        return self._mutate(fn)

    def set_jig_materials(self, case_ids: Sequence[str], support: str, punch: str) -> ProjectManifest:
        """굽힘 지그 재질(rigid|steel|aluminum). 강체가 아니면 탄성 지그를 허용하는 시험(TestKind.elastic_jig) 케이스에만."""
        from ap_pkg_matfit.domain.specimens import JIG_MATERIALS
        for name, v in (("support_material", support), ("punch_material", punch)):
            if v not in JIG_MATERIALS:
                raise _invalid(f"알 수 없는 지그 재질: {v!r}", name)

        def fn(m: ProjectManifest) -> ProjectManifest:
            ids = set(case_ids)
            missing = sorted(ids - {c.case_id for c in m.cases})
            if missing:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {missing}")
            bad = [c.case_id for c in m.cases
                   if c.case_id in ids and not getattr(TEST_KINDS.get(c.test_id), "elastic_jig", False)]
            if bad and (support != "rigid" or punch != "rigid"):
                allowed = "·".join(k.label for k in TEST_KINDS.all() if k.elastic_jig)
                raise _invalid(f"{allowed}이 아닌 케이스에는 탄성 지그를 지정할 수 없다: {bad}", "support_material")
            return replace(m, cases=tuple(replace(c, support_material=support, punch_material=punch)  # type: ignore[arg-type]
                                          if c.case_id in ids else c for c in m.cases))
        return self._mutate(fn)

    def set_friction(self, case_ids: Sequence[str], static: float, dynamic: float | None,
                     decay: float) -> ProjectManifest:
        """지그↔시편 마찰(정적 μs, 동적 μd(None = μs), 감쇠 DC, 단계 18 D2). 값 오류 → INVALID_INPUT(issues).
        기본값(0, None, 0)이 아니면 굽힘 레시피 연결 시험(3점·4점) 케이스에만(`tests.friction_allowed`).
        μd = μs는 비움(None)으로 저장한다(같은 값을 적어도 해시 그대로).

        시험 레시피(방법) 조건을 따르는 케이스(condition_id)면 케이스를 쓴 뒤 같은 값을 그 방법에도 쓴다(bootstrap이 붙인
        `attach_method_friction` = `BendRecipeService.follow_case_friction`, E에서 마찰 편집을 방법으로 옮길 때까지):
        조합 확정의 조건 사본(`sync_cases`)이 방법 값으로 덮어써 사용자가 적은 값이 사라지지 않게. 저장한 방법은
        `last_friction_methods`, 방법에 쓰지 못한 경고는 `last_friction_warnings`(이 호출의 결과로 새로 정한다)."""
        from ap_pkg_matfit.domain.friction import friction_issues, is_default, normalize_friction
        from ap_pkg_matfit.domain.tests import friction_allowed, friction_only_message
        self.last_friction_methods = ()
        self.last_friction_warnings = ()
        bad_values = [i for i in friction_issues(static, dynamic, decay, "friction") if i.severity == "error"]
        if bad_values:
            raise MatfitError(ErrorCode.INVALID_INPUT, "마찰 값 오류: " + "; ".join(i.message for i in bad_values),
                              issues=tuple(bad_values))
        fs, fd, dc = normalize_friction(float(static) + 0.0, None if dynamic is None else float(dynamic) + 0.0,
                                        float(decay) + 0.0)

        def fn(m: ProjectManifest) -> ProjectManifest:
            ids = set(case_ids)
            missing = sorted(ids - {c.case_id for c in m.cases})
            if missing:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {missing}")
            bad = [c.case_id for c in m.cases if c.case_id in ids and not friction_allowed(c.test_id)]
            if bad and not is_default(fs, fd, dc):
                raise _invalid(f"{friction_only_message()}: {bad}", "friction")
            return replace(m, cases=tuple(replace(c, friction_static=fs, friction_dynamic=fd, friction_decay=dc)
                                          if c.case_id in ids else c for c in m.cases))
        out = self._mutate(fn)
        follow = [c for c in out.cases if c.case_id in set(case_ids) and c.condition_id]
        if follow and callable(self._method_friction):
            saved, warns = self._method_friction(follow, fs, fd, dc)
            self.last_friction_methods, self.last_friction_warnings = tuple(saved), tuple(warns)
        return out

    def attach_methods_for(self, fn: object, tabs: object | None = None) -> None:
        """(시편) → 그 시편을 대상으로 켠 시험 레시피 이름들, `tabs` = 그 레시피가 있는 탭 이름들: `delete_package`가 부른다."""
        self._methods_for, self._method_tabs = fn, tabs

    def attach_recipe_tabs(self, fn: Callable[[], Sequence[str]]) -> None:
        """() → 시험 레시피가 하나라도 있는 모델 탭 키(`RecipeLinkService.recipe_tabs`): `project_tests`가 쓴다."""
        self._recipe_tabs = fn

    def attach_method_friction(self, fn: object) -> None:
        """(조건 케이스들, μs, μd, DC) → (저장한 방법 ID, 경고 Issue): `set_friction`이 방법 조건 케이스에 부른다."""
        self._method_friction = fn

    def link_recipe(self, kind: str, case_ids: Sequence[str], recipe_id: str | None,
                    recipe_hash: str | None = None) -> ProjectManifest:
        """확정 시험 레시피(최신 또는 지정 해시)를 그 연결 종류(`TestKind.recipe_link`)의 케이스에 고정한다.
        recipe_id None이면 연결을 푼다. 다른 연결 종류의 케이스 → INVALID_INPUT. 연결 때 케이스에 하는 일
        (예: CHIT 방향 맞춤)은 어댑터(`RecipeLink.link_case`)가 정한다. `last_end_time_kept`는 이 호출의 결과로 새로
        정한다(종료 시간을 다시 계산하지 않는 연결·실패한 호출은 빈 값 — 앞선 연결의 케이스가 남지 않게)."""
        self.last_end_time_kept = ()
        link = RECIPE_LINKS.require(kind)
        snapshot = None
        if recipe_id is not None:
            h = recipe_hash if recipe_hash is not None else link.latest_hash(self._files, recipe_id)
            if h is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"확정된 {link.label} 없음: {recipe_id}")
            snapshot = link.load(self._files, recipe_id, h)      # 없음 NOT_FOUND, 변조 HASH_MISMATCH

        def fn(m: ProjectManifest) -> ProjectManifest:
            ids = set(case_ids)
            if not ids:
                raise _invalid("케이스가 없다", "case_ids")
            missing = sorted(ids - {c.case_id for c in m.cases})
            if missing:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {missing}")
            bad = sorted(c.case_id for c in m.cases if c.case_id in ids and not link.handles(c))
            if bad:
                raise _invalid(f"{link.case_label}가 아니어서 {link.label}를 연결할 수 없다: {bad}", "case_ids")
            return replace(m, cases=tuple(link.link_case(c, snapshot) if c.case_id in ids else c for c in m.cases))
        m = self._mutate(fn)
        if not link.recompute_end_time:
            return m
        # 데이터가 있으면 새 레시피(초기 간극)로 종료 시간을 다시 계산한다(속도가 없는 등 계산할 수 없으면 그대로).
        # 사용자가 직접 정한 종료 시간(end_time_manual)은 그대로 둔다(`last_end_time_kept`) — 속도도 데이터에서 정하는
        # 시험이면 그 시간에 맞는 속도만 다시 계산한다.
        kept: list[str] = []
        for cid in case_ids:
            c = m.case(cid)
            if c is not None and c.end_time_manual:
                kept.append(cid)
            if c is not None and c.dataset_id is not None and (link.auto_velocity or not c.end_time_manual):
                try:
                    self.apply_auto_end_time(cid)
                except MatfitError:
                    pass
        self.last_end_time_kept = tuple(kept)
        return self.load()

    # -------------------------------------------------------------- CHIT 서비스 연결(bootstrap이 붙인다)

    def attach_chit(self, rigs: object, recipes: object, standin_rig: Path | None) -> None:
        """템플릿 `chit_impact`가 쓸 RigService·RigRecipeService·대역 rig 경로(bootstrap 조립)."""
        self._chit = (rigs, recipes, standin_rig)

    def chit_services(self) -> tuple[object, object, Path | None] | None:
        return self._chit

    def project_tests(self) -> tuple[str, ...]:
        """2. 모델에 보일 시험 탭(`infer_tests`). 새 프로젝트는 빈 튜플."""
        return infer_tests(self.load(), self.recipe_texts(), self._recipe_tabs() if self._recipe_tabs is not None else ())

    def tests_in_use(self) -> tuple[str, ...]:
        """케이스나 계획 단계가 쓰는 시험 탭: 뺄 수 없다(`disable_test`)."""
        return infer_tests(replace(self.load(), enabled_tests=()), self.recipe_texts())

    def recipe_texts(self) -> tuple[str, ...]:
        """저장된 계획 `recipes/*.yaml`의 글(최근에 저장한 것부터). `_`로 시작하는 임시 파일과 읽지 못하는 파일은 뺀다."""
        root = getattr(self._files, "root", None)
        found: list[tuple[int, str, str]] = []
        for p in (Path(root) / "recipes").glob("*.yaml") if root is not None else ():
            if not p.name.startswith("_"):
                try:
                    found.append((-p.stat().st_mtime_ns, p.name, p.read_text(encoding="utf-8")))
                except (OSError, UnicodeDecodeError):
                    pass
        return tuple(text for _age, _name, text in sorted(found))

    def enable_test(self, key: str) -> ProjectManifest:
        """[+ 시험]: 시험 탭을 켠다(케이스·레시피는 만들지 않는다)."""
        if key not in dict(TEST_KINDS.model_tabs(include_legacy=True)):
            raise _invalid(f"알 수 없는 시험: {key!r}", "enabled_tests")
        return self._mutate(lambda m: m if key in m.enabled_tests
                            else replace(m, enabled_tests=tuple(sorted({*m.enabled_tests, key}))))

    def disable_test(self, key: str) -> ProjectManifest:
        """추가한 시험 탭을 끈다(시편·시험 레시피는 그대로). 쓰는 시험이면 INVALID_INPUT(`check_disable_test`)."""
        with self.hold_lock():
            self.check_disable_test(key)
            return self._mutate(lambda m: replace(m, enabled_tests=tuple(t for t in m.enabled_tests if t != key))
                                if key in m.enabled_tests else m)

    def check_disable_test(self, key: str) -> None:
        """케이스나 계획 단계가 쓰는 시험이면 INVALID_INPUT(아무것도 쓰지 않는다)."""
        if key in self.tests_in_use():
            raise _invalid("케이스나 계획 파일의 단계가 쓰는 시험은 뺄 수 없습니다. 3번과 4번 탭에서 먼저 정리하세요", "enabled_tests")

    def update_baseline(self, values: Mapping[str, float], clear: Sequence[str] = ()) -> ProjectManifest:
        """기준값 일부를 바꾸고(`values`) 일부 키를 지운다(`clear`, PKG 재료 물성 표에서 비운 선택 값)."""
        for k, v in values.items():
            if not _PARAM_KEY_RE.match(str(k)) or isinstance(v, bool) or not math.isfinite(float(v)):
                raise _invalid(f"기준 파라미터 오류: {k!r}={v!r}", f"baseline.{k}")
        drop = set(clear) - set(values)

        def fn(m: ProjectManifest) -> ProjectManifest:
            _check_raw_writes(m, values)
            d = {k: v for k, v in m.baseline.as_dict().items() if k not in drop}
            d.update({str(k): float(v) for k, v in values.items()})
            return self._relink(replace(m, baseline=ParameterSet.of(d)))
        return self._mutate(fn)

    def set_baseline(self, values: Mapping[str, float]) -> ProjectManifest:
        for k, v in values.items():
            if not _PARAM_KEY_RE.match(str(k)) or isinstance(v, bool) or not math.isfinite(float(v)):
                raise _invalid(f"기준 파라미터 오류: {k!r}={v!r}", f"baseline.{k}")

        def fn(m: ProjectManifest) -> ProjectManifest:
            _check_raw_writes(m, values)
            return self._relink(replace(m, baseline=m.baseline.merged(ParameterSet.of(values))))
        return self._mutate(fn)

    # -------------------------------------------------------------- 재료카드 적용(단계 18)

    def attach_material_cards(self, library: MaterialCardLibrary) -> None:
        """전역 재료카드 라이브러리(bootstrap이 붙인다)."""
        self._cards = library

    @property
    def material_cards(self) -> MaterialCardLibrary | None:
        return self._cards

    def apply_material_card(self, material: str, card_id: str) -> ProjectManifest:
        """재료 키에 카드를 적용한다: 전역 라이브러리에서 프로젝트 사본(`inputs/material_cards/<card_id>/`)을 만들고
        (이미 있으면 sha 확인), 링크를 넣고, 그 재료의 기준값 `<material>.*`를 전부 지운 뒤 값 카드면 적용 값을 넣는다
        (원본 카드는 비운다). 적용 값 = 승인 최적화에서 등록한 카드의 확인된 fit_values(정적 E·동적 E 따로, 단계 27
        결정 1), 없으면 카드 값(`CardEntry.initial_values`). 탐색 범위·절대 한계 설정은 남긴다. edited=False."""
        entry, data, meta = self._card_for_apply(material, card_id)
        self._copy_card(entry, data, meta)
        link = MaterialCardLink(material, card_id, entry.sha256, entry.kind,
                                "card" if entry.kind == "raw" else str(entry.mode))

        def fn(m: ProjectManifest) -> ProjectManifest:
            d = {k: v for k, v in m.baseline.as_dict().items() if k.partition(".")[0] != material}
            if entry.kind == "value":
                d.update({f"{material}.{k}": float(v) for k, v in entry.initial_values})
            links = sorted([lk for lk in m.material_cards if lk.material != material] + [link],
                           key=lambda lk: lk.material)
            return replace(m, baseline=ParameterSet.of(d), material_cards=tuple(links))
        return self._mutate(fn)

    def check_material_card(self, material: str, card_id: str) -> CardEntry:
        """`apply_material_card`가 쓰기 전에 하는 검사만 한다(아무것도 쓰지 않음): 재료 키·카드 ID 형식, 라이브러리 연결,
        저장된 PKG에 재료 키, 라이브러리 카드(card.k sha·다시 판독), 단위계, 재료 모델 파라미터. 통과하면 라이브러리 항목.
        여러 연결을 한꺼번에 바꿀 때(화면 [PKG 저장]) 모두 먼저 검사해 중간에 멈추지 않게 한다."""
        return self._card_for_apply(material, card_id)[0]

    def _card_for_apply(self, material: str, card_id: str) -> tuple[CardEntry, bytes, bytes]:
        check_material_key(material)
        check_card_id(card_id)
        if self._cards is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "재료카드 라이브러리가 연결되지 않았다")
        m = self.load()
        if material not in _package_materials(m):
            raise _invalid(f"PKG에 없는 재료 이름: {material}", "material")
        # card_files: card.k sha 확인 + card.k 다시 판독 = card.json 판정 필드(values 등). 다르면 INVALID_STATE.
        entry, data, meta = self._cards.card_files(card_id)
        if entry.unit_system != U.REQUIRED_UNIT_SYSTEM:
            raise _invalid(f"재료카드 {card_id} 단위계 불일치: {entry.unit_system}", "card_id")
        specs = self.material_specs()
        unknown = sorted({k for k, _ in (*entry.values, *entry.fit_values) if k not in specs})
        if unknown:                       # 판독기가 재료 모델 이름만 내므로 정상이면 없다(방어)
            raise MatfitError(ErrorCode.INVALID_STATE,
                              f"{LIBRARY_DAMAGED}: 다시 가져오기 ({card_id}: 재료 모델에 없는 파라미터 {unknown})",
                              issues=(Issue(ErrorCode.INVALID_STATE, f"materials.{card_id}", LIBRARY_DAMAGED),))
        for p in m.packages:
            why = coupon_card_issue(p, material, entry.kind)
            if why:
                raise _invalid(why, "material")
        return entry, data, meta

    def clear_material_card(self, material: str) -> ProjectManifest:
        """연결만 뺀다(기준값 유지: 값 카드는 그대로 편집 가능, 원본 카드는 빈 값이라 사용자가 입력). 연결이 없으면 그대로."""
        check_material_key(material)
        return self._mutate(lambda m: m if m.card_link(material) is None else replace(
            m, material_cards=tuple(lk for lk in m.material_cards if lk.material != material)))

    def material_card(self, material: str) -> tuple[MaterialCardLink, CardEntry] | None:
        """재료 키의 연결과 프로젝트 사본 card.json(사본 손상이면 INVALID_STATE). 연결 없으면 None."""
        lk = self.load().card_link(material)
        if lk is None:
            return None
        return lk, read_project_card(self._files, lk.card_id, lk.sha256)[0]

    def _copy_card(self, entry: CardEntry, data: bytes, meta: bytes) -> None:
        rel = card_rel(entry.card_id, CARD_FILE, PROJECT_CARDS_DIR)
        if not (self._files.exists(rel) and sha256_bytes(self._files.read_bytes(rel)) == entry.sha256):
            self._files.write_bytes_atomic(rel, data, kind="material_card_copy")
        self._files.write_bytes_atomic(card_rel(entry.card_id, META_FILE, PROJECT_CARDS_DIR), meta,
                                       kind="material_card_copy_meta")

    def card_name(self, lk: MaterialCardLink) -> str:
        """연결된 재료카드의 이름(프로젝트 사본을 읽을 수 없으면 카드 ID)."""
        try:
            return read_project_card(self._files, lk.card_id, lk.sha256)[0].name
        except MatfitError:
            return lk.card_id

    def _relink(self, m: ProjectManifest) -> ProjectManifest:
        """값 카드 연결의 edited: 그 재료 기준값이 적용 값(`initial_values`)과 다르면 True, 같으면 False(사본을 못 읽으면
        그대로)."""
        if not m.material_cards:
            return m
        base = m.baseline.as_dict()
        links = []
        for lk in m.material_cards:
            if lk.kind == "value":
                try:
                    entry = read_project_card(self._files, lk.card_id, lk.sha256)[0]
                except MatfitError:
                    links.append(lk)
                    continue
                mine = {k.partition(".")[2]: v for k, v in base.items() if k.partition(".")[0] == lk.material}
                lk = replace(lk, edited=not values_match(dict(entry.initial_values), mine))
            links.append(lk)
        return replace(m, material_cards=tuple(links))

    def fit_key_options(self, role: str, package_id: str | None = None, test: str | None = None) -> tuple["FitKeyOption", ...]:
        """4번 피팅 키 목록: 시험 조합과 무관하게 항상 PKG 재료(적층 층·가져온 모델 연결) × 재료 모델의 모든 파라미터.
        재료 모델·재료 키를 바꾸면 바로 갱신된다. 이 단계(role = static|dynamic|joint)에서 탐색할 수 없는 키는 빼지 않고
        `reason`을 붙인다(고정 물성·다른 단계 role·탄성 모드·plastic 모드 침식 키·취성 모드가 안 쓰는 키·경화식과 충돌).
        취성 재료의 강도(`tens_stress`)는 정적 단계에서도 찾는다(`material_modes.is_static_strength`). 점착 요소 `coh_*`는
        cohesive 재료에만, 속도 항 `cs_c`·`cs_p`는 기준값에 그 재료의 값이 있거나 단계의 시험(`test`)이 그 키를 속도 값
        (`TestKind.rate_params`)으로 쓸 때만 낸다. joint = 함께 맞춤 단계(확정값 없이 정적 값과 그 시험의 속도 값을 함께 찾음,
        `speed_plan.stage_role`): static 키와 그 시험의 속도 값을 찾을 수 있다. 범위 = 탐색 범위 또는 모델 한계. `package_id`를
        주면 그 패키지(레시피 패키지)의 재료만 후보로 낸다(다른 PKG 재료는 숨김). 주지 않으면 테이프 시편은 뺀다 — 같은 재료 이름을 쓰는 PKG의 모델이
        점착 요소로 덮이지 않게."""
        m = self.load()
        specs = self.material_specs()
        mats: set[str] = set()
        modes: dict[str, str] = {}
        pkgs = tuple(p for p in m.packages if not is_specimen(p))
        if package_id is not None and m.package(package_id) is not None:
            pkgs = (m.package(package_id),)  # type: ignore[assignment]
        for p in pkgs:
            mats |= {la.material for la in p.layers if la.material}
            imp = getattr(p, "imported", None)
            if imp is not None:
                mats |= {lk.material for lk in imp.links if getattr(lk, "material", None)}
            try:
                modes.update(dict(effective_material_modes(p, m.material_cards)))
            except MatfitError:
                continue
        base = m.baseline.as_dict()
        dflt = self.default_limits(m)
        out = []
        stage_ko = {"static": "정적(1단계)", "dynamic": "정적 결과 확정 뒤 동적 단계"}
        kind = TEST_KINDS.get(test) if test else None
        rates = set(kind.rate_params) if kind is not None else set()
        joint = rates if role == "joint" and kind is not None and kind.rate_base == "joint" else set()
        raw_names = {lk.material: self.card_name(lk) for lk in m.material_cards if lk.kind == "raw"}
        family = kind.family if kind is not None else ""
        for mat in sorted(mats):
            for name, spec in specs.items():
                if not uses_param(modes.get(mat, "auto"), name):
                    continue            # 이 재료 모드에 없는 파라미터(점착 요소 `coh_*` 등)는 행으로도 내지 않는다
                k = f"{mat}.{name}"
                if name in RATE_KEYS and k not in base and name not in rates:
                    continue            # 속도 항(계약 stage29 §17)은 재료 값이 있거나 그 시험의 속도 값일 때만 낸다: 다른 목록은 그대로
                sr = spec.role  # type: ignore[attr-defined]
                if mat in raw_names:
                    why = f"원본 카드 고정({raw_names[mat]})"
                elif modes.get(mat) == "elastic":
                    why = ("시편의 판은 탄성으로 계산해 탐색하지 않음" if all(is_tape(p) for p in pkgs) else
                           "탄성 모드 재료는 탐색 불가(PKG에서 재료 모델을 탄소성으로)")
                elif modes.get(mat) == BRITTLE and not mode_uses(BRITTLE, name):
                    why = BRITTLE_UNUSED
                elif unsearchable(modes.get(mat, "auto"), name):
                    why = unsearchable(modes.get(mat, "auto"), name)
                elif sr == "fixed":
                    why = "고정 물성(기준값으로만 씀)"
                elif (sr != role and not (role == "joint" and (sr == "static" or name in joint))
                      and not (role == "static" and is_static_strength(modes.get(mat, "auto"), name, family))):
                    why = f"{stage_ko.get(sr, sr)}에서 탐색"
                else:
                    why = ""
                if not why:
                    why = law_key_conflict(name, mat, base, modes.get(mat, "auto"))
                kb = m.key_bounds(k, spec, dflt.get(k))  # type: ignore[arg-type]
                out.append(FitKeyOption(k, spec.unit, kb.lower, kb.upper,  # type: ignore[attr-defined]
                                        spec.description, k in base, sr, why, kb.source))  # type: ignore[attr-defined]
        return tuple(out)

    def jig_defaults(self, test_id: str) -> dict[str, float]:
        """공용 지그 편집기 칸(TestKind.jig_fields)의 프로필 기본값 {덮어쓰기 키: 값}: 그 시험의 기본 지그 프로필
        (TestKind.default_jig, 시험 플러그인 `jig_profiles`)에서 0보다 큰 값만. 모르면 빈 dict(안내는 일반 문구)."""
        kind = TEST_KINDS.get(test_id)
        if kind is None or not kind.jig_fields:
            return {}
        try:
            plugin = self._registry.get("test", test_id)
        except MatfitError:
            return {}
        profile = dict(getattr(plugin, "jig_profiles", {}) or {}).get(kind.default_jig)
        out: dict[str, float] = {}
        for key, _label in kind.jig_fields:
            v = getattr(profile, key, None)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                out[key] = float(v)
        return out

    def material_specs(self) -> dict[str, "ParameterSpec"]:
        """등록된 재료 모델 파라미터 {이름: ParameterSpec}(같은 이름은 먼저 등록된 모델 것)."""
        specs: dict[str, ParameterSpec] = {}
        for ref in self._registry.refs("material"):
            try:
                model = self._registry.get("material", ref)
            except MatfitError:
                continue
            for spec in model.parameters():  # type: ignore[attr-defined]
                specs.setdefault(spec.name, spec)
        return specs

    def set_search_bounds(self, bounds: Sequence[tuple[str, float, float]],
                          origins: Mapping[str, str] | None = None) -> ProjectManifest:
        """사용자 지정 탐색 범위 전체를 바꾼다(빠진 키 = 초기값 기준 자동). 예전 프로젝트의 템플릿 고정 범위는 버린다.
        `origins`(단계 22 K1, 키 → catalog|history): 준 키의 출처 표시. None이면 값이 그대로인 키의 기존 출처만 남기고
        값이 바뀐 키의 출처는 지운다(사람이 고치면 사용자 지정)."""
        seen: set[str] = set()
        out: list[tuple[str, float, float]] = []
        for k, lo, hi in bounds:
            if not _PARAM_KEY_RE.match(str(k)) or k in seen:
                raise _invalid(f"탐색 범위 변수 오류(형식·중복): {k!r}", f"search_bounds.{k}")
            if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                raise _invalid(f"탐색 범위는 유한하고 하한 < 상한이어야 한다: {k} [{lo}, {hi}]", f"search_bounds.{k}")
            seen.add(k)
            out.append((str(k), float(lo), float(hi)))
        for k, o in (origins or {}).items():
            if o not in ("catalog", "history"):
                raise _invalid(f"탐색 범위 출처는 catalog|history: {k} {o!r}", f"bound_origins.{k}")

        def fn(m: ProjectManifest) -> ProjectManifest:
            old = m.manual_bounds()
            keep = {k: o for k, o in m.origins().items() if k in seen
                    and old.get(k) == next((lo, hi) for kk, lo, hi in out if kk == k)}
            if origins is not None:
                keep.update({k: o for k, o in origins.items() if k in seen})
            return replace(m, search_bounds=tuple(sorted(out)), bounds_auto=True,
                           bound_origins=tuple(BoundOrigin(k, o) for k, o in sorted(keep.items())))
        return self._mutate(fn)

    def attach_family_ids(self, fn: object) -> None:
        """병합 카탈로그의 family ID 집합을 돌려주는 함수(단계 22 K1, bootstrap이 KnowledgeService로 연결)."""
        self._family_ids = fn

    def attach_default_limits(self, fn: object) -> None:
        """manifest → {키: (하한, 상한)} 카탈로그 한계 기본값(단계 22 K1). 피팅 키 범위 표시가 컴파일과 같게 쓴다."""
        self._default_limits = fn

    def default_limits(self, m: ProjectManifest | None = None) -> dict[str, tuple[float, float]]:
        fn = getattr(self, "_default_limits", None)
        if fn is None:
            return {}
        mm = m or self.load()
        if not mm.material_families:
            return {}
        try:
            return dict(fn(mm))  # type: ignore[operator]
        except MatfitError:
            return {}

    def knows_family(self, family_id: str) -> bool:
        """지금 재료 참고값표에 있는 재료 종류인가(연결된 참고값표가 없으면 묻지 않고 그렇다고 본다)."""
        fn_ids = getattr(self, "_family_ids", None)
        return not family_id or not callable(fn_ids) or family_id in set(fn_ids())

    def set_material_families(self, pairs: Mapping[str, tuple[str, str]]) -> ProjectManifest:
        """재료 분류 전체 교체(재료 키 → (family_id, by)). by ∈ user|agent. 빈 매핑 → 필드가 비어 바이트가 원래대로.
        family ID는 지금 병합 카탈로그에 있어야 한다(연결된 카탈로그가 없으면 형식만 본다)."""
        fn_ids = getattr(self, "_family_ids", None)
        known = set(fn_ids()) if callable(fn_ids) else None
        out: list[MaterialFamily] = []
        for mat, val in sorted(pairs.items()):
            fid, by = (val, "user") if isinstance(val, str) else (val[0], val[1] if len(val) > 1 else "user")
            if not re.match(r"^[a-z0-9_]+$", str(mat)):
                raise _invalid(f"재료 이름 형식 오류: {mat!r}", f"material_families.{mat}")
            if not re.match(r"^[a-z_]+\.[a-z0-9_]+$", str(fid)) or (known is not None and fid not in known):
                raise _invalid(f"참고값표에 없는 재료 종류: {mat} → {fid!r}", f"material_families.{mat}")
            if by not in ("user", "agent"):
                raise _invalid(f"지정한 쪽은 user|agent: {by!r}", f"material_families.{mat}")
            out.append(MaterialFamily(str(mat), str(fid), str(by)))
        return self._mutate(lambda m: replace(m, material_families=tuple(out)))

    def set_search_limits(self, limits: Sequence[tuple[str, float | None, float | None]]) -> ProjectManifest:
        """사용자 절대 한계 전체를 바꾼다(빠진 키 = 모델 한계만). 한쪽만 줄 수 있다(None). 모델 한계와의 관계·초기값은
        실행 전 컴파일 검사(check_bounds)가 본다."""
        seen: set[str] = set()
        out: list[tuple[str, float | None, float | None]] = []
        for k, lo, hi in limits:
            if not _PARAM_KEY_RE.match(str(k)) or k in seen:
                raise _invalid(f"절대 한계 변수 오류(형식·중복): {k!r}", f"search_limits.{k}")
            if lo is None and hi is None:
                continue
            if any(v is not None and not math.isfinite(v) for v in (lo, hi)) or (
                    lo is not None and hi is not None and not lo < hi):
                raise _invalid(f"절대 한계는 유한하고 하한 < 상한이어야 한다: {k} [{lo}, {hi}]", f"search_limits.{k}")
            seen.add(k)
            out.append((str(k), None if lo is None else float(lo), None if hi is None else float(hi)))
        return self._mutate(lambda m: replace(m, search_limits=tuple(sorted(out, key=lambda t: t[0]))))

    # -------------------------------------------------------------- 실행 프로필 덮어쓰기

    def set_default_profile(self, profile_id: str) -> ProjectManifest:
        """프로젝트 기본 실행 프로필(1. 환경에서 고른 것). 없는 프로필이면 NOT_FOUND.

        레시피 `execution_profile`이 프로젝트 기본보다 앞서므로, 예전 기본(또는 빈 값)을 적어 둔 프로젝트 레시피도
        새 기본으로 고친다(템플릿 레시피 등, 4번 계획을 열지 않아도 실행에 반영). 다른 프로필을 고른 레시피는 그대로.
        고친 레시피 = `last_profile_retargets`."""
        if not isinstance(profile_id, str) or not _PROFILE_ID_RE.fullmatch(profile_id):
            raise _invalid(f"솔버 실행 설정 ID 형식 오류: {profile_id!r}", "default_profile")
        self._catalog.execution(profile_id)
        old = self.load().default_profile or ""
        m = self._mutate(lambda m: m if m.default_profile == profile_id
                         else replace(m, default_profile=profile_id))
        self.last_profile_retargets = ()
        if old != profile_id and callable(self._retarget_profiles):
            self.last_profile_retargets = tuple(self._retarget_profiles(self._files, old, profile_id))
        return m

    def attach_profile_retargeter(self, fn: object) -> None:
        self._retarget_profiles = fn

    def execution_overrides(self, profile_id: str) -> Mapping[str, object]:
        if not isinstance(profile_id, str) or not _PROFILE_ID_RE.fullmatch(profile_id):
            raise _invalid(f"솔버 실행 설정 ID 형식 오류: {profile_id!r}", "profile_id")
        rel = f"{EXECUTION_OVERRIDE_DIR}/{profile_id}.json"
        if not self._files.exists(rel):
            return {}
        data = self._files.read_json(rel)
        if not isinstance(data, dict):
            raise _invalid(f"{rel}: 객체가 아니다", rel)
        return dict(data)

    def save_execution_overrides(self, profile_id: str, *, ncpu: int | None = None,
                                 max_parallel_jobs: int | None = None) -> ArtifactRef:
        updates = {"ncpu": ncpu, "max_parallel_jobs": max_parallel_jobs}
        for k, v in updates.items():
            if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 1):
                raise _invalid(f"{k}는 1 이상의 정수여야 한다: {v!r}", k)
        self._catalog.execution(profile_id)     # 없는 프로필이면 NOT_FOUND
        merged = {k: v for k, v in self.execution_overrides(profile_id).items() if k != "solver_command"}
        merged.update({k: v for k, v in updates.items() if v is not None})
        return self._files.write_json_atomic(f"{EXECUTION_OVERRIDE_DIR}/{profile_id}.json", merged,
                                             kind="execution_profile")

    # -------------------------------------------------------------- 표 데이터 등록

    def preview_table(self, source: Path, mapping: curve_table.TableMapping | None = None,
                      case_id: str | None = None) -> curve_table.TablePreview:
        prefer, impact, hz = "displacement", False, 0.0
        if case_id is not None:
            case = self.load().case(case_id)
            if case is None:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
            k = TEST_KINDS.match(case.test_id)
            if k is not None:
                prefer, impact, hz = k.x_axis, k.impact_record, k.lowpass_hz
        return curve_table.preview(Path(source).read_bytes(), mapping, prefer, impact, hz)

    def import_table(self, sources: Sequence[Path], mapping: curve_table.TableMapping, case_id: str,
                     end_indices: Sequence[int | None] = (), band: BandSpec = BandSpec(),
                     update_end_time: bool = True, append: bool = False, toe: bool = False) -> ObservationSet:
        """시험 표 파일을 케이스 데이터셋으로 등록한다. append=True면 기존 반복 곡선 뒤에 덧붙인 새 데이터셋을,
        False면 새 파일만으로 된 데이터셋을 만들어 케이스에 연결한다(이전 데이터셋 파일은 지우지 않는다).
        복제로 다른 케이스의 데이터셋을 공유 중인 케이스와 예제 데이터(`example_loads`)가 든 케이스는 append여도 새 파일만으로 된
        데이터셋을 만든다.
        등록한 뒤 하중(종료 시간·속도)을 데이터에 맞추지 못하면 등록은 그대로 끝내고 이유를 `last_load_gap`에 남긴다.
        충격 기록(`TestKind.impact_record`)에서 사용자가 고쳐야 할 것과, 추측해서 읽었거나 x가 뒤로 간 구간을 뺀 파일은
        `last_data_notes`에 남긴다. 여러 파일은 같은 매핑으로 읽으므로, 하중 부호가 첫 파일과 반대인 파일이 있으면 아무것도 등록하지 않는다.
        `toe` = 굽힘(`TestKind.toe`) 곡선마다 처음 휜 구간을 찾아 없앤다(`domain/toe`). 찾지 못한 파일은 그대로 등록하고 알린다. 원본
        파일은 어느 쪽이든 그대로 보관한다."""
        self.last_load_gap, self.last_data_notes = "", ()
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if not sources:
            raise _invalid("원본 파일이 없다", "sources")
        _check_x_kind(case, mapping.x_kind)                 # 이 시험에 쓸 수 없는 가로축은 파일을 쓰기 전에 거절한다
        curves: list[CurveSeries] = []
        raw_refs: list[ArtifactRef] = []
        trims: list[curve_table.TrimInfo] = []
        encodings: list[str] = []
        delimiters: list[str] = []
        impact = _impact_record(case)
        toe = toe and _test_kind(case.test_id).toe
        datas: list[bytes] = []
        signs: list[int] = []
        for i, src in enumerate(sources):                   # 모두 읽을 수 있을 때만 프로젝트에 쓴다
            name = f"{Path(src).name}: " if len(sources) > 1 else ""
            data = Path(src).read_bytes()
            end = end_indices[i] if i < len(end_indices) else None
            try:
                sniff = curve_table.sniff_table(data)
                axis = curve_table.read_axis(sniff, mapping)
                # 이름(r01…)은 append면 아래서 다시 붙인다
                curve, trim = curve_table.build_curve(data, mapping, end, sha256_bytes(data), f"r{i + 1:02d}", sniff, impact, axis,
                                                      toe)
            except MatfitError as e:
                raise MatfitError(e.code, name + e.message, retryable=e.retryable, detail=e.detail, issues=e.issues) from e
            sign = curve_table.load_sign(curve.y, mapping.x_kind)
            signs.append(sign)
            if sign * signs[0] < 0:
                raise _invalid(f"{name}하중 부호가 첫 파일({Path(sources[0]).name})과 반대입니다. 부호가 같은 파일끼리 나누어 "
                               "등록하세요", "sources")
            self.last_data_notes += tuple(name + n for n in (*sniff.notes, *curve_table.axis_notes(axis, mapping.x_kind)))
            if trim.toe == "unclear":
                self.last_data_notes += (name + TOE_UNCLEAR,)
            if impact and curve.x_kind == AxisKind.TIME:
                self._note_record(curve, Path(src), len(sources), case, axis.rows)
            datas.append(data)
            curves.append(curve)
            trims.append(trim)
            encodings.append(sniff.encoding)
            delimiters.append(sniff.delimiter)
        for src, data, curve in zip(sources, datas, curves, strict=True):
            raw_refs.append(self._files.write_bytes_atomic(f"inputs/raw/in-{(curve.source_sha256 or '')[:12]}/{Path(src).name}", data,
                                                           kind="raw_curve"))
        info: dict[str, object] = {
            "encoding": encodings[0] if len(set(encodings)) == 1 else "mixed",
            "delimiter": delimiters[0] if len(set(delimiters)) == 1 else "mixed",
            "mapping": mapping, "trim": trims,
        }
        if append and self.dataset_shared_from(case_id) is None:
            curves, raw_refs, info = self._appended(case_id, curves, raw_refs, info)
            if "previous_import" in info and _toe_mixed(info["previous_import"], trims):
                self.last_data_notes += (TOE_MIXED,)
        # 복제 케이스가 원본 데이터셋을 공유 중이면 덧붙이지 않고 이 케이스용 새 데이터셋을 만든다(원본과 분리)
        obs = self._register_dataset(case_id, curves, band, tuple(raw_refs), None, import_meta=info)
        if update_end_time:
            self._fit_load(case_id)
        return obs

    def _appended(self, case_id: str, new: list[CurveSeries], new_refs: list[ArtifactRef],
                  info: dict[str, object]) -> tuple[list[CurveSeries], list[ArtifactRef], dict[str, object]]:
        """기존 데이터셋 곡선 + 새 곡선(replicate r{n+1}..로 재명명). 데이터셋이 없거나 예제(가상) 데이터면 새 곡선만."""
        import json

        case = self.load().case(case_id)
        if case is None or case.dataset_id is None or not self._files.exists(dataset_meta_path(case.dataset_id)):
            return new, new_refs, info
        meta = json.loads(self._files.read_bytes(dataset_meta_path(case.dataset_id)))
        if (meta.get("import") or {}).get("example") is not None:
            return new, new_refs, info
        old = list(self.dataset_curves(case_id))
        hashes = list(meta.get("source_hashes", ()))
        if len(hashes) == len(old):          # 밴드 출처 해시는 정렬 집합이라 순서 대응은 필요 없다
            old = [replace(c, source_sha256=h) for c, h in zip(old, hashes)]
        if old and (old[0].x_kind, old[0].x_unit) != (new[0].x_kind, new[0].x_unit):
            raise _invalid(f"기존 데이터({old[0].x_kind.value}, {old[0].x_unit})와 x 종류·단위가 다르다", "mapping")
        taken = {c.label for c in old}
        k = len(old)
        renamed = []
        for c in new:
            k += 1
            while f"r{k:02d}" in taken:
                k += 1
            renamed.append(replace(c, label=f"r{k:02d}"))
        refs = [ArtifactRef.from_json(r) for r in meta.get("raw") or ()] + list(new_refs)
        info = dict(info, appended_to=case.dataset_id, previous_import=meta.get("import"))
        return old + renamed, refs, info

    def set_end_time(self, case_id: str, end_time: float | None) -> ProjectManifest:
        """종료 시간을 직접 정한다(`end_time_manual`: 데이터 등록·하중 저장·레시피 연결 때 다시 계산하지 않음).
        None이면 자동으로 돌린다(데이터가 있으면 바로 다시 계산, 계산할 수 없으면 값은 그대로)."""
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        if end_time is None:
            m = self.update_case(replace(case, end_time_manual=False))
            if case.dataset_id is not None:
                try:
                    self.apply_auto_end_time(case_id)
                except MatfitError:
                    pass
                m = self.load()
            return m
        t = float(end_time)
        if not (math.isfinite(t) and t > 0):
            raise _invalid(f"{case_id}: 종료 시간은 0보다 큰 숫자여야 한다: {end_time!r}", "load.end_time")
        load = {**dict(case.load), "end_time": t}
        m = self.update_case(replace(case, load=tuple(sorted(load.items())), end_time_manual=True))
        link = link_for(case)
        if link is None or not link.auto_velocity or case.dataset_id is None:
            return m
        try:
            self.apply_auto_end_time(case_id)       # 속도만 이 시간에 맞춘다
        except MatfitError:
            pass
        return self.load()

    def auto_end_time(self, case_id: str) -> float | None:
        """자동 종료 시간 계산값(쓰지 않음, 단계 20 A2 §9.7 기본값 출처). 케이스가 없거나 계산할 수 없으면 None."""
        try:
            case = self.load().case(case_id)
            return None if case is None else self._auto_load(replace(case, end_time_manual=False))["end_time"]
        except MatfitError:
            return None

    def set_case_loads(self, case_ids: Sequence[str], velocity: float | None = None, mass: float | None = None,
                       dt2ms: float | None = None, clear_dt2ms: bool = False) -> ProjectManifest:
        """케이스 하중(속도 mm/s·질량 t·Time step s, 저장 단위)을 한 번에 저장한다(GUI `CaseLoadTable.apply` 규칙,
        단계 20 A2 §9.6.2): 준 칸만 덮어쓰고, 결과 속도 > 0·질량(있으면) > 0·Time step 유한(음수 = mass scaling)이어야
        한다. 하나라도 틀리면 아무것도 쓰지 않는다(한 `_mutate`). 그다음 자동 종료 시간 케이스(직접 정하지 않음 + 데이터
        있음)만 다시 계산한다(계산할 수 없으면 그대로)."""
        ids = tuple(dict.fromkeys(str(c) for c in case_ids))
        if not ids:
            raise _invalid("케이스가 없다", "case_ids")
        if dt2ms is not None and clear_dt2ms:
            raise _invalid("dt2ms와 clear_dt2ms를 함께 줄 수 없다", "dt2ms")
        for name, v in (("velocity", velocity), ("mass", mass), (DT2MS_KEY, dt2ms)):
            if v is not None and not (isinstance(v, (int, float)) and math.isfinite(float(v))):
                raise _invalid(f"{name}는 유한한 숫자여야 한다: {v!r}", f"load.{name}")
        if velocity is not None and not float(velocity) > 0:
            raise _invalid(f"속도는 0보다 커야 한다: {velocity!r}", "load.velocity")
        if mass is not None and not float(mass) > 0:
            raise _invalid(f"질량은 0보다 커야 한다: {mass!r}", "load.mass")

        def fn(m: ProjectManifest) -> ProjectManifest:
            by_id = {c.case_id: c for c in m.cases}
            missing = [c for c in ids if c not in by_id]
            if missing:
                raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {', '.join(missing)}",
                                  issues=tuple(Issue(ErrorCode.NOT_FOUND, "case_ids", c) for c in missing))
            new: dict[str, CaseSpec] = {}
            for cid in ids:
                c = by_id[cid]
                load = dict(c.load)
                link = link_for(c)
                if velocity is not None and link is not None and link.auto_velocity:
                    raise _invalid(f"{cid}: 속도는 끝 변위와 종료 시간에서 계산합니다 — 종료 시간을 바꾸세요", "load.velocity")
                if velocity is not None:
                    load["velocity"] = float(velocity)
                if mass is not None:
                    load["mass"] = float(mass)
                if dt2ms is not None:
                    load[DT2MS_KEY] = float(dt2ms)
                elif clear_dt2ms:
                    load.pop(DT2MS_KEY, None)
                if not float(load.get("velocity", 0.0)) > 0 or ("mass" in load and not float(load["mass"]) > 0):
                    raise _invalid(f"{cid}: 속도·질량은 0보다 큰 숫자여야 한다", "load.velocity")
                new[cid] = replace(c, load=tuple(sorted(load.items())))
            return replace(m, cases=tuple(new.get(c.case_id, c) for c in m.cases))
        m = self._mutate(fn)
        for cid in ids:
            c = m.case(cid)
            if c is not None and not c.end_time_manual and c.dataset_id:
                try:
                    self.apply_auto_end_time(cid)
                except MatfitError:
                    pass                  # 레시피 미연결 등: 종료 시간은 그대로
        return self.load()

    def apply_auto_end_time(self, case_id: str) -> float:
        """관측 target의 첫·끝 x, `load.velocity`, 표준 간극으로 `load.end_time`을 계산해 케이스에 기록한다(속도도 데이터에서
        정하는 시험은 속도까지). 사용자가 직접 정한 종료 시간(`end_time_manual`)이면 바꾸지 않고 그 값을 돌려준다
        (`set_end_time(.., None)`로 자동)."""
        case = self.load().case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        auto = self._auto_load(case)
        load = {**dict(case.load), **auto}
        if auto:
            self.update_case(replace(case, load=tuple(sorted(load.items()))))
        return float(load["end_time"])

    def _auto_load(self, case: CaseSpec) -> dict[str, float]:
        """자동으로 정하는 하중 칸(쓰지 않음): 종료 시간, 속도도 데이터에서 정하는 시험(`RecipeLink.auto_velocity`)은 속도까지.
        종료 시간을 직접 정한 케이스면 그 시간은 그대로 두므로, 속도를 정하지 않는 시험에서는 빈 dict다."""
        if _load_fixed(case):
            return {}
        link = link_for(case)
        obs = self.observation(case.case_id)
        kind = _test_kind(case.test_id).jig_kind
        _check_x_kind(case, obs.target.x_kind.value)
        first, last = float(obs.target.x[0]), float(obs.target.x[-1])
        load = link.auto_load(self._files, self.load(), case, last) if link is not None else None
        if load is not None:
            return {k: float(x) for k, x in load.items()}
        v = dict(case.load).get("velocity")
        if v is None:
            raise _invalid("load.velocity가 없어 종료 시간을 계산할 수 없다", "load.velocity")
        # 시험 레시피가 초기 간극을 정하는 연결(예: chit 팁 간극)
        recipe_gap = link.initial_gap(self._files, case) if link is not None else None
        gap = _STANDARD_GAP_MM if recipe_gap is None else recipe_gap
        return {"end_time": auto_end_time_s(kind, first, last, float(v), gap)}

    def refresh_auto_end_times(self, case_ids: Sequence[str]) -> tuple[str, ...]:
        """자동 하중 칸(`_auto_load`: 종료 시간, 테이프는 속도까지)이 지금 공식과 다른 케이스만 다시 계산해 기록하고 그 케이스
        ID를 돌려준다(시험 데이터가 있는 케이스). 공식이 바뀐 뒤(예: 충격 해석 창 1.5배, 이슈 88)나 판의 재료 값을 고친 뒤
        실행 전에 맞추는 용도. 계산할 수 없는 케이스(레시피 미연결 등)는 건너뛴다."""
        changed: list[str] = []
        for cid in dict.fromkeys(case_ids):
            case = self.load().case(cid)
            if case is None or not case.dataset_id:
                continue
            try:
                auto = self._auto_load(case)
            except MatfitError:
                continue
            load = dict(case.load)
            if all(k in load and math.isclose(float(load[k]), v, rel_tol=1e-9, abs_tol=0.0) for k, v in auto.items()):
                continue
            self.update_case(replace(case, load=tuple(sorted({**load, **auto}.items()))))
            changed.append(cid)
        return tuple(changed)

    # -------------------------------------------------------------- 환경

    def check_environment(self, profile_id: str) -> Sequence[Issue]:
        issues: list[Issue] = []
        defaults_rel = "config/project_defaults.json"
        if self._files.exists(defaults_rel):
            try:
                defaults = self._files.read_json(defaults_rel)
            except MatfitError as e:
                defaults = None
                issues.append(Issue(e.code, "project_defaults", e.message))
            if _has_key(defaults, "solver_command"):   # 머신 경로는 프로젝트 기본에서 받지 않는다
                issues.append(Issue(ErrorCode.INVALID_INPUT, "project_defaults.solver_command",
                                    "solver_command(실행 파일 경로)는 이 PC 설정에서만 지정한다(프로젝트 기본 지정 불가)"))
        try:
            p = self._catalog.execution(profile_id)
        except MatfitError as e:
            return tuple(issues) + (e.issues or (Issue(e.code, "profile", e.message),))
        if p.solver_ref not in self._registry.refs("solver"):
            issues.append(Issue(ErrorCode.NOT_FOUND, "solver_ref", f"등록되지 않은 솔버: {p.solver_ref}"))
        if p.executor not in ("local_process", "in_process", "remote_gateway"):
            issues.append(Issue(ErrorCode.INVALID_INPUT, "executor", f"지원하지 않는 실행기: {p.executor}"))
        if p.executor == "remote_gateway":     # 원격 HPC 게이트웨이(단계 21): 주소·토큰은 머신(사용자) 설정
            if not p.gateway_url:
                issues.append(Issue(ErrorCode.INVALID_INPUT, "gateway_url",
                                    "원격 HPC 게이트웨이 주소 미설정: 1. 환경 > 솔버 실행 설정에서 등록"))
            infos = getattr(self._catalog, "list_execution_profiles", None)
            info = next((i for i in infos() if i.profile_id == profile_id), None) if infos is not None else None
            if info is not None and not info.token_set:
                issues.append(Issue(ErrorCode.INVALID_INPUT, "gateway_token",
                                    "원격 HPC 개인 토큰(PAT) 없음: 1. 환경 > 솔버 실행 설정 [수정]에서 입력"))
        if not (10.0 <= p.license_wait_s <= 600.0):
            issues.append(Issue(ErrorCode.INVALID_INPUT, "license_wait_s", "10 ≤ license_wait_s ≤ 600"))
        issues.extend(Issue(ErrorCode.INVALID_INPUT, f, m) for f, m in watch_profile_issues(p))   # 단계 23
        for f in ("max_parallel_jobs", "max_attempts", "ncpu"):
            if getattr(p, f) < 1:
                issues.append(Issue(ErrorCode.INVALID_INPUT, f, "1 이상이어야 한다"))
        if p.executor == "local_process":
            if not p.solver_command:
                issues.append(Issue(ErrorCode.INVALID_INPUT, "solver_command",
                                    "솔버 경로 미설정: 1. 환경 > 솔버 실행 설정에서 등록(이 PC 설정)"))
            else:
                target = command_target(p.solver_command)     # `cmd /c <배치>`면 배치 파일
                if not _executable_exists(target):
                    kind = "배치 파일" if target != p.solver_command[0] else "실행 파일"
                    issues.append(Issue(ErrorCode.NOT_FOUND, "solver_command", f"솔버 {kind} 없음: {target}"))
        if not math.isfinite(p.job_timeout_s) or p.job_timeout_s <= 0:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "job_timeout_s", "양수여야 한다"))
        longest_wait = max(p.license_wait_s, p.backoff_s, p.poll_interval_s)
        if p.lease_s < longest_wait:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "lease_s",
                                f"점유 유지 시간(lease_s) {p.lease_s}초가 최장 대기 주기 {longest_wait}초보다 짧습니다(대기 중 점유가 풀림)"))
        for i, pat in enumerate(p.license_patterns):
            try:
                re.compile(pat)
            except re.error as e:
                issues.append(Issue(ErrorCode.INVALID_INPUT, f"license_patterns[{i}]", f"정규식 오류: {e}"))
        return tuple(issues)


def _has_key(data: object, key: str) -> bool:
    if isinstance(data, dict):
        return key in data or any(_has_key(v, key) for v in data.values())
    if isinstance(data, list):
        return any(_has_key(v, key) for v in data)
    return False


def _executable_exists(exe: str) -> bool:
    """실행 파일 경로가 있거나 PATH에서 찾을 수 있는지."""
    return Path(exe).is_file() or shutil.which(exe) is not None
