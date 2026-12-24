"""2단계 시험 탭(방법·조합 화면, 단계 18 E)의 Qt 없는 계산: 단계 표시줄·상태 배지·안내 띠 글, 미리보기 '변경됨' 판정
(방법 해시 + PKG 형상 해시), 굽힘 미리보기 모델의 단면 요약(`built_summary`, pipeline model_summary.json과 같은 키)과
3D 배열(`preview_arrays`, run_service.model_preview와 같은 계산), 검사 표 행.

화면(`method_flow`·`combo_tabs`)은 이 결과를 표시만 한다. `noun` = 시험 대상을 부르는 말(기본 "PKG", 테이프는 "시편").
계약: docs/contracts/stage18e-recipe-split-ui.md §2·§5.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from ap_pkg_matfit.application.tape_recipes import TapeMethod, used_jig
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import Issue
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.labels import MESH_CHECK_KO, label

DONE, TODO, REDO = "done", "todo", "redo"
DEFAULT_MESH_ID = "aligned_hexa_v1"          # 새 시험 레시피의 메쉬 설정(계획 기본 메쉬와 같다)
STATE_SHORT = {"확정": "확정", "재확정 필요": "다시 확정 필요", "미확정": "미확정"}


def josa(word: str, pair: str) -> str:
    """word에 받침에 맞는 조사를 붙인다. pair = "을/를"·"이/가"·"은/는"(받침 있을 때/없을 때). 한글로 끝나지 않는 말은
    받침이 없는 것으로 읽는다(PKG = 피케이지)."""
    last = word[-1:]
    batchim = "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 > 0
    return word + pair.split("/")[0 if batchim else 1]


def gone_text(method_id: str) -> str:
    """고치던 시험 레시피가 그사이 다른 창이나 도구에서 지워졌을 때."""
    return f"시험 레시피 {method_id}이(가) 다른 곳에서 지워져 고친 값을 저장하지 못했습니다. [다시 읽기]를 누르세요."


def step_titles(noun: str = "PKG") -> tuple[str, str, str]:
    """방법·조합 화면의 단계 이름."""
    return "① 시험 조건", f"② 대상 {noun} 검사", f"③ {noun}별 확정"


@dataclass(frozen=True, slots=True)
class Step:
    state: str            # DONE·TODO·REDO
    text: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class CheckLine:
    """메쉬 검사 표 한 행(항목 키·통과·값·기준·상세)."""
    name: str
    passed: bool
    value: Any = None
    limit: str = ""
    detail: str = ""


@dataclass(frozen=True, slots=True)
class ConditionPreview:
    """조합 미리보기의 조건 하나: 통과면 checks·summary가 있고, 메쉬 검사 실패(MESH_INVALID)·입력 오류면 error와 실패
    검사 행(3D 없음). key = 조건 키(대상마다 모델이 하나뿐인 시험은 "")."""
    key: str
    checks: tuple[CheckLine, ...]
    error: str = ""
    model_id: str = ""

    @property
    def passed(self) -> bool:
        return not self.error and all(c.passed for c in self.checks)

    def first_fail(self) -> str:
        bad = next((c for c in self.checks if not c.passed), None)
        if bad is not None:
            return label(MESH_CHECK_KO, bad.name)
        return self.error


@dataclass(frozen=True, slots=True)
class PackagePreview:
    """PKG 하나의 이번 세션 미리보기(조건마다). key = 미리볼 때의 방법·PKG 형상 키(`change_key`)."""
    package_id: str
    conditions: tuple[ConditionPreview, ...]
    key: str

    @property
    def total(self) -> int:
        return len(self.conditions)

    @property
    def passed_count(self) -> int:
        return sum(1 for c in self.conditions if c.passed)

    @property
    def passed(self) -> bool:
        return bool(self.conditions) and self.passed_count == self.total

    def first_fail(self) -> str:
        bad = next((c for c in self.conditions if not c.passed), None)
        if bad is None:
            return ""
        return f"{bad.key}: {bad.first_fail()}" if bad.key else bad.first_fail()


# ---------------------------------------------------------------- '변경됨' 판정

def method_key(method: Any) -> str:
    """방법의 내용 해시(적용 PKG·메모·라이브러리 버전 참조는 뺀다: 미리보기 결과를 바꾸지 않는다)."""
    try:
        m = replace(method, applies_to=(), note="", library_ref="")
    except (TypeError, ValueError):
        m = method
    return content_hash(m)


def change_key(method: Any, package: Any) -> str:
    """미리보기 '변경됨' 판정 키 = 방법 해시 + PKG 형상 해시. PKG를 모르면 방법 해시만. 테이프 시편은 그 종류가 쓰는 지그
    값만 본다: ENF 값을 고쳐도 DCB 미리보기는 그대로다(확정본의 해시와 같은 규칙)."""
    if isinstance(method, TapeMethod) and (coupon := getattr(package, "tape", None)) is not None:
        method = replace(method, jig=used_jig(coupon.kind, method.jig))
    pgh = package_geometry_hash(package) if package is not None else ""
    return f"{method_key(method)}:{pgh}"


def preview_text(pv: PackagePreview | None, current_key: str | None) -> str:
    """적용 PKG 표 '미리보기·검사' 칸: 이번 세션 결과(없으면 ""), 미리본 뒤 방법·PKG가 바뀌었으면 "변경됨"."""
    if pv is None:
        return ""
    if current_key is not None and current_key != pv.key:
        return "변경됨"
    if pv.passed:
        return f"통과 {pv.passed_count}/{pv.total}"
    return f"실패 · {pv.first_fail()}"


# ---------------------------------------------------------------- 단계·배지·안내 띠

def _structure_errors(issues: Sequence[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "error" and not str(i.path).startswith("applies_to.")]


def combo_steps(*, method_id: str | None, dirty: bool, issues: Sequence[Issue], pkg_dirty: bool,
                applies: Sequence[str], previews: Mapping[str, PackagePreview], keys: Mapping[str, str],
                statuses: Mapping[str, Any], unlinked: Mapping[str, Sequence[str]] | None = None,
                noun: str = "PKG", design: str = "") -> tuple[Step, Step, Step]:
    """① 시험 조건 ② 적용 PKG 검사 ③ 조합 확정. `statuses` = PKG → ComboStatus(이 방법 행), `keys` = PKG → 지금
    `change_key`. 확정된 조합은 ②에서 통과로 센다(확정 때 검사함). `unlinked` = PKG → 확정인데 아직 연결 안 된 케이스
    (있으면 ③은 다 확정이어도 할 일: "확정 n/n · 미연결 u"). `design` = 이 시험의 대상이 프로젝트에 하나도 없을 때의 안내."""
    if not method_id:
        none = Step(TODO, "시험 레시피 없음")
        return none, Step(TODO, ""), Step(TODO, "")
    errs = _structure_errors(issues)
    if dirty:
        s1 = Step(REDO, "미저장", "[미리보기]·[시험 레시피 확정] 때 저장합니다")
    elif errs:
        s1 = Step(REDO, f"입력 오류 {len(errs)}", errs[0].message)
    else:
        s1 = Step(DONE, "저장됨")
    n = len(applies)
    ok = bad = 0
    for p in applies:
        pv = previews.get(p)
        fresh = pv is not None and keys.get(p) == pv.key
        st = getattr(statuses.get(p), "state", "")
        if fresh and not pv.passed:      # type: ignore[union-attr]
            bad += 1
        elif (fresh and pv.passed) or st == "확정":    # type: ignore[union-attr]
            ok += 1
    if pkg_dirty:
        s2 = Step(REDO, f"{noun} 미저장", f"시편 설계 탭에서 [{noun} 저장]")
    elif design:
        s2 = Step(TODO, f"{noun} 없음", design)
    elif not n:
        s2 = Step(TODO, f"대상 {noun} 없음", f"대상 {noun} 탭에서 켜세요")
    elif bad:
        s2 = Step(REDO, f"통과 {ok}/{n} · 실패 {bad}", f"실패한 {josa(noun, '은/는')} 대상 {noun} 탭에서 확인")
    else:
        s2 = Step(DONE if ok == n else TODO, f"통과 {ok}/{n}")
    k = sum(1 for p in applies if getattr(statuses.get(p), "state", "") == "확정")
    rest = [f"{p} {STATE_SHORT.get(getattr(statuses.get(p), 'state', '미확정'), '미확정')}"
            for p in applies if getattr(statuses.get(p), "state", "") != "확정"]
    redo = any(getattr(statuses.get(p), "state", "") == "재확정 필요" for p in applies)
    text = f"확정 {k}/{n}" + (f" ({', '.join(rest)})" if rest else "")
    u = sum(len(v) for p, v in (unlinked or {}).items() if p in applies
            and getattr(statuses.get(p), "state", "") == "확정")
    if n and k == n and u:
        s3 = Step(TODO, f"{text} · 반영 안 됨 {u}", relink_hint(u))
    elif n and k == n:
        s3 = Step(DONE, text)
    else:
        s3 = Step(REDO if redo else TODO, text)
    return s1, s2, s3


def relink_hint(n: int) -> str:
    """확정 조합인데 연결 안 된 케이스가 있을 때의 안내(단계 표시줄 툴팁·[시험 레시피 확정] 툴팁)."""
    return f"확정 모델이 반영 안 된 케이스 {n}개 — [시험 레시피 확정]으로 반영"


def unlinked_notice(unlinked: Mapping[str, Sequence[str]]) -> str:
    """안내 띠: 확정 조합에 연결 안 된 케이스(조합 ID → 케이스, 없으면 ""). 확정 2단계(케이스 연결)가 끝나기 전에
    앱이 닫혔을 때 등."""
    parts = [f"{rid}: {', '.join(ids)}" for rid, ids in unlinked.items() if ids]
    if not parts:
        return ""
    n = sum(len(ids) for ids in unlinked.values())
    return f"⚠ {relink_hint(n)}하세요(" + "; ".join(parts) + ")."


def split_confirm(cells: Sequence[tuple[str, str]],
                  statuses: Sequence[Any]) -> tuple[list[tuple[str, str]], list[str]]:
    """확정 요청 칸 → (스냅샷을 만들 칸 = 확정이 아닌 (방법, PKG), 연결만 할 조합 ID = 이미 확정인 칸)."""
    by = {(s.method_id, s.package_id): s for s in statuses if s.package_id}
    todo: list[tuple[str, str]] = []
    relink: list[str] = []
    for mid, p in dict.fromkeys(cells):
        st = by.get((mid, p))
        if st is not None and st.state == "확정":
            relink.append(st.combo_id)
        else:
            todo.append((mid, p))
    return todo, relink


def confirm_lines(results: Sequence[Any], relinked: Sequence[str] = ()) -> tuple[list[str], int]:
    """확정 결과(ComboResult) 줄과 성공 수. `relinked` = 이미 확정이라 연결만 한 조합(줄 "✓ m--p 연결 …")."""
    lines, ok = [], 0
    again = set(relinked)
    for r in results:
        if r.error is not None:
            lines.append(f"✕ {r.combo_id}: {r.error.message}")
            continue
        ok += 1
        if r.combo_id in again:
            lines.append(f"✓ {r.combo_id} 확정 · " + (f"반영 {', '.join(r.linked)}" if r.linked else
                                                               "새로 반영한 케이스 없음"))
        else:
            lines.append(f"✓ {r.combo_id} 확정" + (f" · 반영 {', '.join(r.linked)}" if r.linked else ""))
    return lines, ok


def combo_badge(*, method_id: str | None, dirty: bool, applies: Sequence[str],
                statuses: Mapping[str, Any]) -> tuple[str, str]:
    """상태 배지(키, 덧붙일 글): 시험 레시피 없음 / 미저장 / 재확정 필요 / 확정됨 k/n / 미확정."""
    if not method_id:
        return "no_method", ""
    if dirty:
        return "unsaved", ""
    states = [getattr(statuses.get(p), "state", "미확정") for p in applies]
    k = states.count("확정")
    if "재확정 필요" in states:
        return "redo", ""
    if states and k == len(states):
        return "combo_done", f"{k}/{len(states)}"
    if k:
        return "combo_part", f"{k}/{len(states)}"
    return "combo_none", ""


def redo_notice(statuses: Sequence[Any]) -> str:
    """안내 띠: 재확정 필요 조합의 사유(없으면 "")."""
    parts = [f"{s.combo_id}: {s.reason}" if s.reason else s.combo_id for s in statuses if s.state == "재확정 필요"]
    if not parts:
        return ""
    return "⚠ 다시 확정 필요 — " + "; ".join(parts) + ". [시험 레시피 확정]으로 다시 확정하세요(그 전에는 실행이 막힙니다)."


def keep_known(methods: Mapping[str, Any], statuses: Sequence[Any],
               packages: Sequence[Any]) -> tuple[dict[str, Any], tuple[Any, ...]]:
    """(방법, 조합 상태)에서 대상 PKG를 이 화면의 PKG 목록에 있는 것만 남긴다. 파일의 `applies_to`에 테이프 시편이나 지운
    PKG가 남아 있어도(예전 저장·바깥 편집) 화면에서 뺄 수 없는 그 조합이 ③ PKG별 확정을 막지 않게 한다. PKG 없는 사유
    행은 그대로. 파일은 대상 체크를 다음에 저장할 때 정리된다(`check_applies_to`)."""
    known = {p.package_id for p in packages}
    keep = {mid: m if known.issuperset(m.applies_to) else
            replace(m, applies_to=tuple(p for p in m.applies_to if p in known)) for mid, m in methods.items()}
    return keep, tuple(s for s in statuses if not s.package_id or s.package_id in known)


def method_label(method_id: str, statuses: Sequence[Any]) -> str:
    """방법 콤보 글: 'bend_std · 확정 2/3'(대상이 없으면 'bend_std · 대상 없음')."""
    mine = [s for s in statuses if s.method_id == method_id and s.package_id]
    if not mine:
        return f"{method_id} · 대상 없음"             # 콤보가 좁아 무엇의 대상인지는 적지 않는다
    k = sum(1 for s in mine if s.state == "확정")
    return f"{method_id} · 확정 {k}/{len(mine)}"


# ---------------------------------------------------------------- 미리보기 모델(굽힘)

def check_lines(built: Any) -> tuple[CheckLine, ...]:
    """BuiltModel의 메쉬 검사 행."""
    return tuple(CheckLine(c.name, bool(c.passed), c.value, str(c.limit), str(c.detail)) for c in built.mesh.checks)


def error_lines(issues: Sequence[Issue]) -> tuple[CheckLine, ...]:
    """MESH_INVALID 오류의 실패 검사 행(path = 검사 키, 3D 없음)."""
    return tuple(CheckLine(str(i.path), False, None, "", i.message) for i in issues)


def built_summary(built: Any, package: Any = None, mesh_spec: Any = None) -> dict[str, Any]:
    """미리보기 모델 요약(pipeline model_only의 model_summary.json과 같은 키, JSON 왕복한 dict): 단면 그림·검사 표용."""
    mesh = built.mesh
    geo = built.geometry
    summary: dict[str, Any] = {
        "model_id": built.model_id, "fingerprint": built.fingerprint, "case": built.case, "setup": built.setup,
        "package": package, "mesh_spec": mesh_spec, "mesh_fingerprint": mesh.fingerprint(),
        "quality": mesh.quality, "checks": mesh.checks, "parts": mesh.parts, "layer_z": geo.layer_z,
        "jigs": geo.jigs, "flexure": geo.flexure,
    }
    if getattr(geo, "blocks", None):
        summary["blocks"] = geo.blocks
    return json.loads(json.dumps(to_jsonable(summary)))


def preview_arrays(built: Any) -> Any:
    """3D 보기 배열(run_service.model_preview와 같은 계산): 노드, 요소의 노드 행 인덱스, 요소 part id, 파트 정보."""
    from ap_pkg_matfit.application.run_service import ModelPreview

    m = built.mesh
    order = np.argsort(m.node_ids)
    idx = order[np.searchsorted(m.node_ids, m.elements, sorter=order)]
    parts = tuple((p.part_id, p.name, p.role, p.material) for p in m.parts)
    return ModelPreview(built.model_id, np.array(m.nodes), idx.astype(np.int64), np.array(m.element_part_ids), parts,
                        None)


__all__ = ["CheckLine", "ConditionPreview", "DEFAULT_MESH_ID", "DONE", "PackagePreview", "REDO", "Step", "TODO",
           "built_summary", "change_key", "check_lines", "combo_badge", "combo_steps", "confirm_lines", "error_lines",
           "josa", "method_key", "method_label", "preview_arrays", "preview_text", "redo_notice", "relink_hint",
           "split_confirm", "step_titles", "unlinked_notice"]
