"""CLI 진입점 (`matfit`). bootstrap.build_app 결과의 Application 서비스만 호출한다 (stage6 §1)."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping, Sequence

from ap_pkg_matfit import agent_connect
from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.client_config import CLIENT_SPECS, CLIENTS, SERVER_KEY, ClientSpec, server_args
from ap_pkg_matfit.agent.registry import dumps as tool_dumps
from ap_pkg_matfit.agent.spec import (
    RUN_WAIT_HARD_MAX_S, RUN_WAIT_MAX_DEFAULT_S, AgentSession, Mode, ServerSettings, ToolContext,
)
from ap_pkg_matfit.agent.messages import internal_error, mode_ko, tier_ko
from ap_pkg_matfit.agent.toolset import TOOLSETS, build_toolset
from ap_pkg_matfit.agent.workspace import AgentWorkspace
from ap_pkg_matfit.application.agent_policy import load_policy
from ap_pkg_matfit.application.approval_service import ApprovalDecision, make_decision_id
from ap_pkg_matfit.application.bend_plastic_fit import fit_request, table_csv
from ap_pkg_matfit.application.cohesive_check import CHECK_FILE, missing_values
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.migrate_v1 import MigrationProgress, plan_lines, progress_text, result_lines
from ap_pkg_matfit.application.ports import CardMeta, ImportSpec, MaterialQuery
from ap_pkg_matfit.application.project_service import PROJECT_FILE
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, link_for
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant
from ap_pkg_matfit.bootstrap import (
    App, AppOverrides, build_agent_host, build_app, build_cohesive_check, build_knowledge, build_material_cards,
    build_user_settings_reader, build_v1_migration, is_frozen, update_waiting, user_settings_dir,
)
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import BandSpec
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.labels import APPROVAL_KO, MESSAGE_KO, REPORT_STATUS_KO, RUN_STATUS_KO, error_text, label
from ap_pkg_matfit.domain.knowledge.catalog import ESTIMATE_NOTE, LAYER_KO
from ap_pkg_matfit.domain.knowledge.plausibility import GRADE_KO, ROOM_TEMPERATURE_KO, summary_text, verdict_lines
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.scatter import ScatterSpec

EXIT_CODES: Mapping[ErrorCode, int] = {
    ErrorCode.INTERNAL: 1,
    ErrorCode.INVALID_INPUT: 3,
    ErrorCode.MESH_INVALID: 3,
    ErrorCode.KEY_OVERLAP: 3,
    ErrorCode.LOCK_MISMATCH: 3,
    ErrorCode.HASH_MISMATCH: 3,
    ErrorCode.CARD_INVALID: 3,
    ErrorCode.REGISTRY_CONFLICT: 3,
    ErrorCode.NOT_FOUND: 4,
    ErrorCode.OFFLINE_CACHE_MISS: 4,
    ErrorCode.INVALID_STATE: 5,
    ErrorCode.STALE_WORKER: 5,
    ErrorCode.APPROVAL_DENIED: 5,
    ErrorCode.MIGRATION_REQUIRED: 5,
    ErrorCode.CONFLICT: 5,
    ErrorCode.POLICY_DENIED: 5,
    ErrorCode.NEEDS_APPROVAL: 5,
}

_STATUS_EXIT: Mapping[RunStatus, int] = {
    RunStatus.SUCCEEDED: 0,
    RunStatus.COMPLETED_WITH_WARNINGS: 0,
    RunStatus.GATE_BLOCKED: 6,
    RunStatus.FAILED: 7,
    RunStatus.CANCELLED: 7,
}
_NON_TERMINAL_EXIT = 8   # queued·running·waiting_license·interrupted·awaiting_lock


class _Out:
    """사람이 읽는 출력과 `--json`(한 줄 JSON)을 한 곳에서 처리한다."""

    def __init__(self, as_json: bool) -> None:
        self.as_json = as_json

    def emit(self, data: object, text: str | Sequence[str] = "") -> None:
        if self.as_json:
            print(json.dumps(to_jsonable(data), ensure_ascii=False, separators=(",", ":")))
        else:
            lines = [text] if isinstance(text, str) else list(text)
            for ln in lines:
                if ln != "":
                    print(ln)


def _issue_lines(issues: Sequence[Issue]) -> list[str]:
    return [f"{i.path}: {i.message}" for i in issues]


def _err(code: ErrorCode | str, message: str, issues: Sequence[Issue] = ()) -> None:
    print(error_text(code, message), file=sys.stderr)
    for ln in _issue_lines(issues):
        print(ln, file=sys.stderr)


# ------------------------------------------------------------------ 인자 해석 도우미

def _project_root(args: argparse.Namespace) -> Path:
    """`--project`(주지 않으면 None → 현재 폴더)."""
    return Path(args.project if args.project is not None else ".").resolve()


def _rel_recipe(root: Path, arg: str) -> str:
    """CLI 인자(현재 폴더 기준 또는 프로젝트 기준) → 프로젝트 상대 POSIX 경로."""
    p = Path(arg)
    for c in ([p] if p.is_absolute() else [Path.cwd() / p, root / p]):
        try:
            r = c.resolve()
            if r.is_file() and r.is_relative_to(root):
                return PurePosixPath(*r.relative_to(root).parts).as_posix()
        except OSError:
            continue
    if p.is_absolute() or ".." in p.parts:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"계획 파일은 프로젝트 폴더 안에 있어야 합니다: {arg}")
    return PurePosixPath(*p.parts).as_posix()


def _read_json_file(path: str) -> Any:
    p = Path(path)
    if not p.is_file():
        raise MatfitError(ErrorCode.NOT_FOUND, f"파일을 찾을 수 없습니다: {path}")
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"JSON 형식이 맞지 않습니다: {path}: {e}") from e


def _import_spec(data: object) -> ImportSpec:
    if not isinstance(data, dict):
        raise MatfitError(ErrorCode.INVALID_INPUT, "mapping.json은 객체여야 합니다")
    try:
        return ImportSpec(**data)
    except TypeError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"mapping.json 항목이 맞지 않습니다: {e}") from e


def _card_meta(data: object) -> CardMeta:
    if not isinstance(data, dict):
        raise MatfitError(ErrorCode.INVALID_INPUT, "meta.json은 객체여야 합니다")
    missing = [k for k in ("name", "model_ref", "materials", "unit_system") if k not in data]
    if missing or not isinstance(data["materials"], dict):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"meta.json의 필수 항목이 없거나 형식이 맞지 않습니다: {missing or 'materials'}")
    return CardMeta(name=str(data["name"]), model_ref=str(data["model_ref"]),
                    materials=tuple(sorted((str(k), v) for k, v in data["materials"].items())),
                    unit_system=str(data["unit_system"]), source=data.get("source", "local"),
                    source_ref=str(data.get("source_ref", "")), notes=str(data.get("notes", "")))


def _study_spec(data: object) -> DesignStudySpec:
    try:
        d = dict(data)  # type: ignore[call-overload]
        variants = tuple(DesignVariant(str(v["variant_id"]), tuple(v["card_ids"]), str(v.get("label", "")),
                                       None if v.get("package_id") is None else str(v["package_id"]))
                         for v in d["variants"])
        return DesignStudySpec(
            study_id=d["study_id"], test_id=d["test_id"], case_ids=tuple(d["case_ids"]), package_id=d["package_id"],
            mesh_id=d["mesh_id"], variants=variants, metrics=tuple(d["metrics"]),
            objective_id=d.get("objective_id"), profile_id=d.get("profile_id"))
    except (KeyError, TypeError, ValueError) as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"study.json 형식이 맞지 않습니다: {e!r}") from e


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ------------------------------------------------------------------ 명령 구현 (각각 종료 코드 반환)

def _cmd_project_init(args: argparse.Namespace, out: _Out) -> int:
    root = _project_root(args)
    root.mkdir(parents=True, exist_ok=True)
    m = build_app(root, args.profile).project_service.init_project(args.id, args.name)
    out.emit({"project_id": m.project_id, "name": m.name, "root": str(root)}, f"프로젝트 생성: {m.project_id} ({root})")
    return 0


_CANCEL_EXIT = 130  # Ctrl+C로 취소한 변환(convert-v1 전용)


def _convert_progress(as_json: bool) -> Callable[[MigrationProgress], None]:
    """단계가 바뀔 때와 복사 10%마다 stderr에 한 줄(--json이면 없음)."""
    state: dict[str, Any] = {"phase": None, "step": -1}

    def cb(p: MigrationProgress) -> None:
        if as_json:
            return
        if p.phase != state["phase"]:
            state["phase"], state["step"] = p.phase, -1
            if p.phase != "copy":
                print(progress_text(p), file=sys.stderr)
                return
        if p.phase == "copy":
            step = 10 * p.done // p.total if p.total else 10
            if step > state["step"]:
                state["step"] = step
                print(f"{progress_text(p)} ({step * 10}%)", file=sys.stderr)
    return cb


def _cmd_project_convert_v1(args: argparse.Namespace, out: _Out) -> int:
    """v1 프로젝트 → v2 복사본(단계 18 D3 §6.4). 원본은 읽기만 한다."""
    src = _project_root(args)
    dest = Path(args.dest).resolve() if args.dest else None
    hardlink = not args.no_hardlink
    mig = build_v1_migration()
    try:
        plan = mig.plan(src, dest, hardlink=hardlink)
        if args.dry_run:
            text = [f"원본: {plan.src}", f"복사본: {plan.dest}", *plan_lines(plan, hardlink)]
            if plan.dest_exists:
                text.append(f"대상 폴더가 이미 있습니다 — 제안 {plan.suggestion}")
            text += [f"막음: {b}" for b in plan.blockers] + [f"경고: {w}" for w in plan.warnings]
            out.emit({"plan": plan}, text)
            return 0 if plan.ok else EXIT_CODES[ErrorCode.INVALID_STATE]
        cancel = threading.Event()
        try:
            old = signal.signal(signal.SIGINT, lambda *_: cancel.set())
        except ValueError:  # 주 스레드가 아니면(시험) 신호를 못 건다
            old = None
        try:
            result = mig.convert(src, plan.dest, hardlink=hardlink, progress=_convert_progress(out.as_json),
                                 cancel=cancel.is_set)
        finally:
            if old is not None:
                signal.signal(signal.SIGINT, old)
    except MatfitError as e:
        _err(e.code, e.message, e.issues)
        for k, v in e.detail:
            print(f"{k}: {v}", file=sys.stderr)
        return _CANCEL_EXIT if e.code is ErrorCode.CANCELLED else EXIT_CODES.get(e.code, 1)
    out.emit({"result": result}, [*result_lines(result, plan.methods), *(f"경고: {w}" for w in result.warnings)])
    return 0


def _cmd_data_import(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    spec = _import_spec(_read_json_file(args.mapping))
    qc_values: list[float] = []
    if args.qc_values:
        try:
            qc_values = [float(v) for v in args.qc_values.split(",") if v.strip()]
        except ValueError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"--qc-values 형식이 맞지 않습니다: {e}") from e
    obs = app.project_service.import_dataset([Path(f) for f in args.files], spec, args.case, BandSpec(),
                                             args.qc_group, qc_values)
    ps = app.project_service
    warnings = [*ps.last_data_notes, *([f"하중을 데이터에 맞추지 못했습니다: {ps.last_load_gap}"] if ps.last_load_gap else [])]
    out.emit({"case_id": args.case, "files": len(args.files), "observation": obs, **({"warnings": warnings} if warnings else {})},
             [f"데이터 가져오기 완료: 케이스 {args.case}, 파일 {len(args.files)}개", *(f"경고: {w}" for w in warnings)])
    return 0


def _cmd_data_scatter(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    try:
        qs = tuple(float(v) for v in args.quantiles.split(",") if v.strip())
    except ValueError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"--quantiles 형식이 맞지 않습니다: {e}") from e
    excl = tuple(v.strip() for v in (args.exclude or "").split(",") if v.strip())
    spec = ScatterSpec(quantiles=qs, family=args.family, exclude=excl)
    svc = app.scatter
    if args.make_cases:
        report, made = svc.make_representative_cases(args.case, spec)
    else:
        report, made = svc.analyze(args.case, spec), ()
    r = report.result
    best = {f.name: f.best.family for f in r.fits}
    lines = [f"산포 분석: 케이스 {args.case}, 시편 {len(r.replicates)}개, 저장 {report.rel_dir}"]
    lines += [f"  {f.name}: {f.best.family}, 평균 {f.mean:.4g}, CoV {f.cov_pct:.2f}%" for f in r.fits]
    lines += [f"  {rep.curve.label}: " + ", ".join(f"{k}={v:.4g}" for k, v in rep.features)
              for rep in r.representatives]
    if made:
        lines.append("대표 케이스: " + ", ".join(made))
    out.emit({"case_id": args.case, "analysis_id": report.analysis_id, "dir": report.rel_dir,
              "n": len(r.replicates), "best": best, "cases": list(made),
              "representatives": [{"tag": rep.curve.label, **dict(rep.features)} for rep in r.representatives]},
             "\n".join(lines))
    return 0


def _cmd_recipe_validate(args: argparse.Namespace, out: _Out) -> int:
    root = _project_root(args)
    app = build_app(root, args.profile)
    issues = [i for i in app.run_service.validate_recipe(_rel_recipe(root, args.recipe), args.profile)]
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        if args.json:
            out.emit({"valid": False, "issues": issues})
        missing = all(i.code == ErrorCode.NOT_FOUND and i.path == "recipe" for i in errors)
        code = ErrorCode.NOT_FOUND if missing else ErrorCode.INVALID_INPUT
        _err(code, "계획 파일 검사 실패", issues)
        return EXIT_CODES[code]
    out.emit({"valid": True, "issues": issues}, ["계획 파일 검사 통과"] + _issue_lines(issues))
    return 0


def _refresh_data_loads(app: App, req: RunRequest) -> tuple[str, ...]:
    """하중을 시험 데이터의 끝 변위로 정하는 케이스(테이프)만 실행 전에 하중을 다시 맞춘다(화면·에이전트와 같게): 판의 재료 값을
    고치면 진동 주기가 바뀐다. 굽힘·소형충격 케이스는 저장한 하중 그대로다. 그런 케이스가 없으면 아무것도 하지 않는다."""
    auto = {c.case_id for c in app.project_service.load().cases if (lk := link_for(c)) is not None and lk.auto_velocity}
    if not auto:
        return ()
    plan, _, _ = app.run_service.compile_plan(req.recipe_path, req.profile_id, req.case_ids, req.mode,  # type: ignore[arg-type]
                                              req.lsdyna_verify)
    return app.project_service.refresh_auto_end_times([c.case_id for st in plan.stages for c in st.cases if c.case_id in auto])


def _cmd_run_submit(args: argparse.Namespace, out: _Out) -> int:
    root = _project_root(args)
    app = build_app(root, args.profile)
    cases = tuple(c for c in (args.cases or "").split(",") if c)
    req = RunRequest("model_only" if args.model_only else "recipe", _rel_recipe(root, args.recipe),
                     profile_id=args.profile, case_ids=cases,
                     lsdyna_verify=not getattr(args, "no_lsdyna_verify", False))
    _refresh_data_loads(app, req)
    run_id = app.run_service.submit(req)
    if args.start_worker:
        app.run_service.ensure_worker()
    out.emit({"run_id": str(run_id)}, str(run_id))
    return 0


def _summary_text(s: Any) -> list[str]:
    planned = "?" if s.planned_count is None else s.planned_count
    status, approval = str(s.status), str(s.approval_state)
    return [f"실행 ID: {s.run_id}", f"상태: {label(RUN_STATUS_KO, status)} ({status})",
            f"승인: {label(APPROVAL_KO, approval)} ({approval})",
            f"단계: {s.stage_id or '-'}", f"진행: {s.done_count}/{planned}", f"마지막 기록 번호: {s.last_seq}",
            f"오류 코드: {s.error_code or '-'}", f"갱신 시각: {s.updated_utc}"]


def _cmd_run_status(args: argparse.Namespace, out: _Out) -> int:
    s = build_app(_project_root(args), args.profile).run_service.status(args.run_id)  # type: ignore[arg-type]
    out.emit(s, _summary_text(s))
    return _STATUS_EXIT.get(RunStatus(s.status), _NON_TERMINAL_EXIT)


def _cmd_run_events(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    for e in app.run_service.events(args.run_id, args.after):  # type: ignore[arg-type]
        planned = "?" if e.planned_count is None else e.planned_count
        code = str(e.message_code)
        out.emit(e, f"{e.seq} {e.time_utc} {e.state} {label(MESSAGE_KO, code)}({code}) 단계={e.stage_id or '-'} "
                    f"해석={e.job_id or '-'} {e.done_count}/{planned} {e.detail}".rstrip())
    return 0


def _cmd_run_cancel(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    app.run_service.cancel(args.run_id)  # type: ignore[arg-type]
    out.emit({"run_id": args.run_id, "cancel_requested": True}, f"취소 요청: {args.run_id}")
    return 0


def _cmd_run_resume(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    app.run_service.resume(args.run_id)  # type: ignore[arg-type]
    out.emit({"run_id": args.run_id, "requeued": True}, f"재개 요청: {args.run_id}")
    return 0


def _cmd_run_confirm_lock(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    s = app.run_service.confirm_lock(args.run_id, args.stage, args.reviewer, args.note)  # type: ignore[arg-type]
    out.emit(s, [f"결과 확정: {args.run_id} 단계={args.stage}"] + _summary_text(s))
    return 0


def _cmd_worker(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    if args.once:
        ran = app.worker.run_once()
        out.emit({"run_id": None if ran is None else str(ran)},
                 f"처리 완료: {ran}" if ran else "대기 중인 실행 없음")
    elif not app.worker.serve(args.poll_interval, args.max_idle, args.generation, stop=update_waiting):
        out.emit({"run_id": None, "superseded": True}, "다른 백그라운드 실행기가 이미 등록되어 있어 종료합니다")
    return 0


def _cmd_approve(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    svc = app.approval_service
    assert svc is not None
    h = args.result_hash or svc.frozen_result_hash(args.run_id)  # type: ignore[attr-defined]
    now = _now()
    did = make_decision_id(now, {"run_id": args.run_id, "verdict": args.verdict, "reviewer": args.reviewer,
                                 "reason": args.reason})
    d = ApprovalDecision(did, args.run_id, "manual", args.verdict, args.reviewer, now, args.reason, h)
    rec = svc.record(args.run_id, d)  # type: ignore[attr-defined]
    out.emit(rec, f"승인 기록: {rec.decision_id} ({rec.verdict})")
    return 0


def _cmd_publish(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    svc = app.publish_service
    assert svc is not None
    m = svc.publish(args.run_id, archive=args.archive)  # type: ignore[attr-defined]
    out.emit(m, [f"물성 카드 내보내기 완료: {label(REPORT_STATUS_KO, m.status_label)}"] + [f"  {f.path}" for f in m.files])
    return 0


def _cmd_library_list(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    recs = app.library.list(MaterialQuery(args.model, args.source, args.text or ""))  # type: ignore[union-attr]
    out.emit(list(recs), [f"{r.card_id}\t{r.model_ref}\t{r.source}\t{r.name}" for r in recs] or ["(카드 없음)"])
    return 0


def _cmd_library_import(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    lib = app.library
    assert lib is not None
    if args.from_run:
        rec = lib.register_approved(args.from_run)  # type: ignore[attr-defined]
    elif args.folder:
        rec = lib.import_folder(str(Path(args.folder).resolve()))  # type: ignore[attr-defined]
    elif args.card:
        if not args.meta:
            raise MatfitError(ErrorCode.INVALID_INPUT, "card.k를 가져오려면 --meta meta.json이 필요합니다")
        meta = _card_meta(_read_json_file(args.meta))
        rec = lib.import_card(ArtifactRef("source", str(Path(args.card).resolve()),  # type: ignore[attr-defined]
                                          "material_card_source", 1, ""), meta)
    else:
        raise MatfitError(ErrorCode.INVALID_INPUT, "card.k --meta, --folder, --from-run 중 하나가 필요합니다")
    out.emit(rec, f"라이브러리 등록: {rec.card_id} ({rec.name})")
    return 0


def _cmd_study_run(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    spec = _study_spec(_read_json_file(args.study))
    pid = spec.profile_id or args.profile or app.project_service.load().default_profile
    assert app.profile_catalog is not None
    profile = app.profile_catalog.execution(pid)
    svc = app.virtual_test_service
    assert svc is not None
    res = svc.run_comparison(spec, profile)  # type: ignore[attr-defined]
    ok = [v for v in res.variants if v.status == "ok"]
    out.emit(res, [f"설계안 비교 완료: {spec.study_id}"] + [f"  {v.variant_id}: {v.status}" for v in res.variants])
    return 0 if ok else 7


def _cmd_rig_import(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    assert app.rigs is not None
    rec = app.rigs.import_rig(Path(args.path).resolve(), args.id,
                              tuple(Path(p).resolve() for p in (args.include or ())))
    m = rec.model
    out.emit({"model": m, "config": rec.config},
             [f"시험기 가져오기: {m.rig_id} ({m.source_name}, 파트 {len(m.parts)}개, "
              f"메쉬 {'있음' if m.has_mesh else '없음'}{', 내장 표준 시험기' if m.standin else ''})"]
             + [f"  {pid}\t{role}" for pid, role in rec.config.roles])
    return 0


def _cmd_rig_roles(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    assert app.rigs is not None
    roles: dict[int, str] = {}
    for item in args.assign:
        pid, sep, role = item.partition("=")
        try:
            if not sep:
                raise ValueError(item)
            roles[int(pid)] = role.strip()
        except ValueError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"역할 지정 형식은 PID=ROLE입니다: {item!r}") from e
    rec = app.rigs.set_roles(args.id, roles)  # type: ignore[arg-type]
    out.emit({"config": rec.config}, [f"역할 저장: {args.id}"] + [f"  {p}\t{r}" for p, r in rec.config.roles])
    return 0


def _cmd_recipe_combo_confirm(args: argparse.Namespace, out: _Out) -> int:
    """시험 레시피(방법) × PKG 조합 확정(`RecipeLinkService.confirm_combos`: 확정 → 조건 사본 → 자동 연결).
    --package가 없으면 방법의 대상 PKG 중 확정이 안 된 것. 줄마다 PKG별 확정·결과·사유, 하나라도 실패하면 첫 실패 코드."""
    app = build_app(_project_root(args), args.profile)
    links = app.recipe_links
    svc = links.service(args.kind)
    noun = RECIPE_LINKS.require(args.kind).noun
    if svc is None or not callable(getattr(svc, "applies_to", None)):
        raise MatfitError(ErrorCode.NOT_FOUND, f"{noun}별 확정을 지원하지 않는 시험 종류입니다: {args.kind!r}")
    pkgs = list(dict.fromkeys(args.package or ()))
    if not pkgs:
        pkgs = [p for p in svc.applies_to(args.method)
                if links.combo_status(args.kind, args.method, p).state != "확정"]
    else:
        svc.method(args.method)                       # 없는 방법 → NOT_FOUND(조합마다 같은 오류를 내지 않게)
    results = links.confirm_combos(args.kind, args.method, pkgs) if pkgs else ()
    rows, lines = [], []
    for r in results:
        h = getattr(r.snapshot, "recipe_hash", None)
        rows.append({"combo_id": r.combo_id, "ok": r.error is None, "recipe_hash": h, "linked": list(r.linked),
                     "error": None if r.error is None else {"code": str(r.error.code), "message": r.error.message}})
        if r.error is None:
            linked = f" · 케이스에 반영 {', '.join(r.linked)}" if r.linked else ""
            lines.append(f"{r.combo_id}\t확정 {str(h)[:12]}{linked}")
        else:
            lines.append(f"{r.combo_id}\t실패\t{r.error.code}: {r.error.message}")
    if not results:
        lines.append(f"확정할 {noun} 없음: 시험 레시피 {args.method}의 대상 {noun}{'가' if noun == 'PKG' else '이'} 모두 확정되어 있습니다")
    out.emit({"kind": args.kind, "method_id": args.method, "results": rows}, lines)
    failed = [r.error for r in results if r.error is not None]
    if not failed:
        return 0
    code = failed[0].code
    return EXIT_CODES.get(code if isinstance(code, ErrorCode) else ErrorCode.INTERNAL, 1)


def _package_lines(pkg: Any) -> list[str]:
    imp = pkg.imported
    pl = imp.placement
    lines = [f"패키지 {pkg.package_id}: {imp.source_name} (파일 식별값 {imp.source_sha256[:12]})",
             f"  치수 {pkg.length_mm:.6g} x {pkg.width_mm:.6g} x {imp.height_mm:.6g} mm, 장착면 {imp.mount}"
             f"(자동 {imp.mount_auto}), 회전 {pl.rotation_deg}, 오프셋 ({pl.offset_x_mm:g}, {pl.offset_y_mm:g})"]
    links = {lk.pid: lk for lk in imp.links}
    for p in imp.parts:
        lk = links[p.pid]
        how = f"link {lk.material}" if lk.mode == "link" else f"keep MID {p.mid}"
        lines.append(f"  {p.pid}\t{p.name}\t요소 {p.n_elements}\t{how}")
    return lines


def _cmd_package_import(args: argparse.Namespace, out: _Out) -> int:
    app = build_app(_project_root(args), args.profile)
    assert app.packages is not None
    pkg = app.packages.import_package(Path(args.path).resolve(), args.id)
    warns = [i for i in app.packages.model(args.id).issues if i.severity == "warning"]
    out.emit({"package": pkg, "warnings": warns}, _package_lines(pkg) + _issue_lines(warns))
    return 0


def _cmd_package_links(args: argparse.Namespace, out: _Out) -> int:
    from ap_pkg_matfit.domain.package_import import PartLink
    app = build_app(_project_root(args), args.profile)
    assert app.packages is not None
    pkg = app.packages.get(args.id)
    links = {lk.pid: lk for lk in pkg.imported.links}  # type: ignore[union-attr]
    for item in args.assign:
        pid, sep, val = item.partition("=")
        try:
            if not sep:
                raise ValueError(item)
            p = int(pid)
        except ValueError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"재료 연결 지정 형식은 PID=재료이름 또는 PID=keep입니다: {item!r}") from e
        links[p] = PartLink(p, "keep", "") if val.strip() == "keep" else PartLink(p, "link", val.strip())
    pkg = app.packages.set_links(args.id, list(links.values()))
    out.emit({"package": pkg}, _package_lines(pkg))
    return 0


def _cmd_package_place(args: argparse.Namespace, out: _Out) -> int:
    from ap_pkg_matfit.domain.package_import import ImportedPlacement
    app = build_app(_project_root(args), args.profile)
    assert app.packages is not None
    pkg = app.packages.get(args.id)
    if args.mount is not None or args.mount_tol is not None:
        imp = pkg.imported
        pkg = app.packages.set_mount(args.id, args.mount or imp.mount,  # type: ignore[union-attr]
                                     imp.mount_tol_mm if args.mount_tol is None else args.mount_tol)  # type: ignore[union-attr]
    if args.rotation is not None or args.offset_x is not None or args.offset_y is not None:
        pl = pkg.imported.placement  # type: ignore[union-attr]
        pkg = app.packages.set_placement(args.id, ImportedPlacement(
            pl.rotation_deg if args.rotation is None else args.rotation,
            pl.offset_x_mm if args.offset_x is None else args.offset_x,
            pl.offset_y_mm if args.offset_y is None else args.offset_y))
    out.emit({"package": pkg}, _package_lines(pkg))
    return 0


# ------------------------------------------------------------------ 재료카드(단계 18)

def _card_library(args: argparse.Namespace) -> Any:
    lib = getattr(args, "library", None)
    return build_material_cards(Path(lib).resolve() if lib else None)


def _picks(items: Sequence[str]) -> dict[int, str]:
    out: dict[int, str] = {}
    for item in items:
        mid, _, name = item.partition("=")
        try:
            out[int(mid.strip())] = name.strip()
        except ValueError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"--pick 형식은 MID 또는 MID=이름입니다: {item!r}") from e
    return out


def _entry_line(e: Any) -> str:
    flag = " (숨김)" if e.hidden else ""
    return f"{e.card_id}\t{e.kind}\t{e.mode or '-'}\t{e.keyword}\tMID {e.source_mid}\t{e.name}{flag}"


def _cmd_cards_import(args: argparse.Namespace, out: _Out) -> int:
    lib = _card_library(args)
    path = Path(args.path).resolve()
    if args.dry_run:
        cands = lib.preview(path, args.unit_system)
        lines = []
        for c in cands:
            have = f" (이미 있음 {c.existing_card_id})" if c.existing_card_id else ""
            lines.append(f"MID {c.source_mid}\t{c.status}\t{c.keyword}\t{c.title or '-'}\t{c.default_name}"
                         f"\t{c.card_id or '-'}{have}")
            lines += [f"  함께 가져옴: {b}" for b in c.bundle] + [f"  이유: {r}" for r in c.reasons]
        out.emit(list(cands), lines or ["(재료 없음)"])
        return 0
    entries = lib.commit(path, args.unit_system, _picks(args.pick) if args.pick else None)
    out.emit([e.as_json() for e in entries],
             [f"재료카드 등록: {len(entries)}개"] + [_entry_line(e) for e in entries])
    return 0


def _cmd_cards_list(args: argparse.Namespace, out: _Out) -> int:
    entries = _card_library(args).list(include_hidden=args.all)
    out.emit([e.as_json() for e in entries], [_entry_line(e) for e in entries] or ["(카드 없음)"])
    return 0


def _cmd_cards_show(args: argparse.Namespace, out: _Out) -> int:
    lib = _card_library(args)
    e = lib.get(args.card_id)
    text = lib.card_text(args.card_id)
    lines = [_entry_line(e), f"원본 파일: {e.source_file}", f"단위계: {e.unit_system}",
             f"가져온 시각: {e.imported_utc}"]
    lines += [f"  값 {k} = {v:.10g}" for k, v in e.values] + [f"  추정 {k} = {v:.6g}" for k, v in e.hint]
    lines += [f"  최적화 결과(적용 값) {k} = {v:.10g}" for k, v in e.fit_values]
    lines += [f"  곡선·표: {list(e.curves)}"] if e.curves else []
    lines += [f"  이유: {r}" for r in e.reasons] + ([f"메모: {e.notes}"] if e.notes else []) + ["", text.rstrip("\n")]
    out.emit({"card": e.as_json(), "card_k": text}, lines)
    return 0


def _cmd_cards_rename(args: argparse.Namespace, out: _Out) -> int:
    e = _card_library(args).rename(args.card_id, args.name)
    out.emit(e.as_json(), f"이름 변경: {e.card_id} → {e.name}")
    return 0


def _cmd_cards_hide(args: argparse.Namespace, out: _Out) -> int:
    e = _card_library(args).hide(args.card_id)
    out.emit(e.as_json(), f"목록에서 뺌: {e.card_id} ({e.name})")
    return 0


def _material_app(args: argparse.Namespace) -> App:
    lib = getattr(args, "library", None)
    return build_app(_project_root(args), args.profile,
                     AppOverrides(library_root=Path(lib).resolve() if lib else None))


def _cmd_material_apply(args: argparse.Namespace, out: _Out) -> int:
    ps = _material_app(args).project_service
    m = ps.apply_material_card(args.material, args.card_id)
    lk = m.card_link(args.material)
    vals = sorted((k, v) for k, v in m.baseline.values if k.partition(".")[0] == args.material)
    out.emit({"link": lk, "baseline": dict(vals)},
             [f"재료카드 적용: {args.material} ← {args.card_id} ({lk.kind if lk else '-'})"]
             + [f"  {k} = {v:.10g}" for k, v in vals])
    return 0


def _cmd_material_unlink(args: argparse.Namespace, out: _Out) -> int:
    _material_app(args).project_service.clear_material_card(args.material)
    out.emit({"material": args.material, "unlinked": True}, f"재료카드 연결 해제: {args.material}")
    return 0


# ------------------------------------------------------------------ 점착 요소 1개 확인(단계 26 §9)

def _number_items(items: Sequence[str]) -> dict[str, float]:
    """`이름=값` 목록 → 숫자 표."""
    out: dict[str, float] = {}
    for item in items:
        name, sep, val = item.partition("=")
        try:
            if not (sep and name.strip()) or name.strip() in out:
                raise ValueError
            out[name.strip()] = float(val)
        except ValueError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이름=숫자 형식이고 이름은 한 번씩만 써야 합니다: {item!r}") from e
    return out


def _cmd_cohesive_deck(args: argparse.Namespace, out: _Out) -> int:
    folder = Path(args.out).resolve()
    svc = build_cohesive_check(folder)
    values = svc.values(args.family or "", _number_items(args.set))
    miss = missing_values(values)
    if miss:
        _err(ErrorCode.INVALID_INPUT, f"필수 값이 없습니다: {', '.join(miss)} — --set 이름=값 으로 넣으세요")
        return 2
    plan = svc.write(svc.plan(values, args.thickness, args.rate, args.family or ""))
    lines = [f"확인 덱: {folder}(두께 {plan.thickness_mm:g} mm)"]
    lines += [f"{c.name}\t최대 응력 {c.max_stress_mpa:.4g} MPa\t파괴 에너지 {c.fracture_energy_n_mm:.4g} N/mm\t"
              f"속도 {c.velocity_mm_s:.4g} mm/s\t끝 시각 {c.end_time_s:.4g} s\t추정 스텝 {c.steps:,}" for c in plan.cases]
    lines += [f"주의: {w}" for w in plan.warnings]
    lines.append("각 폴더에서 LS-DYNA로 main.k를 돌린 뒤 matfit cohesive compare 로 비교하세요")
    out.emit({"folder": str(folder), "check": CHECK_FILE, **to_jsonable(plan)}, lines)
    return 0


def _cmd_cohesive_compare(args: argparse.Namespace, out: _Out) -> int:
    """통과 0. 실패한 케이스가 있거나 결과가 하나도 없으면 1(결과가 없는 케이스만으로는 실패가 아니다)."""
    rows = build_cohesive_check(Path(args.folder).resolve()).compare()
    lines = ["케이스\t판정\t초기 강성 결과/기댓값(MPa/mm)\t최대 응력 결과/기댓값(MPa)\t파괴 에너지 결과/기댓값(N/mm)\t"
             "일 곡선 최대 차이\t이유"]
    for c, r in rows:
        if r.stress_error is None:
            lines.append(f"{c.name}\t{'결과 없음' if r.status == 'missing' else '실패'}\t\t\t\t\t"
                         f"{'' if r.status == 'missing' else r.message}")
            continue
        stiff = "-" if r.stiffness_error is None else (
            f"{r.initial_stiffness_mpa_mm:.4g} / {c.initial_stiffness_mpa_mm:.4g} ({r.stiffness_error:+.2%})")
        lines.append(f"{c.name}\t{'통과' if r.status == 'pass' else '실패'}\t{stiff}\t"
                     f"{r.max_stress_mpa:.4g} / {c.max_stress_mpa:.4g} ({r.stress_error:+.2%})\t"
                     f"{r.fracture_energy_n_mm:.4g} / {c.fracture_energy_n_mm:.4g} ({r.energy_error:+.2%})\t"
                     f"{r.curve_error:.2%}\t{r.message}")
    states = {r.status for _c, r in rows}
    ok = "pass" in states and "fail" not in states
    if "pass" not in states and "fail" not in states:
        lines.append("결과 파일(binout* 또는 glstat)이 하나도 없습니다 — 각 케이스 폴더에서 main.k를 돌린 뒤 다시 비교하세요")
    out.emit({"passed": ok, "cases": [{"expected": to_jsonable(c), "result": to_jsonable(r)} for c, r in rows]}, lines)
    return 0 if ok else 1


# ------------------------------------------------------------------ 3점 굽힘 탄소성(단계 38)

def _cmd_bend_plastic(args: argparse.Namespace, out: _Out) -> int:
    base = Path(args.input).resolve().parent

    def read_text(name: str) -> str:
        path = base / name
        try:
            return path.read_text(encoding="utf-8-sig")
        except OSError as e:
            raise MatfitError(ErrorCode.NOT_FOUND, f"곡선 파일을 읽을 수 없습니다: {path}") from e
        except UnicodeDecodeError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"곡선 파일은 UTF-8이어야 합니다: {path}") from e

    result = fit_request(_read_json_file(args.input), read_text)
    if args.table:
        target = Path(args.table)
        try:
            with target.open("x", encoding="utf-8", newline="\n") as f:
                f.write(table_csv(result))
        except FileExistsError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"파일이 이미 있습니다: {target}") from e
        except OSError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"파일을 쓸 수 없습니다: {target}: {e}") from e
    lines = [
        f"{result['procedure']}\t{result['verification']}",
        f"탄성계수 {result['youngs_modulus_mpa']:.5g} MPa({'고정값' if result['youngs_modulus_given'] else '곡선에서 찾음'})",
        f"0.2 % 항복응력 {result['yield_stress_02_mpa']:.4g} MPa",
        f"측정이 이른 소성변형률 {result['plastic_strain_max']:.4g}",
        f"하중 오차 {result['force_rmse']:.2%}(최대 하중 대비)",
        "경화식 계수\t" + " ".join(f"{k}={v:.5g}" for k, v in result["hardening"].items()),
    ]
    lines += [f"주의: {w}" for w in result["warnings"]]
    if args.table:
        lines.append(f"소성 표: {args.table}")
    out.emit(result, lines)
    return 0


# ------------------------------------------------------------------ 재료 지식 카탈로그(단계 22 K1)

def _knowledge(args: argparse.Namespace) -> Any:
    """프로젝트 폴더(project.json)가 있으면 그 App의 지식 서비스, 없으면 카탈로그만 읽는 서비스."""
    root = _project_root(args)
    if (root / PROJECT_FILE).is_file():
        return build_app(root, args.profile).knowledge
    return build_knowledge()


def _layer_lines(svc: Any) -> list[str]:
    out = []
    for st in svc.layers_status():
        if st.layer != "builtin" and not st.present and not st.issues:
            state = "없음"
        else:
            state = f"읽음(재료 종류·덮어쓴 항목 {st.n_families}개)" if st.loaded else "오류 — 무시됨"
        name = f"{st.label} 참고값표" if st.layer == "team" else LAYER_KO.get(st.layer, st.layer)
        out.append(f"{name}: {state}")
        out += [f"  - {m}" for m in st.issues]
    return out


def _cmd_knowledge_families(args: argparse.Namespace, out: _Out) -> int:
    svc = _knowledge(args)
    cat = svc.catalog()
    if args.family:
        fam = cat.family(args.family)
        if fam is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"참고값표에 없는 재료 종류(family)입니다: {args.family}")
        lines = [f"{fam.family_id}\t{fam.label_ko}\t{cat.group_label(fam.group)}\t{LAYER_KO.get(fam.layer, fam.layer)}",
                 f"다른 이름: {', '.join(fam.aliases) or '-'}"]
        for prm in fam.params:
            unit = f" (÷ {prm.ratio_to})" if prm.ratio_to else ""
            basis = "/".join(dict.fromkeys(prm.limit_basis))
            if prm.estimate:
                # 추정 항목(단계 22 §3.10): 한계는 모델 입력 범위일 뿐이라 물리 한계로 보이지 않게
                lines.append(f"  {prm.name}{unit}: 대표 {prm.typical:g} · 범위 {prm.range[0]:g}~{prm.range[1]:g} "
                             f"({ESTIMATE_NOTE} — 물리 한계 없음, 판정 안 함, 출처 {', '.join(prm.src)})")
                continue
            lines.append(f"  {prm.name}{unit}: 대표 {prm.typical:g} · 범위 {prm.range[0]:g}~{prm.range[1]:g} · 한계 "
                         f"{prm.limit[0]:g}~{prm.limit[1]:g} ({LAYER_KO.get(prm.limit_layer, prm.limit_layer)}, "
                         f"{basis}, 출처 {', '.join(prm.limit_src or prm.src)})"
                         + (f" · 이유: {prm.limit_reason}" if prm.limit_reason else ""))
        lines += [f"  물성 간 조건: {r.rule} ({r.grade}, 출처 {', '.join(r.src) or '-'})" for r in fam.relations]
        lines.append(f"{ROOM_TEMPERATURE_KO}.")
        out.emit({"family": fam, "layers": svc.layers_status()}, lines + _layer_lines(svc))
        return 0
    rows = [{"family_id": f.family_id, "label_ko": f.label_ko, "group": f.group, "layer": f.layer,
             "params": len(f.params)} for f in cat.families]
    lines = [f"{r['family_id']}\t{r['label_ko']}\t{LAYER_KO.get(r['layer'], r['layer'])}\t파라미터 {r['params']}개"
             for r in rows]
    out.emit({"families": rows, "fingerprint": cat.fingerprint, "layers": svc.layers_status()},
             lines + [f"참고값표 파일 식별값: {cat.fingerprint[:12]} · {ROOM_TEMPERATURE_KO}"] + _layer_lines(svc))
    return 0


def _cmd_knowledge_validate(args: argparse.Namespace, out: _Out) -> int:
    svc = _knowledge(args)
    if args.file:
        if not Path(args.file).is_file():
            raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {args.file}")
        errs = svc.validate_file(str(Path(args.file).resolve()), args.layer)
        if errs:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"참고값표 파일 검사 실패({len(errs)}건): {args.file}",
                              issues=tuple(Issue(ErrorCode.INVALID_INPUT, args.file, m) for m in errs))
        out.emit({"valid": True, "file": args.file, "layer": args.layer},
                 f"참고값표 파일 검사 통과({LAYER_KO.get(args.layer, args.layer)} 자리): {args.file}")
        return 0
    bad = [(st, m) for st in svc.layers_status() for m in st.issues]
    if bad:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"참고값표 층 오류 {len(bad)}건(그 층은 무시됨)",
                          issues=tuple(Issue(ErrorCode.INVALID_INPUT, st.label, m) for st, m in bad))
    out.emit({"valid": True, "layers": svc.layers_status(), "fingerprint": svc.catalog().fingerprint},
             ["병합 참고값표 검사 통과"] + _layer_lines(svc))
    return 0


def _verdict_text(v: Any, head: str) -> list[str]:
    lines = [f"{head}: {GRADE_KO[v.worst]} · {summary_text(v)}"] + [f"  {t}" for t in verdict_lines(v)]
    if v.unclassified:
        lines.append(f"  판정 못 함(종류 미지정 재료): {', '.join(v.unclassified)}")
    return lines + [f"{ROOM_TEMPERATURE_KO}."]


def _cmd_knowledge_check(args: argparse.Namespace, out: _Out) -> int:
    root = _project_root(args)
    if not (root / PROJECT_FILE).is_file():
        raise MatfitError(ErrorCode.NOT_FOUND, f"프로젝트 파일(project.json)을 찾을 수 없습니다: {root}")
    svc = build_app(root, args.profile).knowledge
    if args.stage and not args.run:
        raise MatfitError(ErrorCode.INVALID_INPUT, "--stage는 --run과 함께 써야 합니다")
    if not args.run:
        v = svc.check_baseline()
        out.emit({"scope": "baseline", "verdict": v}, _verdict_text(v, "기준값 물리 타당성"))
        return 0
    v = svc.check_stage(args.run, args.stage) if args.stage else svc.check_run(args.run)
    scope = f"{args.run} {args.stage}" if args.stage else args.run
    if v is None:
        out.emit({"scope": scope, "verdict": None}, f"{scope}: 판정 없음(종류가 지정된 재료가 없거나 피팅 단계가 아님)")
        return 0
    out.emit({"scope": scope, "verdict": v}, _verdict_text(v, f"{scope} 물리 타당성(지금 근거)"))
    return 0


# ------------------------------------------------------------------ 에이전트 도구(단계 20)

def _cmd_tools_list(args: argparse.Namespace, out: _Out) -> int:
    specs = build_toolset(getattr(args, "toolset", "full")).specs()
    out.emit([{"name": s.name, "tier": s.tier.name, "since": s.since, "title": s.title} for s in specs],
             [f"{s.name}\t{s.tier.name}\t{s.since}\t{s.title}" for s in specs])
    return 0


def _cmd_tools_schema(args: argparse.Namespace, out: _Out) -> int:
    print(tool_dumps(dict(build_toolset().get(args.name).input_schema)))
    return 0


def _tool_args(args: argparse.Namespace) -> object:
    if args.args_file:
        return _read_json_file(args.args_file)
    if args.args is None:
        return {}
    try:
        return json.loads(args.args)
    except json.JSONDecodeError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"--args JSON 형식이 맞지 않습니다: {e}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "args", f"JSON 형식이 맞지 않습니다: {e}"),)) from e


def _tools_workspace(args: argparse.Namespace) -> AgentWorkspace:
    """`tools call`의 작업 공간(§10.4): `--project`면 그 폴더를 예전처럼 연다. 없으면 현재 폴더가 프로젝트(project.json)
    일 때만 열고, 아니면 열린 프로젝트 없이(서버와 같이 project_recent·project_open·server_info·registry_list만 됨)."""
    host = build_agent_host(args.profile)
    if args.project is not None:
        return AgentWorkspace(host, build_app(_project_root(args), args.profile))
    cwd = Path.cwd().resolve()
    return AgentWorkspace(host, build_app(cwd, args.profile) if _is_project_dir(cwd) else None)


def _cmd_tools_call(args: argparse.Namespace, out: _Out) -> int:
    """도구 한 번 호출 → 봉투 한 줄(항상 JSON). 세션은 호출마다 새로 만든다. 종료 코드: ok 0, 아니면 오류 코드 표."""
    registry = build_toolset()
    workspace = _tools_workspace(args)
    clock = workspace.clock()
    now = clock.now_utc() if clock is not None else _now()
    ctx = ToolContext(workspace, AgentSession.start(Mode(args.mode), args.client, now))
    try:
        tool_args = _tool_args(args)
    except MatfitError as e:
        env = registry.reject(ctx, args.name, e, args.args if args.args is not None else {"args_file": args.args_file})
    else:
        env = registry.call(ctx, args.name, tool_args)
    print(tool_dumps(env))
    if env["ok"]:
        return 0
    try:
        return EXIT_CODES.get(ErrorCode(env["error"]["code"]), 1)
    except ValueError:
        return 1


# ------------------------------------------------------------------ MCP 서버·클라이언트 연결(단계 20 A3)

def _require_project_dir(root: Path) -> None:
    if not (root / PROJECT_FILE).is_file():
        raise MatfitError(ErrorCode.NOT_FOUND, f"pkg_matfit 프로젝트 폴더가 아닙니다: {root}",
                          issues=(Issue(ErrorCode.NOT_FOUND, "project", f"{PROJECT_FILE}를 찾을 수 없습니다"),))


def _run_wait_max(text: str) -> float:
    try:
        v = float(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"숫자가 아닙니다: {text}") from e
    if not 1.0 <= v <= RUN_WAIT_HARD_MAX_S:
        raise argparse.ArgumentTypeError(f"1~{RUN_WAIT_HARD_MAX_S:g} 초: {text}")
    return v


def _cmd_mcp(args: argparse.Namespace, out: _Out) -> int:
    """MCP stdio 서버(표준 출력은 프로토콜 전용). 프로그램 단위(§10.4): `--project`를 주면 시작할 때 열고, 없으면 열린
    프로젝트 없이 시작한다(에이전트가 project_recent·project_open으로 연다). `--print-config`는 클라이언트 등록용
    JSON만 출력(파일 쓰지 않음)."""
    root = None if args.project is None else _project_root(args)
    if args.print_config:
        if root is not None and not (root / PROJECT_FILE).is_file():
            print(f"경고: {root}에 {PROJECT_FILE}가 없습니다(프로젝트 폴더가 맞는지 확인하세요)", file=sys.stderr)
        entry = {"command": agent_connect.console_python(),
                 "args": server_args(None if root is None else str(root), args.mode, args.client_name, args.toolset,
                                     frozen=is_frozen())}
        print(json.dumps({"mcpServers": {SERVER_KEY: entry}}, ensure_ascii=False, indent=2))
        return 0
    from ap_pkg_matfit.agent import mcp_server  # mcp SDK는 선택 의존성([agent])

    mcp_server.require_mcp()
    host = build_agent_host(args.profile, AppOverrides(lock_label="mcp"))   # 프로젝트 잠금 holder "mcp"(A2 §9.6.1)
    # 시작 때 연 프로젝트는 세션의 처음 프로젝트(epoch 0, A2 §9.6.5). 없음·프로젝트 아님 → NOT_FOUND(4), v1 →
    # MIGRATION_REQUIRED(5)
    workspace = AgentWorkspace(host, None if root is None else host.open_project(root))
    registry = build_toolset(args.toolset)
    clock = workspace.clock()
    now = clock.now_utc() if clock is not None else _now()
    session = AgentSession.start(Mode(args.mode), args.client_name or "mcp", now)
    return mcp_server.serve_stdio(workspace, registry, session,
                                  ServerSettings(run_wait_max_s=_server_run_wait(args.run_wait_max_s, host)),
                                  explicit_client=bool(args.client_name))


def _server_run_wait(cli_value: float | None, host: Any) -> float:
    """`run_wait_max_s` 우선순위(A2 §9.8.2): CLI `--run-wait-max-s` > 정책 파일(있고 유효할 때) > 기본 50 s."""
    if cli_value is not None:
        return float(cli_value)
    load = load_policy(getattr(host, "agent_policy", None))
    if load.ok and load.exists:
        return float(load.policy.run_wait_max_s)
    return RUN_WAIT_MAX_DEFAULT_S


def _is_project_dir(path: Path) -> bool:
    try:
        return (path / PROJECT_FILE).is_file()
    except OSError:
        return False


def _listed_projects() -> tuple[tuple[str, ...], str | None]:
    """GUI 최근·고정 프로젝트(사용자 설정, 읽기 전용 — 깨진 파일도 이름을 바꾸거나 쓰지 않음)와 못 읽었을 때의 사유 —
    `agent connect`의 예전 프로젝트 단위 연결 정리 대상. 못 읽으면 빈 목록."""
    try:
        settings = build_user_settings_reader()
        items = (*settings.recent_projects(), *settings.pinned_projects())
        note = settings.problem()
    except Exception as e:  # noqa: BLE001 - 설정 파일은 보조 정보
        return (), f"사용자 설정을 읽지 못했습니다: {type(e).__name__}: {e}"[:300]
    return tuple(dict.fromkeys(str(p) for p in items)), note


def _workspace_root(args: argparse.Namespace) -> Path:
    """`--workspace`(주지 않으면 현재 폴더) — 클라이언트 작업 폴더(설치 폴더, §10.4). 폴더가 없으면 NOT_FOUND."""
    root = Path(args.workspace if args.workspace is not None else ".").resolve()
    if not root.is_dir():
        raise MatfitError(ErrorCode.NOT_FOUND, f"작업 폴더를 찾을 수 없습니다: {root}",
                          issues=(Issue(ErrorCode.NOT_FOUND, "workspace", "폴더를 찾을 수 없습니다"),))
    return root


def _ignored_project_options(args: argparse.Namespace, *, project: bool) -> list[str]:
    """받기만 하고 쓰지 않는 예전 프로젝트 선택 옵션(옛 배치 호환, §10.4)."""
    out = []
    if project and args.project is not None:
        out.append("--project")
    if getattr(args, "recent_project", False):
        out.append("--recent-project")
    if getattr(args, "pick_project", False):
        out.append("--pick")
    return out


def _ignored_note(options: Sequence[str], spec: ClientSpec = CLIENT_SPECS["gemini"]) -> str:
    return (f"참고: 프로젝트 선택 옵션({', '.join(options)})은 이제 쓰지 않습니다 — {spec.short}는 설치 폴더에 연결하고 "
            f"프로젝트는 {spec.short}에서 project_recent·project_open으로 엽니다.")


def _internal(e: Exception) -> MatfitError:
    """agent connect·disconnect의 분류되지 않은 예외 → INTERNAL(`--json`이어도 §3 봉투로 내도록)."""
    return MatfitError(ErrorCode.INTERNAL, internal_error(f"{type(e).__name__}: {e}")[:500])


def _agent_error(out: _Out, e: MatfitError, data: Mapping[str, Any] | None = None) -> int:
    """agent connect·disconnect 오류: `--json`이면 §3 봉투 모양 한 줄, 아니면 표준 오류(수동 조각 포함)."""
    snippet = dict(e.detail).get("manual_snippet")
    snippet_file = dict(e.detail).get("snippet_file")
    guide = list(dict(e.detail).get("install_guide") or ())
    if out.as_json:
        err: dict[str, Any] = {"code": str(e.code), "message": e.message,
                               "issues": [{"path": i.path, "message": i.message, "severity": i.severity}
                                          for i in e.issues],
                               "retryable": bool(e.retryable), "hint": []}
        if snippet:
            err["manual_snippet"] = snippet
        if snippet_file:
            err["snippet_file"] = snippet_file
        if guide:
            err["install_guide"] = guide
        env: dict[str, Any] = {"ok": False, "error": err, "toolset_version": TOOLSET_VERSION, "warnings": []}
        if data is not None:
            env["data"] = dict(data)
        print(json.dumps(env, ensure_ascii=False, separators=(",", ":")))
    else:
        _err(e.code, e.message, e.issues)
        if snippet:
            print(f"수동으로 넣을 조각({snippet_file or '.gemini/settings.json'}):", file=sys.stderr)
            print(snippet, file=sys.stderr)
        for line in guide:
            print(line, file=sys.stderr)
    return EXIT_CODES.get(e.code, 1)


def _legacy_lines(d: Mapping[str, Any]) -> list[str]:
    cleaned, failed = d.get("legacy_cleaned") or [], d.get("legacy_failed") or []
    lines = []
    if cleaned:
        lines.append(f"예전 프로젝트별 Gemini 연결 {len(cleaned)}곳을 정리했습니다(그 연결이 더한 것만 지움, 백업 남김): "
                     + ", ".join(cleaned))
    for f in failed:
        lines.append(f"예전 프로젝트별 Gemini 연결을 정리하지 못했습니다: {f['path']} — {f['reason']}")
    return lines


def _builtin_off(d: Mapping[str, Any], *, where: bool = False) -> str:
    """끈 클라이언트 내장 도구(사람용). Codex는 셸 feature + 읽기 전용 샌드박스."""
    names = list(d["excluded_builtin"])
    if d.get("sandbox_mode"):
        names.append("읽기 전용 샌드박스" if d["sandbox_mode"] == "read-only" else f"샌드박스 {d['sandbox_mode']}")
    if not names:
        return "없음"
    return ", ".join(names) + ("(이 폴더에서만, 켜려면 --allow-shell)" if where else "")


def _check_lines(d: Mapping[str, Any]) -> list[str]:
    lines = []
    if d.get("check"):
        c = d["check"]
        lines.append(f"  점검: MCP 서버 시작·도구 {c['tools']}개 확인(toolset {c['toolset_version']})")
    trust = d.get("client_trust")
    if trust == "trusted":
        lines.append("  Codex 폴더 신뢰: 신뢰함(trusted) — 이 폴더 설정을 읽습니다")
    elif trust == "untrusted":
        lines.append(f"  Codex 폴더 신뢰: 신뢰하지 않음(untrusted) — Codex가 이 폴더 설정을 읽지 않습니다: "
                     f"{agent_connect.codex_home() / 'config.toml'}의 [projects] 항목에서 이 폴더를 지우고 다시 실행해 "
                     "Trust and continue를 고르세요")
    elif trust == "unknown":
        lines.append("  Codex 폴더 신뢰: 아직 정하지 않음 — 처음 실행할 때 Trust and continue를 고르세요")
    return lines


def _connect_lines(d: Mapping[str, Any], spec: ClientSpec = CLIENT_SPECS["gemini"]) -> list[str]:
    changed = "없음(이미 같은 설정)"
    if d.get("codex_file") == "ours_with_extras":
        changed = "없음(matfit 관리 값이 같음 — 파일에 더한 다른 설정은 그대로 둠)"
    if d["changed"]:
        changed = "예" + (f" (백업 {d['backup_path']})" if d.get("backup_path") else "")
    lines = [f"{spec.display} 연결{' 미리보기(쓰지 않음)' if d.get('dry_run') else ''}: {d['settings_path']}"]
    if d.get("local_settings_path"):
        lines.append(f"  개인 설정: {d['local_settings_path']}"
                     + (f" (백업 {d['local_backup_path']})" if d.get("local_backup_path") else ""))
    lines += [f"  작업 폴더: {d['workspace']} (프로그램 단위 — 프로젝트는 {spec.short}에서 엽니다)",
              f"  변경: {changed}",
              f"  연결 모드: {mode_ko(d['mode'])}({d['mode']}), 최고 등급: {tier_ko(d['max_tier'])}({d['max_tier']})",
              f"  끈 {spec.short} 내장 도구: {_builtin_off(d)}"]
    lines += _check_lines(d)
    lines += [f"  {ln}" for ln in _legacy_lines(d)]
    return [*lines, "다음:", *(f"  - {s}" for s in d.get("next") or ())]


def _connect_quiet_lines(d: Mapping[str, Any], spec: ClientSpec = CLIENT_SPECS["gemini"]) -> list[str]:
    """`--quiet`(connect_<client>.bat): 설정을 바꿨을 때만(처음 연결·모드 변경·설치 위치 변경) 짧은 요약 — 더한 것,
    끈 내장 도구, 점검 결과, 예전 프로젝트별 연결 정리, 프로젝트 여는 법, 폴더 신뢰, 되돌리는 법. 바뀐 것이 없으면
    예전 연결을 정리했을 때만 그 한 줄."""
    if not d["changed"]:
        return _legacy_lines(d)
    backups = [b for b in (d.get("backup_path"), d.get("local_backup_path")) if b]
    lines = [f"{spec.display}를 이 폴더에 연결했습니다(프로그램 단위): {d['settings_path']}"
             + (f", {d['local_settings_path']}" if d.get("local_settings_path") else "")
             + (f" (백업 {', '.join(backups)})" if backups else ""),
             f"  더한 것: MCP 서버 {SERVER_KEY}({spec.server_where}, 프로젝트 없이 시작), 연결 모드 "
             f"{mode_ko(d['mode'])}({d['mode']}, 최고 등급 {tier_ko(d['max_tier'])} {d['max_tier']})",
             f"  끈 {spec.short} 내장 도구: {_builtin_off(d, where=True)}"]
    lines += _check_lines(d)
    lines += [f"  {ln}" for ln in _legacy_lines(d)]
    if d.get("mcpjson_disabled"):
        lines.append("  주의: 전에 matfit 서버를 '사용 안 함'으로 골라 Claude Code가 켜지 않습니다 — "
                     "claude mcp reset-project-choices 뒤 다시 실행하세요")
    return [*lines, f"  {agent_connect.open_project_line(spec.short)}", f"  {spec.trust_hint}",
            f"  되돌리기: 설치 폴더의 {spec.disconnect_bat}(이 연결이 더한 것만 지웁니다)"]


def _require_client(dry_run: bool, spec: ClientSpec = CLIENT_SPECS["gemini"]) -> str:
    """`--require-client`·`--run-client`: 클라이언트 명령(gemini·codex·claude) 경로. PATH에 없으면 설치 안내와 함께
    NOT_FOUND(설치는 하지 않는다)."""
    exe = agent_connect.find_client(spec.client)
    if exe is None:
        msg = (f"{spec.display}({spec.command} 명령)를 PATH에서 찾지 못했습니다"
               + ("" if dry_run else ". 연결 설정은 끝났습니다"))
        raise MatfitError(ErrorCode.NOT_FOUND, msg,
                          issues=(Issue(ErrorCode.NOT_FOUND, "client", f"{spec.command} 명령을 찾을 수 없습니다"),),
                          detail=(("install_guide", tuple(agent_connect.install_guide_lines(spec.client))),))
    return exe


def _connect_mode(args: argparse.Namespace, workspace: Path, record_dir: Path) -> tuple[Mode, bool]:
    """모드·--allow-shell: 명령 줄 값 → (`--keep-mode`면) 이 작업 폴더의 연결 기록 값(사용자 설정 폴더, 클라이언트별)
    → 기본(operate, 셸 끔)."""
    mode, shell = args.mode, args.allow_shell
    if args.keep_mode:
        rec_mode, rec_shell = agent_connect.recorded_mode(record_dir, workspace, args.client)
        mode = rec_mode if mode is None else mode
        shell = rec_shell if shell is None else shell
    return Mode(mode if mode is not None else Mode.OPERATE.value), bool(shell)


def _cmd_agent_connect(args: argparse.Namespace, out: _Out) -> int:
    """MCP 클라이언트(Gemini CLI·Codex CLI·Claude Code) 작업 폴더 설정에 matfit 서버(프로젝트 없이 시작) 등록(§10.4·
    §10.6). 승인 명령은 두지 않는다(§9). 프로젝트 선택 옵션은 받기만 하고 쓰지 않는다(한 줄 안내). GUI 최근 프로젝트
    목록은 바꾸지 않고, 그 목록의 예전 프로젝트 단위 Gemini 연결은 기록된 것만 정리한다(Gemini만). `--check-if-changed`면
    설정을 바꿨을 때만 `--check`를 한다(Codex는 폴더 신뢰도 읽어 본다). `--run-client`면 이어서 같은 창에서 클라이언트를
    작업 폴더에서 실행하고 그 종료 코드로 끝낸다(connect_<client>.bat)."""
    data: dict[str, Any] | None = None
    exe: str | None = None
    spec = CLIENT_SPECS[args.client]
    try:
        if args.run_client and (out.as_json or args.dry_run):
            msg = "--run-client는 --json·--dry-run과 함께 쓸 수 없습니다"
            raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "run_client", msg),))
        workspace = _workspace_root(args)
        ignored = _ignored_project_options(args, project=True)
        if ignored and not out.as_json:
            print(_ignored_note(ignored, spec), file=sys.stderr)
        record_dir = user_settings_dir()
        mode, allow_shell = _connect_mode(args, workspace, record_dir)
        listed, settings_note = _listed_projects() if spec.client == "gemini" else ((), None)
        data = agent_connect.connect_client(spec.client, workspace, mode, record_dir=record_dir,
                                            allow_shell=allow_shell, dry_run=args.dry_run, legacy_projects=listed)
        data["ignored_options"] = ignored
        data["settings_note"] = settings_note
        if args.check or (args.check_if_changed and data["changed"]):
            if not out.as_json:
                print("MCP 서버를 한 번 띄워 점검합니다(몇 초 걸릴 수 있음)…", file=sys.stderr, flush=True)
            srv = data["server"]
            data["check"] = agent_connect.check_server(srv["command"], srv["args"], srv.get("cwd") or str(workspace))
            if spec.client == "codex":
                data["client_trust"] = agent_connect.codex_trust(workspace)
        if args.require_client or args.run_client:
            exe = _require_client(args.dry_run, spec)
    except MatfitError as e:
        return _agent_error(out, e, data)
    except Exception as e:  # noqa: BLE001 - --json이어도 §3 봉투(INTERNAL, 1)
        return _agent_error(out, _internal(e), data)
    if out.as_json:
        print(json.dumps({"ok": True, "data": data}, ensure_ascii=False, separators=(",", ":")))
        return 0
    for line in (_connect_quiet_lines(data, spec) if args.quiet else _connect_lines(data, spec)):
        print(line)
    if args.run_client and exe is not None:
        return _run_client(workspace, mode, allow_shell, exe, spec)
    if args.open_client and not args.dry_run:
        print()
        if spec.client == "gemini":
            agent_connect.offer_open_gemini(workspace)
        else:
            agent_connect.offer_open_client(spec.client, workspace)
    return 0


def _run_client(workspace: Path, mode: Mode, allow_shell: bool, exe: str,
                spec: ClientSpec = CLIENT_SPECS["gemini"]) -> int:
    """`--run-client`: 한 줄 알리고 같은 창에서 클라이언트 실행(작업 폴더 = 연결한 폴더), 종료 코드 그대로."""
    shell = f", {spec.short} 셸·파일 쓰기 도구 켬" if allow_shell else ""
    print(f"{spec.display}를 엽니다 — 작업 폴더: {workspace}, 연결 모드 {mode_ko(mode)}({mode}){shell}")
    print(f'  프로젝트는 {spec.short}에게 말하세요(예: "{agent_connect.OPEN_PROJECT_EXAMPLE}"). 서버 점검은 '
          f"{spec.connect_bat} --check, 해제는 {spec.disconnect_bat}")
    try:
        code = agent_connect.run_client(workspace, agent_connect.client_command(exe, label=spec.command),
                                        display=spec.display)
    except MatfitError as e:
        return _agent_error(_Out(False), e)
    if code != 0:
        print(f"{spec.display}가 종료 코드 {code}로 끝났습니다", file=sys.stderr)
    return code


def _cmd_agent_disconnect(args: argparse.Namespace, out: _Out) -> int:
    """작업 폴더 연결 해제(기록된 항목만). Gemini는 `--project PATH`면 그 프로젝트의 예전 프로젝트 단위 연결도 해제한다
    (§10.4) — 그 부분은 부분 결과(`legacy_project.error`)로 알리고 해제 전체를 실패로 만들지 않는다(작업 폴더는 이미
    바뀜). Codex·Claude는 예전 연결이 없어 `--project`도 받기만 한다. `--recent-project`·`--pick`은 받기만 하고 쓰지
    않는다."""
    spec = CLIENT_SPECS[args.client]
    gemini = spec.client == "gemini"
    try:
        workspace = _workspace_root(args)
        legacy: Path | None = None
        if args.project is not None and gemini:
            legacy = _project_root(args)
            _require_project_dir(legacy)
        ignored = _ignored_project_options(args, project=not gemini)
        if ignored and not out.as_json:
            print(_ignored_note(ignored, spec), file=sys.stderr)
        data = agent_connect.disconnect_client(spec.client, workspace, record_dir=user_settings_dir(),
                                               dry_run=args.dry_run)
        data["legacy_project"] = (None if legacy is None
                                  else agent_connect.legacy_project_result(legacy, dry_run=args.dry_run))
        data["ignored_options"] = ignored
    except MatfitError as e:
        return _agent_error(out, e)
    except Exception as e:  # noqa: BLE001 - --json이어도 §3 봉투(INTERNAL, 1)
        return _agent_error(out, _internal(e))
    if out.as_json:
        print(json.dumps({"ok": True, "data": data}, ensure_ascii=False, separators=(",", ":")))
        return 0

    def changed(d: Mapping[str, Any], none: str) -> str:
        return ("예" + (f" (백업 {d['backup_path']})" if d.get("backup_path") else "")) if d["changed"] else none

    print(f"{spec.display} 연결 해제{' 미리보기(쓰지 않음)' if data['dry_run'] else ''}: {data['settings_path']}")
    print(f"  작업 폴더: {workspace}")
    kept = data.get("kept")
    rewritten = (kept is None and data.get("codex_file") in ("ours_with_extras", "user_edited")
                 and not data.get("removed_files"))
    if kept == "modified":
        print(f"  변경: 없음(사람이 고친 파일이라 그대로 둠 — 직접 [mcp_servers.{SERVER_KEY}]를 지우거나 파일을 지우세요)")
    elif kept == "no_record":
        print("  변경: 없음(연결 기록이 없어 이 연결이 쓴 파일인지 몰라 그대로 둠 — 필요하면 직접 지우세요)")
    elif kept in ("ours_with_extras", "user_edited"):
        print(f"  변경: 없음(다른 설정이 함께 있는데 자동으로 다시 쓰지 못해 그대로 둠) — matfit 서버 항목이 아직 이 파일에 "
              "있습니다. 직접 지울 줄(또는 파일을 지우세요):")
        for line in data.get("manual_remove") or ():
            print(f"    - {line}")
    elif rewritten:
        print(f"  변경: {changed(data, '없음')} — matfit 관리 값만 빼고 다시 씀(다른 설정은 남김, 주석·줄 모양은 백업에)")
    else:
        print(f"  변경: {changed(data, '없음(matfit 항목이 없음)')}")
    if data.get("local_backup_path"):
        print(f"  개인 설정 백업: {data['local_backup_path']}")
    if data["removed_server"]:
        print(f"  지운 서버: {spec.server_where}")
    if data.get("removed_files"):
        print(f"  지운 파일·폴더(이 연결이 만든 것): {', '.join(data['removed_files'])}")
    if data["restored_builtin"]:
        print(f"  다시 켠 {spec.short} 내장 도구: {', '.join(data['restored_builtin'])}")
    lp = data["legacy_project"]
    if lp is not None and lp.get("error"):
        print(f"  예전 프로젝트 연결: {lp['path']} — 해제하지 못했습니다({lp['error']['code']}): "
              f"{lp['error']['message']}")
    elif lp is not None:
        print(f"  예전 프로젝트 연결: {lp['project']} — 변경: {changed(lp, '없음')}")
    if rewritten:       # 남은 파일은 사용자 파일이라 다시 연결은 쓰지 않고 넣을 줄을 보인다(§10.6 메모)
        print(f"  다시 연결: 이 파일에는 이제 사람이 더한 설정만 남아 {spec.connect_bat}이 파일을 바꾸지 않고 넣을 줄을 "
              "보입니다 — 그 줄을 넣거나, 남은 설정이 필요 없으면 이 파일을 지운 뒤 다시 연결하세요")
    else:
        print(f"  다시 연결은 {spec.connect_bat}")
    return 0


def _cmd_gui(args: argparse.Namespace, out: _Out) -> int:
    from ap_pkg_matfit.ui.__main__ import main as gui_main  # PySide6는 선택 의존성이라 지연 import

    argv = ["--project", str(_project_root(args))]
    if args.profile:
        argv += ["--profile", args.profile]
    return gui_main(argv)


# ------------------------------------------------------------------ 파서

def _common() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--project", default=argparse.SUPPRESS, help="프로젝트 폴더(기본: 현재 폴더)")
    p.add_argument("--profile", default=argparse.SUPPRESS, help="솔버 실행 설정 ID")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="프로그램이 읽을 수 있는 JSON으로 출력")
    return p


def build_parser() -> argparse.ArgumentParser:
    common = _common()
    parser = argparse.ArgumentParser(prog="matfit", description="AP PKG 가상시험·재료물성 자동 역추정")
    parser.add_argument("--project", default=None, help="프로젝트 폴더(기본: 현재 폴더)")
    parser.add_argument("--profile", default=None, help="솔버 실행 설정 ID")
    parser.add_argument("--json", action="store_true", help="프로그램이 읽을 수 있는 JSON으로 출력")
    top = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def leaf(sub: Any, name: str, func: Callable[..., int], help_: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, parents=[common], help=help_)
        sp.set_defaults(func=func)
        return sp

    def group(name: str, help_: str) -> Any:
        g = top.add_parser(name, help=help_)
        return g.add_subparsers(dest=f"{name}_command", required=True, metavar="SUBCOMMAND")

    proj = group("project", "프로젝트")
    sp = leaf(proj, "init", _cmd_project_init, "프로젝트 초기화")
    sp.add_argument("--id", required=True)
    sp.add_argument("--name", required=True)
    sp = leaf(proj, "convert-v1", _cmd_project_convert_v1,
              "예전 버전(v1) 프로젝트를 새 형식 사본으로 변환(원본은 그대로)")
    sp.add_argument("--dest", default=None, help="사본 폴더(기본: <원본>_v2)")
    sp.add_argument("--dry-run", action="store_true", help="계획만 출력")
    sp.add_argument("--no-hardlink", action="store_true", help="실행 결과 파일도 모두 복사")

    data = group("data", "데이터")
    sp = leaf(data, "import", _cmd_data_import, "시험 곡선 가져오기")
    sp.add_argument("--case", required=True)
    sp.add_argument("--mapping", required=True, help="ImportSpec JSON")
    sp.add_argument("--qc-group", default=None)
    sp.add_argument("--qc-values", default=None, help="쉼표로 구분한 장비 QC 값")
    sp.add_argument("files", nargs="+")

    sp = leaf(data, "scatter", _cmd_data_scatter, "반복 시험 산포 분석(분포 맞춤·분위 대표 곡선)")
    sp.add_argument("--case", required=True)
    sp.add_argument("--quantiles", default="0.05,0.5,0.95", help="쉼표로 구분한 분위(기본 0.05,0.5,0.95)")
    sp.add_argument("--family", choices=("normal", "lognormal", "weibull"), default=None,
                    help="분포 고정(기본: 곡선 지표별로 가장 잘 맞는 분포)")
    sp.add_argument("--exclude", default=None, help="제외할 시편 이름(쉼표 구분)")
    sp.add_argument("--make-cases", action="store_true", help="분위마다 <case>_pNN 대표 케이스 생성")

    sp = leaf(group("recipe", "계획 파일"), "validate", _cmd_recipe_validate, "계획 파일 검사")
    sp.add_argument("recipe")

    run = group("run", "실행")
    sp = leaf(run, "submit", _cmd_run_submit, "실행 요청")
    sp.add_argument("recipe")
    sp.add_argument("--model-only", action="store_true")
    sp.add_argument("--cases", default=None, help="쉼표로 구분한 케이스 ID")
    sp.add_argument("--start-worker", action="store_true",
                    help="실행 요청 뒤 이 프로젝트의 백그라운드 실행기가 없으면 따로 띄운다")
    sp.add_argument("--no-lsdyna-verify", action="store_true",
                    help="GPU 솔버 실행 설정 최적화의 확정 카드 LS-DYNA 검증을 생략한다(기본: 포함)")
    sp = leaf(run, "status", _cmd_run_status, "실행 상태")
    sp.add_argument("run_id")
    sp = leaf(run, "events", _cmd_run_events, "실행 진행 기록")
    sp.add_argument("run_id")
    sp.add_argument("--after", type=int, default=0)
    sp = leaf(run, "cancel", _cmd_run_cancel, "실행 취소")
    sp.add_argument("run_id")
    sp = leaf(run, "resume", _cmd_run_resume, "이어서 실행")
    sp.add_argument("run_id")
    sp = leaf(run, "confirm-lock", _cmd_run_confirm_lock, "결과 확정(검토 후 확정 단계: 결과 확정 대기 → 다음 차례)")
    sp.add_argument("run_id")
    sp.add_argument("--stage", required=True)
    sp.add_argument("--reviewer", required=True)
    sp.add_argument("--note", default="")

    sp = leaf(top, "worker", _cmd_worker, "백그라운드 실행기 실행")
    sp.add_argument("--once", action="store_true")
    sp.add_argument("--poll-interval", type=float, default=2.0)
    sp.add_argument("--max-idle", type=float, default=None)
    sp.add_argument("--generation", type=int, default=None, help=argparse.SUPPRESS)  # launcher 예약 세대(내부용)

    sp = leaf(top, "approve", _cmd_approve, "승인 기록")
    sp.add_argument("run_id")
    sp.add_argument("--verdict", required=True, choices=["approved", "held", "rejected"])
    sp.add_argument("--reviewer", required=True)
    sp.add_argument("--reason", required=True)
    sp.add_argument("--result-hash", default=None)

    sp = leaf(top, "publish", _cmd_publish, "리포트·물성 카드 내보내기")
    sp.add_argument("run_id")
    sp.add_argument("--archive", action="store_true")

    lib = group("library", "물성 라이브러리")
    sp = leaf(lib, "list", _cmd_library_list, "카드 목록")
    sp.add_argument("--model", default=None)
    sp.add_argument("--source", default=None)
    sp.add_argument("--text", default=None)
    sp = leaf(lib, "import", _cmd_library_import, "카드 가져오기")
    sp.add_argument("card", nargs="?", default=None)
    sp.add_argument("--meta", default=None)
    sp.add_argument("--folder", default=None)
    sp.add_argument("--from-run", default=None)

    sp = leaf(group("study", "설계안 비교"), "run", _cmd_study_run, "설계안 가상 비교 실행")
    sp.add_argument("study", help="DesignStudySpec JSON")

    rig = group("rig", "시험기(CHIT)")
    sp = leaf(rig, "import", _cmd_rig_import, "시험기 .k 가져오기")
    sp.add_argument("path")
    sp.add_argument("--id", required=True)
    sp.add_argument("--include", action="append", default=None, help="*INCLUDE 파일(여러 번)")
    sp = leaf(rig, "roles", _cmd_rig_roles, "파트 역할 지정(PID=fixed 그대로 사용|replace 새로 생성|drop 빼기)")
    sp.add_argument("id")
    sp.add_argument("assign", nargs="+", metavar="PID=ROLE")

    sp = leaf(group("recipe-combo", "시험 레시피(방법) × PKG별 확정"), "confirm", _cmd_recipe_combo_confirm,
              "PKG별 확정(→ 조건별 케이스에 확정 모델 반영)")
    sp.add_argument("--kind", required=True, choices=RECIPE_LINKS.kinds(),
                    help="시험 종류(bend = 굽힘, rig = CHIT, tape = 테이프 정적, tape_impact = 테이프 고속, tape_shear = 테이프 고속 전단,"
                         " compression = 압축)")
    sp.add_argument("method", metavar="METHOD", help="시험 레시피(방법) ID")
    sp.add_argument("--package", action="append", default=None, metavar="P",
                    help="PKG 또는 테이프 시편 ID(여러 번). 없으면 대상 중 확정이 안 된 것")

    pk = group("package", "가져온 패키지(.k)")
    sp = leaf(pk, "import", _cmd_package_import, "패키지 상세 .k 가져오기(kind=imported)")
    sp.add_argument("path")
    sp.add_argument("--id", required=True)
    sp = leaf(pk, "links", _cmd_package_links, "파트 재료 연결(PID=재료이름 | PID=keep)")
    sp.add_argument("id")
    sp.add_argument("assign", nargs="+", metavar="PID=KEY")
    sp = leaf(pk, "place", _cmd_package_place, "장착면·배치(회전·오프셋)")
    sp.add_argument("id")
    sp.add_argument("--mount", default=None, choices=["-z", "+z", "-x", "+x", "-y", "+y"])
    sp.add_argument("--mount-tol", type=float, default=None)
    sp.add_argument("--rotation", type=int, default=None, choices=[0, 90, 180, 270])
    sp.add_argument("--offset-x", type=float, default=None)
    sp.add_argument("--offset-y", type=float, default=None)

    cards = group("cards", "재료카드 라이브러리(공용)")

    def card_leaf(name: str, func: Callable[..., int], help_: str) -> argparse.ArgumentParser:
        sp = leaf(cards, name, func, help_)
        sp.add_argument("--library", default=None, help="공용 라이브러리 폴더(기본: 환경 변수 AP_PKG_MATFIT_LIBRARY → 사용자 설정 폴더)")
        return sp

    sp = card_leaf("import", _cmd_cards_import, ".k 파일을 재료마다 카드로 가져오기(--dry-run = 미리보기)")
    sp.add_argument("path")
    sp.add_argument("--unit-system", default=U.REQUIRED_UNIT_SYSTEM)
    sp.add_argument("--pick", action="append", default=None, metavar="MID[=이름]",
                    help="등록할 MID(여러 번). 없으면 등록 가능한 것 전부")
    sp.add_argument("--dry-run", action="store_true")
    sp = card_leaf("list", _cmd_cards_list, "카드 목록")
    sp.add_argument("--all", action="store_true", help="숨긴 카드도")
    sp = card_leaf("show", _cmd_cards_show, "카드 내용")
    sp.add_argument("card_id")
    sp = card_leaf("rename", _cmd_cards_rename, "카드 이름 바꾸기")
    sp.add_argument("card_id")
    sp.add_argument("name")
    sp = card_leaf("hide", _cmd_cards_hide, "카드를 목록에서 빼기(삭제)")
    sp.add_argument("card_id")

    mat = group("material", "PKG 재료 ↔ 재료카드")
    sp = leaf(mat, "apply", _cmd_material_apply, "재료 이름에 카드 적용(그 재료 기준값을 카드 값으로 교체)")
    sp.add_argument("material")
    sp.add_argument("card_id")
    sp.add_argument("--library", default=None)
    sp = leaf(mat, "unlink", _cmd_material_unlink, "재료 이름의 카드 연결 해제(기준값 유지)")
    sp.add_argument("material")
    sp.add_argument("--library", default=None)

    coh = group("cohesive", "점착 요소(*MAT_240) 요소 1개 확인 덱")
    sp = leaf(coh, "deck", _cmd_cohesive_deck, "인장·전단 확인 덱 쓰기(값 = 재료 종류 대표값 ← --set)")
    sp.add_argument("--out", required=True, help="덱을 쓸 폴더(새 폴더 또는 전에 이 명령으로 만든 폴더)")
    sp.add_argument("--thickness", required=True, type=float, help="점착층 두께 mm")
    sp.add_argument("--family", default=None, help="재료 종류 ID(예: polymer.psa)")
    sp.add_argument("--set", nargs="+", action="extend", default=[], metavar="NAME=VALUE",
                    help="재료 값(예: coh_g2c=2.0), 재료 종류 대표값보다 앞선다")
    sp.add_argument("--rate", type=float, default=None, help="변형률 속도 1/s: 속도 항을 켠 덱 두 개를 더한다")
    sp = leaf(coh, "compare", _cmd_cohesive_compare, "돌린 결과(binout*·glstat)를 기댓값과 비교(최대 응력·파괴 에너지·일 곡선 "
                                                       "2 %%, 초기 강성 5 %%)")
    sp.add_argument("folder")

    bend = group("bend", "단일 재료 굽힘(솔버 없이 계산)")
    sp = leaf(bend, "plastic", _cmd_bend_plastic, "3점 굽힘 하중-처짐에서 탄성계수·경화식 계수·소성 표를 찾기(검증 전)")
    sp.add_argument("input", help="시편 치수와 곡선 파일을 적은 JSON(docs/contracts/stage38-bend-plastic.md)")
    sp.add_argument("--table", default=None, help="소성 표를 쓸 새 CSV 파일")

    kn = group("knowledge", "재료 종류별 참고값표·물리 타당성")
    sp = leaf(kn, "families", _cmd_knowledge_families, "재료 종류 목록(참고값표 합본) 또는 한 재료 종류 상세 + 참고값표 층 상태")
    sp.add_argument("--family", default=None, help="재료 종류 ID(family, 예: polymer.emc)")
    sp = leaf(kn, "validate", _cmd_knowledge_validate, "병합 참고값표 검사, 또는 로컬 파일 하나를 그 층 자리에 넣어 검사")
    sp.add_argument("--file", default=None, help="catalog.local.yaml 경로")
    sp.add_argument("--layer", default="user", choices=["user", "team"], help="파일을 넣을 층(기본 user)")
    sp = leaf(kn, "check", _cmd_knowledge_check, "기준값 판정, 또는 실행·단계 판정(지금 근거) + 원인")
    sp.add_argument("--run", default=None)
    sp.add_argument("--stage", default=None)

    tools = group("tools", "에이전트 도구: 목록·입력 스키마·호출")
    sp = leaf(tools, "list", _cmd_tools_list, "도구 목록(이름·등급·도입 버전·제목)")
    sp.add_argument("--toolset", choices=list(TOOLSETS), default="full", help="도구 세트(기본 full 전체, mcp와 같음; core는 기본 도구만)")
    sp = leaf(tools, "schema", _cmd_tools_schema, "도구 입력 스키마(JSON 한 줄)")
    sp.add_argument("name")
    sp = leaf(tools, "call", _cmd_tools_call, "도구 호출(결과 JSON 한 줄)")
    sp.add_argument("name")
    src = sp.add_mutually_exclusive_group()
    src.add_argument("--args", default=None, help="인자 JSON 객체(예: '{\"run_id\": \"run-…\"}')")
    src.add_argument("--args-file", default=None, help="인자 JSON 파일")
    sp.add_argument("--mode", choices=[m.value for m in Mode], default=Mode.READ_ONLY.value,
                    help="연결 모드(기본 read_only; read_only 읽기만 · assist 초안까지 · operate 실행까지)")
    sp.add_argument("--client", default="cli", help="호출자 이름(에이전트 작업 기록 표시용, ≤ 40자)")

    modes = [m.value for m in Mode]
    sp = leaf(top, "mcp", _cmd_mcp, "MCP stdio 서버(에이전트 도구; 표준 출력 = 프로토콜)")
    sp.add_argument("--mode", choices=modes, default=Mode.READ_ONLY.value,
                    help="연결 모드(기본 read_only; read_only 읽기만 · assist 초안까지 · operate 실행까지)")
    sp.add_argument("--client-name", default=None, help="클라이언트 이름(에이전트 작업 기록 표시용, 기본: MCP clientInfo)")
    sp.add_argument("--toolset", choices=list(TOOLSETS), default="full", help="낼 도구 세트(기본 full 전체, core는 기본 도구만)")
    sp.add_argument("--run-wait-max-s", type=_run_wait_max, default=None,
                    help=(f"run_wait 대기 상한 초(최대 {RUN_WAIT_HARD_MAX_S:g}; 안 주면 에이전트 허용 기준 파일의 "
                          f"run_wait_max_s, 그것도 없으면 {RUN_WAIT_MAX_DEFAULT_S:g})"))
    sp.add_argument("--print-config", action="store_true",
                    help="서버를 띄우지 않고 클라이언트 등록용 JSON(mcpServers.matfit)만 출력")

    agent = group("agent", "MCP 클라이언트 연결(승인 명령은 없다 — 승인은 GUI에서만)")
    sp = leaf(agent, "connect", _cmd_agent_connect,
              "작업 폴더(설치 폴더) 클라이언트 설정에 matfit 서버 등록(gemini .gemini/settings.json · codex .codex/config.toml "
              "· claude .mcp.json과 .claude/settings.local.json, 백업 후 병합; 프로젝트는 에이전트가 project_open으로 연다)")
    sp.add_argument("--client", required=True, choices=list(CLIENTS),
                    help="gemini = Gemini CLI, codex = Codex CLI(ChatGPT), claude = Claude Code")
    sp.add_argument("--workspace", default=None,
                    help="클라이언트 작업 폴더(기본: 현재 폴더; connect_<client>.bat은 설치 폴더 \"%%~dp0.\")")
    sp.add_argument("--mode", choices=modes, default=None,
                    help="서버 연결 모드(기본 operate 실행까지, --keep-mode면 기록된 모드; read_only 읽기만 · "
                         "assist 초안까지)")
    sp.add_argument("--allow-shell", action=argparse.BooleanOptionalAction, default=None,
                    help="클라이언트 내장 셸·파일 쓰기 도구를 끄지 않는다(기본 끔, --keep-mode면 기록된 값)")
    sp.add_argument("--keep-mode", action="store_true",
                    help="--mode·--[no-]allow-shell을 주지 않으면 이 작업 폴더 연결 기록(사용자 설정 폴더)의 값을 이어 쓴다"
                         "(connect_<client>.bat용)")
    sp.add_argument("--check", action="store_true",
                    help="적힌 명령으로 서버를 띄워 MCP initialize·tools/list 확인(codex는 폴더 신뢰도 읽어 봄)")
    sp.add_argument("--check-if-changed", action="store_true",
                    help="설정을 바꿨을 때만(처음 연결·모드 변경·설치 위치 변경) --check를 한다(connect_<client>.bat용)")
    sp.add_argument("--dry-run", action="store_true", help="쓰지 않고 바뀔 내용만 보인다")
    sp.add_argument("--pick-project", "--pick", action="store_true",
                    help="받기만 하고 쓰지 않는다(예전 배치 호환; 프로젝트는 에이전트가 project_open으로 연다)")
    sp.add_argument("--recent-project", action="store_true",
                    help="받기만 하고 쓰지 않는다(예전 배치 호환; --project도 connect에서는 쓰지 않는다)")
    sp.add_argument("--open-client", action="store_true",
                    help="연결 뒤 클라이언트가 있으면 작업 폴더에서 새 창으로 열지 묻는다(없으면 설치 안내)")
    sp.add_argument("--quiet", action="store_true",
                    help="사람용 출력은 설정을 바꿨을 때만 짧은 요약(connect_<client>.bat용, --json에는 영향 없음)")
    sp.add_argument("--require-client", action="store_true",
                    help="연결 뒤 클라이언트 명령이 PATH에 없으면 설치 안내를 내고 NOT_FOUND(4)로 끝낸다(설치는 하지 않음)")
    sp.add_argument("--run-client", action="store_true",
                    help="연결 뒤 같은 창에서 작업 폴더를 작업 폴더로 클라이언트를 실행하고 그 종료 코드로 끝낸다"
                         "(--require-client 포함, --json·--dry-run과 함께 못 씀; connect_<client>.bat용)")
    sp = leaf(agent, "disconnect", _cmd_agent_disconnect,
              "연결 해제(작업 폴더에서 연결 기록에 있는 항목만 지움; gemini는 --project PATH면 그 프로젝트의 예전 연결도)")
    sp.add_argument("--client", required=True, choices=list(CLIENTS),
                    help="gemini = Gemini CLI, codex = Codex CLI(ChatGPT), claude = Claude Code")
    sp.add_argument("--workspace", default=None, help="클라이언트 작업 폴더(기본: 현재 폴더)")
    sp.add_argument("--dry-run", action="store_true", help="쓰지 않고 바뀔지만 보인다")
    sp.add_argument("--pick-project", "--pick", action="store_true", help="받기만 하고 쓰지 않는다(예전 배치 호환)")
    sp.add_argument("--recent-project", action="store_true", help="받기만 하고 쓰지 않는다(예전 배치 호환)")

    leaf(top, "gui", _cmd_gui, "GUI 실행")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as e:
        return int(e.code) if isinstance(e.code, int) else 2
    out = _Out(bool(args.json))
    try:
        return int(args.func(args, out))
    except MatfitError as e:
        _err(e.code, e.message, e.issues)
        if e.code is ErrorCode.MIGRATION_REQUIRED:
            print(f"matfit project convert-v1 --project {_project_root(args)}", file=sys.stderr)
        return EXIT_CODES.get(e.code, 1)
    except Exception as e:  # noqa: BLE001 - 분류되지 않은 예외는 INTERNAL(1)
        _err(ErrorCode.INTERNAL, internal_error(f"{type(e).__name__}: {e}"))
        return EXIT_CODES[ErrorCode.INTERNAL]


if __name__ == "__main__":
    raise SystemExit(main())
