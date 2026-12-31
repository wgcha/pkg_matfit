"""시험 레시피 라이브러리 화면의 Qt 없는 계산(단계 25, 계약 docs/contracts/stage25-recipe-library.md §8): 상태 줄 글, 바뀐 값의
표시 이름(`VALUE_LABELS[종류]`)·값 서식, 구분 글, 치수 검사 줄, 시험기 설정 고르기 글.

새 시험 종류는 `VALUE_LABELS`에 `경로 → ValueLabel`만 더한다(경로 한 마디를 `*`로 쓰면 그 마디가 이름의 `{}` 자리에 들어간다).
이름이 없는 경로는 경로 그대로 보인다. 화면(`ui/pages/recipe_library_*.py`)은 이 결과를 표시만 한다.
`subject` = 시험 대상을 부르는 말(기본 "PKG", 테이프는 "시편": `RecipeLibraryKind.subject`).
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from ap_pkg_matfit.application.method_fields import method_fields
from ap_pkg_matfit.application.recipe_combos import split_combo
from ap_pkg_matfit.application.compression_recipes import CompressionMethod
from ap_pkg_matfit.application.dupont_layout import NORMAL, SHEAR, DupontLayout
from ap_pkg_matfit.application.tape_recipes import TapeMethod
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.labels import DIRECT_CONTACT_KO
from ap_pkg_matfit.domain.local_time import seoul_text
from ap_pkg_matfit.domain.pkg_mesh import PKG_ELEMENT_LABELS, PKG_MESH_LABELS
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import chit_model
from ap_pkg_matfit.ui.view_models import describe_error

NO_VALUE = "없음"

# ---------------------------------------------------------------- 상태 줄

NO_METHOD_TEXT = "라이브러리에서 표준 시험 레시피를 불러올 수 있습니다."
NO_REF_TEXT = "라이브러리에 없는 시험 레시피"
UNKNOWN_TEXT = "(이 PC 라이브러리에 같은 버전 없음)"
UNREADABLE_TEXT = "이 PC 라이브러리를 읽지 못함"
UNSAVED_WHY = "저장하지 않은 값이 있습니다. 먼저 확정하세요."
BUSY_WHY = "작업이 끝나면 쓸 수 있습니다."
_REGISTER_TIP = "확정한 이 시험 레시피의 조건을 라이브러리에 등록합니다({} 형상과 하중은 넣지 않습니다)."
REGISTER_TIP = _REGISTER_TIP.format("PKG")
LOAD_TIP = "라이브러리의 시험 레시피를 골라 새 시험 레시피로 가져옵니다. 지금 있는 시험 레시피는 그대로 둡니다."
TIP_CHANGES = 12                    # 도구 설명에 보일 바뀐 값 줄 수


@dataclass(frozen=True, slots=True)
class BarText:
    """상태 줄 한 줄: 글(plain)·꾸민 글(rich)·바탕(tone: ""·info·warning)·도구 설명·바꿀 버전(없으면 None)."""
    plain: str
    rich: str
    tone: str = ""
    tip: str = ""
    newer_rev: int | None = None


@dataclass(frozen=True, slots=True)
class BarWords:
    """상태 줄에서 라이브러리마다 다른 글: 고른 것이 없음 · 라이브러리에 없음 · 기본 항목이 프로그램과 함께 바뀜."""
    empty: str
    no_ref: str
    new_builtin: str


RECIPE_WORDS = BarWords(NO_METHOD_TEXT, NO_REF_TEXT, "기본 레시피가 새로 바뀜")


def breakable(text: str) -> str:
    """긴 이름도 좁은 칸에서 줄이 바뀌게: `_`·`-` 뒤와 이어진 12글자마다 폭 없는 공백을 끼운다(보이는 글은 같다)."""
    return re.sub(r"([_-]|[^\s_-]{12}(?=[^\s_-]))", "\\1\u200b", text)


def _bold(text: str) -> str:
    return f"<b>{html.escape(breakable(text))}</b>"


def error_text(exc: BaseException) -> str:
    """오류 → 사람이 읽을 글(오류 코드·경로 없이 사유만)."""
    if not isinstance(exc, MatfitError):
        return describe_error(exc)
    more = [i.message for i in exc.issues if i.message not in exc.message]
    return " / ".join([exc.message, *more])


LOCKED_TEXT = "다른 창에서 라이브러리를 쓰는 중입니다. 잠시 뒤 다시 누르세요."
COMPARED_AGAIN = "최신 버전과 다시 비교했습니다. 확인하고 다시 누르세요."


def register_error_text(exc: BaseException) -> str:
    """등록 실패 글: 라이브러리 잠금을 못 잡은 것(기다렸다 다시 누르면 된다)과 그 사이 새 버전이 생긴 것(비교가 바뀌었으니
    보고 다시 누른다)을 구분한다. 둘 다 CONFLICT라 detail의 reason을 본다."""
    reason = dict(exc.detail).get("reason", "") if isinstance(exc, MatfitError) else ""
    if reason == "lock_timeout":
        return LOCKED_TEXT
    return f"{error_text(exc)} — {COMPARED_AGAIN}" if reason == "newer_version" else error_text(exc)


def bar_text(status: Any, has_method: bool, kind: str | Mapping[str, ValueLabel] = "", error: str = "",
             words: BarWords = RECIPE_WORDS) -> BarText:
    """상태(`LibraryStatus`·`SpecimenStatus`) → 상태 줄. `kind` = 바뀐 값의 이름표(시험 종류 또는 이름표), `error` = 라이브러리를 읽지
    못한 사유(그때는 사유만 보인다)."""
    if error:
        text = f"라이브러리를 읽지 못했습니다 — {error}"
        return BarText(text, html.escape(text), "warning", text)
    if not has_method or status is None:
        return BarText(words.empty, html.escape(words.empty))
    ref = status.ref
    if ref is None or status.state == "none":
        return BarText(words.no_ref, html.escape(words.no_ref))
    name = f"{ref.recipe_id} v{ref.rev}"
    plain, rich, tone, tip = f"라이브러리 {name}", f"라이브러리 {_bold(name)}", "", ""
    if status.state == "changed":
        n = len(status.changes)
        plain += f" · 바뀐 값 {n}개"
        rich += f" · 바뀐 값 <b>{n}개</b>"
        tone, tip = "info", changes_tip(kind, status.changes)
    elif status.state == "unknown":
        why = f"({UNREADABLE_TEXT}: {status.error})" if status.error else UNKNOWN_TEXT
        plain += f"에서 불러옴 {why}"
        rich += f"에서 불러옴 {html.escape(breakable(why))}"
        tone, tip = ("warning", status.error) if status.error else ("", "")
    newer = None
    if status.newer:
        newer = int(status.latest_rev)
        new = f"새 버전 v{newer} 있음" if newer > ref.rev else words.new_builtin
        plain += f" · {new}"
        rich += f" · <b>{html.escape(new)}</b>"
        tone = "warning"
    return BarText(plain, rich, tone, tip, newer)


def register_state(status: Any, has_method: bool, unsaved: bool, busy: bool, subject: str = "PKG") -> tuple[bool, str]:
    """[라이브러리에 등록]을 켤지와 도구 설명(꺼져 있으면 사유)."""
    if busy:
        return False, BUSY_WHY
    if not has_method or status is None:
        return False, "시험 레시피를 먼저 만들거나 불러오세요."
    if unsaved:
        return False, UNSAVED_WHY
    if not status.can_register:
        return False, status.why or f"{subject}별 확정이 있어야 등록할 수 있습니다."
    return True, _REGISTER_TIP.format(subject)


# ---------------------------------------------------------------- 값 표시 이름·서식

@dataclass(frozen=True, slots=True)
class ValueLabel:
    """값 하나의 표시 이름과 서식. `scale` = 표시 단위 환산(값 × scale), `choices` = 값 → 글, `none` = 값이 비었을 때 글,
    `text` = 그 밖의 서식 함수."""
    label: str
    scale: float = 1.0
    choices: Mapping[Any, str] = field(default_factory=dict)
    none: str = NO_VALUE
    text: Callable[[Any], str] | None = None


_YES = {True: "있음", False: "없음"}
_AUTO = {0: "자동"}
JIG_MATERIALS: Mapping[Any, str] = {"steel": "Steel(탄성)", "aluminum": "Al(탄성)", "rigid": "강체"}
_SIDES: Mapping[Any, str] = {"front": "전면", "rear": "후면"}
_LINES: Mapping[Any, str] = {"along_width": "폭(W) 방향", "along_length": "길이(L) 방향"}
_FRICTION = (("static", "정적 마찰 μs", NO_VALUE), ("dynamic", "동적 마찰 μd", "정적과 같음"),
             ("decay", "마찰 감쇠 DC [s/mm]", NO_VALUE))
_FORCE: Mapping[Any, str] = {"rig": "시험기 접촉", "tip": "팁 접촉", "section": "센서 단면"}

# 시험기 설정(역할·인터페이스). 시험기를 쓰는 종류가 같이 쓴다: 시험기 설정 비교는 이 이름 그대로, 방법 값에서는 `rig.` 아래
RIG_LABELS: Mapping[str, ValueLabel] = {
    "rig_id": ValueLabel("시험기"),
    "rig_sha256": ValueLabel("시험기 파일", text=lambda v: f"식별값 {str(v)[:8]}"),
    "roles.*": ValueLabel("파트 {} 역할", choices=chit_model.ROLE_LABELS),
    "interface.impact_axis": ValueLabel("충격 축"),
    "interface.mount_pid": ValueLabel("장착 파트", choices={0: NO_VALUE}),
    "interface.mount_center": ValueLabel("장착 중심 [mm]"),
    "interface.force.contact": ValueLabel("힘 측정 방식", choices=_FORCE),
    "interface.force.entity_id": ValueLabel("힘 측정 번호", choices={0: NO_VALUE}),
    "interface.force.component": ValueLabel("힘 방향"),
    "interface.force.sign": ValueLabel("힘 부호", choices={1.0: "+", -1.0: "−"}),
    "interface.force.section_plane": ValueLabel("힘 측정 단면 위치"),
    "interface.base_fix": ValueLabel("밑면 고정"),
    "interface.base_fix.*": ValueLabel("파트 {} 밑면 고정", choices=chit_model.BASE_FIX_LABELS),
    "interface.base_sets": ValueLabel("밑면 고정 절점 묶음 번호"),
}


ID_LABELS: Mapping[str, ValueLabel] = {
    f"ids.{key}": ValueLabel(f"{name} 번호 시작값", choices=_AUTO)
    for key, name in (("node", "절점"), ("element", "요소"), ("part", "파트"), ("mid", "재료"), ("secid", "단면"),
                      ("set", "묶음"), ("contact", "접촉"))}


def _chit_labels() -> dict[str, ValueLabel]:
    """소형충격 값 이름: 입력 칸(`chit_model.FIELDS`) 이름 그대로 + 칸이 없는 값."""
    c = "chit"
    out = {f"rig.{k}": v for k, v in RIG_LABELS.items()}
    out |= {f"{c}.load_type": ValueLabel("하중 조건", choices=chit_model.LOAD_LABELS),
            f"{c}.side": ValueLabel("방향", choices=chit_model.SIDE_LABELS)}
    for key, f in chit_model.FIELDS.items():
        if key in chit_model.FRICTION_KEYS:
            continue
        name = chit_model.field_label(key)
        unit = " [mm]" if key.endswith("_mm") and "[" not in name else ""
        # 표에서는 값만 보이므로 입력 칸 안내("(0=끔)")를 값 글로 옮긴다
        bare = re.sub(r" \(0=[^)]*\)", "", name) + unit
        off = re.search(r"\(0=([^)]*)\)", f.label)
        out[chit_model.value_path(key)] = ValueLabel(bare, chit_model.value_scale(key), {0: off[1]} if off else {},
                                                     off[1] if off else NO_VALUE)
    for key in chit_model.PIN_KEYS:
        path = chit_model.value_path(key)
        out[path] = replace(out[path], choices={0: "없음(원통형)"})
    out |= {f"{c}.supports": ValueLabel("지그 지지 L/R"), f"{c}.plate": ValueLabel("받침판")}
    for (_k, label, none), key in zip(_FRICTION, chit_model.FRICTION_KEYS):
        out[f"{c}.{key}"] = ValueLabel(label, none=none)
    out |= {
        f"{c}.plate.pocket": ValueLabel("받침판 후면 홈(음각)", choices=_YES),
        f"{c}.plate.pocket_clearance_mm": ValueLabel("받침판 홈 여유 [mm]"),
        f"{c}.placement.rotation_deg": ValueLabel("패키지 회전 [°]"),
        f"{c}.tip.material.material": ValueLabel("충격체 팁 재질", choices=chit_model.TIP_MATERIALS),
        f"{c}.tip.material.e_mpa": ValueLabel("충격체 팁 E [MPa]", none="재질 기본값"),
        f"{c}.tip.material.nu": ValueLabel("충격체 팁 ν", none="재질 기본값"),
        f"{c}.tip.material.hourglass": ValueLabel("충격체 팁 요소 떨림 억제", choices=_YES, none="재질 기본값"),
        f"{c}.mesh.pcb_min_layers": ValueLabel("메쉬 PCB 최소 층 수"),
        f"{c}.mesh.min_elements_per_layer": ValueLabel("메쉬 패키지 층당 최소 요소 수"),
        f"{c}.mesh.tip_core_fraction": ValueLabel("메쉬 팁 중심부 비율"),
        f"{c}.mesh.max_aspect_ratio": ValueLabel("메쉬 검사 종횡비 기준"),
        f"{c}.mesh.min_scaled_jacobian": ValueLabel("메쉬 검사 야코비안 기준"),
        f"{c}.mesh.gap_tolerance_mm": ValueLabel("메쉬 검사 간격 허용 [mm]"),
        f"{c}.mesh.solid_elform": ValueLabel("요소 계산 방식(ELFORM)"),
        f"{c}.contacts.board": ValueLabel("PCB와 지그 연결", choices={"tied": "붙임", "automatic": "접촉"}),
        f"{c}.direct_contact": ValueLabel("충격면 연결", choices=DIRECT_CONTACT_KO),
        f"{c}.output_dt_s": ValueLabel("출력 간격 [s]", none="자동"),
        f"{c}.rig_board_pid": ValueLabel("시험기 PCB 사용", choices={0: "새로 만듦"}, text=lambda v: f"파트 {v}"),
    }
    return out | ID_LABELS


def _bend_labels() -> dict[str, ValueLabel]:
    """굽힘 값 이름: 지그 칸 이름은 시험 설명서(`TestKind.jig_fields`) 그대로."""
    jig = {key: label for k in TEST_KINDS.all() if k.recipe_link == "bend" for key, label in k.jig_fields}
    own = "시험 레시피 값"                                # 조건 칸이 비면 시험 레시피 값을 쓴다
    out = {"test_id": ValueLabel("시험", text=_test_name), "jig_profile_id": ValueLabel("기본 지그"),
           "mesh_id": ValueLabel("메쉬 설정"),
           "support_material": ValueLabel("받침 재질", choices=JIG_MATERIALS),
           "punch_material": ValueLabel("압자 재질", choices=JIG_MATERIALS)}
    out |= {f"jig_overrides.{k}": ValueLabel(lab, none="기본 지그 값") for k, lab in jig.items()}
    out |= {f"pkg_mesh.{k}": ValueLabel(f"패키지 메쉬 {lab}" + (" [mm]" if k.endswith("_mm") else ""), none="메쉬 설정 값")
            for k, lab in PKG_MESH_LABELS.items()}
    out |= {"pkg_element": ValueLabel("요소 계산 방식", choices=PKG_ELEMENT_LABELS)}
    out |= {f"friction_{k}": ValueLabel(lab, none=none) for k, lab, none in _FRICTION}
    out |= {"conditions.*.orientation": ValueLabel("조건 {} 방향", choices=_SIDES, none="조건 없음"),
            "conditions.*.bend_line": ValueLabel("조건 {} 굽힘선", choices=_LINES, none="조건 없음"),
            "conditions.*.span_offset_mm": ValueLabel("조건 {} 스팬 이동 [mm]", none="조건 없음"),
            "conditions.*.jig_profile_id": ValueLabel("조건 {} 기본 지그", none=own),
            "conditions.*.support_material": ValueLabel("조건 {} 받침 재질", choices=JIG_MATERIALS, none=own),
            "conditions.*.punch_material": ValueLabel("조건 {} 압자 재질", choices=JIG_MATERIALS, none=own)}
    out |= {f"conditions.*.jig_overrides.{k}": ValueLabel(f"조건 {{}} {lab}", none=own) for k, lab in jig.items()}
    out |= {f"conditions.*.friction_{k}": ValueLabel(f"조건 {{}} {lab}", none=own) for k, lab, _none in _FRICTION}
    return out


def _test_name(test_id: Any) -> str:
    k = TEST_KINDS.get(str(test_id))
    return k.label if k is not None else str(test_id)


TAPE_CHOICES: Mapping[Any, str] = {"block": "블록", "hinge": "힌지", "steel": "강철", "aluminum": "알루미늄", "rigid": "강체",
                                   "urethane": "우레탄", "custom": "직접 입력", "circle": "원형", "rect": "사각", "tied": "붙임",
                                   "automatic": "얹기"}


def _tape_labels(kind: str, *methods: Any) -> dict[str, ValueLabel]:
    """테이프 값 이름: 에이전트가 읽는 이름(`method_fields.METHOD_RULES`)과 같은 표를 쓴다. `methods` = 칸을 다 보이게 하는 방법들."""
    out = {}
    for f in (f for m in methods for f in method_fields(kind, m)):
        name, _, empty = f.label.partition("(비우면 ")
        rho = f.unit == "t/mm^3"
        unit = "g/cm³" if rho else f.unit
        out[f.path] = ValueLabel(name + (f" [{unit}]" if unit else ""), chit_model.RHO_SCALE if rho else 1.0,
                                 TAPE_CHOICES if isinstance(f.value, str) else {}, empty.rstrip(")") or NO_VALUE)
    return out


def _dupont_labels(layout: DupontLayout) -> dict[str, ValueLabel]:
    """구멍은 모양마다 쓰는 칸이 달라 두 모양의 방법에서 이름을 모은다."""
    circle = layout.method_type("labels", None, layout.default_spec())   # type: ignore[arg-type] # 시험기 칸은 아래에서 따로 더한다
    plate = circle.spec.jig_plate
    rect = replace(circle, spec=replace(circle.spec, jig_plate=replace(plate, opening=replace(plate.opening, shape="rect"))))
    pin = {f"spec.{k}": ValueLabel(f"팁 {chit_model.FIELDS[k].label} [mm]", choices={0: "없음(원통형)"})     # 칸은 없다(늘 0)
           for k in chit_model.PIN_KEYS}
    return {**{f"rig.{k}": v for k, v in RIG_LABELS.items()}, **_tape_labels(layout.test.recipe_link or "", circle, rect), **pin,
            **ID_LABELS}


VALUE_LABELS: dict[str, Mapping[str, ValueLabel]] = {"rig": _chit_labels(), "bend": _bend_labels(),
                                                     "tape": _tape_labels("tape", TapeMethod("labels")),
                                                     "tape_impact": _dupont_labels(NORMAL), "tape_shear": _dupont_labels(SHEAR),
                                                     "compression": _tape_labels("compression", CompressionMethod("labels"))}


def find_label(labels: Mapping[str, ValueLabel], path: str) -> tuple[ValueLabel, str] | None:
    """경로의 이름: 같은 경로 먼저, 없으면 `*` 한 마디를 쓰는 경로. 반환 = (이름표, `*` 자리 글). 없으면 None."""
    hit = labels.get(path)
    if hit is not None:
        return hit, ""
    parts = path.split(".")
    for i, part in enumerate(parts):
        hit = labels.get(".".join([*parts[:i], "*", *parts[i + 1:]]))
        if hit is not None:
            return hit, part
    return None


def _number(v: float, digits: int = 6) -> str:
    s = f"{v:.{digits}g}"
    if "e" in s and 1.0e-6 <= abs(v) < 1.0e12:
        s = f"{v:.0f}" if abs(v) >= 1.0 else f"{v:.12f}".rstrip("0")
    return s


def value_text(label: ValueLabel | None, value: Any, digits: int = 6) -> str:
    """값 → 표시 글(선택 값은 이름, 숫자는 표시 단위, 목록은 쉼표로)."""
    lab = label or ValueLabel("")
    if value is None or value == ():
        return lab.none
    try:
        if value in lab.choices:
            return lab.choices[value]
    except TypeError:                                   # 목록처럼 이름표에서 찾을 수 없는 값
        pass
    if lab.text is not None:
        return lab.text(value)
    if isinstance(value, bool):
        return "예" if value else "아니요"
    if isinstance(value, (int, float)):
        return _number(value * lab.scale, digits) if lab.scale != 1.0 or isinstance(value, float) else str(value)
    if isinstance(value, (list, tuple)):
        return ", ".join(value_text(None, v, digits) for v in value)
    return str(value)


@dataclass(frozen=True, slots=True)
class ChangeLine:
    """바뀐 값 한 줄: 이름 · 앞 값 · 뒤 값(표시 글)."""
    label: str
    old: str
    new: str


def change_line(labels: Mapping[str, ValueLabel], change: Any) -> ChangeLine:
    """바뀐 값(`ValueChange`) → 한 줄. 이름을 모르는 경로는 경로 그대로. 자릿수를 줄여 같아 보이면 자릿수를 늘린다."""
    found = find_label(labels, change.path)
    lab, part = found if found is not None else (None, "")
    text = lab.label if lab is not None else str(change.path)
    name = text.replace("{}", part)
    old, new = value_text(lab, change.old), value_text(lab, change.new)
    if old == new and change.old is not None and change.new is not None:
        old, new = value_text(lab, change.old, 15), value_text(lab, change.new, 15)
    return ChangeLine(name, old, new)


def change_lines(kind: str | Mapping[str, ValueLabel], changes: Iterable[Any]) -> tuple[ChangeLine, ...]:
    """이 종류 방법 값의 바뀐 줄들(`kind` 대신 이름표를 바로 줘도 된다)."""
    labels = VALUE_LABELS.get(kind, {}) if isinstance(kind, str) else kind
    return tuple(change_line(labels, c) for c in changes)


def rig_change_lines(changes: Iterable[Any]) -> tuple[ChangeLine, ...]:
    """시험기 설정(`RigMatch.changes`: `roles.<PID>`·`interface.…`)의 바뀐 줄들."""
    return tuple(change_line(RIG_LABELS, c) for c in changes)


def line_text(line: ChangeLine) -> str:
    return f"{line.label}: {line.old} → {line.new}"


def changes_tip(kind: str | Mapping[str, ValueLabel], changes: Sequence[Any]) -> str:
    lines = [line_text(c) for c in change_lines(kind, changes[:TIP_CHANGES])]
    more = len(changes) - len(lines)
    return "\n".join(["바뀐 값(라이브러리 → 지금)", *lines, *([f"… 그 밖에 {more}개"] if more > 0 else [])])


# ---------------------------------------------------------------- 불러오기 창

DAMAGED = "읽을 수 없음"


def origin_text(entry: Any) -> str:
    """구분 칸: 기본 / 내가 갱신함 / 등록(숨긴 것은 '숨김'을 붙인다)."""
    if entry.error:
        return DAMAGED
    if entry.base == "builtin":
        text = "기본" if all(v.builtin for v in entry.versions) else "내가 갱신함"
    else:
        text = "등록"
    return f"{text} · 숨김" if entry.hidden else text


def version_text(version: Any) -> str:
    """버전 콤보 목록 글: 'v2 · 2026-12-23 · 메모'(기본 레시피는 '기본'). 날짜는 등록한 서울 날짜."""
    if version.builtin:
        return f"v{version.rev} · 기본"
    reg = str(version.registered_utc)
    parts = [f"v{version.rev}", seoul_text(reg, "%Y-%m-%d", reg[:10]), str(version.note).strip()]
    return " · ".join(p for p in parts if p)


@dataclass(frozen=True, slots=True)
class CheckText:
    """치수 검사 표 한 줄: 고른 레시피 × PKG, 결과 글, 색(success·warning·danger)."""
    target: str
    result: str
    tone: str


def _first(messages: Sequence[str]) -> str:
    return messages[0] + (f" 외 {len(messages) - 1}건" if len(messages) > 1 else "")


def _reasons(package_id: str, texts: Sequence[str], subject: str) -> list[str]:
    """사유 앞의 'PKG <ID>:'를 뺀다(줄 이름에 이미 있고, 같은 사유의 PKG를 한 줄로 묶게)."""
    return [re.sub(rf"^{subject} {re.escape(package_id)}(?::\s*|\s+)", "", t) for t in texts]


def check_lines(plans: Iterable[Any], subject: str = "PKG") -> tuple[CheckText, ...]:
    """불러오기 계획(`LoadPlan`) → 치수 검사 줄. 결과가 같은 PKG는 한 줄로 묶고, 걸린 PKG는 사유와 함께 보인다(불러올 수는
    있다). 불러올 수 없는 레시피는 사유만."""
    out: list[CheckText] = []
    tab = "적용 PKG" if subject == "PKG" else f"대상 {subject}"
    for p in plans:
        name = p.pick.recipe_id
        if p.error:
            out.append(CheckText(name, f"불러올 수 없음: {p.error}", "danger"))
            continue
        if not p.checks:
            out.append(CheckText(name, f"적용할 {subject} 없음 → 불러온 뒤 {tab} 탭에서 고르세요", "warning"))
            continue
        groups: dict[tuple[str, str], list[str]] = {}
        for c in p.checks:
            if c.errors:
                key = (f"{_first(_reasons(c.package_id, c.errors, subject))} → 불러온 뒤 수정", "warning")
            elif c.warnings:
                key = (f"맞음 · 확인: {_first(_reasons(c.package_id, c.warnings, subject))}", "success")
            else:
                key = ("맞음", "success")
            groups.setdefault(key, []).append(c.package_id)
        out += [CheckText(f"{name} × {', '.join(pkgs)}", text, tone) for (text, tone), pkgs in groups.items()]
    return tuple(out)


def combo_text(combo: str) -> str:
    """조합 ID → '시험 레시피 × PKG'."""
    pair = split_combo(combo)
    return " × ".join(pair) if pair is not None else combo


def affected_subject(affected: Sequence[str], specimens: Collection[str]) -> str:
    """재확정이 필요해지는 조합의 대상 이름. 소형충격과 테이프 고속은 시험기를 함께 쓰므로 지금 창의 시험과 다를 수 있다.
    `specimens` = "시편"으로 부르는 대상 ID. 둘이 섞였으면 "PKG·시편"."""
    names = {"시편" if (split_combo(c) or ("", ""))[1] in specimens else "PKG" for c in affected}
    return "·".join(sorted(names)) or "PKG"


def affected_text(affected: Sequence[str], subject: str = "PKG") -> str:
    """재확정이 필요해지는 조합 한 줄(없으면 "")."""
    if not affected:
        return ""
    return f"다시 확정해야 하는 {subject}별 시험 모델 {len(affected)}개: {', '.join(map(combo_text, affected))}"


def shared_text(methods: Sequence[str]) -> str:
    """시험기 설정이 함께 바뀌는 다른 시험 레시피 한 줄(확정하지 않은 것·함께 고른 것도. 없으면 "")."""
    return f"시험 레시피 {', '.join(methods)}의 시험기 설정도 함께 바뀝니다." if methods else ""


ADD_RIG = "새 시험기로 추가"


def replace_rig(affected: Sequence[str], subject: str = "PKG") -> str:
    """[지금 시험기 설정 바꾸기] 고르기 글(다시 확정해야 하는 대상별 시험 모델 수)."""
    n = len(affected)
    return "지금 시험기 설정 바꾸기" + (f" — {subject}별 시험 모델 {n}개 다시 확정" if n else "")


def rig_diff_text(match: Any, limit: int = 2) -> str:
    """'시험기 X 설정이 다릅니다(파트 12 역할: 그대로 사용 → 빼기 외 1개)'."""
    lines = [line_text(x) for x in rig_change_lines(match.changes)]
    more = f" 외 {len(lines) - limit}개" if len(lines) > limit else ""
    return f"시험기 {match.rig_id} 설정이 다릅니다" + (f"({', '.join(lines[:limit])}{more})" if lines else "")


def rig_apply_text(match: Any) -> str:
    """다른 시험 레시피가 쓰지 않는 시험기: 설정을 레시피 값으로 맞춘다는 안내."""
    lines = [line_text(x) for x in rig_change_lines(match.changes)]
    return f"시험기 {match.rig_id} 설정을 레시피 값으로 맞춥니다({', '.join(lines[:3])}" + \
        (f" 외 {len(lines) - 3}개)" if len(lines) > 3 else ")")


def load_summary(results: Sequence[Any]) -> tuple[str, str]:
    """불러온 뒤 메시지와 색: 불러온 시험 레시피, 다음 할 일, 실패 사유."""
    ok = [r for r in results if not r.error]
    bad = [f"{r.recipe_id}: {r.error}" for r in results if r.error]
    text = ""
    if ok:
        names = ", ".join(r.method_id if r.method_id == r.recipe_id else f"{r.method_id}({r.recipe_id} v{r.rev})"
                          for r in ok)
        text = f"불러옴: {names} — 하중을 정하고 [시험 레시피 확정]을 누르세요."
    if bad:
        text += ("\n" if text else "") + "불러오지 못함: " + " / ".join(bad)
    return text, ("success" if not bad else "warning" if ok else "danger")


__all__ = ["ADD_RIG", "BUSY_WHY", "BarText", "BarWords", "COMPARED_AGAIN", "ChangeLine", "CheckText", "DAMAGED", "JIG_MATERIALS",
           "LOAD_TIP", "LOCKED_TEXT", "NO_METHOD_TEXT", "NO_REF_TEXT", "NO_VALUE", "REGISTER_TIP", "RIG_LABELS",
           "TAPE_CHOICES", "UNKNOWN_TEXT", "UNREADABLE_TEXT", "UNSAVED_WHY", "VALUE_LABELS", "ValueLabel",
           "affected_text", "bar_text",
           "breakable", "change_line", "change_lines", "changes_tip", "check_lines", "combo_text", "error_text",
           "find_label", "line_text", "load_summary", "origin_text", "register_error_text", "register_state",
           "replace_rig", "rig_apply_text", "rig_change_lines", "rig_diff_text", "shared_text", "value_text",
           "version_text"]
