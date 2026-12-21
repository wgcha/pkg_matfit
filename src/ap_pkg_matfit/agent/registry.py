"""도구 등록·호출(단계 20 §2·§3): 정책(모드·등급) → 인자 스키마 검사 → 기본값 채움 → 핸들러 → 결과 봉투,
호출마다 감사 로그 한 줄. `call`은 예외를 밖으로 내지 않고 항상 봉투(dict)를 돌려준다.

R1 이상 도구(쓰기)는 핸들러 전에 시작 줄(`phase: "start"`)을 먼저 남기고, 그 기록이 실패하면 실행하지 않고
`INTERNAL`이다. 끝 줄은 평소 기록에 `phase: "end"`를 더한 것이다(§3: R1 이상은 시작·끝 두 줄). R0 줄은 그대로.

감사 로그 위치는 호출을 시작할 때 정한다(§10.4): 열린 프로젝트가 있으면 `<project>/agent/audit.jsonl`, 없으면 사용자
설정 폴더 `agent/audit.jsonl`(작업 공간 호스트의 기록기). 열린 프로젝트가 없어 난 오류(`NoOpenProject`)의 hint는
`project_recent`·`project_open`이다.

A2(§9.3.5·§9.6.5·§9.10): 오류 봉투에 `detail`(object, `MatfitError.detail`이 있을 때만), 모든 감사 줄에 `project_root`
(호출 시작 때 열린 프로젝트), R1 이상 시작 줄에 `manifest_hash`, 끝 줄에 `CallInfo`(핸들러가 `ctx.call_info`로 채움)의
`manifest_hash_after`·`project_root_after`·`approval_id`·`cost`·`charge_id`·`created`·`policy`. 성공한 호출 결과의
`manifest_hash`(64 hex)는 작업 공간에 발급 기록으로 남긴다(쓰기 가드의 프로젝트 전환 검사)."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Mapping

from jsonschema import Draft202012Validator

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable

from . import TOOLSET_VERSION
from .audit import AUDIT_VERSION, args_sha256, now_utc, truncate_args, write_audit
from .messages import internal_error, mode_ko, tier_ko
from .schema_rules import schema_issues
from .spec import MAX_DESCRIPTION, MODE_MAX_TIER, NAME_RE, CallInfo, Tier, ToolContext, ToolSpec

MAX_RESULT_BYTES = 8192
MAX_INTERNAL_MESSAGE = 300
MAX_WARNING = 200
MAX_CREATED = 20
HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def manifest_hash_of(app: Any) -> str:
    """열린 프로젝트의 지금 project.json 해시(프로젝트·project.json이 없거나 못 읽으면 "")."""
    ps = getattr(app, "project_service", None) if app is not None else None
    fn = getattr(ps, "manifest_hash", None)
    if fn is None:
        return ""
    try:
        h = fn()
    except Exception:  # noqa: BLE001 - 감사 보조 정보
        return ""
    return h if isinstance(h, str) else ""


def error_detail(err: MatfitError) -> dict[str, Any]:
    """`MatfitError.detail` 쌍 → 봉투 `error.detail` object(값은 JSON으로 바꿀 수 있는 그대로, 보통 문자열)."""
    out: dict[str, Any] = {}
    for pair in err.detail:
        try:
            k, v = pair
        except (TypeError, ValueError):
            continue
        try:
            out[str(k)] = to_jsonable(v)
        except (MatfitError, TypeError, ValueError):
            out[str(k)] = str(v)
    return out


def dumps(obj: object) -> str:
    """봉투·결과 직렬화(정렬 키, UTF-8 그대로, 공백 없음). 같은 입력이면 같은 문자열."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _issue(code: ErrorCode, path: str, message: str) -> Issue:
    return Issue(code, path, message)


def _schema_errors(schema: Mapping[str, Any], args: Mapping[str, Any]) -> tuple[Issue, ...]:
    """jsonschema 검사 오류 → Issue(path = 점 경로; 최상위 누락·남는 인자는 그 이름)."""
    out = []
    for err in Draft202012Validator(schema).iter_errors(args):
        parts = [str(p) for p in err.absolute_path]
        inst = err.instance if isinstance(err.instance, Mapping) else {}
        names: list[str] = []
        if err.validator == "required":
            names = [str(n) for n in err.validator_value if n not in inst]
        elif err.validator == "additionalProperties":
            props = (err.schema or {}).get("properties") or {}
            names = sorted(str(n) for n in inst if n not in props)
        for n in names or [""]:
            path = ".".join([*parts, n] if n else parts) or "args"
            out.append(_issue(ErrorCode.INVALID_INPUT, path, err.message))
    return tuple(sorted(set(out), key=lambda i: (i.path, i.message)))


def _with_defaults(schema: Mapping[str, Any], value: object) -> object:
    """스키마 `default`를 빠진 선택 인자에 채운 사본(object 속성, 중첩 포함)."""
    if not isinstance(value, Mapping) or schema.get("type") != "object":
        return value
    out = dict(value)
    for name, sub in (schema.get("properties") or {}).items():
        if not isinstance(sub, Mapping):
            continue
        if name not in out and "default" in sub:
            out[name] = json.loads(json.dumps(sub["default"]))
        if name in out:
            out[name] = _with_defaults(sub, out[name])
    return out


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    # -------------------------------------------------------------- 등록·조회

    def register(self, spec: ToolSpec) -> None:
        if not isinstance(spec.name, str) or not NAME_RE.fullmatch(spec.name):
            raise MatfitError(ErrorCode.REGISTRY_CONFLICT, f"도구 이름 형식 오류(^[a-z][a-z0-9_]{{2,47}}$): {spec.name!r}")
        if spec.name in self._specs:
            raise MatfitError(ErrorCode.REGISTRY_CONFLICT, f"이미 등록된 도구: {spec.name}")
        if len(spec.description) > MAX_DESCRIPTION:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"도구 설명이 {MAX_DESCRIPTION}자를 넘는다: {spec.name}({len(spec.description)}자)")
        bad = schema_issues(spec.input_schema)
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"도구 {spec.name} 입력 스키마가 공통 부분집합을 벗어난다",
                              issues=tuple(_issue(ErrorCode.INVALID_INPUT, "input_schema", m) for m in bad))
        self._specs[spec.name] = spec

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs[n] for n in sorted(self._specs))

    def get(self, name: str) -> ToolSpec:
        spec = self._specs.get(name)
        if spec is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"도구를 찾을 수 없습니다: {name}",
                              issues=(_issue(ErrorCode.NOT_FOUND, "tool", f"등록되지 않은 도구: {name}"),))
        return spec

    def __len__(self) -> int:
        return len(self._specs)

    # -------------------------------------------------------------- 호출

    def call(self, ctx: ToolContext, name: str, args: object) -> dict[str, Any]:
        """도구 호출 → 봉투. 순서: 없는 도구(NOT_FOUND) → 모드·등급(POLICY_DENIED) → 인자 스키마(INVALID_INPUT) →
        기본값 채움 → 핸들러(MatfitError는 그 코드, 그 밖의 예외는 INTERNAL) → 결과 상한(INTERNAL) → 감사 로그."""
        return self._run(ctx, name, args, None)

    def reject(self, ctx: ToolContext, name: str, error: MatfitError, args: object = None) -> dict[str, Any]:
        """핸들러를 부르지 않고 오류 봉투를 만든다(예: CLI `--args` JSON 형식 오류). 감사 로그도 남긴다."""
        return self._run(ctx, name, {} if args is None else args, error)

    def _run(self, ctx: ToolContext, name: str, args: object, preset: MatfitError | None) -> dict[str, Any]:
        session = ctx.session
        ws = ctx.workspace
        sink = ws.audit_sink()                     # 호출 시작 때 열린 프로젝트(없으면 사용자 설정 폴더)
        start_root = ws.root
        session.seq += 1
        seq = session.seq
        t0 = time.perf_counter()
        spec = self._specs.get(name)
        info = CallInfo()
        hctx = ctx.with_call(info)                 # 핸들러용 사본(같은 workspace·session·settings)
        data: object = None
        err: MatfitError | None = None
        started = False

        def record(phase: str | None, ok: bool | None, code: str | None, duration_ms: int | None) -> dict[str, Any]:
            arg_run = args.get("run_id") if isinstance(args, Mapping) and isinstance(args.get("run_id"), str) else None
            rec: dict[str, Any] = {
                "v": AUDIT_VERSION, "time_utc": now_utc(sink), "session_id": session.session_id, "seq": seq,
                "client": session.client, "mode": str(session.mode), "tool": name,
                "tier": None if spec is None else spec.tier.name, "args_sha256": args_sha256(args),
                "args": truncate_args(args), "ok": ok, "code": code,
                "run_id": arg_run if arg_run is not None else info.run_id,
                "duration_ms": duration_ms, "toolset_version": TOOLSET_VERSION,
                "project_root": None if start_root is None else str(start_root)}
            if phase is not None:
                rec["phase"] = phase
            if phase == "start":
                rec["manifest_hash"] = manifest_hash_of(ws.current)
            elif phase == "end":
                root_after = info.project_root_after
                if root_after is None and ws.root is not None:
                    root_after = str(ws.root)
                rec.update({
                    "manifest_hash_after": (info.manifest_hash_after if info.manifest_hash_after is not None
                                            else manifest_hash_of(ws.current)),
                    "project_root_after": root_after, "approval_id": info.approval_id, "cost": info.cost,
                    "charge_id": info.charge_id, "created": list(info.created[:MAX_CREATED]), "policy": info.policy})
            elif info.created:                     # R0 한 줄: request_human_action만 created(§9.10)
                rec["created"] = list(info.created[:MAX_CREATED])
            return rec

        def before_handler() -> None:
            """R1 이상: 핸들러 전에 시작 줄. 기록하지 못하면 실행하지 않는다(§3)."""
            nonlocal started
            if spec is None or spec.tier < Tier.R1:
                return
            try:
                write_audit(sink, record("start", None, None, None))
            except Exception as e:  # noqa: BLE001 - 어떤 기록 실패든 쓰기 도구는 멈춘다
                why = e.message if isinstance(e, MatfitError) else f"{type(e).__name__}: {e}"
                raise MatfitError(ErrorCode.INTERNAL, internal_error(f"audit_write_failed: {why}")[:MAX_INTERNAL_MESSAGE]) from e
            started = True

        try:
            self._admit(ctx, spec, name)
            if preset is not None:
                raise preset
            data = self._invoke(hctx, spec, name, args, before_handler)  # type: ignore[arg-type]
        except MatfitError as e:
            err = e
        except Exception as e:  # noqa: BLE001 - 도구 버그·예기치 않은 오류도 봉투로 돌려준다
            err = MatfitError(ErrorCode.INTERNAL, internal_error(f"{type(e).__name__}: {e}")[:MAX_INTERNAL_MESSAGE])
        env: dict[str, Any] = {"ok": err is None, "tool": name, "session_id": session.session_id, "seq": seq,
                               "toolset_version": TOOLSET_VERSION,
                               "warnings": [str(w)[:MAX_WARNING] for w in info.warnings]}
        if err is None:
            env["data"] = data
            h = data.get("manifest_hash") if isinstance(data, Mapping) else None
            if isinstance(h, str) and HASH_RE.fullmatch(h):
                ws.issue(h)                        # 지금 epoch에 발급(§9.6.5) — 실패한 호출의 값은 남기지 않는다
        else:
            code = str(err.code)
            forced = getattr(err, "hint", None)        # NoOpenProject: 도구와 무관하게 project_recent·project_open
            env["error"] = {
                "code": code, "message": str(err.message),
                "issues": [{"path": i.path, "message": i.message, "severity": i.severity} for i in err.issues],
                "retryable": bool(err.retryable),
                "hint": list(forced) if forced is not None else
                list(spec.hints.get(code, ())) if spec is not None else []}
            detail = error_detail(err)
            if detail:
                env["error"]["detail"] = detail
        end = record("end" if started else None, err is None, None if err is None else str(err.code),
                     int(round((time.perf_counter() - t0) * 1000.0)))
        try:
            write_audit(sink, end)
        except Exception as e:  # noqa: BLE001 - R0 호출은 감사 기록 실패에도 결과를 준다(§3)
            why = e.message if isinstance(e, MatfitError) else f"{type(e).__name__}: {e}"
            env["warnings"].append(f"audit_write_failed: {why}"[:MAX_WARNING])
        return env

    @staticmethod
    def _admit(ctx: ToolContext, spec: ToolSpec | None, name: str) -> None:
        """없는 도구(NOT_FOUND) → 모드·등급 정책(R3는 어느 모드도, 그 밖은 MODE_MAX_TIER 초과면 POLICY_DENIED)."""
        if spec is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"도구를 찾을 수 없습니다: {name}",
                              issues=(_issue(ErrorCode.NOT_FOUND, "tool", f"등록되지 않은 도구: {name}"),))
        mode = ctx.session.mode
        allowed = MODE_MAX_TIER[mode]
        if spec.tier == Tier.R3 or spec.tier > allowed:
            human = spec.tier == Tier.R3
            why = (f"도구 {name}은 사람만 할 수 있는 작업({tier_ko(spec.tier.name)} 등급 {spec.tier.name})이라 어느 연결 모드에서도 "
                   f"부를 수 없습니다(지금 {mode_ko(mode)}, {mode}). GUI에서 하세요" if human
                   else f"지금 연결 모드({mode_ko(mode)}, {mode})에서는 쓸 수 없는 기능입니다. 도구 {name}은 "
                        f"{tier_ko(spec.tier.name)} 등급({spec.tier.name})이고 이 모드는 {tier_ko(allowed.name)} 등급"
                        f"({allowed.name})까지만 허용합니다")
            # A2 §9.4 1단계·§9.8.4: 봉투 detail.reason(모드·등급 = MODE_TIER, 사람 전용 R3 = HUMAN_ONLY)
            raise MatfitError(ErrorCode.POLICY_DENIED, why, issues=(_issue(ErrorCode.POLICY_DENIED, "tool", why),),
                              detail=(("reason", "HUMAN_ONLY" if human else "MODE_TIER"), ("mode", str(mode)),
                                      ("tier", spec.tier.name)))

    def _invoke(self, ctx: ToolContext, spec: ToolSpec, name: str, args: object,
                before_handler: Callable[[], None] = lambda: None) -> object:
        if not isinstance(args, Mapping):
            raise MatfitError(ErrorCode.INVALID_INPUT, "인자는 JSON 객체여야 합니다",
                              issues=(_issue(ErrorCode.INVALID_INPUT, "args", "인자는 JSON 객체여야 합니다"),))
        bad = _schema_errors(spec.input_schema, args)
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"입력값이 맞지 않습니다: {name}", issues=bad)
        filled = _with_defaults(spec.input_schema, args)
        before_handler()
        data = spec.handler(ctx, filled)  # type: ignore[arg-type]
        try:
            payload = to_jsonable(data)
            size = len(dumps(payload).encode("utf-8"))
        except (MatfitError, TypeError, ValueError) as e:
            raise MatfitError(ErrorCode.INTERNAL, internal_error(f"결과 직렬화 실패: {name}: {e}")[:MAX_INTERNAL_MESSAGE]) from e
        if size > MAX_RESULT_BYTES:
            raise MatfitError(ErrorCode.INTERNAL, internal_error(f"결과 상한 초과: {name} {size} B > {MAX_RESULT_BYTES} B"))
        return payload
