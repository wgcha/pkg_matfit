"""재료카드 전역 라이브러리(단계 18, 계약 stage18-material-cards.md §1·§2).

배치(시험기·지그 라이브러리와 같은 루트 `rig_library.default_library_root`, 환경 변수 `AP_PKG_MATFIT_LIBRARY`):
- `materials/<card_id>/card.k` — 정규화 묶음 텍스트(UTF-8, LF). 내용 불변, `card_id = "mc-" + sha256(card.k)[:12]`.
- `materials/<card_id>/card.json` — 표시 필드(이름·메모·숨김 등, 정렬 키). 이름·메모·숨김만 바뀐다(`card.json`만 다시 쓴다).

가져오기는 미리보기(`preview`) → 확정(`commit`) 2단계다. 같은 내용을 다시 가져오면 같은 항목(멱등, 이름·메모 유지,
숨김이었으면 다시 보이게). 삭제 = `hidden: true`(목록에서만 뺀다). 이미 있는 폴더의 `card.k`는 덮어쓰지 않는다(전체
sha256이 다르면 — 12자 접두 충돌 — INVALID_STATE).

`card.json`의 판정 필드(kind·mode·values·hint·curves·키워드)는 `card.k`(sha 확인)에서 다시 판독할 수 있는 캐시다:
읽을 때 이름 형식·유한 값을 확인하고(`CardEntry.from_json`), 적용(`card_files`) 때 `card.k`를 다시 판독해 같아야
쓴다. 어긋나면 INVALID_STATE("재료카드 라이브러리 card.json 손상"). 같은 파일을 다시 가져오면 판정 필드를 새로 쓴다.

프로젝트 사본(`inputs/material_cards/<card_id>/`)은 적용 때 `ProjectService.apply_material_card`가 바이트 그대로
복사한다(`read_project_card`로 읽고 sha를 확인). 기존 프로젝트 라이브러리 `library/materials/`(S9·승인 결과 등록)와는
별개다.

`card.json`의 `fit_values`(단계 27 결정 1, 선택): 승인 최적화 결과에서 등록한 값 카드는 그 재료의 피팅 값 전체(정적 E·
동적 E 따로 등)를 함께 보관한다. 발행 카드(`card.k`)에는 E가 하나(동적 E가 있으면 동적 E)라 카드만으로는 정적 E를 알 수
없기 때문이다. `card_id`는 지금처럼 `card.k` 내용 ID다(`fit_values`는 ID·sha 밖). 읽을 때 확인한다: `fit_values`를 발행·
최적화와 같은 재료 모델(`resolve`, rate 기본 dynamic) + 인코더로 다시 쓴 카드가 `card.k`와 바이트가 같아야 쓴다. 아니면
메모리에서 버리고(카드 값으로 돌아감) 판정 근거에 이유를 붙인다 — 이 확인 결과는 쓰지 않는다(이름·메모·숨김 편집도
저장된 `fit_values`를 그대로 쓰고 이유는 card.json에 남기지 않는다). 적용 값(`CardEntry.initial_values`) = 확인한
`fit_values`, 없으면 카드 값.

`card.json`의 `origin`(단계 31, 선택): 파일이 아니라 다른 시스템(MatNexus)에서 받은 카드의 출처다. 표시 전용이고 ID·sha
밖이다. 같은 내용을 다시 받으면 새 출처로 바꾼다(확정 상태 등). 서버 주소는 넣지 않는다.
"""
from __future__ import annotations

import dataclasses
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, sha256_bytes
from ap_pkg_matfit.domain.local_time import seoul_text
from ap_pkg_matfit.domain.material_cards import (
    CARD_MODE, ELASTIC_EROSION_MODE, VALUE_MODES, MaterialCardLink, check_card_id, check_card_name, safe_card_name,
)
from ap_pkg_matfit.domain.materials import MaterialModel, ParameterSet, RawMaterialCard

from .ports import CardContext, Clock, MaterialCardReader, MaterialEncoder, ParsedMaterialCard, ProjectFiles

CARDS_DIR = "materials"                    # 전역 라이브러리 루트 기준
PROJECT_CARDS_DIR = "inputs/material_cards"  # 프로젝트 루트 기준(적용한 카드 사본)
CARD_FILE = "card.k"
META_FILE = "card.json"
SCHEMA = 1
REL_TOL = 1e-9

Status = Literal["value", "raw", "rejected"]
FIT_IGNORED = "최적화 결과 값(fit_values)을 쓰지 않음"   # card.json fit_values 확인 실패 이유의 머리글
FIT_SOURCE = "fit_values"                         # 판독기 오류 문구용 이름
_PARAM_RE = re.compile(r"^[a-z0-9_]+$")
LIBRARY_DAMAGED = "재료카드 라이브러리 card.json 손상"
# 이유·오류 글에 넣는 card.json 이름(키)의 한도: card.json은 sha 밖이라 아주 긴 키·많은 키가 화면·프로젝트 사본
# card.json에 그대로 번지지 않게 한다(모르는 키는 앞 3개만, 키마다 40자, fit_values 확인 실패 이유는 200자)
_REASON_NAMES = 3
_REASON_NAME_LEN = 40
_REASON_LEN = 200
# 단계 27 전 판독기가 원본으로 저장했을 수 있는 키워드(탄성 + 침식): 읽을 때 다시 판정한다(§4.1)
_REJUDGE_BASES = ("*MAT_ELASTIC", "*MAT_001")


def card_rel(card_id: str, name: str, base: str = CARDS_DIR) -> str:
    return f"{base}/{check_card_id(card_id)}/{name}"


@dataclass(frozen=True, slots=True)
class CardOrigin:
    """다른 시스템에서 받은 카드의 출처(단계 31). 표시와 나중의 개정 확인에 쓴다. 서버 주소·토큰은 넣지 않는다."""
    system: str                          # "matnexus"
    card_code: str                       # 그 시스템의 카드 번호(예: "C-000038")
    card_uid: str
    status: str                          # "published"(확정) | 그 밖(초안)
    format_key: str                      # 받은 형식(예: "dyna_rate")
    format_label: str
    material_code: str
    material_name: str
    header: tuple[str, ...] = ()         # 받은 파일의 머리 주석(card.k에는 *MAT 앞 주석이 남지 않는다)

    def as_json(self) -> dict[str, object]:
        out: dict[str, object] = dataclasses.asdict(self)
        out["header"] = list(self.header)
        return out

    @classmethod
    def from_json(cls, data: object) -> "CardOrigin":
        if not isinstance(data, Mapping):
            raise ValueError("origin이 객체가 아니다")
        texts = {f.name: str(data.get(f.name, "")) for f in dataclasses.fields(cls) if f.name != "header"}
        return cls(**texts, header=tuple(str(ln) for ln in data.get("header") or ()))


@dataclass(frozen=True, slots=True)
class CardEntry:
    """`card.json` 한 개. values·hint는 (이름, 값) 정렬 쌍(JSON에서는 객체)."""
    card_id: str
    sha256: str
    name: str
    notes: str
    hidden: bool
    kind: Literal["value", "raw"]
    keyword: str
    base_keyword: str
    source_file: str
    source_mid: int
    unit_system: str
    imported_utc: str
    mode: str | None
    values: tuple[tuple[str, float], ...]
    hint: tuple[tuple[str, float], ...]
    curves: tuple[int, ...]
    reasons: tuple[str, ...]
    schema: int = SCHEMA
    # 승인 최적화 결과의 그 재료 피팅 값(단계 27 결정 1, 값 카드만). 비면 card.json에 쓰지 않는다(예전 바이트 그대로).
    fit_values: tuple[tuple[str, float], ...] = ()
    # 다른 시스템에서 받은 카드의 출처(단계 31). None이면 card.json에 쓰지 않는다(예전 바이트 그대로).
    origin: CardOrigin | None = None

    def as_json(self) -> dict[str, object]:
        out: dict[str, object] = {
            "schema": self.schema, "card_id": self.card_id, "sha256": self.sha256, "name": self.name,
            "notes": self.notes, "hidden": self.hidden, "kind": self.kind, "keyword": self.keyword,
            "base_keyword": self.base_keyword, "source_file": self.source_file, "source_mid": self.source_mid,
            "unit_system": self.unit_system, "imported_utc": self.imported_utc, "mode": self.mode,
            "values": dict(self.values), "hint": dict(self.hint), "curves": list(self.curves),
            "reasons": list(self.reasons)}
        if self.fit_values:
            out["fit_values"] = dict(self.fit_values)
        if self.origin is not None:
            out["origin"] = self.origin.as_json()
        return out

    @property
    def initial_values(self) -> tuple[tuple[str, float], ...]:
        """PKG에 적용할 값(초기값): 값 카드면 `fit_values`(있으면, 라이브러리가 읽을 때 card.k로 확인한 것), 없으면 카드
        값. 원본 카드는 빈 값."""
        if self.kind != "value":
            return ()
        return self.fit_values or self.values

    @classmethod
    def from_json(cls, data: object) -> "CardEntry":
        """card.json → 항목. values·hint 이름은 `^[a-z0-9_]+$`, 값은 유한 실수, mode는 값 카드면 elastic|plastic|
        plastic_erosion|auto(탄성 + 침식, 단계 27)·원본 카드면 null, 곡선 ID는 양의 정수, fit_values(선택)는 values와
        같은 형식. 어긋나면 INVALID_INPUT("card.json 형식 오류"). fit_values와 card.k의 일치는 라이브러리가 본다."""
        if not isinstance(data, Mapping):
            raise MatfitError(ErrorCode.INVALID_INPUT, "card.json이 객체가 아니다")
        try:
            kind = str(data["kind"])
            if kind not in ("value", "raw"):
                raise ValueError(f"kind {kind!r}")
            mode = data.get("mode")
            if (kind == "value" and mode not in VALUE_MODES) or (kind == "raw" and mode is not None):
                raise ValueError(f"kind {kind}의 mode {mode!r}")
            curves = tuple(data.get("curves") or ())
            if any(isinstance(c, bool) or not isinstance(c, int) or c <= 0 for c in curves):
                raise ValueError(f"curves {list(curves)!r}")
            return cls(
                card_id=check_card_id(str(data["card_id"])), sha256=str(data["sha256"]), name=str(data["name"]),
                notes=str(data.get("notes", "")), hidden=bool(data.get("hidden", False)),
                kind=kind,  # type: ignore[arg-type]
                keyword=str(data["keyword"]), base_keyword=str(data["base_keyword"]),
                source_file=str(data.get("source_file", "")), source_mid=int(data.get("source_mid", 0)),
                unit_system=str(data["unit_system"]), imported_utc=str(data.get("imported_utc", "")),
                mode=None if mode is None else str(mode),
                values=_number_pairs(data.get("values") or {}, "values"),
                hint=_number_pairs(data.get("hint") or {}, "hint"),
                curves=curves,
                reasons=tuple(str(r) for r in data.get("reasons") or ()), schema=int(data.get("schema", SCHEMA)),
                fit_values=_number_pairs(data.get("fit_values") or {}, "fit_values"),
                origin=CardOrigin.from_json(data["origin"]) if data.get("origin") is not None else None)
        except (KeyError, TypeError, ValueError, OverflowError) as e:   # OverflowError: int(inf) 등
            raise MatfitError(ErrorCode.INVALID_INPUT, f"card.json 형식 오류: {e}") from e

    def raw_card(self, material: str, text: str) -> RawMaterialCard:
        return RawMaterialCard(material, self.card_id, self.sha256, self.base_keyword, text, self.curves,
                               self.hint, self.name)


@dataclass(frozen=True, slots=True)
class ImportCandidate:
    """가져오기 미리보기 한 줄(재료 하나)."""
    source_mid: int
    keyword: str
    title: str
    bundle: tuple[str, ...]
    status: Status
    reasons: tuple[str, ...]
    default_name: str
    card_id: str                  # 등록하면 쓸 ID(거부는 "")
    existing_card_id: str         # 라이브러리에 이미 있으면 그 ID, 없으면 ""
    mode: str | None = None
    values: tuple[tuple[str, float], ...] = ()
    hint: tuple[tuple[str, float], ...] = ()
    text: str = ""                # 등록하면 card.k가 될 글(거부는 "")


def _number_pairs(obj: object, what: str) -> tuple[tuple[str, float], ...]:
    """{이름: 값} → 정렬 쌍. 이름 `^[a-z0-9_]+$`(재료 키 접두사 없음), 값 유한 실수만(bool·NaN·inf·실수 범위를 넘는
    정수 거부 — 그 항목만 card.json 손상)."""
    if not isinstance(obj, Mapping):
        raise ValueError(f"{what}가 객체가 아니다")
    out: list[tuple[str, float]] = []
    for k, v in obj.items():
        if not isinstance(k, str) or not _PARAM_RE.fullmatch(k):
            raise ValueError(f"{what} 이름 {_clip(repr(k), _REASON_NAME_LEN)}")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{what}.{k} 값 {v!r}")
        f = _as_float(v)
        if not math.isfinite(f):
            raise ValueError(f"{what}.{k} 값 {v!r}" if isinstance(v, float) else f"{what}.{k} 값이 실수 범위 밖(너무 큰 정수)")
        out.append((k, f))
    return tuple(sorted(out))


def _clip(text: object, limit: int) -> str:
    """이유·오류 글에 넣는 짧은 글: `limit`자를 넘으면 잘라 "…"를 붙이고, 인쇄할 수 없는 글자는 "?"로 바꾼다."""
    s = str(text)
    cut = len(s) > limit
    s = "".join(ch if ch.isprintable() else "?" for ch in (s[:limit - 1] if cut else s))
    return s + "…" if cut else s


def _names(names: list[str]) -> str:
    """이유 글의 이름 목록: 앞 `_REASON_NAMES`개(각 `_REASON_NAME_LEN`자까지), 나머지는 "외 n개"."""
    shown = ", ".join(_clip(n, _REASON_NAME_LEN) for n in names[:_REASON_NAMES])
    more = len(names) - _REASON_NAMES
    return f"{shown} 외 {more}개" if more > 0 else shown


def _as_float(v: int | float) -> float:
    """실수로 바꾼다. 실수 범위를 넘는 정수(예: 1 뒤에 0이 400개)는 inf(유한 값 검사에서 NaN·inf와 같이 거부)."""
    try:
        return float(v)
    except OverflowError:
        return math.inf


def _close(a: float, b: float) -> bool:
    return a == b or abs(a - b) <= REL_TOL * max(abs(a), abs(b))


def values_match(a: Mapping[str, float], b: Mapping[str, float]) -> bool:
    """값 카드 값과 기준값 비교(상대 1e-9, 키 집합 같음)."""
    return set(a) == set(b) and all(_close(float(a[k]), float(b[k])) for k in a)


def judged_differences(entry: CardEntry, c: ParsedMaterialCard) -> list[str]:
    """card.json 판정 필드 중 `card.k` 판독(`c`)과 다른 것의 이름(같으면 빈 목록)."""
    diff = [n for n, a, b in (("kind", entry.kind, c.status), ("mode", entry.mode, c.mode),
                              ("keyword", entry.keyword, c.keyword),
                              ("base_keyword", entry.base_keyword, c.base_keyword),
                              ("source_mid", entry.source_mid, c.source_mid), ("curves", entry.curves, c.curves))
            if a != b]
    diff += [n for n, a, b in (("values", entry.values, c.values), ("hint", entry.hint, c.hint))
             if not values_match(dict(a), dict(b))]
    return diff


def read_project_card(files: ProjectFiles, card_id: str, sha256: str) -> tuple[CardEntry, str]:
    """프로젝트 사본(`inputs/material_cards/<card_id>/`) → (card.json, card.k 텍스트). 없거나 sha가 다르면
    INVALID_STATE("재료카드 사본 손상: 다시 적용")."""
    rel = card_rel(card_id, CARD_FILE, PROJECT_CARDS_DIR)
    meta_rel = card_rel(card_id, META_FILE, PROJECT_CARDS_DIR)
    try:
        if not files.exists(rel) or not files.exists(meta_rel):
            raise MatfitError(ErrorCode.NOT_FOUND, "사본 없음")
        data = files.read_bytes(rel, sha256)
        entry = CardEntry.from_json(files.read_json(meta_rel))
        if entry.card_id != card_id or entry.sha256 != sha256:
            raise MatfitError(ErrorCode.HASH_MISMATCH, "card.json 불일치")
        return entry, data.decode("utf-8")
    except (MatfitError, UnicodeDecodeError) as e:
        why = e.message if isinstance(e, MatfitError) else str(e)
        raise MatfitError(ErrorCode.INVALID_STATE, f"재료카드 사본 손상: 다시 적용 ({card_id}: {why})",
                          issues=(Issue(ErrorCode.INVALID_STATE, f"material_cards.{card_id}",
                                        "재료카드 사본 손상: 다시 적용"),)) from e


class MaterialCardLibrary:
    """전역 재료카드 라이브러리. `files`는 라이브러리 루트 기준 ProjectFiles(경로 검사·원자적 쓰기)."""

    def __init__(self, files: ProjectFiles, reader: MaterialCardReader, clock: Clock,
                 model: MaterialModel | None = None, encoder: MaterialEncoder | None = None) -> None:
        self._files = files
        self._reader = reader
        self._clock = clock
        self._model = model          # 값 카드가 재료 모델로 풀리는지 확인(실패하면 원본 카드로 내린다)
        # 발행·최적화와 같은 인코더: card.json fit_values가 card.k를 그대로 다시 만드는지 확인(없으면 fit_values를 안 쓴다)
        self._encoder = encoder

    # -------------------------------------------------------------- 가져오기

    def _parse_data(self, data: bytes, name: str, unit_system: str) -> tuple[ParsedMaterialCard, ...]:
        """.k 바이트 → 판정한 재료 묶음. `name`은 판독기 오류 문구용 파일 이름."""
        parsed = self._reader.split(data, name)
        if unit_system != U.REQUIRED_UNIT_SYSTEM:
            why = f"단위계 {unit_system}는 가져올 수 없음({U.REQUIRED_UNIT_SYSTEM}만)"
            parsed = tuple(_reject(c, why) for c in parsed)
        return tuple(self._model_check(c) for c in parsed)

    def _model_check(self, c: ParsedMaterialCard) -> ParsedMaterialCard:
        """값 카드: 재료 모델이 그 값·mode를 받는지(범위 등). 아니면 원본 카드로 내린다(이유에 모델 문구)."""
        if c.status != "value" or self._model is None or c.mode is None:
            return c
        try:
            self._model.resolve(ParameterSet.of({f"m.{k}": v for k, v in c.values}), (("m", c.mode),))
        except MatfitError as e:
            why = "; ".join(f"{i.path.partition('.')[2] or i.path}: {i.message}" for i in e.issues) or e.message
            return ParsedMaterialCard(c.source_mid, c.keyword, c.base_keyword, c.title, "raw", c.text, None, (),
                                      c.hint, c.curves, c.bundle,
                                      (*c.reasons, f"재료 모델 범위·PKG별 시험 모델 밖: {why}"))
        return c

    def preview(self, path: Path, unit_system: str = U.REQUIRED_UNIT_SYSTEM) -> tuple[ImportCandidate, ...]:
        p = Path(path)
        return self.preview_data(_read_file(p), p.name, unit_system)

    def preview_data(self, data: bytes, name: str, unit_system: str = U.REQUIRED_UNIT_SYSTEM
                     ) -> tuple[ImportCandidate, ...]:
        """`preview`의 바이트 판(파일이 아닌 곳에서 받은 카드, 단계 31). 쓰지 않는다."""
        out = []
        for c in self._parse_data(data, name, unit_system):
            cid = "" if c.status == "rejected" else card_id_of(c.text)
            existing = cid if cid and self._files.exists(card_rel(cid, META_FILE)) else ""
            out.append(ImportCandidate(c.source_mid, c.keyword, c.title, c.bundle, c.status, c.reasons,
                                       _default_name(c), cid, existing, c.mode, c.values, c.hint,
                                       "" if c.status == "rejected" else c.text))
        return tuple(out)

    def commit(self, path: Path, unit_system: str = U.REQUIRED_UNIT_SYSTEM,
               picks: Mapping[int, str] | None = None) -> tuple[CardEntry, ...]:
        """고른 MID만 등록한다(`picks`: MID → 이름, 빈 이름 = 기본 이름). None이면 등록 가능한 것 전부.
        거부된 MID·파일에 없는 MID를 고르면 INVALID_INPUT(아무것도 등록하지 않음). 고른 재료 중 하나라도 라이브러리와
        부딪히면(같은 card_id 폴더에 다른 내용 등) 아무것도 쓰지 않는다(`commit_data`). = `commit_data(파일 바이트, 파일 이름)`."""
        p = Path(path)
        return self.commit_data(_read_file(p), p.name, unit_system, picks)

    def commit_data(self, data: bytes, source_file: str, unit_system: str = U.REQUIRED_UNIT_SYSTEM,
                    picks: Mapping[int, str] | None = None, *,
                    fits: Mapping[int, tuple[tuple[str, float], ...]] | None = None,
                    notes: Mapping[int, str] | None = None,
                    origins: Mapping[int, CardOrigin] | None = None) -> tuple[CardEntry, ...]:
        """`commit`의 바이트 판(19b §8.1): `source_file`은 card.json 출처 칸(파일 이름 또는 "최적화 승인 <run>")이다.
        판정·멱등·덮어쓰기 거부 규칙은 `commit`과 같다.

        쓰기 전에 고른 재료를 모두 읽기만으로 확인한다(19b §15 보완, `_existing`): 하나라도 막히면(같은 card_id 폴더에 다른
        내용·손상된 card.json이 다른 내용을 가리킴·쓸 자리에 파일이 아닌 것) 아무것도 쓰지 않고 막힌 재료의 이유를 한
        오류에 모두 쓴다(재료가 하나면 그 오류 그대로). 같은 내용은 그대로 둔다(쓰지 않음). 확인 뒤에도 쓰기가 도중에
        실패하면(I/O) 그때까지 등록한 항목을 `PartialCommitError.written`에 담아 알린다. `fits`(MID → 확인한 fit_values,
        `register_approved`)는 그 재료 항목의 card.json `fit_values`가 된다(이미 있는 항목은 `_store` 규칙). `notes`(MID → 글)는
        새 항목의 메모다. `origins`(MID → 출처, 단계 31)는 새 항목이든 있던 항목이든 card.json `origin`이 된다."""
        parsed = self._parse_data(data, source_file, unit_system)
        by_mid: dict[int, list[ParsedMaterialCard]] = {}
        for c in parsed:
            by_mid.setdefault(c.source_mid, []).append(c)
        if picks is None:
            chosen = [(c, "") for c in parsed if c.status != "rejected"]
        else:
            chosen = []
            issues: list[Issue] = []
            for mid, name in picks.items():
                hits = [c for c in by_mid.get(int(mid), []) if c.status != "rejected"]
                if not hits:
                    why = "; ".join(r for c in by_mid.get(int(mid), []) for r in c.reasons) or "파일에 없는 MID"
                    issues.append(Issue(ErrorCode.INVALID_INPUT, f"picks.{mid}", f"MID {mid} 가져올 수 없음: {why}"))
                    continue
                if name:
                    check_card_name(name)
                chosen.append((hits[0], name))
            if issues:
                raise MatfitError(ErrorCode.INVALID_INPUT, issues[0].message, issues=tuple(issues))
        self._precheck(chosen)
        written: list[CardEntry] = []
        for c, name in chosen:
            try:
                written.append(self._store(c, name, source_file, unit_system, (fits or {}).get(c.source_mid, ()),
                                           (notes or {}).get(c.source_mid, ""), (origins or {}).get(c.source_mid)))
            except (MatfitError, OSError) as e:
                if not written:
                    raise
                raise PartialCommitError(tuple(written), _label(c, name), e) from e
        return tuple(written)

    def _precheck(self, chosen: list[tuple[ParsedMaterialCard, str]]) -> None:
        """`commit_data`의 쓰기 전 확인(읽기만). 막힌 재료가 있으면 이유를 모두 모아 오류 하나로 낸다."""
        blocked: list[tuple[str, MatfitError]] = []
        for c, name in chosen:
            try:
                self._existing(c)
            except MatfitError as e:
                if len(chosen) == 1:
                    raise
                blocked.append((_label(c, name), e))
        if blocked:
            parts = [f"{label}: {e.message}" for label, e in blocked]
            raise MatfitError(
                blocked[0][1].code,
                f"재료 {len(chosen)}개 중 {len(blocked)}개를 등록할 수 없어 아무것도 등록하지 않았다 — " + "; ".join(parts),
                issues=tuple(Issue(e.code, f"materials.{label}", part) for (label, e), part in zip(blocked, parts)))

    def register_approved(self, data: bytes, run_id: str, fit_values: Mapping[str, float] | None = None,
                          notes: Mapping[str, str] | None = None, *, example: bool = False) -> tuple[CardEntry, ...]:
        """승인·발행된 물성 카드(`publish/material.k` 바이트, `ApprovalService.approved_card`)를 재료마다 등록한다(19b §8.1):
        `commit_data(data, "최적화 승인 <run_id>", picks=모든 MID)`. 새 항목 이름 = "<재료 제목>_fit_<MMDD>"(run_id 날짜).
        같은 내용은 같은 card_id라 다시 불러도 항목 수가 같다(이미 있으면 이름·메모 유지, 숨김이면 다시 보임). 값/원본 판정은
        가져오기 규칙 그대로다(§2: 손실 없이 값으로 못 바꾸는 재료는 원본 카드). 등록할 수 없는 재료가 하나라도 있으면
        INVALID_INPUT(아무것도 등록하지 않음).

        `fit_values`(승인 물성 `<재료 키>.<파라미터>`, 단계 27 결정 1)를 주면 값 카드마다 그 재료(카드 제목 = 재료 키)의
        피팅 값 중 카드에 쓰이는 키 + `dynamic_e`를 card.json `fit_values`로 함께 보관한다(그 값으로 다시 쓴 카드가 card.k와
        바이트가 같을 때만 — `fit_problem`). 같은 card.k가 이미 있으면 처음 보관한 fit_values를 그대로 둔다(없었으면 더한다).
        `notes`(재료 키 → 글, `ApprovedCard.notes`)는 그 재료의 새 항목의 메모가 된다. `example`(예제 결과)이면 새 항목 이름이
        "<재료 제목>_예제_fit_<MMDD>"이다: 카드를 고르는 목록에는 이름만 보인다."""
        tail = f"{'예제_' if example else ''}fit_{_run_mmdd(run_id)}"
        source = f"최적화 승인 {run_id}"
        picks: dict[int, str] = {}
        fits: dict[int, tuple[tuple[str, float], ...]] = {}
        memos: dict[int, str] = {}
        for c in self._parse_data(data, source, U.REQUIRED_UNIT_SYSTEM):
            base = c.title.strip() or _default_name(c)
            picks.setdefault(c.source_mid, safe_card_name(f"{base}_{tail}", f"MID {c.source_mid}_{tail}"))
            fit = self._fit_for(c, fit_values or {})
            if fit:
                fits.setdefault(c.source_mid, fit)
            memos.setdefault(c.source_mid, (notes or {}).get(c.title.strip(), ""))
        if not picks:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"승인 물성 카드에 재료가 없다: {run_id}")
        return self.commit_data(data, source, U.REQUIRED_UNIT_SYSTEM, picks, fits=fits, notes=memos)

    def _fit_for(self, c: ParsedMaterialCard, fit_values: Mapping[str, float]) -> tuple[tuple[str, float], ...]:
        """승인 물성에서 값 카드 `c`의 fit_values: 재료 키 = 카드 제목, 키 = 카드에 쓰이는 키(판독 값) + dynamic_e.
        card.k를 그대로 다시 만들지 못하면 빈 값(카드 값만 등록)."""
        mat = c.title.strip()
        if c.status != "value" or not mat or not fit_values:
            return ()
        allowed = set(dict(c.values)) | {"dynamic_e"}
        fit = {}
        for key, v in fit_values.items():
            m, _, name = str(key).partition(".")
            if m == mat and name in allowed:
                fit[name] = float(v)
        if not fit or self.fit_problem(fit, c.status, c.mode, c.values, c.source_mid, c.title, c.text):
            return ()
        return tuple(sorted(fit.items()))

    def fit_problem(self, fit: Mapping[str, float], kind: str, mode: str | None,
                    values: tuple[tuple[str, float], ...], mid: int, title: str, card_k: str) -> str:
        """fit_values를 쓸 수 없는 이유(빈 문자열 = 쓸 수 있음). 값 카드이고, 키가 카드에 쓰이는 키(`values`) + dynamic_e
        안이고, 그 값을 카드 mode로 재료 모델 `resolve`(발행과 같은 rate 기본 dynamic) → 인코더(같은 MID·제목) → 판독기
        정규화로 다시 쓴 카드가 `card_k`와 같아야 한다(정적 E·동적 E 등 카드에 하나만 남는 값도 그 결과가 카드와 같아야
        한다)."""
        if kind != "value" or mode is None:
            return "원본 카드"
        if self._model is None or self._encoder is None:
            return "확인할 재료 모델·인코더 없음"
        if not fit:
            return "값 없음"
        allowed = set(dict(values)) | {"dynamic_e"}
        extra = sorted(set(fit) - allowed)
        if extra:
            return f"카드에 없는 값 {_names(extra)}"
        try:
            state = self._model.resolve(ParameterSet.of({f"m.{k}": float(v) for k, v in fit.items()}), (("m", mode),))
            state = dataclasses.replace(state, materials=tuple(dataclasses.replace(mp, material=title)
                                                               for mp in state.materials))
            ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, ((title, int(mid)),), (int(mid), int(mid)))
            text = self._encoder.encode(state, ctx).text
            again = self._reader.split(text.encode("utf-8"), FIT_SOURCE)
        except (MatfitError, ValueError, TypeError) as e:
            return f"다시 쓰기 실패: {e.message if isinstance(e, MatfitError) else e}"
        if len(again) != 1 or again[0].text != card_k:
            return "그 값으로 다시 쓴 카드가 card.k와 다름"
        return ""

    def _check_fit(self, e: CardEntry) -> CardEntry:
        """card.json fit_values 확인(단계 27 결정 1): 쓸 수 없으면 메모리에서 버리고(카드 값으로) 판정 근거에 이유를 붙인다.
        fit_values가 없으면 card.k를 읽지 않는다."""
        if not e.fit_values:
            return e
        why = ""
        try:
            data = self._files.read_bytes(card_rel(e.card_id, CARD_FILE), e.sha256)
            text = data.decode("utf-8")
            parsed = self._reader.split(data, CARD_FILE)
        except (MatfitError, OSError, ValueError) as err:
            why = f"card.k 읽기 실패: {err.message if isinstance(err, MatfitError) else err}"
            text, parsed = "", ()
        if not why:
            title = parsed[0].title if len(parsed) == 1 else ""
            why = self.fit_problem(dict(e.fit_values), e.kind, e.mode, e.values, e.source_mid, title, text)
        if not why:
            return e
        return _replace(e, fit_values=(), reasons=(*e.reasons, f"{FIT_IGNORED}: {_clip(why, _REASON_LEN)}"))

    def _existing(self, c: ParsedMaterialCard) -> tuple[str, str, bytes, CardEntry | None]:
        """`_store`의 읽기 단계(아무것도 쓰지 않는다) → (card_id, sha256, card.k 바이트, 같은 내용의 기존 항목(쓸 바탕
        `_base` — fit_values는 저장된 그대로) 또는 None).
        폴더가 이미 있으면 내용(`card.k`)은 절대 바꾸지 않는다: 전체 sha256이 다르면(12자 접두 충돌) INVALID_STATE.
        손상된 card.json의 읽히는 sha256 칸이 다른 내용을 가리키거나 쓸 자리에 파일이 아닌 것이 있어도 INVALID_STATE."""
        data = c.text.encode("utf-8")
        sha = sha256_bytes(data)
        cid = "mc-" + sha[:12]
        card_p, meta_rel = card_rel(cid, CARD_FILE), card_rel(cid, META_FILE)

        def collision(other: str) -> MatfitError:
            return MatfitError(ErrorCode.INVALID_STATE,
                               f"재료카드 {cid} 폴더에 다른 내용이 있다(sha256 {other[:16]}… != {sha[:16]}…): "
                               "카드 내용은 바꾸지 않는다(덮어쓰기 거부)",
                               issues=(Issue(ErrorCode.INVALID_STATE, f"materials.{cid}", "card_id 충돌"),))

        blocked = self._not_a_file(cid)
        if blocked:
            raise MatfitError(ErrorCode.INVALID_STATE, f"재료카드 {cid}: {blocked} — 쓰지 않는다",
                              issues=(Issue(ErrorCode.INVALID_STATE, f"materials.{cid}", blocked),))
        if self._files.exists(card_p):
            have = sha256_bytes(self._files.read_bytes(card_p))
            if have != sha:
                raise collision(have)
        old: CardEntry | None = None
        if self._files.exists(meta_rel):
            try:
                old = self._base(cid)
            except MatfitError:
                # 손상된 card.json: 판정·표시 필드는 새로 쓰되, 읽히는 sha256 칸이 다른 내용을 가리키면 거부한다
                # (card.k가 빠진 폴더에서 다른 카드를 덮어쓰지 않도록)
                claimed = _claimed_sha(self._files.read_bytes(meta_rel))
                if claimed and claimed != sha:
                    raise collision(claimed) from None
                old = None
            if old is not None and old.sha256 != sha:
                raise collision(old.sha256)
        return cid, sha, data, old

    def _not_a_file(self, cid: str) -> str:
        """쓸 자리(`materials/`·`materials/<cid>/`·card.k·card.json)에 폴더·파일이 아닌 것이 있으면 그 이유(읽기만).
        루트를 모르는 ProjectFiles면 확인하지 않는다("")."""
        root = getattr(self._files, "root", None)
        if root is None:
            return ""
        base = Path(root) / CARDS_DIR
        for p, want_dir in ((base, True), (base / cid, True), (base / cid / CARD_FILE, False),
                            (base / cid / META_FILE, False)):
            if p.exists() and (p.is_dir() != want_dir):
                rel = p.relative_to(root).as_posix()
                return f"{rel} 자리에 {'폴더가 아닌 것' if want_dir else '파일이 아닌 것'}이 있다"
        return ""

    def _store(self, c: ParsedMaterialCard, name: str, source_file: str, unit_system: str,
               fit: tuple[tuple[str, float], ...] = (), note: str = "",
               origin: CardOrigin | None = None) -> CardEntry:
        """등록(`_existing`으로 확인한 뒤 쓴다). `note`는 새 항목의 메모다. 같은 내용이면 이름·메모를 유지하고(숨김은 해제), card.json
        판정 필드가 손상됐으면 새로 쓴다. `fit`(확인한 fit_values)은 새 항목이나 fit_values가 없는(또는 확인에 실패한) 기존 항목에만
        넣는다 — 같은 card.k를 다른 실행에서 다시 등록해도 처음 보관한 값을 그대로 둔다(단계 27 결정 1). 새 `fit`이 없으면
        저장된 fit_values는 확인에 실패해도 그대로 두고(확인 결과·이유는 쓰지 않음) 돌려주는 항목은 `get`과 같다.
        `origin`은 있던 항목에서도 새것으로 바꾼다(없이 부르면 있던 출처를 그대로 둔다)."""
        cid, sha, data, old = self._existing(c)
        card_p = card_rel(cid, CARD_FILE)
        if not self._files.exists(card_p):
            self._files.write_bytes_atomic(card_p, data, kind="material_card_source")
        view = self._check_fit(old) if old is not None else None      # `get`과 같은 항목(저장된 fit_values를 쓸 수 있나)
        if old is not None and view is not None and not judged_differences(old, c):
            keep = old if (view.fit_values or not fit or old.kind != "value") else _with_fit(old, fit)
            if keep.hidden:
                keep = _replace(keep, hidden=False)
            if origin is not None:
                keep = _replace(keep, origin=origin)
            return self._save_edit(keep) if keep != old else view
        entry = CardEntry(
            card_id=cid, sha256=sha, name=check_card_name(name) if name else _default_name(c), notes=note,
            hidden=False, kind=c.status,  # type: ignore[arg-type]
            keyword=c.keyword, base_keyword=c.base_keyword, source_file=source_file, source_mid=c.source_mid,
            unit_system=unit_system, imported_utc=self._clock.now_utc(), mode=c.mode,
            values=tuple(sorted(c.values)), hint=tuple(sorted(c.hint)), curves=c.curves, reasons=c.reasons,
            fit_values=fit if c.status == "value" else (), origin=origin)
        if old is not None and view is not None:
            # 판정 필드만 고치고 표시 필드는 유지. fit_values = 쓸 수 있는 저장 값 → 새 값 → 저장 값 그대로(지우지 않음)
            entry = _replace(entry, name=old.name, notes=old.notes, source_file=old.source_file,
                             imported_utc=old.imported_utc, origin=origin or old.origin,
                             fit_values=(view.fit_values or entry.fit_values or old.fit_values)
                             if c.status == "value" else ())
            return self._save_edit(entry)
        return self._save(entry)

    def _save(self, entry: CardEntry) -> CardEntry:
        self._files.write_json_atomic(card_rel(entry.card_id, META_FILE), entry.as_json(), kind="material_card")
        return entry

    # -------------------------------------------------------------- 조회·표시 필드

    def list(self, include_hidden: bool = False) -> tuple[CardEntry, ...]:
        """등록 카드(이름·ID 순). 숨긴 카드는 `include_hidden`일 때만."""
        root = getattr(self._files, "root", None)
        base = Path(root) / CARDS_DIR if root is not None else None
        if base is None or not base.is_dir():
            return ()
        out: list[CardEntry] = []
        for d in sorted(base.iterdir()):
            if not d.is_dir() or not _is_card_id(d.name) or d.is_symlink():
                continue
            try:
                e = self.get(d.name)
            except MatfitError:
                continue
            if include_hidden or not e.hidden:
                out.append(e)
        return tuple(sorted(out, key=lambda e: (e.name, e.card_id)))

    def get(self, card_id: str) -> CardEntry:
        """항목(메모리): 지금 규칙으로 다시 판정하고(`_rejudge`) fit_values를 확인한 것(`_check_fit`). 디스크는 바꾸지 않는다."""
        return self._check_fit(self._base(card_id))

    def _base(self, card_id: str) -> CardEntry:
        """card.json → 쓸 바탕 항목(`_load`의 두 번째 값): 저장된 항목을 지금 규칙으로 다시 판정한 것. fit_values는 저장된
        그대로다 — 이름·메모·숨김을 고쳐 쓰거나 다시 가져와 숨김을 풀 때 이 항목을 바탕으로 쓴다(확인 결과·FIT_IGNORED
        이유는 쓰지 않는다, 단계 27 결정 1 보완). 없으면 NOT_FOUND, 손상이면 INVALID_STATE."""
        rel = card_rel(card_id, META_FILE)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"재료카드 없음: {card_id}")
        return self._load(card_id, self._files.read_bytes(rel))[1]

    def _load(self, card_id: str, meta: bytes) -> tuple[CardEntry, CardEntry]:
        """card.json 바이트 → (저장된 항목, 쓸 바탕 항목). 형식 오류·ID 불일치는 INVALID_STATE(라이브러리 card.json 손상).
        쓸 바탕 = 저장된 항목을 지금 규칙으로 다시 판정한 것(`_rejudge`, 단계 27 §4.1). 읽기만으로는 쓰지 않고, 그 항목의
        card.json을 다른 이유로 쓸 때(`_save`: 이름·메모·숨김, 숨긴 항목 다시 가져오기·등록) 새 판정이 기록된다.
        fit_values 확인(`_check_fit`, 결정 1)은 읽을 때마다 하는 메모리 판정이라 여기서 하지 않는다 — 저장된 fit_values는
        새 값으로 바꿀 때(`_store`)만 바뀐다(인코더 형식이 바뀌어 확인에 실패해도 편집만으로 지워지지 않음)."""
        try:
            e = CardEntry.from_json(json.loads(meta))
            if e.card_id != card_id:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"card.json의 ID가 폴더와 다르다: {e.card_id} != {card_id}")
        except (MatfitError, ValueError) as err:       # json.JSONDecodeError·UnicodeDecodeError는 ValueError
            why = err.message if isinstance(err, MatfitError) else f"JSON 형식 오류: {err}"
            raise _damaged(card_id, why) from err
        return e, self._rejudge(e)

    def _rejudge(self, e: CardEntry) -> CardEntry:
        """단계 27 전 판독기가 원본으로 저장한 탄성 + 침식 항목을 지금 규칙으로 다시 판정한다(메모리, §4.1).
        대상은 kind raw이고 base_keyword가 `*MAT_ELASTIC`/`*MAT_001`인 항목만(그 밖은 card.k를 읽지 않는다). card.k를 sha
        확인으로 읽어 판독기 + 재료 모델 검사로 다시 판정하고, 재료 1개·value·mode auto이며 keyword·base_keyword·
        source_mid·curves·hint가 같으면 kind·mode·values·reasons만 바꾼 항목을 돌려준다. 그 밖(card.k 없음·sha 불일치·
        판독 오류·다른 결과)은 그대로(손상 판정은 `card_files`가 한다). 같은 card.k → 같은 결과(결정적)."""
        if e.kind != "raw" or e.base_keyword not in _REJUDGE_BASES or e.unit_system != U.REQUIRED_UNIT_SYSTEM:
            return e
        try:
            data = self._files.read_bytes(card_rel(e.card_id, CARD_FILE), e.sha256)
            parsed = [self._model_check(c) for c in self._reader.split(data, CARD_FILE)]
        except (MatfitError, OSError, ValueError):
            return e
        if len(parsed) != 1:
            return e
        c = parsed[0]
        same = ((c.keyword, c.base_keyword, c.source_mid, tuple(c.curves))
                == (e.keyword, e.base_keyword, e.source_mid, tuple(e.curves)) and values_match(dict(c.hint), dict(e.hint)))
        if c.status != "value" or c.mode != ELASTIC_EROSION_MODE or not same:
            return e
        return _replace(e, kind="value", mode=c.mode, values=tuple(sorted(c.values)), reasons=tuple(c.reasons))

    def card_text(self, card_id: str) -> str:
        e = self.get(card_id)
        return self._files.read_bytes(card_rel(card_id, CARD_FILE), e.sha256).decode("utf-8")

    def card_files(self, card_id: str) -> tuple[CardEntry, bytes, bytes]:
        """(항목, card.k 바이트, card.json 바이트) — 프로젝트 사본용(적용). card.k sha를 확인하고, card.k를 다시 판독한
        판정 필드(kind·mode·values·hint·curves·키워드)가 card.json과 같은지 본다(card.json은 sha 밖이라 캐시로 본다).
        읽을 때 다시 판정한 항목(단계 27 §4.1)이면 세 번째 값은 저장된 바이트가 아니라 `_save`가 쓸 바이트
        (`canonical_json(항목) + "\n"`)다 — 사본 card.json과 연결이 같은 판정을 갖도록."""
        rel = card_rel(card_id, META_FILE)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"재료카드 없음: {card_id}")
        meta = self._files.read_bytes(rel)
        stored, base = self._load(card_id, meta)
        e = self._check_fit(base)
        if e != stored:
            meta = canonical_json(e.as_json()) + b"\n"
        data = self._files.read_bytes(card_rel(card_id, CARD_FILE), e.sha256)
        parsed = [self._model_check(c) for c in self._reader.split(data, CARD_FILE)]
        if len(parsed) != 1:
            raise _damaged(card_id, f"card.k 재료 {len(parsed)}개")
        if parsed[0].status == "rejected":     # 등록한 뒤 판정 규칙이 엄격해진 카드(단계 31: 열해석 재료)
            raise MatfitError(ErrorCode.INVALID_STATE, f"이 재료카드는 쓸 수 없다: {'; '.join(parsed[0].reasons)}")
        diff = judged_differences(e, parsed[0])
        if diff:
            raise _damaged(card_id, f"card.k 읽기와 다른 칸: {', '.join(diff)}")
        return e, data, meta

    def rename(self, card_id: str, name: str) -> CardEntry:
        return self._save_edit(_replace(self._base(card_id), name=check_card_name(name)))

    def set_name(self, card_id: str, name: str) -> CardEntry:
        """`rename`과 같다(`set_notes`와 짝). 화면은 이 이름을 쓴다 — UI의 `.rename`은 파일 쓰기 검사에 걸린다
        (tests/unit/test_module_independence.py)."""
        return self.rename(card_id, name)

    def set_notes(self, card_id: str, notes: str) -> CardEntry:
        if not isinstance(notes, str) or len(notes) > 2000:
            raise MatfitError(ErrorCode.INVALID_INPUT, "메모는 2000자 이하 문자열")
        return self._save_edit(_replace(self._base(card_id), notes=notes))

    def hide(self, card_id: str, hidden: bool = True) -> CardEntry:
        """삭제 = 목록에서만 뺀다(`hidden`). 파일은 그대로(적용한 프로젝트는 사본을 쓴다)."""
        return self._save_edit(_replace(self._base(card_id), hidden=bool(hidden)))

    def _save_edit(self, entry: CardEntry) -> CardEntry:
        """표시 필드만 고친 바탕 항목(`_base`)을 쓰고 `get`과 같은 항목(fit_values 확인)을 돌려준다."""
        return self._check_fit(self._save(entry))


class PartialCommitError(MatfitError):
    """`commit_data` 쓰기가 도중에 실패함(쓰기 전 확인은 통과, I/O 등): `written`은 그때까지 등록한 항목(19b §15 보완).
    화면은 이 항목으로 목록을 다시 읽고 실패를 알린다."""

    def __init__(self, written: tuple[CardEntry, ...], failed: str, cause: BaseException) -> None:
        why = cause.message if isinstance(cause, MatfitError) else f"{type(cause).__name__}: {cause}"
        code = cause.code if isinstance(cause, MatfitError) else ErrorCode.INTERNAL
        names = ", ".join(e.name for e in written)
        super().__init__(code, f"재료카드 일부만 등록했다: {names} — {failed}에서 쓰기 실패: {why}",
                         issues=(Issue(code, f"materials.{failed}", why),))
        self.written = tuple(written)


def _label(c: ParsedMaterialCard, name: str) -> str:
    """오류 글의 재료 이름: "<항목 이름>(MID n)"."""
    return f"{name or _default_name(c)}(MID {c.source_mid})"


def _damaged(card_id: str, why: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_STATE, f"{LIBRARY_DAMAGED}: 다시 가져오기 ({card_id}: {why})",
                       issues=(Issue(ErrorCode.INVALID_STATE, f"materials.{card_id}", LIBRARY_DAMAGED),))


def _claimed_sha(meta: bytes) -> str:
    """손상된 card.json에서 sha256 칸만 읽는다(접두 충돌 판단용). 못 읽으면 빈 문자열."""
    try:
        data = json.loads(meta)
    except ValueError:
        return ""
    v = data.get("sha256") if isinstance(data, Mapping) else None
    return v if isinstance(v, str) else ""


def card_id_of(text: str) -> str:
    return "mc-" + sha256_bytes(text.encode("utf-8"))[:12]


# ---------------------------------------------------------------- 적용 규칙(메모리) — 가상검증 설계안(단계 19 §2.1)

def apply_card_values(baseline: ParameterSet, material: str, entry: CardEntry) -> ParameterSet:
    """재료 키에 카드를 적용한 기준값(`ProjectService.apply_material_card`와 같은 규칙, 쓰기 없음): 그 키의 `<material>.*`를
    전부 지우고 값 카드면 적용 값(`initial_values` = fit_values 또는 카드 values)을 `<material>.<param>`으로 넣는다(원본
    카드는 비운다)."""
    d = {k: v for k, v in baseline.as_dict().items() if k.partition(".")[0] != material}
    if entry.kind == "value":
        d.update({f"{material}.{k}": float(v) for k, v in entry.initial_values})
    return ParameterSet.of(d)


def card_link(material: str, entry: CardEntry) -> MaterialCardLink:
    """재료 키 → 카드 연결(`apply_material_card`가 넣는 것과 같다, edited=False). mode = 값 카드 mode | 원본 "card"."""
    return MaterialCardLink(material, entry.card_id, entry.sha256, entry.kind,
                            CARD_MODE if entry.kind == "raw" else str(entry.mode))


def copy_project_card(files: ProjectFiles, library: "MaterialCardLibrary | None", card_id: str) -> CardEntry:
    """프로젝트 사본(`inputs/material_cards/<card_id>/`)을 만들거나 손상만 고친다(가상검증 제출, 단계 19 §2.3) →
    사본 card.json 항목(컴파일이 읽는 것).

    라이브러리에 그 카드가 있으면 `card_files`(sha·다시 판독)와 단위계를 확인한다. 사본이 온전하면(`read_project_card`:
    card.k sha = 라이브러리 sha, card.json 판독·ID·sha 일치) **아무것도 쓰지 않는다** — 라이브러리에서 이름·메모·숨김을
    바꿨어도 사본 card.json을 다시 쓰지 않는다. 사본 card.json은 최적화 계획이 해시하는 값(원본 카드 이름 등)이라 가상검증
    제출이 최적화 계획·덱을 바꾸면 안 되기 때문이다. 이름 변경은 2. 모델 › PKG에서 그 카드를 다시 적용할 때
    (`ProjectService.apply_material_card`, 사용자 명시 동작) 사본에 들어간다.
    사본이 없거나 손상이면 고친다: `card.k`는 없거나 sha가 다를 때만, `card.json`은 없거나 읽을 수 없거나 ID·sha가 다를
    때만 라이브러리 바이트로 쓴다. 라이브러리에 없거나 연결되지 않았으면 있는 사본을 그대로 쓴다(사본 card.json의 sha로
    `read_project_card`). 둘 다 없으면 NOT_FOUND(라이브러리 없음이면 INVALID_STATE)."""
    check_card_id(card_id)
    got = library_card(library, card_id)
    if got is None:
        return project_card(files, card_id, library is not None)[0]
    entry, data, meta = got
    try:
        return read_project_card(files, card_id, entry.sha256)[0]       # 온전한 사본: 그대로
    except MatfitError:
        pass
    rel = card_rel(card_id, CARD_FILE, PROJECT_CARDS_DIR)
    if not (files.exists(rel) and sha256_bytes(files.read_bytes(rel)) == entry.sha256):
        files.write_bytes_atomic(rel, data, kind="material_card_copy")
    meta_rel = card_rel(card_id, META_FILE, PROJECT_CARDS_DIR)
    if not _meta_ok(files, meta_rel, card_id, entry.sha256):
        files.write_bytes_atomic(meta_rel, meta, kind="material_card_copy_meta")
    return read_project_card(files, card_id, entry.sha256)[0]


def _meta_ok(files: ProjectFiles, meta_rel: str, card_id: str, sha256: str) -> bool:
    """사본 card.json이 있고 판독되며 ID·sha가 맞는가(`read_project_card`의 card.json 검사와 같다)."""
    if not files.exists(meta_rel):
        return False
    try:
        e = CardEntry.from_json(files.read_json(meta_rel))
    except (MatfitError, ValueError):
        return False
    return e.card_id == card_id and e.sha256 == sha256


def library_card(library: "MaterialCardLibrary | None", card_id: str) -> tuple[CardEntry, bytes, bytes] | None:
    """라이브러리 카드 (항목, card.k, card.json): sha·다시 판독(`card_files`) + 단위계 확인. 라이브러리가 없거나 그 카드가
    없으면 None, 손상·단위계 불일치는 INVALID_STATE / INVALID_INPUT."""
    if library is None:
        return None
    try:
        entry, data, meta = library.card_files(card_id)
    except MatfitError as e:
        if e.code == ErrorCode.NOT_FOUND:
            return None
        raise
    if entry.unit_system != U.REQUIRED_UNIT_SYSTEM:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"재료카드 {entry.name}({card_id}) 단위계 불일치: {entry.unit_system}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, f"materials.{card_id}", "단위계 불일치"),))
    return entry, data, meta


def project_card(files: ProjectFiles, card_id: str, library_attached: bool = True) -> tuple[CardEntry, str]:
    """프로젝트 사본만 읽는다(사본 card.json의 sha로 `read_project_card`). 사본이 없으면 NOT_FOUND(라이브러리가
    연결되지 않았으면 INVALID_STATE "재료카드 라이브러리가 연결되지 않았다"), 손상이면 INVALID_STATE."""
    meta_rel = card_rel(card_id, META_FILE, PROJECT_CARDS_DIR)
    if not files.exists(meta_rel):
        if not library_attached:
            raise MatfitError(ErrorCode.INVALID_STATE, f"재료카드 라이브러리가 연결되지 않았다(카드 {card_id} 사본도 없음)")
        raise MatfitError(ErrorCode.NOT_FOUND, f"재료카드 없음: {card_id}(라이브러리·프로젝트 사본 모두)")
    try:
        sha = CardEntry.from_json(files.read_json(meta_rel)).sha256
    except (MatfitError, ValueError) as e:
        why = e.message if isinstance(e, MatfitError) else str(e)
        raise MatfitError(ErrorCode.INVALID_STATE, f"재료카드 사본 손상: 다시 적용 ({card_id}: {why})") from e
    return read_project_card(files, card_id, sha)


@dataclass(frozen=True, slots=True)
class CardCurve:
    """`card.k` 안 곡선·표 블록 하나(화면 표시용: 함께 보관한 곡선/표·첫 곡선 미리보기).
    keyword = `*DEFINE_CURVE` | `*DEFINE_TABLE`(_TITLE 뗀 것). points = 곡선이면 (가로, 세로) 원본 값(SFA·SFO·OFFA·OFFO
    적용 전), 표면 (값, 곡선 ID)."""
    keyword: str
    curve_id: int
    points: tuple[tuple[float, float], ...]


def _num_field(text: str) -> float:
    s = text.strip()
    return float(s) if s else 0.0


def card_curves(text: str) -> tuple[CardCurve, ...]:
    """정규화 카드 텍스트 → 곡선·표 블록(원래 순서). 첫 데이터 줄 = ID 줄(10자 고정 칸 또는 쉼표), 다음 줄 = 점(20자 고정
    칸 2개 또는 쉼표). `$` 주석·빈 줄은 건너뛰고, 읽히지 않는 블록·줄은 뺀다(표시 전용, 판정은 가져오기 판독기가 한다)."""
    out: list[CardCurve] = []
    blocks: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("*"):
            blocks.append((line.strip().upper(), []))
        elif blocks and line.strip() and not line.startswith("$"):
            blocks[-1][1].append(line)
    for kw, lines in blocks:
        base = kw[:-len("_TITLE")] if kw.endswith("_TITLE") else kw
        if base not in ("*DEFINE_CURVE", "*DEFINE_TABLE"):
            continue
        data = lines[1:] if kw.endswith("_TITLE") else lines
        if not data:
            continue
        head = data[0]
        try:
            cid = int(_num_field(head.split(",")[0] if "," in head else head[:10]))
        except ValueError:
            continue
        pts: list[tuple[float, float]] = []
        for ln in data[1:]:
            parts = ln.split(",")[:2] if "," in ln else [ln[:20], ln[20:40]]
            try:
                pts.append((_num_field(parts[0]), _num_field(parts[1] if len(parts) > 1 else "")))
            except ValueError:
                continue
        out.append(CardCurve(base, cid, tuple(pts)))
    return tuple(out)


def _read_file(p: Path) -> bytes:
    try:
        return p.read_bytes()
    except OSError as e:
        raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {p}") from e


_RUN_ID_RE = re.compile(r"^run-(\d{4}(\d{4})T\d{6}Z)-[0-9a-z]+$")


def _run_mmdd(run_id: str) -> str:
    """실행 ID(`run-YYYYMMDDTHHMMSSZ-xxxxxx`, 숫자는 UTC)를 낸 서울 날짜 MMDD. 형식이 다르면 INVALID_INPUT."""
    m = _RUN_ID_RE.fullmatch(str(run_id))
    if m is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"실행 ID 형식 오류: {run_id!r}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "run_id", "run-YYYYMMDDTHHMMSSZ-…"),))
    return seoul_text(m.group(1), "%m%d", m.group(2))


def _is_card_id(name: str) -> bool:
    try:
        check_card_id(name)
    except MatfitError:
        return False
    return True


def _replace(e: CardEntry, **kw: object) -> CardEntry:
    return dataclasses.replace(e, **kw)  # type: ignore[arg-type]


def _with_fit(e: CardEntry, fit: tuple[tuple[str, float], ...]) -> CardEntry:
    """fit_values를 넣고, 예전 fit_values 확인 실패 이유(`FIT_IGNORED`)는 판정 근거에서 뺀다."""
    return _replace(e, fit_values=tuple(fit), reasons=tuple(r for r in e.reasons if not r.startswith(FIT_IGNORED)))


def _reject(c: ParsedMaterialCard, why: str) -> ParsedMaterialCard:
    return ParsedMaterialCard(c.source_mid, c.keyword, c.base_keyword, c.title, "rejected", "", None, (), (), (), (),
                              (why, *c.reasons) if c.status == "rejected" else (why,))


def _default_name(c: ParsedMaterialCard) -> str:
    fallback = f"{c.base_keyword.lstrip('*')} MID {c.source_mid}"
    return safe_card_name(c.title, fallback)


__all__ = ["MaterialCardLibrary", "PartialCommitError", "CardEntry", "CardOrigin", "ImportCandidate", "CardCurve", "read_project_card", "card_rel",
           "card_id_of", "card_curves", "values_match", "judged_differences", "apply_card_values", "card_link",
           "copy_project_card", "library_card", "project_card", "CARDS_DIR", "PROJECT_CARDS_DIR", "CARD_FILE",
           "META_FILE", "LIBRARY_DAMAGED", "FIT_IGNORED"]
