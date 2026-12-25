"""프로그램 단위 도구(R0, 단계 20 §10.4, since 0.4.0): project_recent(GUI 최근 프로젝트 목록), project_open(이 세션의
작업 프로젝트 열기·바꾸기). 둘 다 열린 프로젝트 없이 부를 수 있고, 사용자 설정(GUI 최근 목록)은 바꾸지 않는다.

A2(§9.3.7, since 0.5.0): project_create(R1, core) — 템플릿으로 새 프로젝트를 없거나 빈 폴더에 만들고 연다. 허용 부모
폴더(정책 `project_dirs` ∪ GUI 최근·고정 프로젝트의 부모, 바로 그 폴더만)·빈 폴더 검사는 이 도구가 `Path`로 먼저 하고,
만들기(`build_app` + `project_templates.create_project` + `agent/created.json`)는 호스트(`ProgramHost.create_project`,
bootstrap)가 한다. 만든 뒤 작업 공간을 그 프로젝트로 바꾸고(`epoch` + 1) GUI 최근 목록 맨 앞에 더한다.
`PROJECT_TOOLS`(이미 `build_toolset`에 등록)는 그대로 두고 새 튜플 `PROJECT_WRITE_TOOLS`로 낸다(등록은 P4, §9.13)."""
from __future__ import annotations

import errno
import os
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from ap_pkg_matfit.application import agent_policy
from ap_pkg_matfit.application.project_templates import TEMPLATE_IDS
from ap_pkg_matfit.domain.digest import clip_text
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from .. import TOOLSET_VERSION, guard
from ..spec import Tier, ToolContext, ToolSpec
from ..workspace import path_key
from .common import absolute_path, check_pattern, fit_budget, folder_name_issue, invalid, object_schema, service

SINCE = "0.4.0"
MAX_RECENT = 20
MAX_NAME = 80                   # 이름·ID 표시 길이
MAX_PATH = 1024                 # project_open 경로 입력 최대 길이(서버 검증 보조)
_BAD_NAME_ERRNOS = frozenset({errno.ENAMETOOLONG, errno.EINVAL})
_BAD_NAME_WINERRORS = frozenset({123, 161, 206})   # ERROR_INVALID_NAME·ERROR_BAD_PATHNAME·ERROR_FILENAME_EXCED_RANGE


def _listed(fn: Any) -> tuple[str, ...]:
    """사용자 설정 목록(못 읽으면 빈 목록 — 설정 파일은 보조 정보)."""
    if fn is None:
        return ()
    try:
        return tuple(str(p) for p in fn() if isinstance(p, str) and p.strip())
    except Exception:  # noqa: BLE001
        return ()


def _settings_note(host: Any) -> str | None:
    """호스트가 사용자 설정을 못 읽었으면 그 사유(목록은 빈 것), 아니면 None."""
    fn = getattr(host, "settings_problem", None)
    if fn is None:
        return None
    try:
        note = fn()
    except Exception:  # noqa: BLE001 - 보조 정보
        return None
    return clip_text(note, 400) if isinstance(note, str) and note else None


def _clip(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return clip_text(value, MAX_NAME) or None


def _project_recent(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    ws = ctx.workspace
    host = ws.host
    recent = _listed(getattr(host, "recent_projects", None))
    pinned = _listed(getattr(host, "pinned_projects", None))
    pinned_keys = {path_key(p) for p in pinned}
    order: list[str] = []
    seen: set[str] = set()
    for p in (*recent, *pinned):            # GUI 최근 목록 순서 그대로, 최근 목록에 없는 고정 프로젝트는 뒤에
        k = path_key(p)
        if k not in seen:
            seen.add(k)
            order.append(p)
    limit = int(args["limit"])
    rows = []
    for p in order[:limit]:
        peek = host.peek_project(p)         # type: ignore[union-attr] - order가 있으면 host가 있다
        rows.append({"path": p, "name": _clip(peek.name), "project_id": _clip(peek.project_id),
                     "exists": bool(peek.exists), "is_project": bool(peek.is_project),
                     "pinned": path_key(p) in pinned_keys})
    root = ws.root
    data: dict[str, Any] = {"projects": rows, "projects_more": max(len(order) - limit, 0),
                            "current": None if root is None else str(root), "settings_note": _settings_note(host)}
    return fit_budget(data, ("projects",))


PROJECT_RECENT = ToolSpec(
    name="project_recent", title="최근 프로젝트", tier=Tier.R0, since=SINCE, handler=_project_recent, core=True,
    input_schema=object_schema({"limit": {"type": "integer", "minimum": 1, "maximum": MAX_RECENT, "default": 10,
                                          "description": f"최대 개수(1~{MAX_RECENT}, 기본 10)"}}),
    description=(
        "사용 시점: 시작(프로그램). 이 PC 사용자의 최근 프로젝트 목록을 GUI(1. 환경 탭 '최근 프로젝트')와 같은 출처(사용자 설정)"
        "에서 순서 그대로 준다: 첫 항목이 GUI에서 가장 최근에 연 프로젝트이고, 최근 목록에 없는 고정 프로젝트는 뒤에 "
        "붙는다. 항목: path(절대 경로), name·project_id(project.json, 없으면 null), exists(폴더 있음), "
        "is_project(프로젝트 파일 있음), pinned(고정). current = 이번 연결에서 지금 열린 프로젝트 경로(없으면 null). "
        "settings_note = 사용자 설정 파일을 못 읽어 목록이 비었을 때 그 사유(아니면 null). "
        "사용자가 프로젝트를 말하면 이름·경로로 찾아 그 path를 project_open에 넣는다. 말하지 않았으면 첫 항목을 열지 "
        "사용자에게 확인한다. 목록을 바꾸지 않는다(읽기)."))


def _bad_path(raw: str) -> str | None:
    """열기 전에 거르는 쓸 수 없는 경로: NUL 문자, 인코딩할 수 없는 문자, OS가 이름으로 받지 않는 경로(너무 김·잘못된
    문자). 없는 경로는 여기서 거르지 않는다(열 때 NOT_FOUND)."""
    if "\x00" in raw:
        return "경로에 NUL 문자(\\x00)가 있습니다"
    try:
        os.stat(raw)
    except ValueError as e:             # 인코딩할 수 없는 문자 등
        return f"쓸 수 없는 경로입니다: {e}"
    except OSError as e:
        if e.errno in _BAD_NAME_ERRNOS or getattr(e, "winerror", None) in _BAD_NAME_WINERRORS:
            return f"쓸 수 없는 경로입니다: {e.strerror or e}"
    return None


def _invalid_path(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "path", msg),))


def _project_open(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    raw = str(args["path"])
    if not raw.strip() or not Path(raw).is_absolute():
        raise _invalid_path("path는 프로젝트 폴더의 절대 경로여야 합니다(project_recent의 path를 그대로 넣으세요)")
    bad = _bad_path(raw)
    if bad is not None:
        raise _invalid_path(f"{bad} (project_recent의 path를 그대로 넣으세요)")
    ws = ctx.workspace
    previous = ws.root
    ws.open(Path(raw))
    ps = service(ctx, "project_service")
    m = ps.load()
    return {"project_root": str(ws.root), "project_id": m.project_id, "name": clip_text(m.name, MAX_NAME),
            "manifest_hash": ps.manifest_hash(), "previous": None if previous is None else str(previous)}


PROJECT_OPEN = ToolSpec(
    name="project_open", title="프로젝트 열기", tier=Tier.R0, since=SINCE, handler=_project_open, core=True,
    input_schema=object_schema({"path": {"type": "string", "maxLength": MAX_PATH,
                                         "description": "프로젝트 폴더 절대 경로(project_recent의 path)"}}, ["path"]),
    hints=MappingProxyType({"NOT_FOUND": ("project_recent",), "INVALID_INPUT": ("project_recent",)}),
    description=(
        "사용 시점: 시작(프로그램). 프로젝트 폴더(절대 경로)를 이번 연결의 작업 프로젝트로 연다. 그 뒤 project_overview·"
        "run_*·result_*·journal_* 도구가 이 프로젝트를 다룬다. data: project_root, project_id, name, manifest_hash(프로젝트 상태 확인값), "
        "previous(전에 열려 있던 프로젝트 경로, 없으면 null). 같은 경로를 다시 열면 그대로 성공한다. 실패하면 열려 있던 "
        "프로젝트가 그대로 남는다: 절대 경로가 아니거나 쓸 수 없는 경로(NUL 문자 등)면 INVALID_INPUT, 폴더나 "
        "프로젝트 파일(project.json)이 없으면 NOT_FOUND(project_recent로 경로 확인), 예전 버전 프로젝트면 "
        "MIGRATION_REQUIRED(사람이 GUI에서 새 형식 사본으로 변환). 프로젝트를 바꾸면 이전 프로젝트의 run_id·결과를 섞지 "
        "않는다. GUI 최근 목록은 바꾸지 않는다(읽기 등급)."))

PROJECT_TOOLS: tuple[ToolSpec, ...] = (PROJECT_RECENT, PROJECT_OPEN)


# ---------------------------------------------------------------- project_create (A2 §9.3.7, R1, core)

CREATE_SINCE = "0.5.0"
PROJECT_ID_RE = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
GUI_DEFAULT_PROFILE = "local_dyna"      # GUI 새 프로젝트(템플릿)와 같은 기본 실행 프로필
TEMPLATE_ID_MAX = 40
FOLDER_NAME_MAX = 64
NAME_MAX = 80
PROFILE_ID_MAX = 80
CREATE_HINT = ("request_human_action",)


def _denied_dir(message: str, path: str, allowed: tuple[str, ...], note: str | None) -> MatfitError:
    detail: list[tuple[str, Any]] = [("reason", "PROJECT_DIR"), ("path", path), ("allowed", list(allowed))]
    if note:
        detail.append(("settings_note", note))
    return guard.GuardError(ErrorCode.POLICY_DENIED, message, hint=CREATE_HINT, retryable=False, detail=tuple(detail),
                            issues=(Issue(ErrorCode.POLICY_DENIED, "parent_dir", message),))


def _policy_invalid(load: Any, path: str, allowed: tuple[str, ...]) -> MatfitError:
    """정책 파일 오류로 정책 `project_dirs`를 빈 것으로 봤는데 부모가 최근·고정 프로젝트 부모도 아닐 때(§9.8.2 닫힌 쪽)."""
    where = ", ".join(allowed) if allowed else "없음"
    msg = (f"에이전트 허용 기준 파일에 오류가 있어 허용 폴더 설정(project_dirs)을 쓰지 않습니다: {load.error} ({load.path}). "
           f"지금 허용된 부모 폴더: {where}")[:600]
    detail = (("reason", "POLICY_INVALID"), ("path", load.error_path), ("message", str(load.error)),
              ("policy_path", load.path), ("allowed", list(allowed)))
    return guard.GuardError(ErrorCode.POLICY_DENIED, msg, hint=CREATE_HINT, retryable=False, detail=detail,
                            issues=(Issue(ErrorCode.POLICY_DENIED, "parent_dir", msg),))


def _create_failed(e: BaseException, path: Path) -> MatfitError:
    """만들기·열기 도중 실패: 그 오류 코드 + detail{reason: create_failed, path}(반쯤 만든 폴더는 지우지 않는다)."""
    if isinstance(e, MatfitError):
        code, msg, issues = e.code, e.message, e.issues
    else:
        code, msg, issues = ErrorCode.INTERNAL, f"{type(e).__name__}: {e}", ()
    msg = (f"{msg} — 폴더 {path}는 반쯤 만들어졌을 수 있습니다(지우지 않음). 다른 folder_name을 쓰거나 "
           "request_human_action kind delete로 사람에게 지워 달라고 요청하세요")[:600]
    return guard.GuardError(code, msg, hint=CREATE_HINT, retryable=False,
                            detail=(("reason", "create_failed"), ("path", str(path))), issues=tuple(issues))


def _target_problem(target: Path) -> str | None:
    """대상 폴더가 없거나 빈 폴더면 None, 아니면 사유(쓰지 않는다)."""
    try:
        if target.is_symlink():
            return "링크(바로 가기)입니다"
        if not target.exists():
            return None
        if not target.is_dir():
            return "같은 이름의 파일이 있습니다"
        if (target / "project.json").is_file():
            return "이미 프로젝트입니다. 열려면 project_open을 쓰세요"
        if any(target.iterdir()):
            return "비어 있지 않습니다"
    except OSError as e:
        return f"확인할 수 없습니다: {e.strerror or e}"
    return None


def _project_create(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    ws = ctx.workspace
    host = ws.host
    # 1. 입력 검사(아무것도 쓰기 전)
    parent_raw = absolute_path(args.get("parent_dir"), "parent_dir")
    project_id = check_pattern(args.get("project_id"), PROJECT_ID_RE, "project_id",
                               "프로젝트 ID(영문·숫자로 시작, 영문·숫자·_·.·-, 64자 이하)")
    folder = str(args.get("folder_name") or project_id)
    why = folder_name_issue(folder)
    if why is not None:
        raise invalid("folder_name", f"폴더 이름으로 쓸 수 없습니다({why}): {folder!r}")
    name = " ".join(str(args.get("name") or project_id).split())[:NAME_MAX] or project_id
    template_id = str(args["template_id"])
    if template_id not in TEMPLATE_IDS:
        msg = f"알 수 없는 템플릿입니다: {template_id!r} — {', '.join(TEMPLATE_IDS)} 중 하나를 쓰세요"
        raise MatfitError(ErrorCode.NOT_FOUND, msg, issues=(Issue(ErrorCode.NOT_FOUND, "template_id", msg),))
    create = getattr(host, "create_project", None) if host is not None else None
    if not callable(create):
        raise MatfitError(ErrorCode.INVALID_STATE, "이번 연결에서는 새 프로젝트를 만들 수 없습니다(앱에 연결되지 않은 상태)")
    # 2. 허용 부모 폴더(§9.8.7): 정책 project_dirs ∪ GUI 최근·고정 프로젝트의 부모, 바로 그 폴더만
    recent = _listed(getattr(host, "recent_projects", None))
    pinned = _listed(getattr(host, "pinned_projects", None))
    load = guard.policy(ctx)
    check = agent_policy.check_project_parent(str(parent_raw), load, recent, pinned)
    note = _settings_note(host)
    if check.inside_project:
        raise _denied_dir(f"부모 폴더가 다른 프로젝트 안입니다: {parent_raw}", str(parent_raw), check.allowed, note)
    if not check.ok and not load.ok:
        raise _policy_invalid(load, str(parent_raw), check.allowed)
    if not check.ok:
        where = ", ".join(check.allowed) if check.allowed else "없음 — 사람이 에이전트 허용 기준 파일의 project_dirs에 적어야 합니다"
        raise _denied_dir(f"새 프로젝트를 만들 수 없는 부모 폴더입니다: {parent_raw} (허용: {where})"[:600], str(parent_raw),
                          check.allowed, note)
    parent = Path(parent_raw).resolve()
    if not parent.is_dir():
        msg = f"부모 폴더를 찾을 수 없습니다: {parent}"
        raise MatfitError(ErrorCode.NOT_FOUND, msg, issues=(Issue(ErrorCode.NOT_FOUND, "parent_dir", msg),))
    # 3. 대상 폴더: 없거나 빈 폴더
    target = parent / folder
    problem = _target_problem(target)
    if problem is not None:
        msg = f"대상 폴더 {target}: {problem}"
        raise MatfitError(ErrorCode.INVALID_INPUT, msg, detail=(("reason", "folder_not_empty"), ("path", str(target))),
                          issues=(Issue(ErrorCode.INVALID_INPUT, "folder_name", msg),))
    # 4. 실행 프로필
    profile_id = str(args.get("profile_id") or getattr(host, "default_profile", None) or GUI_DEFAULT_PROFILE)
    exists = getattr(host, "profile_exists", None)
    if callable(exists) and not exists(profile_id):
        msg = f"솔버 실행 설정을 찾을 수 없습니다: {profile_id}"
        raise MatfitError(ErrorCode.NOT_FOUND, msg, issues=(Issue(ErrorCode.NOT_FOUND, "profile_id", msg),))
    # 5. 만들기(호스트) → agent/created.json(§9.11) → 열기(작업 공간 전환, epoch + 1)
    session = ctx.session
    created_by = f"agent:{session.session_id}"
    clock = ws.clock()
    now = str(clock.now_utc()) if clock is not None else ""
    provenance = {"v": 1, "created_by": created_by, "session_id": session.session_id, "client": session.client,
                  "created_utc": now, "template_id": template_id, "profile_id": profile_id,
                  "toolset_version": TOOLSET_VERSION}
    previous = ws.root
    try:
        create(target, template_id, project_id, name, profile_id, provenance)
        ws.open(target)
    except Exception as e:  # noqa: BLE001 - 작업 공간은 이전 프로젝트 그대로
        raise _create_failed(e, target) from e
    app = ws.require()
    root = str(ws.root)
    info = ctx.call_info
    if info is not None:
        info.add_created("project", root)
    # 6. GUI 최근 목록 맨 앞(실패하면 경고만)
    remember = getattr(host, "remember_project", None)
    added = False
    if callable(remember):
        try:
            added = bool(remember(root))
        except Exception:  # noqa: BLE001 - 보조 정보
            added = False
    if not added and info is not None:
        info.warnings.append(f"recent_not_updated: {_settings_note(host) or '사용자 설정을 쓰지 못했습니다'}")
    ps = app.project_service
    m = ps.load()
    return {"project_root": root, "project_id": m.project_id, "name": clip_text(m.name, MAX_NAME),
            "template_id": template_id, "profile_id": m.default_profile, "recipe_path": f"recipes/{template_id}.yaml",
            "cases_n": len(m.cases), "manifest_hash": ps.manifest_hash(),
            "previous": None if previous is None else str(previous), "recent_added": added, "created_by": created_by}


PROJECT_CREATE = ToolSpec(
    name="project_create", title="새 프로젝트 만들기", tier=Tier.R1, since=CREATE_SINCE, handler=_project_create,
    core=True,
    input_schema=object_schema({
        "parent_dir": {"type": "string", "maxLength": MAX_PATH,
                       "description": ("새 프로젝트 폴더를 둘 부모 폴더 절대 경로: server_info.budget.project_dirs 중 "
                                       "하나(그 아래 하위 폴더는 안 됨)")},
        "project_id": {"type": "string", "maxLength": 64,
                       "description": "프로젝트 ID(영문·숫자로 시작, 영문·숫자·_·.·-)"},
        "template_id": {"type": "string", "maxLength": TEMPLATE_ID_MAX,
                        "description": ("템플릿: standard_2stage(굽힘+CHIT 2단계) · bending_3point · chit_impact · tape_static(테이프 "
                                        "DCB·ENF) · tape_static_fast(그 뒤에 듀폰 프레임 고속 단계까지) · tape_fast(듀폰 프레임만, 한 속도 "
                                        "카드) · tape_fast_shear(고속 전단, 한 속도 카드) · compression_static(압축). 테이프와 압축은 예시 데이터와 확정까지 있어 바로 실행하고 솔버 실행 설정은 mock_test로 "
                                        "정해진다")},
        "folder_name": {"type": "string", "maxLength": FOLDER_NAME_MAX,
                        "description": "새 폴더 이름(안 주면 project_id). 없거나 빈 폴더여야 합니다"},
        "name": {"type": "string", "maxLength": NAME_MAX, "description": "표시 이름(안 주면 project_id)"},
        "profile_id": {"type": "string", "maxLength": PROFILE_ID_MAX,
                       "description": "기본 솔버 실행 설정(안 주면 서버 기본, 없으면 local_dyna)"},
    }, ["parent_dir", "project_id", "template_id"]),
    hints=MappingProxyType({"POLICY_DENIED": CREATE_HINT, "INVALID_INPUT": ("project_recent", "project_open"),
                            "NOT_FOUND": ("project_recent", "request_human_action"),
                            "INVALID_STATE": CREATE_HINT}),
    description=(
        "화면: 1. 환경(새 프로젝트, R1 초안 쓰기: 초안까지·실행까지 모드). GUI '새 프로젝트(템플릿)'와 같은 프로젝트를 부모 폴더 "
        "아래 새 폴더(없거나 빈 폴더)에 만들고 이번 연결의 작업 프로젝트로 연다(열린 프로젝트 없이도 된다). 부모 "
        "폴더는 server_info.budget.project_dirs(허용 기준 파일의 project_dirs + GUI 최근 프로젝트가 있는 폴더) 중 "
        "하나와 같아야 한다 — 아니면 "
        "POLICY_DENIED PROJECT_DIR(request_human_action kind setup). 비어 있지 않은 폴더·기존 프로젝트는 INVALID_INPUT "
        "folder_not_empty(덮어쓰지 않음). 만든 프로젝트는 GUI 최근 목록 맨 앞에 들어간다. data: project_root, "
        "project_id, name, template_id, profile_id, recipe_path, cases_n, manifest_hash(바로 쓰기 도구에 넣는다), "
        "previous, recent_added, created_by. 이전 프로젝트의 manifest_hash·run_id는 더 쓰지 않는다."))

PROJECT_WRITE_TOOLS: tuple[ToolSpec, ...] = (PROJECT_CREATE,)
