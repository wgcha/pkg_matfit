"""로컬 물성 라이브러리 `library/materials/<card_id>/{card.k, meta.json}` (단계 5, S9.1).

카드 본문은 원본 바이트 그대로 보존하고(`card_id` = `mc-` + sha256 앞 12자), 키워드 파싱으로 MID·모델을
확인해 `ParameterSet`으로 판독한다(지원: `*MAT_024`/`*MAT_001` + `*MAT_ADD_EROSION`, 단계 4 `decode_cards`).
판독할 수 없으면 `parameters=None`으로 등록하고 그 카드를 쓰는 설계안만 실행 시 실패한다.
"""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.approval_service import (
    APPROVED_FILE, FROZEN, ApprovedMaterialSet, _latest_decision,
)
from ap_pkg_matfit.application.ports import (
    CardContext, CardMeta, MaterialCardRecord, MaterialQuery,
)
from ap_pkg_matfit.application.registry import Registry
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.materials import MaterialModel, ParameterSet
from ap_pkg_matfit.domain.refs import ArtifactRef, RunId
from ap_pkg_matfit.domain.labels import internal_error

from ..files.project_files import LocalProjectFiles
from ..solvers.lsdyna.material_cards import (
    KW_001, KW_002, KW_024, KW_EROSION, MODEL_REF as LSDYNA_CARD_MODEL, Mat024ErosionEncoder, decode_cards,
    decoded_to_parameters,
)

LIBRARY_DIR = "library/materials"
CARD_FILE = "card.k"
META_FILE = "meta.json"
_ID_RE = re.compile(r"^mc-[0-9a-f]{12}$")
_MAT_RE = re.compile(r"^[a-z0-9_]+$")
_META_KEYS = ("name", "model_ref", "materials", "unit_system", "source", "source_ref", "notes")

# 사용자 카드 키워드 → (판독기 키워드, 제목 줄 있음). 나머지 `*MAT_*`·기타 키워드는 판독 불가.
_ALIASES: dict[str, tuple[str, bool]] = {
    "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE": (KW_024, True), "*MAT_024_TITLE": (KW_024, True),
    "*MAT_PIECEWISE_LINEAR_PLASTICITY": (KW_024, False), "*MAT_024": (KW_024, False),
    "*MAT_ELASTIC_TITLE": (KW_001, True), "*MAT_001_TITLE": (KW_001, True),
    "*MAT_ELASTIC": (KW_001, False), "*MAT_001": (KW_001, False),
    KW_002: (KW_002, True),              # 볼층 등가: matfit 주석 줄이 있는 카드만 읽힌다
    "*MAT_ADD_EROSION": (KW_EROSION, False),
}
_BODY = (KW_024, KW_001, KW_002)         # 재료 본체 키워드
_STRUCTURAL = ("*KEYWORD", "*END")
_PASSTHROUGH = ("*DEFINE_CURVE",)   # 경화식 곡선 표(LCSS). 판독은 `$# matfit-hr` 계수 줄로 한다.


def _normalize_keywords(text: str) -> str:
    """지원 키워드를 판독기 형식(제목 붙은 024/001, ADD_EROSION)으로 맞춘다. 지원 밖 키워드면 CARD_INVALID."""
    out: list[str] = []
    seen = False
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if line.startswith("*"):
            kw = line.strip().split()[0].upper()
            if kw in _STRUCTURAL:
                continue
            if kw in _PASSTHROUGH:
                out.append(kw)
                continue
            if kw not in _ALIASES:
                raise MatfitError(ErrorCode.CARD_INVALID, f"지원하지 않는 키워드 {kw}(*MAT_024/001 + *MAT_ADD_EROSION + *DEFINE_CURVE만)")
            target, titled = _ALIASES[kw]
            out.append(target)
            if not titled and target != KW_EROSION:
                out.append("untitled")
            seen = True
            continue
        out.append(line)
    if not seen:
        raise MatfitError(ErrorCode.CARD_INVALID, "재료 키워드가 없다")
    return "\n".join(out) + "\n"


def decode_card_text(text: str, meta: CardMeta) -> tuple[ParameterSet, tuple[str, ...]]:
    """키워드 파싱 → MID 대조(meta.materials) → `<재료>.<파라미터>`. 실패는 CARD_INVALID/NOT_FOUND."""
    if meta.model_ref != LSDYNA_CARD_MODEL:
        raise MatfitError(ErrorCode.CARD_INVALID, f"모델 {meta.model_ref}의 카드 읽기 도구가 없다")
    cards = decode_cards(_normalize_keywords(text))
    mids = dict(meta.materials)
    by_mid = {v: k for k, v in mids.items()}
    card_mids = sorted({c.mid for c in cards})
    base_mids = sorted({c.mid for c in cards if c.keyword in _BODY})
    unmapped = [m for m in card_mids if m not in by_mid]
    if unmapped:
        raise MatfitError(ErrorCode.CARD_INVALID, f"meta.materials에 없는 카드 MID: {unmapped}")
    absent = sorted(k for k, v in mids.items() if v not in base_mids)
    if absent:
        raise MatfitError(ErrorCode.CARD_INVALID, f"카드에 재료 본체 키워드가 없는 재료: {absent}")
    dup = [m for m in base_mids if sum(1 for c in cards if c.mid == m and c.keyword in _BODY) > 1]
    if dup:
        raise MatfitError(ErrorCode.CARD_INVALID, f"같은 MID에 재료 본체 키워드 중복: {dup}")
    params = decoded_to_parameters(cards, by_mid)
    kws = tuple(sorted({f"{c.keyword}:{c.mid}" for c in cards}))
    return params, kws


def _check_meta(meta: CardMeta) -> None:
    if not meta.name:
        raise MatfitError(ErrorCode.INVALID_INPUT, "카드 이름이 없다")
    if meta.source not in ("local", "matnexus"):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 카드 출처: {meta.source!r}")
    if meta.unit_system != U.REQUIRED_UNIT_SYSTEM:
        raise MatfitError(ErrorCode.INVALID_INPUT,
                          f"단위계 불일치: {meta.unit_system!r} (필수 {U.REQUIRED_UNIT_SYSTEM!r})")
    if not meta.materials:
        raise MatfitError(ErrorCode.INVALID_INPUT, "materials(재료 이름 → MID)가 비어 있다")
    for k, mid in meta.materials:
        if not _MAT_RE.match(k) or not isinstance(mid, int) or isinstance(mid, bool) or mid < 1:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"materials 항목 오류: {k!r} → {mid!r}")
    if len({mid for _, mid in meta.materials}) != len(meta.materials):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"materials MID 중복: {meta.materials}")


def read_card_meta(data: object) -> CardMeta:
    """`meta.json`(키 name, model_ref, materials{key: mid}, unit_system, source, source_ref, notes) → CardMeta."""
    if not isinstance(data, dict):
        raise MatfitError(ErrorCode.INVALID_INPUT, "meta.json은 객체여야 한다")
    missing = [k for k in ("name", "model_ref", "materials", "unit_system") if k not in data]
    if missing:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"meta.json 필수 항목 누락: {missing}")
    mats = data["materials"]
    if not isinstance(mats, dict):
        raise MatfitError(ErrorCode.INVALID_INPUT, "meta.json materials는 {재료: MID} 객체여야 한다")
    return CardMeta(
        name=str(data["name"]), model_ref=str(data["model_ref"]),
        materials=tuple(sorted((str(k), v) for k, v in mats.items())),  # type: ignore[misc]
        unit_system=str(data["unit_system"]), source=data.get("source", "local"),
        source_ref=str(data.get("source_ref", "")), notes=str(data.get("notes", "")))


class LocalMaterialLibrary:  # MaterialLibrary
    def __init__(self, files: LocalProjectFiles, registry: Registry) -> None:
        self._files = files
        self._registry = registry

    # -------------------------------------------------------------- 내부

    def _dir(self, card_id: str) -> str:
        return f"{LIBRARY_DIR}/{card_id}"

    def _read_source(self, path: str) -> Path:
        """프로젝트 상대 POSIX 또는 절대 경로(사용자가 내려받은 위치)."""
        p = Path(path)
        if p.is_absolute():
            return p
        rel = PurePosixPath(path.replace("\\", "/"))
        # 상대 경로는 프로젝트 안만: '..'·드라이브 상대(C:foo)·빈 경로로 프로젝트 밖을 가리키지 못하게 한다
        # 드라이브는 Windows 규칙으로 본다: POSIX의 Path("C:foo")는 드라이브가 없어 Linux에서 그냥 통과했다
        if not rel.parts or ".." in rel.parts or PureWindowsPath(path).anchor or p.anchor or rel.is_absolute():
            raise MatfitError(ErrorCode.INVALID_INPUT, f"프로젝트 상대 경로가 아니다(절대 경로 또는 '..' 없는 상대): {path!r}")
        return self._files.root.joinpath(*rel.parts)

    def _store(self, data: bytes, record: MaterialCardRecord) -> MaterialCardRecord:
        ref = self._files.write_bytes_atomic(f"{self._dir(record.card_id)}/{CARD_FILE}", data, kind="material_card")
        record = dataclasses.replace(record, card=ref)
        self._files.write_json_atomic(f"{self._dir(record.card_id)}/{META_FILE}", record, kind="material_card_meta")
        return record

    def _existing(self, card_id: str) -> MaterialCardRecord | None:
        return self.get(card_id) if self._files.exists(f"{self._dir(card_id)}/{META_FILE}") else None

    def _model(self, ref: str) -> MaterialModel:
        return self._registry.get("material", ref)  # type: ignore[return-value]   # 미등록 NOT_FOUND

    # -------------------------------------------------------------- 공개

    def get(self, card_id: str) -> MaterialCardRecord:
        if not isinstance(card_id, str) or not _ID_RE.fullmatch(card_id):
            raise MatfitError(ErrorCode.NOT_FOUND, f"카드 ID 형식이 아니다: {card_id!r}")
        rel = f"{self._dir(card_id)}/{META_FILE}"
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"라이브러리에 카드 없음: {card_id}")
        rec: MaterialCardRecord = decode(MaterialCardRecord, self._files.read_json(rel))
        return rec

    def list(self, filter: MaterialQuery) -> list[MaterialCardRecord]:  # noqa: A002 (계약 이름)
        base = self._files.root / "library" / "materials"
        out: list[MaterialCardRecord] = []
        if base.is_dir():
            for d in sorted(base.iterdir()):
                if not (d.is_dir() and _ID_RE.fullmatch(d.name) and (d / META_FILE).is_file()):
                    continue
                rec = self.get(d.name)
                if filter.model_ref is not None and rec.model_ref != filter.model_ref:
                    continue
                if filter.source is not None and rec.source != filter.source:
                    continue
                t = filter.text.strip().lower()
                if t and t not in rec.name.lower() and t not in rec.card_id:
                    continue
                out.append(rec)
        return sorted(out, key=lambda r: r.card_id)

    def import_card(self, source: ArtifactRef, meta: CardMeta) -> MaterialCardRecord:
        _check_meta(meta)
        model = self._model(meta.model_ref)
        p = self._read_source(source.path)
        if not p.is_file():
            raise MatfitError(ErrorCode.NOT_FOUND, f"카드 파일 없음: {source.path}")
        data = p.read_bytes()
        sha = sha256_bytes(data)
        if source.sha256 and source.sha256 != sha:
            raise MatfitError(ErrorCode.HASH_MISMATCH, f"카드 파일이 확정 당시와 다릅니다: {source.path}")
        card_id = "mc-" + sha[:12]
        hit = self._existing(card_id)
        if hit is not None:   # 멱등: 같은 바이트는 같은 카드
            return hit
        history: list[str] = [f"source_sha256:{sha}"]
        params: ParameterSet | None
        try:
            text = data.decode("utf-8-sig")
            params, kws = decode_card_text(text, meta)
        except (MatfitError, UnicodeDecodeError) as e:
            msg = e.message if isinstance(e, MatfitError) else f"UTF-8 아님: {e}"
            params = None
            history.append(f"decode_failed: {msg}")
        else:
            history.append("decoded: " + ",".join(kws))
            try:
                model.resolve(params)
            except MatfitError as e:   # 단독으로 불완전한 카드(기준값과 병합해 쓰는 경우)는 경고만
                history.append(f"resolve_warning: {e.message}")
        name = PurePosixPath(source.path.replace("\\", "/")).name
        record = MaterialCardRecord(
            card_id=card_id, name=meta.name, model_ref=meta.model_ref, source=meta.source,
            source_ref=meta.source_ref or name, unit_system=meta.unit_system, materials=meta.materials,
            parameters=params, card=source, validation_history=tuple(history))
        return self._store(data, record)

    def import_folder(self, folder: str) -> MaterialCardRecord:
        root = self._read_source(folder)
        card, meta_p = root / CARD_FILE, root / META_FILE
        if not card.is_file() or not meta_p.is_file():
            raise MatfitError(ErrorCode.NOT_FOUND, f"폴더에 card.k와 meta.json이 모두 있어야 한다: {folder}")
        try:
            meta = read_card_meta(json.loads(meta_p.read_bytes().decode("utf-8-sig")))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"meta.json 형식 오류: {e}") from e
        src = f"{folder.rstrip('/')}/{CARD_FILE}" if not Path(folder).is_absolute() else str(card)
        return self.import_card(ArtifactRef("source", src, "material_card_source", 1, ""), meta)

    def register_approved(self, run_id: RunId) -> MaterialCardRecord:
        rd = f"runs/{run_id}"
        approved_rel = f"{rd}/{APPROVED_FILE}"
        if not self._files.exists(approved_rel):
            raise MatfitError(ErrorCode.APPROVAL_DENIED, f"승인 기록 없음: {run_id}")
        approved: ApprovedMaterialSet = decode(ApprovedMaterialSet, self._files.read_json(approved_rel))
        latest = _latest_decision(self._files, run_id)
        frozen = f"{rd}/{FROZEN}"
        current = sha256_bytes(self._files.read_bytes(frozen)) if self._files.exists(frozen) else ""
        if latest is None or latest.verdict != "approved" or latest.decision_id != approved.decision_id \
                or approved.result_hash != current:
            raise MatfitError(ErrorCode.APPROVAL_DENIED,
                              f"유효한 승인이 아니다(최신 결정·결과가 승인 당시와 다름): {run_id}")
        U.require_unit_system(approved.unit_system)
        model = self._model(approved.model_ref)
        data, materials = self._approved_card(rd, approved, model)
        sha = sha256_bytes(data)
        card_id = "mc-" + sha[:12]
        hit = self._existing(card_id)
        if hit is not None:
            return hit
        record = MaterialCardRecord(
            card_id=card_id, name=f"{run_id} 승인 물성", model_ref=approved.model_ref, source="stage_result",
            source_ref=f"{run_id}/{approved.decision_id}", unit_system=approved.unit_system,
            materials=materials, parameters=approved.parameters,
            card=ArtifactRef("source", approved_rel, "approved_material", 1, ""),
            validation_history=(f"approved:{approved.decision_id}", f"result_hash:{approved.result_hash}",
                                *(f"warning:{w}" for w in approved.warnings),
                                *(f"material_mode:{m}={md}"
                                  for m, md in tuple(getattr(approved, "material_modes", ()) or ())),
                                *(f"warning:원본 카드 재료 {m} 제외(고정 재료, 피팅 결과 아님)"
                                  for m, md in tuple(getattr(approved, "material_modes", ()) or ())
                                  if md == "card")))
        return self._store(data, record)

    def _approved_card(self, rd: str, approved: ApprovedMaterialSet,
                       model: MaterialModel) -> tuple[bytes, tuple[tuple[str, int], ...]]:
        """발행된 `publish/material.k`(현재 발행 매니페스트가 같은 결정으로 기록한 것)를 쓰고, 없으면 같은
        인코더로 다시 만든다(바이트 동일 규칙). 재료 → MID는 카드 제목(= 재료 이름)에서 읽는다."""
        card_rel, man_rel = f"{rd}/publish/material.k", f"{rd}/publish/manifest.json"
        data: bytes | None = None
        if self._files.exists(card_rel) and self._files.exists(man_rel):
            man = self._files.read_json(man_rel)["manifest"]  # type: ignore[index]
            entry = next((f for f in man["files"] if f["path"] == card_rel), None)
            if man.get("decision_id") == approved.decision_id and entry is not None:
                data = self._files.read_bytes(card_rel, entry["sha256"])
        if data is None:
            if approved.model_ref != LSDYNA_CARD_MODEL:
                raise MatfitError(ErrorCode.NOT_FOUND, internal_error(f"{approved.model_ref} 카드 인코더가 없음"))
            mats = sorted({k.partition(".")[0] for k, _ in approved.parameters.values})
            ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, tuple((m, i + 1) for i, m in enumerate(mats)))
            modes = tuple(getattr(approved, "material_modes", ()) or ())   # 발행 카드와 같은 모드
            data = Mat024ErosionEncoder().encode(model.resolve(approved.parameters, modes),
                                                 ctx).text.encode("utf-8")
        cards = decode_cards(data.decode("utf-8"))
        materials = tuple(sorted({(c.title, c.mid) for c in cards if c.keyword in _BODY}))
        return data, materials
