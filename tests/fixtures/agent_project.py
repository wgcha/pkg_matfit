"""단계 20 A2 P4 시험 도우미: 에이전트 호스트(tmp 사용자 설정 폴더) + 작업 공간 하나 + 전체 도구 묶음(`build_toolset()`)
으로 도구를 부르는 `AgentWorld`, 그리고 굽힘 템플릿(`bending_3point`) 케이스의 합성 시험 CSV(Mock 참값 곡선).

- `agent_world(tmp_path, monkeypatch, ...)`: `make_project`로 만든 Mock 프로젝트를 호스트로 열어 둔 작업 공간(세션 시작
  때 연 프로젝트 = epoch 0이라 `world.hash()`를 기대 해시로 바로 쓴다). `project=False`면 프로젝트 없이 시작.
- `world.ok/err/call(name, args, mode=, session_id=)`: 결과 봉투 크기(§3 ≤ 8 KiB + 여유)를 함께 확인한다.
- `bend_csvs(folder, ...)`: 템플릿 케이스(받침·압자 steel 포함) 그대로 Mock 응답 참값 곡선을 계산해 반복 CSV를 쓴다
  (머리글 `Stroke (mm),Load (N)` — `data_preview_table`이 추천 매핑을 찾는 형식). 재료 값은 `make_project.TRUE_PARAMS`
  (시험용 합성 값)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, ToolRegistry, dumps
from ap_pkg_matfit.agent.spec import Mode, ToolContext
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.workspace import AgentWorkspace
from ap_pkg_matfit.application.project_templates import list_templates
from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.agent_host import SESSION_ID, HostFixture, make_host
from tests.fixtures.make_project import TRUE_PARAMS, ProjectFixture, make_project, truth_curve

REG = build_toolset()
STATIC_TRUTH_KEYS = ("die.static_e", "emc.static_e")


def audit_lines(root: Path | str) -> list[dict[str, Any]]:
    p = Path(root).joinpath(*AUDIT_REL.split("/"))
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


@dataclass
class AgentWorld:
    hf: HostFixture
    ws: AgentWorkspace
    fx: ProjectFixture | None = None
    reg: ToolRegistry = field(default=REG)
    _ctxs: dict[tuple[Mode, str], ToolContext] = field(default_factory=dict, repr=False)

    @property
    def app(self) -> Any:
        return self.ws.require()

    @property
    def root(self) -> Path:
        return Path(self.app.project_root)

    @property
    def settings_dir(self) -> Path:
        return self.hf.settings_dir

    def ctx(self, mode: Mode = Mode.OPERATE, session_id: str = SESSION_ID) -> ToolContext:
        """(모드, 세션)마다 같은 문맥 — 세션 안 호출 순번(감사 seq)이 이어진다."""
        key = (Mode(mode), session_id)
        if key not in self._ctxs:
            self._ctxs[key] = self.hf.ctx(mode=mode, session_id=session_id, workspace=self.ws)
        return self._ctxs[key]

    def call(self, name: str, args: Mapping[str, Any] | None = None, *, mode: Mode = Mode.OPERATE,
             session_id: str = SESSION_ID, ctx: ToolContext | None = None) -> dict[str, Any]:
        env = self.reg.call(ctx or self.ctx(mode, session_id), name, dict(args or {}))
        assert len(dumps(env).encode("utf-8")) <= MAX_RESULT_BYTES + 400, name
        return env

    def ok(self, name: str, args: Mapping[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
        env = self.call(name, args, **kw)
        assert env["ok"], (name, env.get("error"))
        return env["data"]

    def err(self, name: str, args: Mapping[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
        env = self.call(name, args, **kw)
        assert not env["ok"], (name, env.get("data"))
        return env["error"]

    def hash(self) -> str:
        return self.app.project_service.manifest_hash()

    def audit(self, root: Path | str | None = None) -> list[dict[str, Any]]:
        return audit_lines(self.root if root is None else root)

    def end_line(self, tool: str, root: Path | str | None = None) -> dict[str, Any]:
        return [r for r in self.audit(root) if r["tool"] == tool and r.get("phase") == "end"][-1]

    def run_once(self) -> str | None:
        return self.app.worker.run_once()

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / run_id

    def agent_json(self, run_id: str) -> dict[str, Any] | None:
        p = self.run_dir(run_id) / "agent.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def agent_world(tmp_path: Path, monkeypatch: Any, *, policy: Mapping[str, Any] | None = None, project: bool = True,
                folder: str = "a", **project_kw: Any) -> AgentWorld:
    """tmp 사용자 설정 폴더의 호스트 + (기본) `make_project(tmp_path / folder, **project_kw)`를 연 작업 공간."""
    hf = make_host(tmp_path, monkeypatch)
    if policy is not None:
        hf.write_policy(policy)
    if not project:
        return AgentWorld(hf, hf.workspace())
    fx = make_project(Path(tmp_path) / folder, **project_kw)
    app = hf.host.open_project(fx.root)
    return AgentWorld(hf, hf.workspace(app), fx)


def set_gate(fx: ProjectFixture, policy: str = "continue_with_warning") -> None:
    """굽힘 Stage 게이트 정책을 바꾸고 프로젝트 게이트 프로필이 강성 지표를 늘 실패(사전 승인 경고)로 보게 한다 — 게이트
    결과 `continue_with_warning`(정책 stop이면 `stop`). 사람이 GUI에서 바꾼 것의 대역."""
    from tests.fixtures.make_project import write_config_profile

    p = fx.root / fx.recipe_path
    old = "gate: {policy: stop, profile: bending_qualification_v1}"
    text = p.read_text(encoding="utf-8")
    assert old in text
    p.write_text(text.replace(old, f"gate: {{policy: {policy}, profile: bending_qualification_v1}}"),
                 encoding="utf-8", newline="\n")
    write_config_profile(fx.root, "gates", "bending_qualification_v1",
                         {"required_metrics": ["stiffness"], "max_rel_error_pct": -1.0,
                          "preapproved_warnings": ["METRIC_FAIL"]})


def bend_csvs(folder: Path, scratch: Path, *, template_id: str = "bending_3point",
              true_params: Mapping[str, float] | None = None, scales: Sequence[float] = (0.99, 1.0, 1.01),
              case_ids: Sequence[str] | None = None) -> dict[str, list[Path]]:
    """템플릿 케이스별 반복 CSV(`<folder>/<case>/rNN.csv`). 참값 곡선은 `scratch`에 만든 Mock 프로젝트 App(등록부·메쉬
    카탈로그)으로 계산한다 — 템플릿의 패키지·케이스·기준값 그대로, 정적 키만 참값으로 바꾼다."""
    tpl = next(t for t in list_templates() if t.template_id == template_id)
    truth = dict(TRUE_PARAMS if true_params is None else true_params)
    params = tpl.baseline.merged(ParameterSet.of({k: v for k, v in truth.items() if k in STATIC_TRUTH_KEYS}))
    app = make_project(Path(scratch)).app()
    out: dict[str, list[Path]] = {}
    for case in tpl.cases:
        if case_ids is not None and case.case_id not in case_ids:
            continue
        c = truth_curve(app, tpl.package, case, params)
        files = []
        for i, s in enumerate(scales):
            p = Path(folder) / case.case_id / f"r{i + 1:02d}.csv"
            p.parent.mkdir(parents=True, exist_ok=True)
            rows = [f"Stroke ({c.x_unit}),Load ({c.y_unit})"] + [f"{a:.6g},{b * s:.6g}" for a, b in zip(c.x, c.y)]
            p.write_text("\n".join(rows) + "\n", encoding="utf-8")
            files.append(p)
        out[case.case_id] = files
    return out


__all__ = ["REG", "AgentWorld", "agent_world", "audit_lines", "bend_csvs", "set_gate"]
