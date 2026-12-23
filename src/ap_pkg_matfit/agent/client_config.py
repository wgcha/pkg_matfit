"""MCP 클라이언트 설정 병합 규칙(A3 §10.1·§10.4, 순수 함수 — 파일 읽기·쓰기는 진입점 `agent_connect`).

Gemini CLI 작업 폴더 설정(`<workspace>/.gemini/settings.json`, workspace = 설치 폴더)에 `mcpServers.matfit`만 넣고,
기본으로 Gemini 내장 셸·파일 쓰기 도구를 `tools.exclude`에 더한다. 서버는 프로그램 단위라 프로젝트 없이 시작한다
(args에 `--project` 없음, §10.4). 무엇을 더했는지는 기록(사용자 설정 폴더 `agent/connect_gemini.json`)에 남겨 해제 때
그것만 지운다(사용자가 원래 가진 exclude 항목·다른 서버·다른 키는 그대로). 예전 프로젝트 단위 연결(§10.1)의 기록은
`<project>/agent/connect_gemini.json`이었다(같은 상대 경로, 정리 대상).
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from .spec import Mode

SERVER_KEY = "matfit"                       # 밑줄 없음: Gemini CLI가 mcp_{서버}_{도구}로 부르고 밑줄로 나눈다
CLIENTS = ("gemini",)
GEMINI_SETTINGS_REL = ".gemini/settings.json"
GEMINI_RECORD_REL = "agent/connect_gemini.json"     # 사용자 설정 폴더 기준(§10.4); 예전 연결은 프로젝트 기준(§10.1)
GEMINI_CLIENT_NAME = "gemini-cli"
# Gemini CLI 내장 도구 중 셸 실행·파일 쓰기(문서 geminicli.com/docs/reference/tools, 2026-12-16 확인). 읽기 도구는 둔다.
GEMINI_SHELL_WRITE_TOOLS = ("run_shell_command", "write_file", "replace")
GEMINI_TIMEOUT_MS = 600_000
SERVER_DESCRIPTION = "pkg_matfit 재료 피팅 도구"
RECORD_NAME_LISTS = ("excluded_builtin", "created")     # 기록에서 해제에 쓰는 목록(문자열 목록이어야 한다)


def server_args(project: str | None, mode: Mode | str, client_name: str | None = None,
                toolset: str | None = None, frozen: bool = False) -> list[str]:
    """`python <args>`로 MCP stdio 서버를 띄우는 인자(`-m ap_pkg_matfit.cli mcp …`, 설치본 `matfit.exe`면 `mcp …`).
    `project`가 None이면 프로젝트 없이 시작한다(프로그램 단위, §10.4)."""
    args = ["mcp"] if frozen else ["-m", "ap_pkg_matfit.cli", "mcp"]
    if project is not None:
        args += ["--project", str(project)]
    args += ["--mode", str(Mode(mode))]
    if client_name:
        args += ["--client-name", client_name]
    if toolset and toolset != "full":
        args += ["--toolset", toolset]
    return args


def server_entry(python: str, workspace: str, mode: Mode | str, client_name: str | None = GEMINI_CLIENT_NAME,
                 frozen: bool = False) -> dict[str, Any]:
    """`mcpServers.matfit` 항목(Gemini CLI 형식: command·args·cwd·timeout·trust·description). 서버는 프로젝트 없이
    시작하고(args에 `--project` 없음) 작업 폴더(`cwd`)는 workspace다(§10.4)."""
    return {"command": str(python), "args": server_args(None, mode, client_name, frozen=frozen), "cwd": str(workspace),
            "timeout": GEMINI_TIMEOUT_MS, "trust": False, "description": SERVER_DESCRIPTION}


def _invalid(path: str, message: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, message, issues=(Issue(ErrorCode.INVALID_INPUT, path, message),))


def parse_settings(text: str | None, where: str = GEMINI_SETTINGS_REL) -> dict[str, Any]:
    """설정 파일 글 → 객체. 없으면(None·빈 글) 빈 객체, JSON 객체가 아니면(주석 포함) INVALID_INPUT."""
    if text is None or not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{where}가 JSON이 아니어서(주석·끝 쉼표 등) 자동으로 고치지 않는다",
                          issues=(Issue(ErrorCode.INVALID_INPUT, where, f"JSON 형식 오류 {e.lineno}행 {e.colno}열: "
                                        f"{e.msg}"),)) from e
    if not isinstance(data, dict):
        raise _invalid(where, f"{where}의 최상위가 JSON 객체가 아니다")
    return data


def record_problem(record: object) -> str | None:
    """연결 기록(사용자 설정 폴더 v2 항목·예전 프로젝트 기록) 모양 검사: JSON 객체이고 `excluded_builtin`·`created`가
    (있으면) 문자열 목록이어야 한다. 아니면 사유 — 호출하는 쪽은 그 기록을 못 읽는 기록으로 본다(해제가 엉뚱한 것을
    지우거나 형식 오류로 멈추지 않게). 맞으면 None."""
    if not isinstance(record, Mapping):
        return "기록이 JSON 객체가 아니다"
    for key in RECORD_NAME_LISTS:
        v = record.get(key)
        if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            return f"기록의 {key}가 문자열 목록이 아니다"
    return None


def _names(record: Mapping[str, Any] | None, key: str) -> tuple[str, ...]:
    """기록의 이름 목록(문자열 목록이 아니면 빈 것 — 모양 검사는 `record_problem`, 여기서는 멈추지 않게만)."""
    v = (record or {}).get(key)
    return tuple(x for x in v if isinstance(x, str)) if isinstance(v, (list, tuple)) else ()


def manual_snippet(entry: Mapping[str, Any], exclude: Sequence[str]) -> str:
    """설정 파일을 자동으로 고칠 수 없을 때 사람이 넣을 조각(JSON)."""
    snippet: dict[str, Any] = {"mcpServers": {SERVER_KEY: dict(entry)}}
    if exclude:
        snippet["tools"] = {"exclude": list(exclude)}
    return json.dumps(snippet, ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class MergeResult:
    settings: dict[str, Any]
    changed: bool
    excluded: tuple[str, ...]               # 이 연결이 관리하는(우리가 더한) tools.exclude 이름
    created: tuple[str, ...]                # 우리가 새로 만든 컨테이너 키(해제 때 비면 지움)


def _obj(parent: Mapping[str, Any], key: str, where: str) -> dict[str, Any] | None:
    v = parent.get(key)
    if v is None:
        return None
    if not isinstance(v, dict):
        raise _invalid(where, f"{where}가 객체가 아니다")
    return v


def merge_gemini(settings: Mapping[str, Any], entry: Mapping[str, Any], *, allow_shell: bool,
                 record: Mapping[str, Any] | None = None) -> MergeResult:
    """`mcpServers.matfit`를 넣고(있으면 바꿈) `tools.exclude`를 맞춘다. 원본은 바꾸지 않는다.

    exclude: `--allow-shell`이 아니면 셸·파일 쓰기 도구 중 없는 것을 더한다. 전에 우리가 더한 것(record)이 이제 필요
    없으면(`--allow-shell`) 그것만 뺀다. 사용자가 원래 넣어 둔 이름은 건드리지 않고 관리 목록에도 넣지 않는다."""
    before = copy.deepcopy(dict(settings))
    out = copy.deepcopy(dict(settings))
    prev_created = _names(record, "created")
    created: list[str] = []
    servers = _obj(out, "mcpServers", "mcpServers")
    if servers is None:
        servers = out["mcpServers"] = {}
        created.append("mcpServers")
    servers[SERVER_KEY] = copy.deepcopy(dict(entry))
    ours = list(_names(record, "excluded_builtin"))
    want = () if allow_shell else GEMINI_SHELL_WRITE_TOOLS
    tools = _obj(out, "tools", "tools")
    exclude = None if tools is None else tools.get("exclude")
    if exclude is not None and not (isinstance(exclude, list) and all(isinstance(x, str) for x in exclude)):
        raise _invalid("tools.exclude", "tools.exclude가 문자열 목록이 아니다")
    managed = [n for n in ours if n in want and exclude is not None and n in exclude]
    if exclude is not None:
        drop = {n for n in ours if n not in want}
        if drop:
            tools["exclude"] = exclude = [n for n in exclude if n not in drop]   # type: ignore[index]
    add = [n for n in want if exclude is None or n not in exclude]
    if add:
        if tools is None:
            tools = out["tools"] = {}
            created.append("tools")
        if exclude is None:
            exclude = tools["exclude"] = []
            created.append("tools.exclude")
        exclude.extend(add)
        managed += add
    keep_created = [c for c in prev_created if c not in created and _present(out, c)]
    return MergeResult(out, out != before, tuple(sorted(dict.fromkeys(managed))),
                       tuple(sorted(dict.fromkeys([*keep_created, *created]))))


def _present(settings: Mapping[str, Any], dotted: str) -> bool:
    node: object = settings
    for part in dotted.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return False
        node = node[part]
    return True


def unmerge_gemini(settings: Mapping[str, Any], record: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """해제: `mcpServers.matfit`와 기록에 있는 exclude 이름만 지운다. 기록에 우리가 만든 컨테이너가 있으면 비었을 때
    지운다. 기록이 없으면 `mcpServers.matfit`만 지운다."""
    out = copy.deepcopy(dict(settings))
    before = copy.deepcopy(out)
    created = set(_names(record, "created"))
    servers = out.get("mcpServers")
    if isinstance(servers, dict) and SERVER_KEY in servers:
        del servers[SERVER_KEY]
        if not servers and "mcpServers" in created:
            del out["mcpServers"]
    ours = set(_names(record, "excluded_builtin"))
    tools = out.get("tools")
    if ours and isinstance(tools, dict) and isinstance(tools.get("exclude"), list):
        tools["exclude"] = [n for n in tools["exclude"] if n not in ours]
        if not tools["exclude"] and "tools.exclude" in created:
            del tools["exclude"]
        if not tools and "tools" in created:
            del out["tools"]
    return out, out != before


def settings_text(settings: Mapping[str, Any]) -> str:
    """쓰는 형식: 들여쓰기 2, 한글 그대로, 끝 줄바꿈. 키 순서는 원본 순서(새 키는 끝)."""
    return json.dumps(settings, ensure_ascii=False, indent=2) + "\n"
