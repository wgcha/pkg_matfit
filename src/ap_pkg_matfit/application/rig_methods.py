"""시험기 위에서 하는 시험의 시험 레시피(방법) 공용 부분(계약 stage28-tape-impact §4): 방법의 시험기 설정 사본 갱신, 다시 확정
사유, 고정 파트, 생성 ID 기저 검사.

방법과 확정본이 시험기 설정(`rig`)과 ID 기저(`ids`)를 갖는 종류의 확정 서비스가 `RigMethodStore`를 이어받는다. 저장·상태·자동
연결은 `method_store`가 하고, 시험 사양의 검사와 확정본 만들기는 이어받은 서비스가 한다(소형충격 = `rig_recipes`).
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Self

from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.rig import RigConfig, RigPart

from .method_store import M, MethodStore, R
from .ports import ProjectFiles
from .recipe_combos import method_changed_reason, pkg_changed_reason
from .rig_service import RigRecord, RigService

if TYPE_CHECKING:
    from .project_service import ProjectService


def rig_config_change(cur: "RigConfig | None", old: "RigConfig") -> str | None:
    """지금 시험기 설정(하중 채널·충격 축·장착 파트·밑면 고정·파트 역할)이 확정 스냅샷(`old`)과 다르면 사유, 같거나
    비교할 수 없으면 None. rig 원본(.k)이 바뀐 경우는 컴파일러가 따로 경고하므로 여기서는 보지 않는다."""
    if cur is None or cur.rig_sha256 != old.rig_sha256:
        return None
    diffs = []
    if cur.interface.force != old.interface.force:
        diffs.append("하중 채널")
    if cur.interface.impact_axis != old.interface.impact_axis:
        diffs.append("충격 축")
    if cur.interface.mount_pid != old.interface.mount_pid or \
            tuple(cur.interface.mount_center) != tuple(old.interface.mount_center):
        diffs.append("장착 파트")
    if (cur.interface.base_fix, cur.interface.base_sets) != (old.interface.base_fix, old.interface.base_sets):
        diffs.append("밑면 고정")
    if tuple(cur.roles) != tuple(old.roles):
        diffs.append("파트 역할")
    return f"시험기 설정({'·'.join(diffs)})이 확정 때와 다르다" if diffs else None


def rig_refresh_reason(cur: "RigConfig", stored: "RigConfig") -> str:
    """방법의 시험기 설정 사본(`stored`)을 지금 설정(`cur`)으로 갱신한 사유: `rig_config_change`, 그것이 보지 않는
    차이(rig 원본 sha만 바뀜 등)면 기본 글. 방법 검사 경고와 재확정 실패 오류가 같은 글을 쓴다."""
    return rig_config_change(cur, stored) or f"시험기 {cur.rig_id} 설정이 시험 레시피 저장 때와 다르다"


def _combo_mismatch(method: Any, package_id: str, pgh: str, rec: Any, cur_rig: RigConfig | None, *,
                    same_spec: bool) -> str | None:
    """조합 확정본이 지금 방법·PKG·시험기와 맞지 않는 사유(맞으면 None): PKG 형상 → 시험 사양(`same_spec`: 종류마다 견준
    결과)·시험기 설정 → 방법 ID 기저의 0이 아닌 칸 → 지금 시험기 설정 변경 순."""
    if rec.package_geometry_hash != pgh:
        return pkg_changed_reason(package_id)
    if not same_spec:
        return method_changed_reason(method.method_id)
    if method.rig != rec.rig:     # 다른 조합 재확정이 방법의 시험기 설정을 갱신했으면 사유는 시험기 설정 변경
        return rig_config_change(cur_rig, rec.rig) or method_changed_reason(method.method_id)
    for k in ("node", "element", "part", "mid", "secid", "set", "contact"):
        v = getattr(method.ids, k)
        if v != 0 and v != getattr(rec.ids, k):
            return method_changed_reason(method.method_id)
    return rig_config_change(cur_rig, rec.rig)


def _fixed_parts(rec: RigRecord, rig: RigConfig) -> list[RigPart]:
    """이 설정에서 고정(fixed)인 시험기 파트(PID 순)."""
    roles = dict(rig.roles)
    return [p for p in sorted(rec.model.parts, key=lambda q: q.pid) if roles.get(p.pid) == "fixed"]


def _id_issues(ids: IdPlan) -> list[Issue]:
    """요청한 시작 번호 검사: 0(자동) 이상 정수."""
    issues = []
    for k in ("node", "element", "part", "mid", "secid", "set", "contact"):
        v = getattr(ids, k)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            issues.append(Issue(ErrorCode.INVALID_INPUT, f"ids.{k}", f"시작 번호가 {v!r}입니다 — 0(자동) 또는 양의 정수를 넣으세요"))
    return issues


class RigMethodStore(MethodStore[M, R]):
    """시험기를 쓰는 종류의 방법 × 대상 확정 서비스 공용 부분. 방법 DTO는 `rig`·`ids`, 확정본 DTO는 `rig`·`ids` 칸을 갖는다."""

    def __init__(self, files: ProjectFiles, projects: "ProjectService", rigs: RigService) -> None:
        super().__init__(files, projects)
        self._rigs = rigs

    def with_rigs(self, rigs: RigService) -> Self:
        """같은 프로젝트를 다른 시험기 목록으로 보는 서비스(쓰기 없는 계획용: `ProjectRigs.trial()`). 방법 초안·검사·조합
        상태가 그 목록의 시험기 설정을 읽는다."""
        out = copy.copy(self)
        out._rigs = rigs
        return out

    def current_rig_config(self, rig_id: str) -> RigConfig | None:
        """지금 시험기 설정(프로젝트 복사본 또는 라이브러리 + 프로젝트 덮어쓰기). 없으면 None."""
        try:
            return self._rigs.get(rig_id).config
        except (MatfitError, AttributeError):
            return None

    # -------------------------------------------------------------- 방법의 시험기 설정 사본

    def _current(self, method: Any) -> Any:
        """방법의 시험기 설정 사본을 지금 시험기 설정으로 갱신한 방법(쓰기 없음). 같으면 그대로.
        시험기를 읽을 수 없으면 MatfitError(사유에 시험기·방법 ID)."""
        try:
            rec = self._rigs.get(method.rig.rig_id)
        except MatfitError as e:
            msg = (f"시험기 {method.rig.rig_id}를 읽을 수 없어 시험 레시피 {method.method_id}의 시험기 설정을 지금 설정으로 "
                   f"갱신할 수 없다: {e.message}")
            raise MatfitError(e.code, msg, issues=(Issue(e.code, "rig", msg),)) from e
        if rec.config == method.rig:
            return method
        return self._with_rig(method, rec)

    def _with_rig(self, method: Any, rec: RigRecord) -> Any:
        """시험기 설정을 `rec`의 것으로 바꾼 방법. 시험 사양이 시험기 역할을 따라가는 종류는 그 값도 여기서 바꾼다."""
        return replace(method, rig=rec.config)

    def _refresh_issues(self, stored: Any, current: Any) -> list[Issue]:
        """저장본(`stored`)과 갱신한 방법(`current`)이 다르면 경고 하나(확정하면 지금 설정으로 갱신한다)."""
        if current == stored:
            return []
        why = rig_refresh_reason(current.rig, stored.rig)
        return [Issue(ErrorCode.INVALID_STATE, "rig", f"{why} — 확정하면 시험 레시피 {stored.method_id}의 시험기 설정을 "
                                                      "지금 설정으로 갱신한다", "warning")]

    def _confirm_current(self, method_id: str, recipe_id: str, confirm: Callable[[Any], R]) -> R:
        """저장된 방법의 시험기 설정 사본을 지금 설정으로 갱신해 `confirm(방법)`으로 확정하고, 바뀌었으면 확정 뒤 방법을 저장한다
        (시험기·지그 변수를 고친 뒤 재확정 = 새 확정본). 갱신한 설정으로 확정이 실패하면 오류 앞에 갱신 사유를 붙인다."""
        stored: Any = self.method(method_id)
        src: Any = None
        try:
            src = self._current(stored)
            recipe = confirm(src)
        except MatfitError as e:
            if src is None or src.rig == stored.rig:    # 갱신 못 함(그 오류에 사유가 있다)·갱신 없음: 그대로
                raise
            msg = (f"{rig_refresh_reason(src.rig, stored.rig)} — 지금 시험기 설정으로 {self.link.noun}별 시험 모델 {recipe_id}를 "
                   f"확정할 수 없다: {e.message}")
            raise MatfitError(e.code, msg, issues=e.issues or (Issue(e.code, "rig", msg),)) from e
        if src != stored:
            self._write_method(src)
        return recipe


__all__ = ["RigMethodStore", "rig_config_change", "rig_refresh_reason"]
