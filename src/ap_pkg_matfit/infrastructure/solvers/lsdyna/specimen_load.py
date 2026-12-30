"""끝난 해석의 결과 파일에서 소재에 가해진 하중(시편에 닿은 면의 접촉력)을 읽는다(단계 33, 계약 stage33-specimen-load §2).

덱은 모든 접촉의 힘을 이미 적고 있어(`*DATABASE_RCFORC`) 덱과 시험 레시피를 바꾸지 않는다. 어느 접촉을 읽을지는 시험 레시피 연결의
종류(`TestKind.recipe_link`)로 정한다. 접촉 번호와 방향은 덱 작성기의 값을 그대로 쓴다.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ap_pkg_matfit.application.ports import ChannelMap
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.rig import RigConfig
from ap_pkg_matfit.domain.specimen_load import BACKING, SENSOR, SENSOR_LABEL, SPECIMEN, LoadLine, pressing

from . import chit_deck, compression_deck, dupont_deck
from .output import LsDynaResultReader

_log = logging.getLogger(__name__)
_FAR_SENSOR = " 센서 하중은 이 힘이 지그와 시험기를 지나 센서에 닿은 값이라 늦게 오르고 크기도 다릅니다."
_SAME = " 이 시험 레시피는 팁의 접촉력을 시험과 견주므로 센서 하중이 곧 소재 하중입니다."


@dataclass(frozen=True, slots=True)
class ContactLoad:
    """읽을 접촉 하나. `sign` = 시편 쪽(master) 성분을 누르는 쪽이 +가 되게 하는 부호."""
    key: str
    label: str
    contact_id: int
    component: str
    sign: float


@dataclass(frozen=True, slots=True)
class LoadPlan:
    contacts: tuple[ContactLoad, ...]        # 첫 항목이 소재 하중
    note: str                                # 무엇을 읽은 값인지(사용자 글)
    with_sensor: bool = True                 # 센서 하중을 나란히 보이는가


def _along(rig: RigConfig) -> tuple[str, float]:
    """충격 축 "-x" → ("x", −1): 충격체가 시편을 미는 힘은 충격 방향이다."""
    axis = rig.interface.impact_axis
    return axis[1], -1.0 if axis.startswith("-") else 1.0


def _on_rig(rig: RigConfig, contacts: tuple[ContactLoad, ...], note: str) -> LoadPlan:
    same = rig.interface.force.contact == "tip"
    return LoadPlan(contacts, note + (_SAME if same else _FAR_SENSOR), not same)


def _chit(recipe: Any) -> LoadPlan:
    comp, sign = _along(recipe.rig)
    tip = recipe.ids.contact + chit_deck.K_TIP
    if recipe.chit.side == "front" or recipe.chit.load_type == "direct":      # 직접 부착은 보드가 없어 뒤집어 놓아도 팁이 패키지를 친다
        return _on_rig(recipe.rig, (ContactLoad(SPECIMEN, "소재 하중(팁이 패키지에 준 힘)", tip, comp, sign),),
                       "소재 하중은 팁과 패키지가 맞닿은 면의 힘입니다.")
    out = [ContactLoad(SPECIMEN, "소재 하중(팁이 보드에 준 힘)", tip, comp, sign)]
    note = "팁이 보드 뒷면을 때리므로 소재 하중은 팁과 보드가 맞닿은 면의 힘입니다."
    groove = chit_deck.groove_contact_id(recipe)
    if groove is not None:
        out.append(ContactLoad(BACKING, "받침판이 패키지를 받친 힘", groove, comp, sign))
        note += " 패키지가 직접 눌린 힘은 받침판이 받친 힘으로 보세요."
    return _on_rig(recipe.rig, tuple(out), note)


def _dupont(recipe: Any) -> LoadPlan:
    comp, sign = _along(recipe.rig)
    line = ContactLoad(SPECIMEN, "소재 하중(팁이 창판에 준 힘)", recipe.ids.contact + dupont_deck.K_TIP, comp, sign)
    return _on_rig(recipe.rig, (line,), "소재 하중은 팁과 창판이 맞닿은 면의 힘입니다. 테이프가 받는 힘은 여기서 창판을 움직이는 데 "
                                        "쓴 힘만큼 다릅니다.")


def _compression(_snapshot: Any) -> LoadPlan:
    top = compression_deck.CONTACT_IDS["platen_top"]
    return LoadPlan((ContactLoad(SPECIMEN, "소재 하중(위 평판이 누른 힘)", top, "z", -compression_deck.FORCE_SIGN),),
                    "소재 하중은 위 평판과 시편이 맞닿은 면의 힘이고, 센서 하중은 아래 평판(하중계) 값입니다. 힘이 시편을 지나는 "
                    "시간과 시편의 관성만큼 다릅니다.")


# 시험 레시피 연결 종류 → 읽을 접촉. `TestKind.load_at_specimen`을 끈 시험은 여기에 있어야 한다
PLANS: dict[str, Callable[[Any], LoadPlan]] = {
    "rig": _chit, "tape_impact": _dupont, "tape_shear": _dupont, "compression": _compression}


def load_plan(link: str | None, snapshot: Any) -> LoadPlan:
    make = PLANS.get(link or "")
    if make is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"소재 하중을 읽는 방법이 없는 시험 연결: {link!r}")
    return make(snapshot)


def read_loads(reader: LsDynaResultReader, workdir: str, plan: LoadPlan, result: SimulationResult) -> tuple[LoadLine, ...]:
    """소재 하중·받친 힘(결과 파일의 접촉력)과 센서 하중(판독해 둔 결과의 하중–시간). 소재 하중을 읽지 못하면 오류이고, 나머지는 없으면
    빠진다."""
    lines: list[LoadLine] = []
    parsed: dict[str, dict] = {}
    for c in plan.contacts:
        try:
            t, f = reader.channel(workdir, ChannelMap(c.label, "rcforc", c.contact_id, c.component, c.sign), parsed)
        except MatfitError as e:
            if c.key == SPECIMEN:
                raise
            _log.warning("%s: %s", workdir, e.message)
            continue
        lines.append(LoadLine(c.key, c.label, pressing(CurveSeries(t, f, AxisKind.TIME, AxisKind.FORCE, U.TIME, U.FORCE,
                                                                   source_sha256=None, label=c.label))))
    sensor = result.curve("force_time") if plan.with_sensor else None
    if sensor is not None:
        lines.append(LoadLine(SENSOR, SENSOR_LABEL, sensor))
    return tuple(lines)


__all__ = ["PLANS", "ContactLoad", "LoadPlan", "load_plan", "read_loads"]
