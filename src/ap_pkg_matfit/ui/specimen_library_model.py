"""시편 라이브러리 화면의 Qt 없는 계산(단계 40, 계약 docs/contracts/stage40-specimen-library.md §7): 상태 줄 글, 바뀐 값의 표시 이름,
재료를 어떻게 넣는지 알리는 줄. 값 서식·버전 글·상태 줄 틀은 시험 레시피 라이브러리의 것(`recipe_library_model`)을 같이 쓴다.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from ap_pkg_matfit.domain.compression_spec import SHAPE_SIZES, size_label
from ap_pkg_matfit.domain.knowledge.proposal import MODE_KO
from ap_pkg_matfit.domain.specimen_library import KIND_KO, material_names
from ap_pkg_matfit.domain.tape_coupon import COUPON_SIZES
from ap_pkg_matfit.domain.tape_frame import FRAME_SIZES
from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui.combo_model import josa
from ap_pkg_matfit.ui.recipe_library_model import BarText, BarWords, ChangeLine, CheckText, ValueLabel

LOAD_TIP = "라이브러리의 PKG나 시편을 골라 새 PKG·시편으로 가져옵니다. 지금 있는 것은 그대로 둡니다."
UPDATE_TIP = "이 {}의 치수와 재료 이름을 라이브러리의 새 버전으로 바꿉니다(바뀌는 값을 먼저 보여 줍니다)."
REGISTER_TIP = "저장한 이 {}의 형상과 재료 초기값을 라이브러리에 등록합니다. 다른 프로젝트에서 불러올 수 있습니다."
CONTENTS = "형상·재료 이름과 재료 초기값이 들어갑니다. 탐색 범위·시험 레시피·하중은 넣지 않습니다."
KEEP, RENAME = "keep", "rename"
KEEP_TEXT, RENAME_TEXT = "이 프로젝트 값 쓰기", "새 재료 이름으로 가져오기"
DIFFS_SHOWN = 2                                          # 재료 줄에 보일 다른 값 수(나머지는 "외 n개")


# ---------------------------------------------------------------- 값 표시 이름

def value_labels(params: Iterable[tuple[str, str, float]], family_name: Callable[[str], str] = str) -> dict[str, ValueLabel]:
    """`domain.specimen_library`가 펴 놓은 경로의 이름표. `params` = 재료 표의 열(파라미터, 머리글, 표시 배율), `family_name` = 재료
    종류 ID → 이름."""
    out = {"kind": ValueLabel("종류", choices=KIND_KO),
           "pkg.length_mm": ValueLabel("길이 L [mm]"), "pkg.width_mm": ValueLabel("폭 W [mm]"),
           "imported.source": ValueLabel("원본 파일"), "imported.mount": ValueLabel("장착면"),
           "imported.mount_tol_mm": ValueLabel("장착면 판정 여유 [mm]"),
           "placement.rotation_deg": ValueLabel("회전 [°]"), "placement.offset_x_mm": ValueLabel("오프셋 X [mm]"),
           "placement.offset_y_mm": ValueLabel("오프셋 Y [mm]"),
           "links.*": ValueLabel("파트 {} 재료", choices={"": "원본 카드 유지"}), "modes.*": ValueLabel("재료 {} 모델", choices=MODE_KO)}
    out |= {f"tape.{k}": ValueLabel(f"{lab} [mm]") for k, lab in COUPON_SIZES}
    out |= {"tape.arm_material": ValueLabel("판 재료"), "tape.tape_material": ValueLabel("테이프 재료")}
    out |= {f"frame.{k}": ValueLabel(f"{lab} [mm]") for k, lab, _lo, _hi in FRAME_SIZES}
    out |= {"frame.panel_shift_b_mm": ValueLabel("창판이 벗어난 거리 [mm]"), "frame.panel_material": ValueLabel("창판 재료"),
            "frame.tape_material": ValueLabel("테이프 재료")}
    out |= {f"compression.{k}": ValueLabel(f"{size_label(shape, k)} [mm]") for shape in SHAPE_SIZES for k in SHAPE_SIZES[shape]}
    out |= {"compression.diameter_mm": ValueLabel("지름(원뿔대는 아랫면) [mm]"), "compression.material": ValueLabel("재료")}
    block = {"name": "이름", "length_mm": "길이 L [mm]", "width_mm": "폭 W [mm]", "on_block": "놓이는 곳", "offset_x_mm": "dx [mm]",
             "offset_y_mm": "dy [mm]", "overmold": "오버몰드"}
    out |= {f"blocks.*.{k}": ValueLabel(f"블록 {{}} {lab}") for k, lab in block.items()}
    out["blocks.*.on_block"] = ValueLabel("블록 {} 놓이는 곳", choices={0: "맨 아래"}, text=lambda v: f"블록 {v}")
    layer = {"name": "이름", "thickness_mm": "두께 [mm]", "material": "재료", "bonded_to_below": "아래층과 붙임", "block": "블록"}
    out |= {f"layers.*.{k}": ValueLabel(f"층 {{}} {lab}") for k, lab in layer.items()}
    out["layers.*.material_model"] = ValueLabel("층 {} 재료 모델", choices=MODE_KO)
    out |= {"balls.diameter_mm": ValueLabel("볼 지름 [mm]"), "balls.pitch_mm": ValueLabel("볼 간격 [mm]")}
    mask = {"length_mm": "길이", "width_mm": "폭", "offset_x_mm": "가운데 x", "offset_y_mm": "가운데 y"}
    out |= {f"masks.*.{k}": ValueLabel(f"마스킹 {{}} {lab} [mm]") for k, lab in mask.items()}
    out |= {f"materials.*.{p}": ValueLabel(f"{{}} {head}", scale) for p, head, scale in params}
    out["materials.*.family"] = ValueLabel("{} 재료 종류", text=lambda v: family_name(str(v)))
    out["materials.*.card"] = ValueLabel("{} 재료카드")
    return out


# ---------------------------------------------------------------- 상태 줄

def noun(side: str) -> str:
    """그 쪽에서 부르는 말."""
    return "PKG" if side == "pkg" else "시편"


def bar_words(side: str) -> BarWords:
    what = noun(side)
    return BarWords(f"라이브러리에서 표준 {josa(what, '을/를')} 불러올 수 있습니다.", f"라이브러리에 없는 {what}",
                    f"기본 {josa(what, '이/가')} 새로 바뀜")


def bar_text(status: Any, side: str, labels: Mapping[str, ValueLabel], error: str = "") -> BarText:
    """상태(`SpecimenStatus`, 저장된 것이 없으면 None) → 상태 줄. 재료 초기값의 차이는 바뀐 값으로 세지 않고 도구 설명에만 적는다."""
    text = rm.bar_text(status, status is not None, labels, error, bar_words(side))
    values = () if error or status is None else rm.change_lines(labels, status.material_changes[:rm.TIP_CHANGES])
    if not values:
        return text
    more = len(status.material_changes) - len(values)
    tip = "\n".join([*filter(None, [text.tip]), "재료 초기값은 라이브러리와 다릅니다(라이브러리 → 지금)", *map(rm.line_text, values),
                     *([f"… 그 밖에 {more}개"] if more > 0 else [])])
    return BarText(text.plain, text.rich, text.tone, tip, text.newer_rev)


def register_state(status: Any, side: str, unsaved: bool, no_project: str = "") -> tuple[bool, str]:
    """[라이브러리에 등록]을 켤지와 도구 설명(꺼져 있으면 사유)."""
    what = noun(side)
    if no_project:
        return False, no_project
    if unsaved:
        return False, f"저장하지 않은 편집이 있습니다. 먼저 [{what} 저장]을 누르세요."
    if status is None:
        return False, f"저장한 {josa(what, '이/가')} 없습니다."
    if not status.can_register:
        return False, str(status.why)
    return True, REGISTER_TIP.format(what)


# ---------------------------------------------------------------- 불러오기 창

def row_materials(specimen: Any) -> str:
    """재료 칸: 이 시편이 쓰는 재료 이름."""
    return ", ".join(material_names(specimen.package)) if specimen is not None else ""


def _diff_text(material: Any, labels: Mapping[str, ValueLabel]) -> str:
    """'E [MPa]: 25000 → 20000 외 1개'(재료 이름은 앞에 이미 적었다)."""
    lines = [rm.line_text(x).removeprefix(f"{material.name} ") for x in rm.change_lines(labels, material.changes[:DIFFS_SHOWN])]
    more = len(material.changes) - len(lines)
    return ", ".join(lines) + (f" 외 {more}개" if more > 0 else "")


def material_lines(plans: Iterable[Any]) -> tuple[CheckText, ...]:
    """불러오기 계획(`LoadPlan`) → 재료를 어떻게 넣는지 줄. 할 일이 같은 재료는 한 줄로 묶는다. 불러올 수 없으면 사유만."""
    out: list[CheckText] = []
    for p in plans:
        name = p.pick.recipe_id
        if p.error:
            out.append(CheckText(name, f"불러올 수 없음: {p.error}", "danger"))
            continue
        groups: dict[tuple[str, str], list[str]] = {}
        for m in p.materials:
            if m.action == "rename":
                key = (f"{m.use}(으)로 가져옴" + (f" — {m.reason}" if m.reason else ""), "warning" if m.reason else "")
            elif m.action == "keep":
                key = (f"이 프로젝트 값을 씀(라이브러리와 {len(m.changes)}개 다름)", "warning")
            elif m.action == "same":
                key = ("이 프로젝트의 재료를 함께 씀", "success")
            elif m.has_values:
                key = ("초기값과 함께 새로 넣음", "success")
            else:
                key = ("이름만 넣음 → 불러온 뒤 재료 표에서 초기값을 확인하세요", "")
            groups.setdefault(key, []).append(m.name)
        out += [CheckText(f"{name} · {', '.join(mats)}", text, tone) for (text, tone), mats in groups.items()]
    return tuple(out)


def choice_text(plan: Any, labels: Mapping[str, ValueLabel]) -> str:
    """고르기 줄의 사유: 이 프로젝트와 값이 다른 재료."""
    parts = [f"{m.name}({_diff_text(m, labels)})" for m in plan.materials if m.action == "keep"]
    return f"이 프로젝트에 같은 이름의 재료가 있고 초기값이 다릅니다(이 프로젝트 → 라이브러리): {', '.join(parts)}"


def load_notes(plans: Iterable[Any]) -> list[str]:
    """안내 줄: 확인할 것 먼저, 이어 이름이 바뀌는 것."""
    ok = [p for p in plans if not p.error]
    return [f"{p.pick.recipe_id}: {w}" for p in ok for w in p.warnings] + [
        f"{p.pick.recipe_id}: 같은 이름이 있어 {p.package_id}(으)로 가져옵니다." for p in ok if p.package_id != p.pick.recipe_id]


def load_summary(results: Sequence[Any]) -> tuple[str, str]:
    """불러온 뒤 메시지와 색."""
    ok, bad = [r for r in results if not r.error], [f"{r.recipe_id}: {r.error}" for r in results if r.error]
    text = ""
    if ok:
        names = ", ".join(r.package_id if r.package_id == r.recipe_id else f"{r.package_id}({r.recipe_id} v{r.rev})" for r in ok)
        text = f"라이브러리에서 불러옴: {names} — 치수와 재료 값을 확인하세요."
    if bad:
        text += ("\n" if text else "") + "불러오지 못함: " + " / ".join(bad)
    return text, ("success" if not bad else "warning" if ok else "danger")


# ---------------------------------------------------------------- 바꾸기 창

def update_lines(plan: Any, with_values: bool, labels: Mapping[str, ValueLabel]) -> tuple[ChangeLine, ...]:
    """바뀌는 값: 형상·재료 이름, 재료 초기값도 바꾸면 이어서 그 값."""
    return rm.change_lines(labels, [*plan.changes, *(plan.material_changes if with_values else ())])


def shared_text(shared: Sequence[str]) -> str:
    return f"같은 재료를 쓰는 {', '.join(shared)}의 초기값도 함께 바뀝니다." if shared else ""


__all__ = ["CONTENTS", "KEEP", "KEEP_TEXT", "LOAD_TIP", "REGISTER_TIP", "RENAME", "RENAME_TEXT", "UPDATE_TIP", "bar_text",
           "bar_words", "choice_text", "load_notes", "load_summary", "material_lines", "noun", "register_state",
           "row_materials", "shared_text", "update_lines", "value_labels"]
