"""v1 변환 기록(`legacy_v1/migration.json`) 읽기 — v2 쪽에서 변환 기록을 읽는 유일한 모듈(단계 18 D3 §2.4).

변환이 끝난 v2 프로젝트를 읽는 코드는 이 기록만 본다. `legacy_v1/` 아래의 v1 확정본·초안 파일은 해석하지 않는다.
쓰는 곳: 조합 상태(§4.7, "재확정 필요" + v1 사유), RunService의 v1 실행 막기(§4.8), 화면의 결과·안내 글.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING

from ap_pkg_matfit.domain.errors import MatfitError

if TYPE_CHECKING:
    from .ports import ProjectFiles

_log = logging.getLogger(__name__)

LEGACY_DIR = "legacy_v1"
MIGRATION_FILE = f"{LEGACY_DIR}/migration.json"
MIGRATION_FORMAT = 1
V1_RUN_MESSAGE = "예전 버전에서 변환한 실행은 보기만 됩니다 — 새로 실행하세요"


@dataclass(frozen=True, slots=True)
class MigrationRecord:
    """변환 기록. combos = 조합 ID → 예전 확정 "R@h12"(없으면 None), runs_v1 = 변환 때 있던 실행 ID,
    methods = 방법 행(JSON 그대로), cases = 케이스 ID → {condition_id, old_link}. 굽힘·CHIT 방법 ID가 같아 두 종류에
    같은 조합 ID가 있으면 그 ID는 combos가 아니라 combos_by_kind(종류 → 조합 ID → R@h12)에 있다. 조회는 `combo_ref`."""
    source_name: str
    combos: Mapping[str, str | None]
    runs_v1: frozenset[str]
    methods: tuple[Mapping[str, object], ...] = ()
    cases: Mapping[str, Mapping[str, object]] = field(default_factory=lambda: MappingProxyType({}))
    warnings: tuple[str, ...] = ()
    unassigned_cases: tuple[str, ...] = ()
    cancelled_runs: tuple[str, ...] = ()
    combos_by_kind: Mapping[str, Mapping[str, str | None]] = field(default_factory=lambda: MappingProxyType({}))

    def combo_ref(self, kind: str, combo_id: str) -> tuple[bool, str | None]:
        """(변환이 만든 그 종류의 조합인가, 예전 확정 "R@h12" 또는 None). 종류("bend"·"rig")마다 따로 본다:
        combos_by_kind에 있으면 그 값, combos에 있으면 그 ID를 만든 방법 행의 종류가 맞을 때만(방법 행이 없는 기록은
        종류를 따지지 않는다)."""
        by_kind = self.combos_by_kind.get(kind, {})
        if combo_id in by_kind:
            return True, by_kind[combo_id]
        if combo_id not in self.combos:
            return False, None
        kinds = self._row_kinds(combo_id)
        if kinds and kind not in kinds:
            return False, None
        return True, self.combos[combo_id]

    def _row_kinds(self, combo_id: str) -> set[str]:
        """이 조합 ID(`<방법>--<PKG>`)를 applies_to로 만드는 방법 행의 종류."""
        mid, sep, pkg = combo_id.partition("--")
        out: set[str] = set()
        if not sep:
            return out
        for row in self.methods:
            applies = row.get("applies_to")
            if row.get("method_id") == mid and isinstance(applies, (list, tuple)) and pkg in applies:
                out.add(str(row.get("kind")))
        return out


def reconfirm_reason(v1_ref: str | None) -> str:
    """변환 직후 조합(확정본 없음)의 "재확정 필요" 사유. v1_ref = "R@h12"이면 해시 8자로 줄인다."""
    if not v1_ref:
        return "예전 버전 변환 — 다시 확정 (예전 버전에서 확정한 적 없음)"
    rid, _, h = v1_ref.rpartition("@")
    return f"예전 버전 변환 — 다시 확정 (예전 확정 {rid}@{h[:8]})" if rid else f"예전 버전 변환 — 다시 확정 (예전 확정 {v1_ref})"


def _strs(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ValueError("문자열 목록이 아니다")
    return tuple(raw)


def parse_migration(raw: object) -> MigrationRecord:
    """migration.json 내용 → 기록. 모양이 틀리면 ValueError."""
    if not isinstance(raw, Mapping) or raw.get("format") != MIGRATION_FORMAT:
        raise ValueError("format 1이 아니다")
    combos = raw.get("combos", {})
    if not isinstance(combos, Mapping) or not all(
            isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in combos.items()):
        raise ValueError("combos 형식 오류")
    cases = raw.get("cases", {})
    if not isinstance(cases, Mapping) or not all(isinstance(v, Mapping) for v in cases.values()):
        raise ValueError("cases 형식 오류")
    by_kind = raw.get("combos_by_kind", {})
    if not isinstance(by_kind, Mapping) or not all(
            isinstance(k, str) and isinstance(v, Mapping) and all(
                isinstance(c, str) and (r is None or isinstance(r, str)) for c, r in v.items())
            for k, v in by_kind.items()):
        raise ValueError("combos_by_kind 형식 오류")
    methods = raw.get("methods", [])
    if not isinstance(methods, list) or not all(isinstance(m, Mapping) for m in methods):
        raise ValueError("methods 형식 오류")
    name = raw.get("source_name", "")
    if not isinstance(name, str):
        raise ValueError("source_name 형식 오류")
    return MigrationRecord(
        source_name=name, combos=MappingProxyType(dict(combos)), runs_v1=frozenset(_strs(raw.get("runs_v1", []))),
        methods=tuple(MappingProxyType(dict(m)) for m in methods),
        cases=MappingProxyType({str(k): MappingProxyType(dict(v)) for k, v in cases.items()}),
        warnings=_strs(raw.get("warnings", [])), unassigned_cases=_strs(raw.get("unassigned_cases", [])),
        cancelled_runs=_strs(raw.get("cancelled_runs", [])),
        combos_by_kind=MappingProxyType({str(k): MappingProxyType(dict(v)) for k, v in by_kind.items()}))


def read_migration(files: "ProjectFiles") -> MigrationRecord | None:
    """변환 기록. 파일이 없으면 None, 깨졌으면 경고 로그를 남기고 None."""
    try:
        if not files.exists(MIGRATION_FILE):
            return None
        return parse_migration(files.read_json(MIGRATION_FILE))
    except (MatfitError, ValueError, OSError) as e:
        _log.warning("예전 버전 변환 기록을 읽지 못했다(%s): %s", MIGRATION_FILE, getattr(e, "message", e))
        return None


class MigrationCache:
    """서비스별 한 번 읽기 캐시(기록은 변환 뒤 바뀌지 않는다)."""

    __slots__ = ("_files", "_done", "_record")

    def __init__(self, files: "ProjectFiles") -> None:
        self._files = files
        self._done = False
        self._record: MigrationRecord | None = None

    def get(self) -> MigrationRecord | None:
        if not self._done:
            self._record = read_migration(self._files)
            self._done = True
        return self._record


__all__ = ["LEGACY_DIR", "MIGRATION_FILE", "MIGRATION_FORMAT", "V1_RUN_MESSAGE", "MigrationRecord", "MigrationCache",
           "reconfirm_reason", "parse_migration", "read_migration"]
