"""재료카드 전역 라이브러리(단계 18, 계약 stage18-material-cards.md §1·§2).

배치(시험기·지그 라이브러리와 같은 루트 `rig_library.default_library_root`, 환경 변수 `AP_PKG_MATFIT_LIBRARY`):
- `materials/<card_id>/card.k` — 정규화 묶음 텍스트(UTF-8, LF). 내용 불변, `card_id = "mc-" + sha256(card.k)[:12]`.
- `materials/<card_id>/card.json` — 표시 필드(이름·메모·숨김 등, 정렬 키). 이름·메모·숨김만 바뀐다(`card.json`만 다시 쓴다).

가져오기는 미리보기(`preview`) → 확정(`commit`) 2단계다. 같은 내용을 다시 가져오면 같은 항목(멱등, 이름·메모 유지,
숨김이었으면 다시 보이게). 삭제 = `hidden: true`(목록에서만 뺀다).

프로젝트 사본(`inputs/material_cards/<card_id>/`)은 적용 때 `ProjectService.apply_material_card`가 바이트 그대로
복사한다(`read_project_card`로 읽고 sha를 확인). 기존 프로젝트 라이브러리 `library/materials/`(S9·승인 결과 등록)와는
별개다.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.material_cards import check_card_id, check_card_name, safe_card_name
from ap_pkg_matfit.domain.materials import MaterialModel, ParameterSet, RawMaterialCard

from .ports import Clock, MaterialCardReader, ParsedMaterialCard, ProjectFiles

CARDS_DIR = "materials"                    # 전역 라이브러리 루트 기준
PROJECT_CARDS_DIR = "inputs/material_cards"  # 프로젝트 루트 기준(적용한 카드 사본)
CARD_FILE = "card.k"
META_FILE = "card.json"
SCHEMA = 1
REL_TOL = 1e-9

Status = Literal["value", "raw", "rejected"]


def card_rel(card_id: str, name: str, base: str = CARDS_DIR) -> str:
    return f"{base}/{check_card_id(card_id)}/{name}"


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

    def as_json(self) -> dict[str, object]:
        return {"schema": self.schema, "card_id": self.card_id, "sha256": self.sha256, "name": self.name,
                "notes": self.notes, "hidden": self.hidden, "kind": self.kind, "keyword": self.keyword,
                "base_keyword": self.base_keyword, "source_file": self.source_file, "source_mid": self.source_mid,
                "unit_system": self.unit_system, "imported_utc": self.imported_utc, "mode": self.mode,
                "values": dict(self.values), "hint": dict(self.hint), "curves": list(self.curves),
                "reasons": list(self.reasons)}

    @classmethod
    def from_json(cls, data: object) -> "CardEntry":
        if not isinstance(data, Mapping):
            raise MatfitError(ErrorCode.INVALID_INPUT, "card.json이 객체가 아니다")
        try:
            kind = str(data["kind"])
            if kind not in ("value", "raw"):
                raise ValueError(f"kind {kind!r}")
            return cls(
                card_id=check_card_id(str(data["card_id"])), sha256=str(data["sha256"]), name=str(data["name"]),
                notes=str(data.get("notes", "")), hidden=bool(data.get("hidden", False)),
                kind=kind,  # type: ignore[arg-type]
                keyword=str(data["keyword"]), base_keyword=str(data["base_keyword"]),
                source_file=str(data.get("source_file", "")), source_mid=int(data.get("source_mid", 0)),
                unit_system=str(data["unit_system"]), imported_utc=str(data.get("imported_utc", "")),
                mode=None if data.get("mode") is None else str(data["mode"]),
                values=tuple(sorted((str(k), float(v)) for k, v in dict(data.get("values") or {}).items())),
                hint=tuple(sorted((str(k), float(v)) for k, v in dict(data.get("hint") or {}).items())),
                curves=tuple(int(c) for c in data.get("curves") or ()),
                reasons=tuple(str(r) for r in data.get("reasons") or ()), schema=int(data.get("schema", SCHEMA)))
        except (KeyError, TypeError, ValueError) as e:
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


def _close(a: float, b: float) -> bool:
    return a == b or abs(a - b) <= REL_TOL * max(abs(a), abs(b))


def values_match(a: Mapping[str, float], b: Mapping[str, float]) -> bool:
    """값 카드 값과 기준값 비교(상대 1e-9, 키 집합 같음)."""
    return set(a) == set(b) and all(_close(float(a[k]), float(b[k])) for k in a)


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
                 model: MaterialModel | None = None) -> None:
        self._files = files
        self._reader = reader
        self._clock = clock
        self._model = model          # 값 카드가 재료 모델로 풀리는지 확인(실패하면 원본 카드로 내린다)

    # -------------------------------------------------------------- 가져오기

    def _parse(self, path: Path, unit_system: str) -> tuple[str, tuple[ParsedMaterialCard, ...]]:
        p = Path(path)
        try:
            data = p.read_bytes()
        except OSError as e:
            raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {path}") from e
        parsed = self._reader.split(data, p.name)
        if unit_system != U.REQUIRED_UNIT_SYSTEM:
            why = f"단위계 {unit_system}는 가져올 수 없음({U.REQUIRED_UNIT_SYSTEM}만)"
            parsed = tuple(_reject(c, why) for c in parsed)
        return p.name, tuple(self._model_check(c) for c in parsed)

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
                                      (*c.reasons, f"재료 모델 범위·조합 밖: {why}"))
        return c

    def preview(self, path: Path, unit_system: str = U.REQUIRED_UNIT_SYSTEM) -> tuple[ImportCandidate, ...]:
        _, parsed = self._parse(path, unit_system)
        out = []
        for c in parsed:
            cid = "" if c.status == "rejected" else card_id_of(c.text)
            existing = cid if cid and self._files.exists(card_rel(cid, META_FILE)) else ""
            out.append(ImportCandidate(c.source_mid, c.keyword, c.title, c.bundle, c.status, c.reasons,
                                       _default_name(c), cid, existing, c.mode, c.values, c.hint))
        return tuple(out)

    def commit(self, path: Path, unit_system: str = U.REQUIRED_UNIT_SYSTEM,
               picks: Mapping[int, str] | None = None) -> tuple[CardEntry, ...]:
        """고른 MID만 등록한다(`picks`: MID → 이름, 빈 이름 = 기본 이름). None이면 등록 가능한 것 전부.
        거부된 MID·파일에 없는 MID를 고르면 INVALID_INPUT(아무것도 등록하지 않음)."""
        source_file, parsed = self._parse(path, unit_system)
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
        return tuple(self._store(c, name, source_file, unit_system) for c, name in chosen)

    def _store(self, c: ParsedMaterialCard, name: str, source_file: str, unit_system: str) -> CardEntry:
        data = c.text.encode("utf-8")
        sha = sha256_bytes(data)
        cid = "mc-" + sha[:12]
        meta_rel = card_rel(cid, META_FILE)
        if self._files.exists(meta_rel):
            old = self.get(cid)
            if not self._files.exists(card_rel(cid, CARD_FILE)) or \
                    sha256_bytes(self._files.read_bytes(card_rel(cid, CARD_FILE))) != sha:
                self._files.write_bytes_atomic(card_rel(cid, CARD_FILE), data, kind="material_card_source")
            if old.hidden:
                return self._save(_replace(old, hidden=False))
            return old
        self._files.write_bytes_atomic(card_rel(cid, CARD_FILE), data, kind="material_card_source")
        entry = CardEntry(
            card_id=cid, sha256=sha, name=check_card_name(name) if name else _default_name(c), notes="",
            hidden=False, kind=c.status,  # type: ignore[arg-type]
            keyword=c.keyword, base_keyword=c.base_keyword, source_file=source_file, source_mid=c.source_mid,
            unit_system=unit_system, imported_utc=self._clock.now_utc(), mode=c.mode,
            values=tuple(sorted(c.values)), hint=tuple(sorted(c.hint)), curves=c.curves, reasons=c.reasons)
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
        rel = card_rel(card_id, META_FILE)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"재료카드 없음: {card_id}")
        e = CardEntry.from_json(self._files.read_json(rel))
        if e.card_id != card_id:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"card.json의 ID가 폴더와 다르다: {e.card_id} != {card_id}")
        return e

    def card_text(self, card_id: str) -> str:
        e = self.get(card_id)
        return self._files.read_bytes(card_rel(card_id, CARD_FILE), e.sha256).decode("utf-8")

    def card_files(self, card_id: str) -> tuple[CardEntry, bytes, bytes]:
        """(항목, card.k 바이트, card.json 바이트) — 프로젝트 사본용. card.k sha를 확인한다."""
        e = self.get(card_id)
        data = self._files.read_bytes(card_rel(card_id, CARD_FILE), e.sha256)
        return e, data, self._files.read_bytes(card_rel(card_id, META_FILE))

    def rename(self, card_id: str, name: str) -> CardEntry:
        return self._save(_replace(self.get(card_id), name=check_card_name(name)))

    def set_notes(self, card_id: str, notes: str) -> CardEntry:
        if not isinstance(notes, str) or len(notes) > 2000:
            raise MatfitError(ErrorCode.INVALID_INPUT, "메모는 2000자 이하 문자열")
        return self._save(_replace(self.get(card_id), notes=notes))

    def hide(self, card_id: str, hidden: bool = True) -> CardEntry:
        """삭제 = 목록에서만 뺀다(`hidden`). 파일은 그대로(적용한 프로젝트는 사본을 쓴다)."""
        return self._save(_replace(self.get(card_id), hidden=bool(hidden)))


def card_id_of(text: str) -> str:
    return "mc-" + sha256_bytes(text.encode("utf-8"))[:12]


def _is_card_id(name: str) -> bool:
    try:
        check_card_id(name)
    except MatfitError:
        return False
    return True


def _replace(e: CardEntry, **kw: object) -> CardEntry:
    import dataclasses
    return dataclasses.replace(e, **kw)  # type: ignore[arg-type]


def _reject(c: ParsedMaterialCard, why: str) -> ParsedMaterialCard:
    return ParsedMaterialCard(c.source_mid, c.keyword, c.base_keyword, c.title, "rejected", "", None, (), (), (), (),
                              (why, *c.reasons) if c.status == "rejected" else (why,))


def _default_name(c: ParsedMaterialCard) -> str:
    fallback = f"{c.base_keyword.lstrip('*')} MID {c.source_mid}"
    return safe_card_name(c.title, fallback)


__all__ = ["MaterialCardLibrary", "CardEntry", "ImportCandidate", "read_project_card", "card_rel", "card_id_of",
           "values_match", "CARDS_DIR", "PROJECT_CARDS_DIR", "CARD_FILE", "META_FILE"]
