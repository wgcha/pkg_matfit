"""MatNexus 오프라인 포트 구현: 로컬 캐시 `library/matnexus_cache/<mat_id>@<version>/`만 본다(네트워크 호출 없음).

온라인 API 클라이언트는 `MatNexusClient` 포트 뒤에 둘 예정이며 구현하지 않는다(설계서 §11-5).
"""
from __future__ import annotations

import dataclasses
import json
import re

from ap_pkg_matfit.application.ports import MaterialCardRecord
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import ArtifactRef

from ..files.project_files import LocalProjectFiles
from .local_library import CARD_FILE, META_FILE, LocalMaterialLibrary, read_card_meta

CACHE_DIR = "library/matnexus_cache"
_PART_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class OfflineMatNexusClient:  # MatNexusClient
    def __init__(self, files: LocalProjectFiles, library: LocalMaterialLibrary) -> None:
        self._files = files
        self._library = library

    def fetch_card(self, mat_id: str, version: str) -> MaterialCardRecord:
        if not (isinstance(mat_id, str) and isinstance(version, str) and _PART_RE.match(mat_id)
                and _PART_RE.match(version)) or ".." in mat_id or ".." in version:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"MatNexus 식별자 형식 오류: {mat_id!r}@{version!r}")
        folder = f"{CACHE_DIR}/{mat_id}@{version}"
        card, meta = f"{folder}/{CARD_FILE}", f"{folder}/{META_FILE}"
        if not (self._files.exists(card) and self._files.exists(meta)):
            raise MatfitError(ErrorCode.OFFLINE_CACHE_MISS,
                              f"오프라인: MatNexus 캐시에 카드 없음 {mat_id}@{version} (네트워크 조회 미지원)",
                              detail=(("mat_id", mat_id), ("version", version)))
        try:
            m = read_card_meta(json.loads(self._files.read_bytes(meta).decode("utf-8-sig")))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"MatNexus 캐시 meta.json 형식 오류: {e}") from e
        m = dataclasses.replace(m, source="matnexus", source_ref=f"{mat_id}@{version}")
        return self._library.import_card(ArtifactRef("source", card, "material_card_source", 1, ""), m)
