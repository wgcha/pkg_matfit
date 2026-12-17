"""도구 등록·호출(단계 20 §2·§3): 정책(모드·등급) → 인자 스키마 검사 → 기본값 채움 → 핸들러 → 결과 봉투,
호출마다 감사 로그 한 줄. `call`은 예외를 밖으로 내지 않고 항상 봉투(dict)를 돌려준다.

R1 이상 도구(쓰기)는 핸들러 전에 시작 줄(`phase: "start"`)을 먼저 남기고, 그 기록이 실패하면 실행하지 않고
`INTERNAL`이다. 끝 줄은 평소 기록에 `phase: "end"`를 더한 것이다(§3: R1 이상은 시작·끝 두 줄). R0 줄은 그대로.

감사 로그 위치는 호출을 시작할 때 정한다(§10.4): 열린 프로젝트가 있으면 `<project>/agent/audit.jsonl`, 없으면 사용자
설정 폴더 `agent/audit.jsonl`(작업 공간 호스트의 기록기). 열린 프로젝트가 없어 난 오류(`NoOpenProject`)의 hint는
`project_recent`·`project_open`이다."""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Mapping

from jsonschema import Draft202012Validator

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable

from . import TOOLSET_VERSION
from .audit import AUDIT_VERSION, args_sha256, now_utc, truncate_args, write_audit
from .schema_rules import schema_issues
from .spec import MAX_DESCRIPTION, MODE_MAX_TIER, NAME_RE, Tier, ToolContext, ToolSpec

MAX_RESULT_BYTES = 8192
MAX_INTERNAL_MESSAGE = 300
MAX_WARNING = 200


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
            raise MatfitError(ErrorCode.NOT_FOUND, f"도구 없음: {name}",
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
        sink = ctx.workspace.audit_sink()          # 호출 시작 때 열린 프로젝트(없으면 사용자 설정 폴더)
        session.seq += 1
        seq = session.seq
        t0 = time.perf_counter()
        spec = self._specs.get(name)
        data: object = None
        err: MatfitError | None = None
        started = False

        def record(phase: str | None, ok: bool | None, code: str | None, duration_ms: int | None) -> dict[str, Any]:
            rec: dict[str, Any] = {
                "v": AUDIT_VERSION, "time_utc": now_utc(sink), "session_id": session.session_id, "seq": seq,
                "client": session.client, "mode": str(session.mode), "tool": name,
                "tier": None if spec is None else spec.tier.name, "args_sha256": args_sha256(args),
                "args": truncate_args(args), "ok": ok, "code": code,
                "run_id": args.get("run_id") if isinstance(args, Mapping) and isinstance(args.get("run_id"), str)
                else None,
                "duration_ms": duration_ms, "toolset_version": TOOLSET_VERSION}
            if phase is not None:
                rec["phase"] = phase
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
                raise MatfitError(ErrorCode.INTERNAL, f"audit_write_failed: {why}"[:MAX_INTERNAL_MESSAGE]) from e
            started = True

        try:
            self._admit(ctx, spec, name)
            if preset is not None:
                raise preset
            data = self._invoke(ctx, spec, name, args, before_handler)  # type: ignore[arg-type]
        except MatfitError as e:
            err = e
        except Exception as e:  # noqa: BLE001 - 도구 버그·예기치 않은 오류도 봉투로 돌려준다
            err = MatfitError(ErrorCode.INTERNAL, f"{type(e).__name__}: {e}"[:MAX_INTERNAL_MESSAGE])
        env: dict[str, Any] = {"ok": err is None, "tool": name, "session_id": session.session_id, "seq": seq,
                               "toolset_version": TOOLSET_VERSION, "warnings": []}
        if err is None:
            env["data"] = data
        else:
            code = str(err.code)
            forced = getattr(err, "hint", None)        # NoOpenProject: 도구와 무관하게 project_recent·project_open
            env["error"] = {
                "code": code, "message": str(err.message),
                "issues": [{"path": i.path, "message": i.message, "severity": i.severity} for i in err.issues],
                "retryable": bool(err.retryable),
                "hint": list(forced) if forced is not None else
                list(spec.hints.get(code, ())) if spec is not None else []}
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
            raise MatfitError(ErrorCode.NOT_FOUND, f"도구 없음: {name}",
                              issues=(_issue(ErrorCode.NOT_FOUND, "tool", f"등록되지 않은 도구: {name}"),))
        mode = ctx.session.mode
        allowed = MODE_MAX_TIER[mode]
        if spec.tier == Tier.R3 or spec.tier > allowed:
            why = (f"{spec.tier.name} 도구는 사람 전용이라 어느 모드에서도 부를 수 없다(모드 {mode})"
                   if spec.tier == Tier.R3
                   else f"{mode} 모드는 {allowed.name}까지만 허용한다(도구 {name}은 {spec.tier.name})")
            raise MatfitError(ErrorCode.POLICY_DENIED, why, issues=(_issue(ErrorCode.POLICY_DENIED, "tool", why),))

    def _invoke(self, ctx: ToolContext, spec: ToolSpec, name: str, args: object,
                before_handler: Callable[[], None] = lambda: None) -> object:
        if not isinstance(args, Mapping):
            raise MatfitError(ErrorCode.INVALID_INPUT, "인자는 JSON 객체여야 한다",
                              issues=(_issue(ErrorCode.INVALID_INPUT, "args", "인자는 JSON 객체여야 한다"),))
        bad = _schema_errors(spec.input_schema, args)
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"인자 검사 실패: {name}", issues=bad)
        filled = _with_defaults(spec.input_schema, args)
        before_handler()
        data = spec.handler(ctx, filled)  # type: ignore[arg-type]
        try:
            payload = to_jsonable(data)
            size = len(dumps(payload).encode("utf-8"))
        except (MatfitError, TypeError, ValueError) as e:
            raise MatfitError(ErrorCode.INTERNAL, f"결과 직렬화 실패: {name}: {e}"[:MAX_INTERNAL_MESSAGE]) from e
        if size > MAX_RESULT_BYTES:
            raise MatfitError(ErrorCode.INTERNAL, f"결과 상한 초과: {name} {size} B > {MAX_RESULT_BYTES} B(도구 결함)")
        return payload
