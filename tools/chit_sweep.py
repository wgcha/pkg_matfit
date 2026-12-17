"""CHIT 모델링 점검 스윕: 4조건(압축/굽힘 × front/rear) × 파라미터 변화로 형상·메쉬·확정·덱·실행을 돌려 보고서를 쓴다.

터미널 전용(GUI 불필요). 새 프로젝트를 `<work>/<stamp>/project`에 만들고(템플릿 chit_impact, 대역 시험기),
`--rig`를 주면 그 시험기를 추가로 가져와 스윕에 쓴다. 결과는 `<work>/<stamp>/report.json`(전체)·`report.md`(요약).

사용 예:
  .venv\\Scripts\\python.exe tools\\chit_sweep.py --work D:\\chit_sweep                       # mesh 단계, 4조건 전체
  .venv\\Scripts\\python.exe tools\\chit_sweep.py --work D:\\chit_sweep --stage deck --quick
  .venv\\Scripts\\python.exe tools\\chit_sweep.py --work D:\\chit_sweep --stage run --quick --rig D:\\rig\\chit.k \\
      --profile local_dyna_mpp --timeout-s 1800

단계: mesh = 형상·메쉬 생성과 검사 / deck = + 레시피 확정과 LS-DYNA 덱 파일 작성 / run = + 조건별 기준 1건 해석
(선택 프로필로 1회 평가) + model_only 실행 1건. 종료 코드: 전부 통과 0, 실패·finding 1, 스크립트 자체 오류 2.

report.md에는 시험기 절대 경로·파트 치수·재료값을 쓰지 않는다(파트 이름·개수·요소 수만). 파라미터 변화도 기준 대비
배율·증분으로만 적는다(기준 값은 시험기 치수에서 나오므로). 절대값은 report.json에만 있다.

이 스크립트는 패키지 공개 API(`build_app`, 서비스, 도메인 DTO)만 쓴다. 테스트 fixture는 import하지 않는다.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import platform
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402

from ap_pkg_matfit.application import project_templates as pt  # noqa: E402
from ap_pkg_matfit.application.evaluations import ModelBuilder, simulation_case, EvalRequest  # noqa: E402
from ap_pkg_matfit.application.ports import (  # noqa: E402
    ExecutionProfile, JobSpec, JobState, RawResultRef,
)
from ap_pkg_matfit.application.recipe_combos import combo_id  # noqa: E402
from ap_pkg_matfit.application.rig_recipes import (  # noqa: E402
    base_card_context, card_context_for, snapshot_dir,
)
from ap_pkg_matfit.application.run_service import RunRequest  # noqa: E402
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app  # noqa: E402
from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft  # noqa: E402
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError  # noqa: E402
from ap_pkg_matfit.domain.refs import WorkspaceRef  # noqa: E402
from ap_pkg_matfit.domain.rig import REPLACE_PATTERNS, suggest_roles, to_canonical  # noqa: E402

# ====================================================================== 설정 표 (여기만 고치면 된다)

CONDITIONS = {                      # 코드 → (load_type, side)
    "comp-front": ("compression", "front"),
    "comp-rear": ("compression", "rear"),
    "bend-front": ("bending", "front"),
    "bend-rear": ("bending", "rear"),
}
ALL = ("compression", "bending")
RIG_STANDIN_ID = pt.CHIT_RIG_ID     # 템플릿이 가져오는 대역 시험기 ID
RIG_USER_ID = "user_rig"            # --rig로 가져오는 시험기 ID
PACKAGE_ID = pt.CHIT_PACKAGE.package_id
MESH_ID = "aligned_hexa_v1"
CASE_LOAD = (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0))   # 템플릿 chit_25와 같음
DECK_SOLVER = "lsdyna@1"            # deck 단계는 프로필과 무관하게 LS-DYNA 덱을 쓴다(실행 없음)
TOL = 1e-5                          # bbox 비교 허용차(mm)

# 수준: ("mul", k) = 기준 × k, ("add", d) = 기준 + d (mm), ("set", v) = v (None 허용)
# applies: 해당 load_type 튜플, sides: 해당 side 튜플(None = 둘 다)
# expect: (가상 파트, 축 n|a|b, 종류 center|size|lo|elements, 계수) — 기대 변화량 = 계수 × (새 값 − 기준 값).
#   가상 파트: 메쉬 파트 이름(소문자) 또는 "package"(층 전체)·"fixture"(고정구 전체). elements는 "요소 수가 바뀜"만 본다.
# quick: --quick일 때 조건당 이 행의 두 수준만 돈다(굽힘 1행, 압축 1행).
PARAMS: list[dict[str, Any]] = [
    dict(path="supports.thickness_mm", lo=("mul", 0.6), hi=("mul", 1.5), applies=("bending",),
         expect=[("jig_support_l", "n", "size", 1.0), ("jig_support_r", "n", "size", 1.0), ("pcb", "n", "center", 1.0)]),
    dict(path="supports.span_mm", lo=("mul", 0.8), hi=("mul", 1.2), applies=("bending",), quick=True,
         expect=[("jig_support_l", "a", "center", -0.5), ("jig_support_r", "a", "center", 0.5)]),
    dict(path="supports.offset_a_mm", lo=("add", -2.0), hi=("add", 2.0), applies=("bending",),
         expect=[("jig_support_l", "a", "center", 1.0), ("jig_support_r", "a", "center", 1.0)]),
    dict(path="supports.offset_b_mm", lo=("add", -2.0), hi=("add", 2.0), applies=("bending",),
         expect=[("jig_support_l", "b", "center", 1.0), ("jig_support_r", "b", "center", 1.0)]),
    dict(path="plate.thickness_mm", lo=("mul", 0.6), hi=("mul", 1.5), applies=("compression",),
         expect=[("bending_jig", "n", "size", 1.0), ("pcb", "n", "center", 1.0)]),
    dict(path="plate.offset_a_mm", lo=("add", -2.0), hi=("add", 2.0), applies=("compression",), quick=True,
         expect=[("bending_jig", "a", "center", 1.0)]),
    dict(path="plate.offset_b_mm", lo=("add", -2.0), hi=("add", 2.0), applies=("compression",),
         expect=[("bending_jig", "b", "center", 1.0)]),
    dict(path="plate.pocket_clearance_mm", lo=("set", 0.2), hi=("set", 1.0), applies=("compression",),
         sides=("rear",), expect=[]),   # 창 경계만 격자선 위에서 움직여 요소 수·bbox는 같을 수 있다 → (b)만 본다
    dict(path="pcb.thickness_mm", lo=("mul", 0.75), hi=("mul", 1.5), applies=ALL,
         expect=[("pcb", "n", "size", 1.0)]),
    dict(path="pcb.offset_a_mm", lo=("add", -2.0), hi=("add", 2.0), applies=ALL,
         expect=[("pcb", "a", "center", 1.0)]),
    dict(path="placement.offset_a_mm", lo=("add", -1.0), hi=("add", 1.0), applies=ALL,
         expect=[("package", "a", "center", 1.0), ("tip", "a", "center", 1.0)]),
    dict(path="placement.offset_b_mm", lo=("add", -1.0), hi=("add", 1.0), applies=ALL,
         expect=[("package", "b", "center", 1.0), ("tip", "b", "center", 1.0)]),
    dict(path="tip.diameter_mm", lo=("mul", 0.5), hi=("mul", 1.5), applies=ALL,
         expect=[("tip", "a", "size", 1.0), ("tip", "b", "size", 1.0)]),
    dict(path="tip.cap_radius_mm", lo=("set", 20.0), hi=("set", None), applies=ALL, expect=[]),
    dict(path="tip.initial_gap_mm", lo=("set", 0.02), hi=("set", 0.2), applies=ALL,
         expect=[("tip", "n", "lo", 1.0)]),
    dict(path="tip.offset_a_mm", lo=("add", -1.0), hi=("add", 1.0), applies=ALL,
         expect=[("tip", "a", "center", 1.0)]),
    dict(path="mesh.pkg_size_mm", lo=("set", 0.5), hi=("set", 0.2), applies=ALL,
         expect=[("package", "-", "elements", 1.0)]),
    dict(path="mesh.fixture_size_mm", lo=("set", 2.0), hi=("set", 0.7), applies=ALL,
         expect=[("fixture", "-", "elements", 1.0)]),
    dict(path="mesh.pcb_size_mm", lo=("set", 1.0), hi=("set", 0.4), applies=ALL,
         expect=[("pcb", "-", "elements", 1.0)]),
    dict(path="mesh.tip_quadrant_divisions", lo=("set", 2), hi=("set", 6), applies=ALL,
         expect=[("tip", "-", "elements", 1.0)]),
]
# 빠진 것: placement.rotation_deg(템플릿 패키지가 14×14 정사각형이라 형상이 안 바뀌는 게 정상 → 오탐), 재료값.

AXIS = {"n": 0, "a": 1, "b": 2}
REPLACE_CATEGORIES = (("JIG_SUPPORT", 2), ("BENDING_JIG", 1), ("PCB", 1), ("TIP", 1))   # (이름 접두, 필요 개수)


# ====================================================================== 보조

def _now() -> float:
    return time.perf_counter()


def _err(e: BaseException) -> dict[str, Any]:
    tb = traceback.format_exception(type(e), e, e.__traceback__)
    out: dict[str, Any] = {"type": type(e).__name__, "message": str(e), "traceback_tail": "".join(tb)[-1500:]}
    if isinstance(e, MatfitError):
        out["code"] = str(e.code)
        out["issues"] = [{"path": i.path, "message": i.message, "severity": i.severity} for i in e.issues][:20]
    return out


def _err_short(e: dict[str, Any] | None) -> str:
    if not e:
        return ""
    msg = e.get("message", "")
    issues = e.get("issues") or []
    if issues:
        msg += " | " + "; ".join(f"{i['path']}: {i['message']}" for i in issues[:3])
    return f"{e.get('code', e.get('type'))}: {msg}"[:300]


def _get(obj: Any, path: str) -> Any:
    for k in path.split("."):
        obj = getattr(obj, k)
    return obj


def _set(obj: Any, path: str, value: Any) -> Any:
    head, _, rest = path.partition(".")
    if not rest:
        return dataclasses.replace(obj, **{head: value})
    return dataclasses.replace(obj, **{head: _set(getattr(obj, head), rest, value)})


def _level_value(base: Any, spec: tuple[str, Any]) -> Any:
    kind, v = spec
    if kind == "set":
        return v
    if base is None:
        raise ValueError("기준 값이 None이라 배율·증분을 적용할 수 없다")
    if kind == "mul":
        return round(float(base) * float(v), 6)
    if kind == "add":
        return round(float(base) + float(v), 6)
    raise ValueError(kind)


def _level_label(spec: tuple[str, Any]) -> str:
    kind, v = spec
    if kind == "mul":
        return f"x{v:g}"
    if kind == "add":
        return f"{v:+g}mm"
    return "None" if v is None else f"={v:g}"


def _sha12(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def _jsonable(o: Any) -> Any:
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: _jsonable(getattr(o, f.name)) for f in dataclasses.fields(o)}
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, float) and not np.isfinite(o):
        return str(o)
    if isinstance(o, (str, int, float, bool)) or o is None:
        return o
    return str(o)


# ====================================================================== 메쉬 요약

def mesh_summary(preview: Any) -> dict[str, Any]:
    """ChitPreview → 요소·절점 수, 품질, 검사, 파트별(정준 좌표) bbox·요소 수, 가상 파트(package·fixture)."""
    m, asm = preview.mesh, preview.assembly
    order = np.argsort(m.node_ids, kind="stable")
    canon = to_canonical(asm.axis, asm.origin, np.asarray(m.nodes))
    parts: dict[str, dict[str, Any]] = {}
    groups: dict[str, list[int]] = {"package": [], "fixture": []}
    for p in m.parts:
        mask = np.asarray(m.element_part_ids) == p.part_id
        conn = np.asarray(m.elements)[mask].reshape(-1)
        idx = order[np.searchsorted(m.node_ids, np.unique(conn), sorter=order)] if conn.size else np.array([], int)
        pts = canon[idx]
        name = p.name.lower()
        parts[name] = {"part_id": int(p.part_id), "role": p.role, "elements": int(mask.sum()),
                       "nodes": int(len(idx)),
                       "lo": pts.min(axis=0).tolist() if len(pts) else None,
                       "hi": pts.max(axis=0).tolist() if len(pts) else None}
        if p.role == "layer":
            groups["package"].append(p.part_id)
        elif p.role == "fixture":
            groups["fixture"].append(p.part_id)
    virtual = {}
    for g, pids in groups.items():
        sel = [v for v in parts.values() if v["part_id"] in pids and v["lo"] is not None]
        if sel:
            virtual[g] = {"elements": sum(v["elements"] for v in sel),
                          "lo": np.min([v["lo"] for v in sel], axis=0).tolist(),
                          "hi": np.max([v["hi"] for v in sel], axis=0).tolist()}
    q = m.quality
    return {
        "ok": bool(preview.ok), "n_nodes": int(q.n_nodes), "n_elements": int(q.n_elements),
        "min_scaled_jacobian": float(q.min_scaled_jacobian), "max_aspect_ratio": float(q.max_aspect_ratio),
        "checks": [{"name": c.name, "passed": bool(c.passed), "value": c.value, "limit": c.limit,
                    "detail": c.detail} for c in preview.checks],
        "fingerprint": m.fingerprint(), "parts": parts, "virtual": virtual,
        "ids": _jsonable(preview.ids), "target": asm.target,
    }


def _part(summary: dict[str, Any], name: str) -> dict[str, Any] | None:
    return summary["parts"].get(name) or summary["virtual"].get(name)


def expectation_checks(row: dict[str, Any], old: Any, new: Any, base: dict[str, Any],
                       var: dict[str, Any]) -> list[dict[str, Any]]:
    """(c) 파라미터 변화량만큼 생성 파트 bbox가 실제로 이동/변화했는지."""
    out = []
    for pname, ax, kind, factor in row.get("expect", []):
        b, v = _part(base, pname), _part(var, pname)
        rec: dict[str, Any] = {"part": pname, "axis": ax, "kind": kind}
        if b is None or v is None:
            rec.update(ok=False, note="파트 없음")
            out.append(rec)
            continue
        if kind == "elements":
            rec.update(base=b["elements"], got=v["elements"], ok=b["elements"] != v["elements"],
                       note="요소 수 변화 기대")
            out.append(rec)
            continue
        i = AXIS[ax]
        if kind == "center":
            bv = (b["lo"][i] + b["hi"][i]) / 2
            vv = (v["lo"][i] + v["hi"][i]) / 2
        elif kind == "size":
            bv, vv = b["hi"][i] - b["lo"][i], v["hi"][i] - v["lo"][i]
        else:  # lo
            bv, vv = b["lo"][i], v["lo"][i]
        exp = factor * (float(new) - float(old))
        got = vv - bv
        rec.update(expected_delta=round(exp, 9), got_delta=round(got, 9), ok=abs(got - exp) <= TOL + 1e-6 * abs(exp))
        out.append(rec)
    return out


# ====================================================================== 케이스

@dataclass
class Case:
    key: str
    cond: str
    load_type: str
    side: str
    param: str | None = None              # None = 기준
    level: str | None = None              # lo | hi
    label: str = "base"
    old: Any = None
    new: Any = None
    stages: dict[str, dict[str, Any]] = field(default_factory=dict)
    mesh: dict[str, Any] | None = None
    recipe_id: str | None = None
    recipe_hash: str | None = None
    deck: dict[str, Any] | None = None
    run: dict[str, Any] | None = None
    expect: list[dict[str, Any]] = field(default_factory=list)
    unchanged: bool = False

    def ok(self) -> bool:
        if any(not s.get("ok") for s in self.stages.values()):
            return False
        if self.mesh is not None and not self.mesh["ok"]:
            return False
        if self.run is not None and not self.run.get("ok"):
            return False
        return True


class Sweep:
    def __init__(self, args: argparse.Namespace, out_dir: Path) -> None:
        self.args = args
        self.out = out_dir
        self.project = out_dir / "project"
        self.cases: list[Case] = []
        self.skipped: list[dict[str, Any]] = []
        self.findings: list[dict[str, Any]] = []
        self.extra: dict[str, Any] = {}
        self.app: App | None = None
        self.rig_id = RIG_STANDIN_ID
        self.rig_path: Path | None = None

    # ---------------------------------------------------------------- 공용
    def log(self, msg: str) -> None:
        print(msg, flush=True)

    def finding(self, kind: str, severity: str, message: str, **kw: Any) -> None:
        self.findings.append({"kind": kind, "severity": severity, "message": message, **kw})

    def timed(self, case: Case, stage: str, fn: Callable[[], Any]) -> Any:
        t = _now()
        try:
            r = fn()
        except Exception as e:  # noqa: BLE001 - 케이스 단위로 기록하고 계속
            case.stages[stage] = {"ok": False, "s": round(_now() - t, 3), "error": _err(e)}
            return None
        case.stages[stage] = {"ok": True, "s": round(_now() - t, 3)}
        return r

    # ---------------------------------------------------------------- 준비
    def setup(self) -> None:
        a = self.args
        self.app = build_app(self.project, a.profile, AppOverrides(launch_worker=False))
        t = _now()
        pt.create_project(self.app.project_service, "chit_impact", "chit_sweep", "CHIT sweep", profile=a.profile,
                          links=self.app.recipe_links)
        self.extra["project_create_s"] = round(_now() - t, 3)
        rigs = self.app.rigs
        assert rigs is not None
        if a.rig:
            self.rig_path = Path(a.rig)
            rigs.import_rig(self.rig_path, RIG_USER_ID)
            self.rig_id = RIG_USER_ID
        else:
            self.rig_path = self.app.standin_rig
        rec = rigs.get(self.rig_id)
        model = rec.model
        self.extra["rig"] = {
            "rig_id": self.rig_id, "file_name": self.rig_path.name, "abs_path": str(self.rig_path.resolve()),
            "size_bytes": self.rig_path.stat().st_size, "sha12": _sha12(self.rig_path),
            "standin": bool(model.standin), "has_mesh": bool(model.has_mesh),
            "parts": [{"pid": p.pid, "name": p.name, "n_elements": p.n_elements, "n_nodes": p.n_nodes,
                       "role": dict(rec.config.roles).get(p.pid)} for p in model.parts],
            "issues": [{"path": i.path, "message": i.message, "severity": i.severity} for i in model.issues],
            "interface": _jsonable(rec.config.interface),
        }
        # (e) 판독 경고
        for i in model.issues:
            self.finding("rig_read_issue", "warning" if i.severity != "error" else "error",
                         f"시험기 판독 {i.severity}: {i.path}: {i.message}")
        # (f) --rig일 때 자동으로 역할이 정해지지 않은 것
        if a.rig:
            self.check_roles(rec)

    def check_roles(self, rec: Any) -> None:
        parts = rec.model.parts
        suggested = dict(suggest_roles(parts))
        fixed_default = [p.name for p in parts if suggested.get(p.pid) == "fixed"]
        self.extra["rig"]["default_fixed_parts"] = fixed_default
        self.extra["rig"]["replace_patterns"] = list(REPLACE_PATTERNS)
        for prefix, need in REPLACE_CATEGORIES:
            got = [p.name for p in parts if suggested.get(p.pid) == "replace"
                   and p.name.strip().upper().startswith(prefix)]
            if len(got) < need:
                self.finding("rig_role_unassigned", "warning",
                             f"이름이 {prefix}*인 파트 {need}개가 필요하지만 자동 대체(replace) {len(got)}개 — "
                             f"기본 치수로 생성된다(역할 수동 지정 필요할 수 있음)")
        names = {p.pid: p.name.strip().upper() for p in parts}
        iface = rec.config.interface
        if names.get(iface.mount_pid) != "POP_BODY":
            self.finding("rig_role_unassigned", "warning",
                         f"장착 파트 POP_BODY 없음 → 대체 규칙으로 '{names.get(iface.mount_pid)}' 선택(확인 필요)")
        if iface.force.contact != "rig":
            self.finding("rig_role_unassigned", "warning",
                         "제목에 SENSOR가 든 TIED 접촉이 없어 하중 채널이 팁 접촉으로 정해졌다(확인 필요)")
        if fixed_default:
            self.finding("rig_role_default_fixed", "info",
                         f"패턴과 안 맞아 기본 fixed가 된 파트 {len(fixed_default)}개: {', '.join(fixed_default)}")

    # ---------------------------------------------------------------- 케이스 목록
    def plan(self) -> None:
        a = self.args
        for cond in a.conditions:
            lt, sd = CONDITIONS[cond]
            self.cases.append(Case(f"{cond}-base", cond, lt, sd))
            k = 0
            for row in PARAMS:
                if a.quick and not row.get("quick"):
                    continue
                if lt not in row["applies"]:
                    self.skipped.append({"cond": cond, "param": row["path"],
                                         "reason": f"{lt}에서는 쓰지 않는 필드"})
                    continue
                if row.get("sides") and sd not in row["sides"]:
                    self.skipped.append({"cond": cond, "param": row["path"],
                                         "reason": f"{sd}에서는 의미 없는 필드({'/'.join(row['sides'])} 전용)"})
                    continue
                for lv in ("lo", "hi"):
                    k += 1
                    self.cases.append(Case(f"{cond}-v{k:02d}", cond, lt, sd, row["path"], lv,
                                           f"{row['path']} {_level_label(row[lv])}"))

    # ---------------------------------------------------------------- 실행
    def method_for(self, case: Case) -> Any:
        """조건 하나 = 시험 레시피(방법) `sw-<key>` 하나(적용 PKG = PACKAGE_ID, 쓰기 없음). 이미 저장했으면 그것."""
        assert self.app is not None and self.app.rig_recipes is not None
        svc = self.app.rig_recipes
        mid = f"sw-{case.key}"
        if mid in svc.methods():
            return svc.method(mid)
        m = svc.new_method(mid, self.rig_id, case.load_type, case.side, applies_to=(PACKAGE_ID,))  # type: ignore[arg-type]
        if case.param is not None:
            row = next(r for r in PARAMS if r["path"] == case.param)
            case.old = _get(m.chit, case.param)
            case.new = _level_value(case.old, row[case.level])  # type: ignore[index]
            m = dataclasses.replace(m, chit=_set(m.chit, case.param, case.new))
        return m

    @staticmethod
    def draft_of(method: Any) -> Any:
        """방법 × PACKAGE_ID 조합 초안(미리보기 `generate`와 조합 확정이 같은 초안을 쓴다)."""
        return RigRecipeDraft(combo_id(method.method_id, PACKAGE_ID), method.rig, PACKAGE_ID, method.chit, method.ids)

    def confirm_method(self, method: Any) -> Any:
        """방법 저장 → 그 PKG 조합 확정(`confirm_combos`). 확정본(RigRecipe), 실패하면 MatfitError."""
        assert self.app is not None
        links = self.app.recipe_links
        links.save_method("rig", method)
        (r,) = links.confirm_combos("rig", method.method_id, [PACKAGE_ID])
        if r.error is not None:
            raise MatfitError(ErrorCode(r.error.code), r.error.message)
        return r.snapshot

    def run_case(self, case: Case, bases: dict[str, Case]) -> None:
        assert self.app is not None and self.app.rig_recipes is not None
        svc = self.app.rig_recipes
        method = self.timed(case, "draft", lambda: self.method_for(case))
        if method is None:
            return
        draft = self.draft_of(method)
        preview = self.timed(case, "generate", lambda: svc.generate(draft))
        if preview is not None:
            case.mesh = mesh_summary(preview)
            base = bases.get(case.cond)
            if case.param is not None and base is not None and base.mesh is not None:
                row = next(r for r in PARAMS if r["path"] == case.param)
                case.unchanged = (case.mesh["fingerprint"] == base.mesh["fingerprint"])
                if not case.unchanged:
                    case.expect = expectation_checks(row, case.old, case.new, base.mesh, case.mesh)
        if self.args.stage == "mesh":
            return
        recipe = self.timed(case, "confirm", lambda: self.confirm_method(method))
        if recipe is None:
            return
        case.recipe_id, case.recipe_hash = recipe.recipe_id, recipe.recipe_hash
        case.deck = self.timed(case, "deck", lambda: self.build_deck(recipe, f"sweep/decks/{case.key}"))

    def chit_case(self, recipe: Any, case_id: str) -> Any:
        """확정본 방법 조건의 케이스(저장 안 함): 방향 = 방법 side, 하중 = CASE_LOAD, 그 확정본에 연결."""
        assert self.app is not None and self.app.recipe_links is not None
        ps = self.app.project_service
        spec = self.app.recipe_links.case_for_condition("rig", recipe.method_id, case_id,
                                                        ps.specimen_for(PACKAGE_ID))
        return dataclasses.replace(spec, orientation=recipe.chit.side, load=CASE_LOAD,
                                   test_recipe_id=recipe.recipe_id, test_recipe_hash=recipe.recipe_hash)

    def eval_request(self, recipe: Any, case_id: str, solver_ref: str, workdir: str) -> Any:
        assert self.app is not None and self.app.profile_catalog is not None
        m = self.app.project_service.load()
        pkg = m.package(PACKAGE_ID)
        builder = ModelBuilder(self.app.registry, pkg, self.app.profile_catalog.mesh(MESH_ID),  # type: ignore[attr-defined]
                               {recipe.recipe_hash: recipe})
        built = builder.build(self.chit_case(recipe, case_id))
        material = self.app.registry.get("material", "plastic_erosion@1").resolve(m.baseline)  # type: ignore[attr-defined]
        ctx = card_context_for(base_card_context(solver_ref, pkg), recipe)
        return EvalRequest(f"sweep.{case_id}", built, material, ctx, WorkspaceRef(workdir))

    def build_deck(self, recipe: Any, workdir: str) -> dict[str, Any]:
        """LS-DYNA 덱(main·rig_fixed·model·case·material)을 프로젝트 안 `workdir`에 쓴다(실행 없음)."""
        assert self.app is not None
        prof = ExecutionProfile(profile_id="sweep_deck_only", solver_ref=DECK_SOLVER, executor="local_process")
        comps = self.app.registry.get("solver", DECK_SOLVER).components(prof)  # type: ignore[attr-defined]
        req = self.eval_request(recipe, "sw_deck", DECK_SOLVER, workdir)
        deck = comps.deck_builder.build(simulation_case(req), req.model.setup.output_request, req.workspace)
        files = []
        for ref in (deck.main,) + tuple(deck.includes):
            p = self.project.joinpath(*ref.path.split("/"))
            files.append({"name": p.name, "rel": ref.path, "path": str(p), "bytes": p.stat().st_size,
                          "sha256": ref.sha256})
        snap = self.project.joinpath(*snapshot_dir(recipe.recipe_id, recipe.recipe_hash).split("/"))
        return {"files": files, "fingerprint": deck.fingerprint, "snapshot": str(snap),
                "model_k_sha256": recipe.model_sha256, "rig_fixed_sha256": recipe.rig_fixed_sha256}

    # ---------------------------------------------------------------- run 단계
    def profile(self) -> Any:
        assert self.app is not None and self.app.profile_catalog is not None
        prof = self.app.profile_catalog.execution(self.args.profile)
        if self.args.timeout_s:
            prof = dataclasses.replace(prof, job_timeout_s=float(self.args.timeout_s))
        return prof

    def run_one(self, case: Case) -> None:
        """기준 케이스 1건을 선택 프로필로 1회 평가(덱 → 제출 → 끝까지 대기 → 판독)."""
        assert self.app is not None and case.recipe_hash is not None
        app = self.app
        prof = self.profile()
        recipe = app.rig_recipes.confirmed(case.recipe_id, case.recipe_hash)  # type: ignore[union-attr,arg-type]
        comps = app.registry.get("solver", prof.solver_ref).components(prof)  # type: ignore[attr-defined]
        workdir = f"sweep/runs/{case.key}/attempt-0001"
        req = self.eval_request(recipe, f"sw_{case.cond.replace('-', '_')}", prof.solver_ref,
                                f"sweep/runs/{case.key}")
        sc = simulation_case(req)
        wd = WorkspaceRef(workdir)
        deck = comps.deck_builder.build(sc, req.model.setup.output_request, wd)
        timeout = float(self.args.timeout_s or prof.job_timeout_s)
        spec = JobSpec(req.job_id, wd, deck, prof.ncpu, prof.memory, timeout, sc.input_fingerprint())
        t0 = _now()
        handle = comps.executor.submit(spec)
        status = comps.executor.poll(handle)
        timed_out = False
        while status.state in (JobState.RUNNING, JobState.STARTING, JobState.QUEUED, JobState.WAITING_LICENSE):
            if _now() - t0 > timeout:
                timed_out = True
                comps.executor.cancel(handle)
                status = comps.executor.poll(handle)
                break
            time.sleep(max(0.05, float(prof.poll_interval_s)))
            status = comps.executor.poll(handle)
        wdir = self.project.joinpath(*workdir.split("/"))
        r: dict[str, Any] = {"profile": prof.profile_id, "solver_ref": prof.solver_ref,
                             "state": str(status.state), "exit_code": status.exit_code,
                             "error_code": str(status.error_code) if status.error_code else None,
                             "detail": status.detail, "timed_out": timed_out, "wall_s": round(_now() - t0, 3),
                             "workdir": str(wdir), "ok": False}
        if status.state == JobState.FINISHED:
            try:
                res = comps.reader.read(RawResultRef(req.job_id, wd, ()), deck.output_mapping)
                curve = res.curve(req.model.profile.curve)
                r["termination"] = res.termination
                r["curve"] = req.model.profile.curve
                r["curves"] = [k for k, _ in res.curves]
                if curve is not None and len(curve.y):
                    r["peak_force_n"] = float(np.max(np.abs(curve.y)))
                    r["curve_points"] = int(len(curve.y))
                r["ok"] = res.termination == "normal" and curve is not None and len(curve.y) > 1
            except Exception as e:  # noqa: BLE001
                r["read_error"] = _err(e)
        logs = sorted(p for p in wdir.glob("*") if p.is_file()) if wdir.is_dir() else []
        r["files"] = [p.name for p in logs]
        for name in ("messag", "d3hsp", "stdout.txt", "solver.log", "stderr.txt"):
            p = wdir / name
            if p.is_file():
                r["log_path"] = str(p)
                r["log_tail"] = p.read_text(encoding="utf-8", errors="replace")[-1500:]
                break
        case.run = r

    def model_only(self, bases: list[Case]) -> dict[str, Any]:
        """기준 케이스들을 프로젝트에 추가·연결하고 model_only 실행 1건(같은 프로세스 worker 루프)."""
        assert self.app is not None
        app = self.app
        ps = app.project_service
        ids = []
        for c in bases:
            if c.recipe_hash is None:
                continue
            cid = f"sw_{c.cond.replace('-', '_')}"
            recipe = app.rig_recipes.confirmed(c.recipe_id, c.recipe_hash)  # type: ignore[union-attr,arg-type]
            spec = app.recipe_links.case_for_condition("rig", recipe.method_id, cid, ps.specimen_for(PACKAGE_ID))
            ps.add_case(dataclasses.replace(spec, load=CASE_LOAD))
            app.recipe_links.autolink_new_case(cid)          # 확정 조합 → 그 확정본에 연결
            ids.append(cid)
        if not ids:
            return {"ok": False, "error": {"message": "확정된 기준 케이스 없음"}}
        text = (self.project / "recipes" / "chit_impact.yaml").read_text(encoding="utf-8")
        text = text.replace("cases: [chit_25, chit_32]", f"cases: [{', '.join(ids)}]")
        text = text.replace("id: chit_impact", "id: chit_sweep", 1)
        ps.save_recipe("recipes/chit_sweep.yaml", text)
        out: dict[str, Any] = {"cases": ids, "profile": self.args.profile}
        t0 = _now()
        run_id = app.run_service.submit(RunRequest("model_only", "recipes/chit_sweep.yaml",
                                                   profile_id=self.args.profile))
        out["run_id"] = str(run_id)
        box: dict[str, Any] = {}

        def work() -> None:
            try:
                box["ran"] = app.worker.run_once()
            except Exception as e:  # noqa: BLE001
                box["error"] = _err(e)

        th = threading.Thread(target=work, daemon=True)
        th.start()
        th.join(float(self.args.timeout_s or 600))
        st = app.run_service.status(run_id)
        out.update(status=str(st.status), wall_s=round(_now() - t0, 3), timed_out=th.is_alive())
        if "error" in box:
            out["error"] = box["error"]
        models = self.project / "runs" / str(run_id) / "models"
        out["models"] = sorted(p.name for p in models.iterdir() if p.is_dir()) if models.is_dir() else []
        out["ok"] = (not th.is_alive()) and "error" not in box and str(st.status) in ("succeeded",)
        return out

    # ---------------------------------------------------------------- 추가 점검
    def determinism(self, base: Case) -> dict[str, Any]:
        """(a) 같은 입력 두 번: 메쉬 지문, (deck 이상) 다른 recipe_id로 재확정한 해시·model.k sha, 덱 바이트."""
        assert self.app is not None and self.app.rig_recipes is not None
        svc = self.app.rig_recipes
        m1 = self.method_for(base)
        d1 = self.draft_of(m1)
        p1, p2 = svc.generate(d1), svc.generate(d1)
        out: dict[str, Any] = {"case": base.key, "mesh_fingerprint_same": p1.mesh.fingerprint() == p2.mesh.fingerprint()}
        if self.args.stage != "mesh" and base.recipe_hash:
            r2 = self.confirm_method(dataclasses.replace(m1, method_id=f"sw-{base.key}-again"))
            r1 = svc.confirmed(base.recipe_id, base.recipe_hash)  # type: ignore[arg-type]
            out["recipe_hash_same"] = r1.recipe_hash == r2.recipe_hash
            out["model_k_same"] = r1.model_sha256 == r2.model_sha256
            out["rig_fixed_same"] = r1.rig_fixed_sha256 == r2.rig_fixed_sha256
            try:
                da = self.build_deck(r1, f"sweep/determinism/{base.key}-a")
                db = self.build_deck(r1, f"sweep/determinism/{base.key}-b")
            except Exception as e:  # noqa: BLE001 - 덱을 못 만드는 경우(메쉬 없는 시험기 등)는 케이스 finding에 이미 있다
                out["deck_error"] = _err_short(_err(e))
            else:
                diff = [fa["name"] for fa, fb in zip(da["files"], db["files"]) if fa["sha256"] != fb["sha256"]]
                out["deck_bytes_same"] = not diff
                out["deck_diff_files"] = diff
        return out

    def collect_findings(self, det: dict[str, Any] | None) -> None:
        if det is not None:
            bad = [k for k, v in det.items() if k.endswith("_same") and v is False]
            if bad:
                self.finding("determinism", "error", f"{det['case']}: 같은 입력인데 다름: {', '.join(bad)}"
                             + (f" (덱 파일 {', '.join(det.get('deck_diff_files') or [])})"
                                if det.get("deck_diff_files") else ""))
        for c in self.cases:
            for st, s in c.stages.items():
                if not s.get("ok"):
                    self.finding("stage_failed", "error", f"{c.key} [{c.label}] {st} 실패: {_err_short(s.get('error'))}",
                                 case=c.key)
            if c.unchanged:
                self.finding("no_effect", "warning",
                             f"{c.key} [{c.label}]: 파라미터를 바꿨는데 메쉬(절점·요소)가 기준과 완전히 같다", case=c.key)
            for e in c.expect:
                if not e["ok"]:
                    if e["kind"] == "elements":
                        msg = f"{e['part']} 요소 수가 안 바뀜({e.get('base')})" if "base" in e else f"{e['part']}: {e.get('note')}"
                    elif "expected_delta" in e:
                        msg = (f"{e['part']} {e['axis']} {e['kind']} 기대 변화 {e['expected_delta']:+.6g} mm, "
                               f"실제 {e['got_delta']:+.6g} mm")
                    else:
                        msg = f"{e['part']}: {e.get('note')}"
                    self.finding("geometry_mismatch", "warning", f"{c.key} [{c.label}]: {msg}", case=c.key)
            if c.mesh is not None:
                for ch in c.mesh["checks"]:
                    if not ch["passed"]:
                        self.finding("check_failed", "error",
                                     f"{c.key} [{c.label}]: 검사 {ch['name']} 실패 (값 {ch['value']}, 한도 {ch['limit']})",
                                     case=c.key)
            if c.run is not None and not c.run.get("ok"):
                self.finding("run_failed", "error",
                             f"{c.key}: 실행 실패 state={c.run.get('state')} exit={c.run.get('exit_code')} "
                             f"timeout={c.run.get('timed_out')} {c.run.get('error_code') or ''} "
                             f"{_err_short(c.run.get('read_error'))}", case=c.key)
        # (e) 제외된 카드 목록(확정본 rig_fixed.json) — 설계상 정상 동작이라 info
        dropped = self.extra.get("rig_fixed_dropped")
        if dropped:
            kinds: dict[str, int] = {}
            for k, _, _ in dropped:
                kinds[k] = kinds.get(k, 0) + 1
            self.finding("rig_fixed_dropped", "info", "rig_fixed.k 작성 때 제외된 카드: "
                         + ", ".join(f"{k} {n}개" for k, n in sorted(kinds.items())))
        mo = self.extra.get("model_only")
        if mo is not None and not mo.get("ok"):
            self.finding("model_only_failed", "error",
                         f"model_only 실행 실패: status={mo.get('status')} timeout={mo.get('timed_out')} "
                         f"{_err_short(mo.get('error'))}")

    def read_dropped(self) -> None:
        c = next((c for c in self.cases if c.recipe_hash), None)
        if c is None:
            return
        p = self.project.joinpath(*snapshot_dir(c.recipe_id, c.recipe_hash).split("/")) / "rig_fixed.json"  # type: ignore[arg-type]
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            self.extra["rig_fixed_dropped"] = [list(x) for x in data.get("dropped", [])]
            self.extra["rig_fixed_kept_parts"] = data.get("kept_parts")

    # ---------------------------------------------------------------- 주 흐름
    def main(self) -> int:
        t_all = _now()
        self.log(f"[setup] 프로젝트 생성: {self.project}")
        self.setup()
        self.plan()
        n = len(self.cases)
        self.log(f"[plan] 케이스 {n}개 (조건 {len(self.args.conditions)}, 단계 {self.args.stage}, "
                 f"건너뜀 {len(self.skipped)})")
        if self.args.stage != "mesh":   # 확정 스냅샷 model.k + 덱 사본 model.k (대역 시험기·기본 메쉬 기준 약 11 MB씩)
            self.log(f"[plan] 디스크 약 {n * 25} MB 예상(케이스당 약 25 MB, 메쉬가 잘면 더 큼)")
        bases: dict[str, Case] = {}
        for i, c in enumerate(self.cases, 1):
            t = _now()
            self.run_case(c, bases)
            if c.param is None:
                bases[c.cond] = c
            ms = c.mesh
            info = f"elems={ms['n_elements']} sj={ms['min_scaled_jacobian']:.3f}" if ms else ""
            self.log(f"[{i:3d}/{n}] {c.key:16s} {c.label:36s} {'OK ' if c.ok() else 'FAIL'} "
                     f"{_now() - t:5.1f}s {info} {'(변화 없음)' if c.unchanged else ''}".rstrip())
        if self.args.stage == "run":
            for c in bases.values():
                if c.recipe_hash is None:
                    continue
                self.log(f"[run] {c.key} 프로필 {self.args.profile} 평가 1회")
                t = _now()
                try:
                    self.run_one(c)
                except Exception as e:  # noqa: BLE001
                    c.run = {"ok": False, "error": _err(e), "state": "error"}
                    c.run["read_error"] = c.run["error"]
                r = c.run or {}
                self.log(f"[run] {c.key} {r.get('state')} peak={r.get('peak_force_n')} "
                         f"points={r.get('curve_points')} {_now() - t:.1f}s")
            self.log("[run] model_only 실행 1건(기준 케이스 전부)")
            try:
                self.extra["model_only"] = self.model_only(list(bases.values()))
            except Exception as e:  # noqa: BLE001
                self.extra["model_only"] = {"ok": False, "error": _err(e)}
            self.log(f"[run] model_only {self.extra['model_only'].get('status')}")
        det = None
        first = next(iter(bases.values()), None)
        if first is not None and first.stages.get("generate", {}).get("ok"):
            self.log(f"[check] 결정성: {first.key}")
            try:
                det = self.determinism(first)
            except Exception as e:  # noqa: BLE001
                det = {"case": first.key, "error": _err(e)}
                self.finding("determinism", "error", f"결정성 점검 중 오류: {_err_short(det['error'])}")
            self.extra["determinism"] = det
        self.read_dropped()
        self.collect_findings(det)
        self.extra["total_s"] = round(_now() - t_all, 2)
        md = self.write_reports()
        self.log(f"[done] {md}")
        bad_cases = [c for c in self.cases if not c.ok()]
        serious = [f for f in self.findings if f["severity"] in ("warning", "error")]
        return 1 if bad_cases or serious else 0

    # ---------------------------------------------------------------- 보고서
    def env(self) -> dict[str, Any]:
        try:
            from importlib.metadata import version
            pkg_version = version("ap-pkg-matfit")
        except Exception:  # noqa: BLE001
            pkg_version = "unknown"
        try:
            commit = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=ROOT, capture_output=True,
                                    text=True, timeout=10).stdout.strip() or "unknown"
            dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True,
                                   timeout=10).stdout.strip() != ""
        except Exception:  # noqa: BLE001
            commit, dirty = "unknown", False
        return {"os": platform.platform(), "python": sys.version.split()[0], "package_version": pkg_version,
                "git_commit": commit + (" (수정 있음)" if dirty else ""), "profile": self.args.profile,
                "stage": self.args.stage, "quick": bool(self.args.quick), "conditions": list(self.args.conditions),
                "started": self.extra.get("started")}

    def write_reports(self) -> Path:
        env = self.env()
        report = {
            "env": env, "args": vars(self.args) | {"rig": self.args.rig},
            "params_table": PARAMS, "skipped": self.skipped,
            "cases": [_jsonable(dataclasses.asdict(c)) for c in self.cases],
            "findings": self.findings, "extra": _jsonable(self.extra),
            "summary": self.summary(),
        }
        (self.out / "report.json").write_text(json.dumps(_jsonable(report), ensure_ascii=False, indent=1),
                                              encoding="utf-8")
        md = self.out / "report.md"
        md.write_text(self.markdown(env), encoding="utf-8")
        return md

    def summary(self) -> dict[str, Any]:
        ok = sum(1 for c in self.cases if c.ok())
        sev: dict[str, int] = {}
        for f in self.findings:
            sev[f["severity"]] = sev.get(f["severity"], 0) + 1
        return {"cases": len(self.cases), "passed": ok, "failed": len(self.cases) - ok, "findings": sev,
                "total_s": self.extra.get("total_s")}

    def markdown(self, env: dict[str, Any]) -> str:
        s = self.summary()
        rig = self.extra.get("rig", {})
        L: list[str] = []
        L.append("# CHIT 스윕 보고서\n")
        L.append(f"- 결과: 케이스 {s['cases']}개, 통과 {s['passed']}, 실패 {s['failed']}, "
                 f"finding {', '.join(f'{k} {v}' for k, v in sorted(s['findings'].items())) or '없음'}, "
                 f"총 {s['total_s']} s")
        L.append(f"- 단계 `{env['stage']}`{' (quick)' if env['quick'] else ''}, 조건 {', '.join(env['conditions'])}, "
                 f"프로필 `{env['profile']}`")
        L.append(f"- 환경: {env['os']}, Python {env['python']}, ap-pkg-matfit {env['package_version']}, "
                 f"git {env['git_commit']}")
        parts = rig.get("parts", [])
        roles: dict[str, int] = {}
        for p in parts:
            roles[str(p.get("role"))] = roles.get(str(p.get("role")), 0) + 1
        L.append(f"- 시험기: `{rig.get('file_name')}` {rig.get('size_bytes')} B, sha256 {rig.get('sha12')}…, "
                 f"{'대역' if rig.get('standin') else '사용자'} 시험기, 메쉬 {'있음' if rig.get('has_mesh') else '없음'}, "
                 f"파트 {len(parts)}개 (" + ", ".join(f"{k} {v}" for k, v in sorted(roles.items())) + ")")
        L.append("  - 파트: " + ", ".join(f"{p['name']}({p['role']}, 요소 {p['n_elements']})" for p in parts))
        L.append("")
        L.append("## 결과 표\n")
        run_cols = self.args.stage == "run"
        hdr = "| 케이스 | 변형 | 생성 | 확정 | 덱 | " + ("실행 | " if run_cols else "") + \
            "요소 | 절점 | 최소 SJ | 최대 AR | 검사 실패 | 기대 변화 | 덱 KB | 시간 s |"
        L.append(hdr)
        L.append("|" + "---|" * (hdr.count("|") - 1))

        def mark(c: Case, st: str) -> str:
            s_ = c.stages.get(st)
            return "-" if s_ is None else ("O" if s_["ok"] else "X")

        for c in self.cases:
            m = c.mesh
            fails = ",".join(ch["name"] for ch in m["checks"] if not ch["passed"]) if m else ""
            exp = "-" if not c.expect else ("O" if all(e["ok"] for e in c.expect) else "X")
            if c.unchanged:
                exp = "변화 없음"
            tsum = sum(v.get("s", 0) for v in c.stages.values())
            row = f"| {c.key} | {c.label} | {mark(c, 'generate')} | {mark(c, 'confirm')} | {mark(c, 'deck')} | "
            if run_cols:
                r = c.run
                row += ("-" if r is None else ("O" if r.get("ok") else "X")) + " | "
            row += (f"{m['n_elements']} | {m['n_nodes']} | {m['min_scaled_jacobian']:.3f} | "
                    f"{m['max_aspect_ratio']:.2f} | " if m else "- | - | - | - | ")
            kb = f"{sum(f['bytes'] for f in c.deck['files']) / 1024:.0f}" if c.deck else "-"
            row += f"{fails or '-'} | {exp} | {kb} | {tsum:.1f} |"
            L.append(row)
        if run_cols:
            L.append("\n## 실행(기준 케이스)\n")
            L.append("| 케이스 | 상태 | 종료 코드 | 피크 하중 N | 곡선 점 | 시간 s | 시간 초과 |")
            L.append("|---|---|---|---|---|---|---|")
            for c in self.cases:
                if c.run is None:
                    continue
                r = c.run
                pk = r.get("peak_force_n")
                L.append(f"| {c.key} | {r.get('state')} | {r.get('exit_code')} | "
                         f"{'-' if pk is None else f'{pk:.4g}'} | {r.get('curve_points', '-')} | "
                         f"{r.get('wall_s', '-')} | {r.get('timed_out', '-')} |")
            mo = self.extra.get("model_only") or {}
            L.append(f"\nmodel_only 실행: status `{mo.get('status')}`, 케이스 {', '.join(mo.get('cases', []))}, "
                     f"모델 {len(mo.get('models', []))}개, {mo.get('wall_s')} s")
        if self.skipped:
            L.append("\n## 건너뛴 파라미터\n")
            for sk in self.skipped:
                L.append(f"- {sk['cond']}: `{sk['param']}` — {sk['reason']}")
        det = self.extra.get("determinism")
        if det:
            L.append("\n## 결정성(기준 1건)\n")
            L.append("- " + ", ".join(f"{k}={v}" for k, v in det.items() if k.endswith("_same")) + f" ({det.get('case')})")
        L.append("\n## Findings\n")
        if not self.findings:
            L.append("없음")
        order = {"error": 0, "warning": 1, "info": 2}
        for f in sorted(self.findings, key=lambda f: order.get(f["severity"], 3)):
            L.append(f"- **{f['severity']}** `{f['kind']}` {f['message']}")
        L.append("\n## 파라미터 표(기준 대비)\n")
        L.append("| 필드 | 작게 | 크게 | 하중 | 면 | quick |")
        L.append("|---|---|---|---|---|---|")
        for r in PARAMS:
            L.append(f"| `{r['path']}` | {_level_label(r['lo'])} | {_level_label(r['hi'])} | "
                     f"{'/'.join(r['applies'])} | {'/'.join(r.get('sides') or ('front', 'rear'))} | "
                     f"{'O' if r.get('quick') else ''} |")
        L.append("\n절대값·검사 상세·덱 경로·traceback은 `report.json` 참조.\n")
        return "\n".join(L)


# ====================================================================== 진입점

def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="CHIT 모델링 점검 스윕(4조건 × 파라미터 변화)")
    ap.add_argument("--work", required=True, help="결과 폴더(하위에 타임스탬프 폴더를 만든다)")
    ap.add_argument("--force", action="store_true", help="--work가 비어 있지 않아도 진행(삭제는 하지 않음)")
    ap.add_argument("--rig", help="시험기 .k (생략하면 내장 대역 시험기)")
    ap.add_argument("--profile", default="mock_test", help="실행 프로필 ID (기본 mock_test)")
    ap.add_argument("--stage", choices=("mesh", "deck", "run"), default="mesh")
    ap.add_argument("--conditions", default=",".join(CONDITIONS),
                    help=f"쉼표 구분: {','.join(CONDITIONS)} (기본 전부)")
    ap.add_argument("--quick", action="store_true", help="파라미터 변화를 조건당 2개로 축소")
    ap.add_argument("--timeout-s", type=float, default=None, help="run 단계 해석 1건 대기 한도(초)")
    a = ap.parse_args(argv)
    conds = [c.strip() for c in a.conditions.split(",") if c.strip()]
    bad = [c for c in conds if c not in CONDITIONS]
    if bad or not conds:
        ap.error(f"알 수 없는 조건: {bad} (가능: {', '.join(CONDITIONS)})")
    a.conditions = conds
    return a


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001
        pass
    args = parse(argv)
    try:
        work = Path(args.work)
        if work.exists() and any(work.iterdir()) and not args.force:
            print(f"--work 폴더가 이미 있고 비어 있지 않다: {work} (--force면 그 아래 새 타임스탬프 폴더에 쓴다)",
                  file=sys.stderr)
            return 2
        if args.rig and not Path(args.rig).is_file():
            print(f"--rig 파일 없음: {args.rig}", file=sys.stderr)
            return 2
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = work / stamp
        k = 1
        while out.exists():
            k += 1
            out = work / f"{stamp}-{k}"
        out.mkdir(parents=True)
        sweep = Sweep(args, out)
        sweep.extra["started"] = datetime.now().isoformat(timespec="seconds")
        return sweep.main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
