"""MCP 클라이언트 설정 병합 규칙(A3 §10.1·§10.4·§10.6, 순수 함수 — 파일 읽기·쓰기는 진입점 `agent_connect`).

세 클라이언트(`CLIENTS`, 표 `CLIENT_SPECS`)를 같은 흐름에 태운다. 서버는 프로그램 단위라 프로젝트 없이 시작하고(args에
`--project` 없음, §10.4) 작업 폴더(workspace = 설치 폴더)의 클라이언트 설정만 쓴다. 무엇을 더했는지는 사용자 설정 폴더
`agent/connect_<client>.json` 기록에 남겨 해제 때 그것만 지운다(사용자가 원래 가진 항목·다른 서버·다른 키는 그대로).

- Gemini CLI: `<workspace>/.gemini/settings.json`에 `mcpServers.matfit`, 기본으로 내장 셸·파일 쓰기 도구를
  `tools.exclude`에 더한다. 예전 프로젝트 단위 연결(§10.1)의 기록은 `<project>/agent/connect_gemini.json`이었다.
- Codex CLI(§10.6): `<workspace>/.codex/config.toml`을 이 연결이 쓴다. TOML 쓰기 라이브러리 없이 고정 틀을 쓰고
  `tomllib`로 다시 읽어 확인한다(`codex_config_text`). 기본으로 `sandbox_mode = "read-only"`와 `[features]
  shell_tool = false`·`unified_exec = false`. 관리 값이 같고 더한 것이 허용 덤(다른 MCP 서버 표, matfit 도구별
  `approval_mode`·`output_token_limit`)뿐이면 우리 파일로 본다(`codex_file_state` "ours_with_extras",
  `codex_managed_diff`·`codex_extra_keys`), 해제는 관리 값만 빼고 다시 쓴다(`toml_document`).
- Claude Code(§10.6): `<workspace>/.mcp.json`에 `mcpServers.matfit`(type stdio), `.claude/settings.local.json`의
  `permissions.deny`에 내장 셸·파일 쓰기 도구, `enabledMcpjsonServers`에 `matfit`.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import tomllib
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from .spec import Mode

SERVER_KEY = "matfit"                       # 밑줄 없음: Gemini CLI가 mcp_{서버}_{도구}로 부르고 밑줄로 나눈다
CLIENTS = ("gemini", "codex", "claude")
GEMINI_SETTINGS_REL = ".gemini/settings.json"
GEMINI_RECORD_REL = "agent/connect_gemini.json"     # 사용자 설정 폴더 기준(§10.4); 예전 연결은 프로젝트 기준(§10.1)
GEMINI_CLIENT_NAME = "gemini-cli"
# Gemini CLI 내장 도구 중 셸 실행·파일 쓰기(문서 geminicli.com/docs/reference/tools, 2026-12-16 확인). 읽기 도구는 둔다.
GEMINI_SHELL_WRITE_TOOLS = ("run_shell_command", "write_file", "replace")
GEMINI_TIMEOUT_MS = 600_000
SERVER_DESCRIPTION = "pkg_matfit 재료 피팅 도구"
RECORD_NAME_LISTS = ("excluded_builtin", "created")     # 기록에서 해제에 쓰는 목록(문자열 목록이어야 한다)

# Codex CLI(§10.6): 작업 폴더 설정은 신뢰한 폴더에서만 읽힌다(`[projects."<폴더>"] trust_level = "trusted"`).
CODEX_CONFIG_REL = ".codex/config.toml"
CODEX_RECORD_REL = "agent/connect_codex.json"
CODEX_CLIENT_NAME = "codex-cli"
CODEX_STARTUP_TIMEOUT_S = 60
CODEX_TOOL_TIMEOUT_S = 600
CODEX_SANDBOX_MODE = "read-only"
CODEX_SHELL_FEATURES = ("shell_tool", "unified_exec")     # 끄는 셸 도구(feature 이름)
# Codex는 stdio 서버에 정해진 환경 변수만 넘긴다(0.180.0 실측: 기본 몇 개 + `env_vars`). GUI와 같은 사용자 설정·
# 라이브러리를 보도록 프로그램이 읽는 위치 변수를 더 넘긴다(`env_vars`는 이름만, 부모에 없으면 넘기지 않음). 토큰 변수는
# 넣지 않는다(§10.1 — 서버는 그런 변수에 기대지 않음).
CODEX_PROGRAM_ENV_VARS = ("APPDATA", "LOCALAPPDATA", "AP_PKG_MATFIT_SETTINGS", "AP_PKG_MATFIT_MACHINE_PROFILE",
                          "AP_PKG_MATFIT_LIBRARY")
# 이 서버가 띄우는 worker와 그 솔버는 서버 환경을 물려받는다(`external_env`). 솔버 라이선스·MPI가 쓰는 잘 알려진 공개
# 변수 이름(LS-DYNA LSTC·Ansys·FlexNet 라이선스, Intel MPI·MS-MPI·Platform MPI)도 넘긴다 — 값은 쓰지 않는다. 사내 이름은
# 여기 두지 않고 사람이 `env_vars`에 더한다(우리 이름이 다 있으면 다시 연결이 그대로 둠, `codex_managed_diff`).
CODEX_SOLVER_ENV_VARS = ("LSTC_LICENSE", "LSTC_LICENSE_SERVER", "LSTC_LICENSE_SERVER_PORT", "LSTC_FILE",
                         "ANSYSLMD_LICENSE_FILE", "ANSYSLI_SERVERS", "LM_LICENSE_FILE",
                         "I_MPI_ROOT", "MSMPI_BIN", "MPI_ROOT")
CODEX_ENV_VARS = (*CODEX_PROGRAM_ENV_VARS, *CODEX_SOLVER_ENV_VARS)
CODEX_HEADER = ("# pkg_matfit 연결이 쓴 Codex CLI 작업 폴더 설정입니다(matfit agent connect --client codex).\n"
                "# 더해도 되는 것은 다른 MCP 서버 표와 matfit 도구별 승인 설정([mcp_servers.matfit.tools.<도구>])뿐 — "
                "그 밖의 설정을 더하면 다시 연결이 멈추고 넣을 줄을 보입니다. 되돌리기: disconnect_codex.bat\n")
# 덤 허용 목록(§10.6 메모, Verifier 2026-12-23): 관리 값 말고 파일에 있어도 되는 것은 다른 MCP 서버 표
# `[mcp_servers.<matfit 아닌 이름>]`과 matfit 표 안 도구별 설정 `tools.<도구>.<아래 키>`뿐(Codex·사람이 도구 승인을 적음).
CODEX_TOOL_EXTRA_KEYS = ("approval_mode", "output_token_limit")
CODEX_EXTRAS_ALLOWED = "허용되는 덤은 다른 MCP 서버와 도구별 승인 설정뿐(allowed extras are only other MCP servers and " \
                       "per-tool approval settings)"
CODEX_REWRITE_HEADER = ("# matfit 연결 해제(disconnect_codex.bat)가 matfit 관리 값만 빼고 다시 쓴 파일입니다. 원래 글·주석은 "
                        "같은 폴더의 config.toml.bak-* 백업에 있습니다.\n")

# Claude Code(§10.6): `.mcp.json`(프로젝트 MCP 서버)과 `.claude/settings.local.json`(git에 안 올라가는 개인 설정).
CLAUDE_MCP_REL = ".mcp.json"
CLAUDE_LOCAL_REL = ".claude/settings.local.json"
CLAUDE_RECORD_REL = "agent/connect_claude.json"
CLAUDE_CLIENT_NAME = "claude-code"
# 이름만 적은 deny는 그 도구를 모델 문맥에서 뺀다(Claude Code 문서 permissions). 읽기 도구는 둔다.
CLAUDE_SHELL_WRITE_TOOLS = ("Bash", "PowerShell", "Edit", "Write", "NotebookEdit")
CLIENT_RECORD_LISTS = (*RECORD_NAME_LISTS, "local_created", "created_files")   # Codex·Claude 기록의 목록 칸


@dataclass(frozen=True)
class ClientSpec:
    """클라이언트 표 한 줄(§10.6): 이름·실행 명령·client-name·표시 이름·설정 파일·기록 경로·설치 안내·끄는 내장 도구."""
    client: str                     # --client 값
    command: str                    # 실행 명령(PATH에서 찾는 이름)
    client_name: str                # 서버 --client-name(감사 기록의 client)
    display: str                    # 사람용 이름("Gemini CLI")
    short: str                      # 문장 안 짧은 이름("Gemini")
    settings_rel: str               # 주 설정 파일(작업 폴더 기준, MCP 서버 항목이 있는 곳)
    record_rel: str                 # 연결 기록(사용자 설정 폴더 기준)
    server_where: str               # 서버 항목 위치(사람용)
    builtin_off: tuple[str, ...]    # 기본으로 끄는 내장 도구(이름)
    install_url: str
    install_cmds: tuple[str, ...]   # 설치 명령 예(설치는 자동으로 하지 않는다)
    trust_hint: str                 # 처음 실행 때 사람이 고를 것(한 줄)
    connect_bat: str
    disconnect_bat: str


CLIENT_SPECS: dict[str, ClientSpec] = {
    "gemini": ClientSpec(
        "gemini", "gemini", GEMINI_CLIENT_NAME, "Gemini CLI", "Gemini", GEMINI_SETTINGS_REL, GEMINI_RECORD_REL,
        "mcpServers.matfit", GEMINI_SHELL_WRITE_TOOLS, "https://geminicli.com/docs/get-started/installation",
        ("npm install -g @google/gemini-cli",),
        "Gemini CLI가 폴더 신뢰(Trust folder)를 물으면 신뢰를 고르세요(그래야 matfit 서버가 켜집니다)",
        "connect_gemini.bat", "disconnect_gemini.bat"),
    "codex": ClientSpec(
        "codex", "codex", CODEX_CLIENT_NAME, "Codex CLI", "Codex", CODEX_CONFIG_REL, CODEX_RECORD_REL,
        "[mcp_servers.matfit]", CODEX_SHELL_FEATURES, "https://developers.openai.com/codex/cli",
        ("npm install -g @openai/codex", "PowerShell에서 irm https://chatgpt.com/codex/install.ps1 | iex"),
        'Codex CLI가 이 폴더를 신뢰할지 물으면 "Trust and continue"를 고르세요("Open restricted"면 이 폴더 설정을 '
        "읽지 않아 matfit 도구가 없습니다)",
        "connect_codex.bat", "disconnect_codex.bat"),
    "claude": ClientSpec(
        "claude", "claude", CLAUDE_CLIENT_NAME, "Claude Code", "Claude", CLAUDE_MCP_REL, CLAUDE_RECORD_REL,
        ".mcp.json mcpServers.matfit", CLAUDE_SHELL_WRITE_TOOLS, "https://code.claude.com/docs/en/setup",
        ("PowerShell에서 irm https://claude.ai/install.ps1 | iex", "winget install Anthropic.ClaudeCode",
         "npm install -g @anthropic-ai/claude-code"),
        "Claude Code가 폴더 신뢰와 .mcp.json의 matfit 서버 사용을 물으면 둘 다 허용하세요(그래야 matfit 서버가 켜집니다)",
        "connect_claude.bat", "disconnect_claude.bat"),
}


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


def codex_server_entry(python: str, workspace: str, mode: Mode | str, frozen: bool = False) -> dict[str, Any]:
    """Codex `[mcp_servers.matfit]` 값(순서 = 파일에 쓰는 순서): command·args·cwd·env_vars·startup_timeout_sec·
    tool_timeout_sec. 서버는 프로젝트 없이 시작한다."""
    return {"command": str(python), "args": server_args(None, mode, CODEX_CLIENT_NAME, frozen=frozen),
            "cwd": str(workspace), "env_vars": list(CODEX_ENV_VARS), "startup_timeout_sec": CODEX_STARTUP_TIMEOUT_S,
            "tool_timeout_sec": CODEX_TOOL_TIMEOUT_S}


def claude_server_entry(python: str, mode: Mode | str, frozen: bool = False) -> dict[str, Any]:
    """Claude Code `.mcp.json`의 `mcpServers.matfit`(type stdio, cwd 칸 없음 — Claude Code가 작업 폴더에서 띄운다)."""
    return {"type": "stdio", "command": str(python), "args": server_args(None, mode, CLAUDE_CLIENT_NAME, frozen=frozen)}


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


def record_problem(record: object, lists: Sequence[str] = RECORD_NAME_LISTS) -> str | None:
    """연결 기록(사용자 설정 폴더 v2 항목·예전 프로젝트 기록) 모양 검사: JSON 객체이고 `lists`(Gemini는
    `excluded_builtin`·`created`, Codex·Claude는 `CLIENT_RECORD_LISTS`)가 (있으면) 문자열 목록이어야 한다. 아니면
    사유 — 호출하는 쪽은 그 기록을 못 읽는 기록으로 본다(해제가 엉뚱한 것을 지우거나 형식 오류로 멈추지 않게). 맞으면
    None."""
    if not isinstance(record, Mapping):
        return "기록이 JSON 객체가 아니다"
    for key in lists:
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


def _merge_names(out: dict[str, Any], parent: str | None, key: str, want: Sequence[str], ours: Sequence[str],
                 created: list[str]) -> list[str]:
    """`out[parent][key]`(parent가 None이면 `out[key]`) 문자열 목록을 맞춘다: `want` 중 없는 것을 더하고, 전에 우리가
    더한 것(`ours`) 중 이제 필요 없는 것만 뺀다. 사용자가 원래 넣어 둔 이름은 건드리지 않고 관리 목록에도 넣지 않는다.
    새로 만든 컨테이너는 `created`에 더한다. 돌려주는 값 = 이 연결이 관리하는(우리가 더한) 이름."""
    where = key if parent is None else f"{parent}.{key}"
    container = out if parent is None else _obj(out, parent, parent)
    names = None if container is None else container.get(key)
    if names is not None and not (isinstance(names, list) and all(isinstance(x, str) for x in names)):
        raise _invalid(where, f"{where}가 문자열 목록이 아니다")
    managed = [n for n in ours if n in want and names is not None and n in names]
    if names is not None:
        drop = {n for n in ours if n not in want}
        if drop:
            container[key] = names = [n for n in names if n not in drop]   # type: ignore[index]
    add = [n for n in want if names is None or n not in names]
    if add:
        if container is None:
            container = out[parent] = {}                                    # type: ignore[index]
            created.append(parent)                                          # type: ignore[arg-type]
        if names is None:
            names = container[key] = []
            created.append(where)
        names.extend(add)
        managed += add
    return managed


def _unmerge_names(out: dict[str, Any], parent: str | None, key: str, ours: set[str], created: set[str]) -> None:
    """해제: `out[parent][key]`에서 `ours`만 지우고, 우리가 만든 컨테이너가 비면 지운다."""
    container = out if parent is None else out.get(parent)
    if not ours or not isinstance(container, dict) or not isinstance(container.get(key), list):
        return
    container[key] = [n for n in container[key] if n not in ours]
    if not container[key] and (key if parent is None else f"{parent}.{key}") in created:
        del container[key]
    if parent is not None and not container and parent in created:
        del out[parent]


def _put_server(out: dict[str, Any], entry: Mapping[str, Any], created: list[str]) -> None:
    servers = _obj(out, "mcpServers", "mcpServers")
    if servers is None:
        servers = out["mcpServers"] = {}
        created.append("mcpServers")
    servers[SERVER_KEY] = copy.deepcopy(dict(entry))


def _drop_server(out: dict[str, Any], created: set[str]) -> None:
    servers = out.get("mcpServers")
    if isinstance(servers, dict) and SERVER_KEY in servers:
        del servers[SERVER_KEY]
        if not servers and "mcpServers" in created:
            del out["mcpServers"]


def _created(out: Mapping[str, Any], previous: Sequence[str], created: Sequence[str]) -> tuple[str, ...]:
    """우리가 만든 컨테이너: 전에 만든 것 중 아직 있는 것 + 이번에 만든 것."""
    keep = [c for c in previous if c not in created and _present(out, c)]
    return tuple(sorted(dict.fromkeys([*keep, *created])))


def merge_gemini(settings: Mapping[str, Any], entry: Mapping[str, Any], *, allow_shell: bool,
                 record: Mapping[str, Any] | None = None) -> MergeResult:
    """`mcpServers.matfit`를 넣고(있으면 바꿈) `tools.exclude`를 맞춘다. 원본은 바꾸지 않는다.

    exclude: `--allow-shell`이 아니면 셸·파일 쓰기 도구 중 없는 것을 더한다. 전에 우리가 더한 것(record)이 이제 필요
    없으면(`--allow-shell`) 그것만 뺀다. 사용자가 원래 넣어 둔 이름은 건드리지 않고 관리 목록에도 넣지 않는다."""
    before = copy.deepcopy(dict(settings))
    out = copy.deepcopy(dict(settings))
    created: list[str] = []
    _put_server(out, entry, created)
    managed = _merge_names(out, "tools", "exclude", () if allow_shell else GEMINI_SHELL_WRITE_TOOLS,
                           _names(record, "excluded_builtin"), created)
    return MergeResult(out, out != before, tuple(sorted(dict.fromkeys(managed))),
                       _created(out, _names(record, "created"), created))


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
    _drop_server(out, created)
    _unmerge_names(out, "tools", "exclude", set(_names(record, "excluded_builtin")), created)
    return out, out != before


def settings_text(settings: Mapping[str, Any]) -> str:
    """쓰는 형식: 들여쓰기 2, 한글 그대로, 끝 줄바꿈. 키 순서는 원본 순서(새 키는 끝)."""
    return json.dumps(settings, ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------- Codex CLI(§10.6): 파일 전체를 이 연결이 소유

_TOML_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def toml_string(text: str) -> str:
    """TOML 기본 문자열: `\\`·`"`·제어 문자만 이스케이프하고 한글 등 비ASCII는 그대로(파일은 UTF-8)."""
    out = []
    for ch in str(text):
        if ch in _TOML_ESCAPES:
            out.append(_TOML_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return toml_string(value)
    if isinstance(value, (list, tuple)) and all(isinstance(x, str) for x in value):
        return "[" + ", ".join(toml_string(x) for x in value) + "]"
    raise TypeError(f"TOML로 쓰지 않는 값: {type(value).__name__}")


def codex_config(entry: Mapping[str, Any], *, allow_shell: bool) -> dict[str, Any]:
    """`codex_config_text`가 쓰는 글을 `tomllib`로 읽었을 때 나와야 하는 값."""
    data: dict[str, Any] = {}
    if not allow_shell:
        data["sandbox_mode"] = CODEX_SANDBOX_MODE
        data["features"] = {name: False for name in CODEX_SHELL_FEATURES}
    data["mcp_servers"] = {SERVER_KEY: copy.deepcopy(dict(entry))}
    return data


def codex_config_text(entry: Mapping[str, Any], *, allow_shell: bool) -> str:
    """Codex 작업 폴더 설정 `.codex/config.toml`의 고정 틀(머리 주석 → 최상위 `sandbox_mode` → `[features]` →
    `[mcp_servers.matfit]`; `--allow-shell`이면 앞의 둘 없음). 쓴 글을 `tomllib`로 다시 읽어 의도한 값과 다르거나
    UTF-8로 쓸 수 없으면 INTERNAL(쓰지 않는다)."""
    lines = CODEX_HEADER.splitlines()
    if not allow_shell:
        lines += [f"sandbox_mode = {toml_string(CODEX_SANDBOX_MODE)}", "", "[features]",
                  *(f"{name} = false" for name in CODEX_SHELL_FEATURES), ""]
    lines.append(f"[mcp_servers.{SERVER_KEY}]")
    lines += [f"{key} = {_toml_value(value)}" for key, value in entry.items()]
    text = "\n".join(lines) + "\n"
    try:
        text.encode("utf-8")
        same = tomllib.loads(text) == codex_config(entry, allow_shell=allow_shell)
    except (UnicodeError, tomllib.TOMLDecodeError) as e:
        raise MatfitError(ErrorCode.INTERNAL, f"Codex 설정 글을 만들지 못했습니다: {type(e).__name__}: {e}") from e
    if not same:
        raise MatfitError(ErrorCode.INTERNAL, "Codex 설정 글을 다시 읽은 값이 의도와 다릅니다(쓰지 않음)")
    return text


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def codex_file_state(current: bytes | None, text: str, record: Mapping[str, Any] | None, *,
                     entry: Mapping[str, Any] | None = None, allow_shell: bool = False) -> str:
    """`.codex/config.toml`을 바꿔도 되는가(§10.6 소유 규칙): `absent`(없음 → 만든다) · `same`(새로 쓸 글과 바이트가
    같음 → 쓰지 않음) · `ours`(지금 글의 sha256이 기록의 `written_sha256`과 같음 → 바꾼다) · `ours_with_extras`(`entry`를
    주었을 때: TOML로 읽히고 관리 값이 모두 쓸 값과 같고 더한 것이 허용 덤뿐 — `codex_extra_keys`가 빈 목록 → 쓰지 않고
    그대로 씀) · `foreign`(사용자 파일, 관리 값이 다르거나 허용 덤 밖의 설정이 있는 고친 파일, 읽을 수 없는 파일 →
    쓰지 않는다)."""
    if current is None:
        return "absent"
    if current == text.encode("utf-8"):
        return "same"
    written = (record or {}).get("written_sha256")
    if isinstance(written, str) and written == sha256_hex(current):
        return "ours"
    if entry is not None:
        data = codex_parse(current)
        if (data is not None and not codex_managed_diff(data, entry, allow_shell=allow_shell)
                and not codex_extra_keys(data, entry, allow_shell=allow_shell)):
            return "ours_with_extras"
    return "foreign"


def codex_parse(raw: bytes) -> dict[str, Any] | None:
    """`.codex/config.toml` 바이트 → TOML 표(UTF-8, BOM 허용 — 신뢰 점검과 같음). 읽을 수 없으면 None."""
    try:
        return tomllib.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None


def _same(a: object, b: object) -> bool:
    """TOML 값 비교(참/거짓과 1/0을 구분, 목록은 원소마다)."""
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def codex_matfit_table(data: Mapping[str, Any]) -> dict[str, Any] | None:
    servers = data.get("mcp_servers")
    table = servers.get(SERVER_KEY) if isinstance(servers, dict) else None
    return table if isinstance(table, dict) else None


def codex_managed_diff(data: Mapping[str, Any], entry: Mapping[str, Any], *, allow_shell: bool
                       ) -> list[tuple[str, object, object]]:
    """이 연결이 관리하는 값 중 지금 파일(`tomllib`로 읽은 표)이 이 연결이 쓸 값과 다른 것: [(점 경로, 지금 값, 쓸
    값)], 없는 값은 None. 관리 값 = `[mcp_servers.matfit]`의 우리 키(`env_vars`는 우리 이름이 모두 있으면 같음 — 사람이
    이름을 더해도 됨), 그리고 `--allow-shell`이 아니면 최상위 `sandbox_mode = "read-only"`와 `[features]`의
    `shell_tool`·`unified_exec` = false. `--allow-shell`이면 그 세 값이 우리 제한 값 그대로 남아 있을 때만 다르다(켜
    달라고 했는데 꺼진 채). 관리 값이 아닌 키는 보지 않는다 — 연결은 `codex_extra_keys`도 보고(허용 덤만), 해제는 이
    함수만 본다(관리 값이 기록대로면 사람이 더한 설정이 있어도 우리 것만 빼고 다시 씀)."""
    out: list[tuple[str, object, object]] = []
    table = codex_matfit_table(data)
    if table is None:
        return [(f"mcp_servers.{SERVER_KEY}", None, dict(entry))]
    for key, want in entry.items():
        now = table.get(key)
        if key == "env_vars" and isinstance(now, list) and isinstance(want, (list, tuple)):
            ok = all(isinstance(n, str) for n in now) and set(want) <= set(now)
        else:
            ok = key in table and _same(now, want)
        if not ok:
            out.append((f"mcp_servers.{SERVER_KEY}.{key}", now, want))
    features = data.get("features") if isinstance(data.get("features"), dict) else {}
    if not allow_shell:
        if not _same(data.get("sandbox_mode"), CODEX_SANDBOX_MODE):
            out.append(("sandbox_mode", data.get("sandbox_mode"), CODEX_SANDBOX_MODE))
        out += [(f"features.{n}", features.get(n), False) for n in CODEX_SHELL_FEATURES if features.get(n) is not False]
    else:
        if _same(data.get("sandbox_mode"), CODEX_SANDBOX_MODE):
            out.append(("sandbox_mode", CODEX_SANDBOX_MODE, None))
        out += [(f"features.{n}", False, None) for n in CODEX_SHELL_FEATURES if features.get(n) is False]
    return out


def _dotted(*parts: object) -> str:
    return ".".join(_toml_key(str(p)) for p in parts)


def codex_extra_keys(data: Mapping[str, Any], entry: Mapping[str, Any], *, allow_shell: bool
                     ) -> list[tuple[str, object]]:
    """관리 값도 허용 덤도 아닌 설정: [(점 경로, 지금 값)] — 연결은 하나라도 있으면 사람이 고친 파일로 본다(쓰지 않음,
    INVALID_STATE + 조각, 경로마다 issue). 허용 덤 = (a) 다른 MCP 서버 표 `[mcp_servers.<matfit 아닌 이름>]`(안의 값은
    보지 않음), (b) `[mcp_servers.matfit]` 안 `tools.<도구>`의 `approval_mode`·`output_token_limit`. 그 밖은 모두 덤
    아님: 최상위 키·표(`default_permissions`·`approval_policy`·`profile`·`[permissions.x]` 등 — 최상위 이름 하나로),
    matfit 표의 다른 키(`enabled`·`env`·`url` 등), `[features]`의 우리 것 아닌 키, `--allow-shell`이면 최상위
    `sandbox_mode`·`[features]` 키 전부(이 연결은 쓰지 않음). `codex_managed_diff`가 알리는 값(우리 키·제한 값이 다름)은
    겹쳐 넣지 않는다."""
    out: list[tuple[str, object]] = []
    for key, value in data.items():
        if key == "mcp_servers":
            table = value.get(SERVER_KEY) if isinstance(value, dict) else None
            if not isinstance(table, dict):
                continue                                    # 다른 서버만(허용) · matfit 표 없음은 관리 값 차이
            for k, v in table.items():
                if k in entry:
                    continue
                if k != "tools" or not isinstance(v, dict):
                    out.append((_dotted("mcp_servers", SERVER_KEY, k), v))
                    continue
                for tool, conf in v.items():
                    if not isinstance(conf, dict):
                        out.append((_dotted("mcp_servers", SERVER_KEY, "tools", tool), conf))
                        continue
                    out += [(_dotted("mcp_servers", SERVER_KEY, "tools", tool, n), x) for n, x in conf.items()
                            if n not in CODEX_TOOL_EXTRA_KEYS]
        elif key == "sandbox_mode" and (not allow_shell or _same(value, CODEX_SANDBOX_MODE)):
            continue                                        # 관리 값(다르면 codex_managed_diff)
        elif key == "features" and isinstance(value, dict):
            out += [(_dotted("features", n), x) for n, x in value.items()
                    if not (n in CODEX_SHELL_FEATURES and (not allow_shell or x is False))]
        elif key == "features" and not allow_shell:
            continue                                        # 표가 아님 → codex_managed_diff가 우리 두 키를 알림
        else:
            out.append((_dotted(key), value))
    return out


def codex_strip_managed(data: Mapping[str, Any], *, allow_shell: bool) -> dict[str, Any]:
    """해제: 관리 값을 뺀 나머지 — `[mcp_servers.matfit]` 표 전체(Codex·사람이 그 안에 더한 키 포함), `--allow-shell`이
    아니었으면 `sandbox_mode`와 `[features]`의 우리 두 키. 그래서 빈 표가 되면 그 표도 뺀다."""
    out = copy.deepcopy(dict(data))
    servers = out.get("mcp_servers")
    if isinstance(servers, dict) and SERVER_KEY in servers:
        del servers[SERVER_KEY]
        if not servers:
            del out["mcp_servers"]
    if not allow_shell:
        out.pop("sandbox_mode", None)
        features = out.get("features")
        if isinstance(features, dict):
            for name in CODEX_SHELL_FEATURES:
                features.pop(name, None)
            if not features:
                del out["features"]
    return out


def codex_manual_remove(*, allow_shell: bool) -> list[str]:
    """자동으로 다시 쓰지 못할 때 사람이 지울 줄(사람용)."""
    lines = [f"[mcp_servers.{SERVER_KEY}] 표 전체(그 머리 줄부터 다음 [ ] 머리 줄 전까지)"]
    if not allow_shell:
        lines += [f'sandbox_mode = "{CODEX_SANDBOX_MODE}"',
                  "[features] 아래 " + "·".join(f"{n} = false" for n in CODEX_SHELL_FEATURES)]
    return lines


_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def _toml_key(key: str) -> str:
    return key if _BARE_KEY.fullmatch(key) else toml_string(key)


def _toml_inline(value: object) -> str:
    """`toml_document`의 값(줄 안): 문자열·정수·실수·참거짓·배열·(배열 안) 인라인 표. 날짜·시각 등은 TypeError."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)                                  # nan은 다시 읽어 같지 않아 되읽기 확인에서 걸린다
    if isinstance(value, str):
        return toml_string(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_inline(x) for x in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_toml_key(str(k))} = {_toml_inline(v)}" for k, v in value.items()) + "}"
    raise TypeError(f"TOML로 다시 쓰지 않는 값: {type(value).__name__}")


def toml_document(data: Mapping[str, Any], header: str = "") -> str:
    """`tomllib`로 읽은 표를 TOML 글로(해제 때 관리 값만 뺀 Codex 설정을 다시 쓰는 데만 씀). 최상위 값 → 표(`[a.b]`)
    순서, 배열 안의 표는 인라인. 주석·줄 모양은 남지 않는다(백업에 있음). 쓴 글을 `tomllib`로 다시 읽어 `data`와
    같지 않거나 쓸 수 없는 값(날짜·시각·nan)·UTF-8로 쓸 수 없는 글이면 ValueError — 호출하는 쪽은 파일을 그대로 둔다."""
    lines = header.splitlines()

    def table(path: list[str], node: Mapping[str, Any]) -> None:
        plain = [(k, v) for k, v in node.items() if not isinstance(v, dict)]
        subs = [(k, v) for k, v in node.items() if isinstance(v, dict)]
        if path and (plain or not subs):
            if lines:
                lines.append("")
            lines.append("[" + ".".join(_toml_key(p) for p in path) + "]")
        lines.extend(f"{_toml_key(str(k))} = {_toml_inline(v)}" for k, v in plain)
        for k, v in subs:
            table([*path, str(k)], v)

    try:
        table([], data)
        text = "\n".join(lines) + "\n" if lines else ""
        text.encode("utf-8")
        same = tomllib.loads(text) == dict(data)
    except (TypeError, UnicodeError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"TOML로 다시 쓸 수 없음: {type(e).__name__}: {e}") from e
    if not same:
        raise ValueError("다시 읽은 값이 원래 값과 다름")
    return text


# ---------------------------------------------------------------- Claude Code(§10.6): 두 JSON 파일 병합

def merge_mcp_json(settings: Mapping[str, Any], entry: Mapping[str, Any],
                   record: Mapping[str, Any] | None = None) -> MergeResult:
    """`.mcp.json`: `mcpServers.matfit`만 넣거나 바꾸고 다른 서버·키는 그대로. 새로 만든 컨테이너는 `created`."""
    before = copy.deepcopy(dict(settings))
    out = copy.deepcopy(dict(settings))
    created: list[str] = []
    _put_server(out, entry, created)
    return MergeResult(out, out != before, (), _created(out, _names(record, "created"), created))


def unmerge_mcp_json(settings: Mapping[str, Any], record: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """`.mcp.json` 해제: `mcpServers.matfit`만 지우고, 우리가 만든 `mcpServers`가 비면 지운다."""
    out = copy.deepcopy(dict(settings))
    before = copy.deepcopy(out)
    _drop_server(out, set(_names(record, "created")))
    return out, out != before


@dataclass(frozen=True)
class LocalMergeResult:
    settings: dict[str, Any]
    changed: bool
    denied: tuple[str, ...]                 # 이 연결이 관리하는(우리가 더한) permissions.deny 이름
    enabled: bool                           # enabledMcpjsonServers의 "matfit"을 우리가 더함
    created: tuple[str, ...]                # 우리가 새로 만든 컨테이너 키


def _prune_created(out: dict[str, Any], created: Sequence[str]) -> None:
    """(Claude만) 우리가 만든 컨테이너(점 경로) 중 빈 목록·빈 객체가 된 것을 깊은 것부터 지운다 — `--allow-shell`로
    우리 deny를 다 빼서 비었거나, 해제에서 지울 우리 이름이 없어도 남은 빈 컨테이너. Gemini는 쓰지 않는다(동작 그대로)."""
    for dotted in sorted(set(created), key=lambda c: c.count("."), reverse=True):
        *parents, last = dotted.split(".")
        node: object = out
        for part in parents:
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict) and isinstance(node.get(last), (list, dict)) and not node[last]:
            del node[last]


def merge_claude_local(settings: Mapping[str, Any], *, allow_shell: bool,
                       record: Mapping[str, Any] | None = None) -> LocalMergeResult:
    """`.claude/settings.local.json`: `permissions.deny`에 셸·파일 쓰기 도구 중 없는 것만 더하고(`--allow-shell`이면
    전에 우리가 더한 것만 뺌), `enabledMcpjsonServers`에 `matfit`이 없으면 더한다. 사용자가 원래 가진 항목은 관리
    목록에 넣지 않는다(해제해도 남음). 다른 키는 그대로. 우리가 만든 컨테이너가 비면(`--allow-shell`) 지운다."""
    before = copy.deepcopy(dict(settings))
    out = copy.deepcopy(dict(settings))
    created: list[str] = []
    denied = _merge_names(out, "permissions", "deny", () if allow_shell else CLAUDE_SHELL_WRITE_TOOLS,
                          _names(record, "excluded_builtin"), created)
    ours_enabled = (SERVER_KEY,) if (record or {}).get("enabled_mcpjson") is True else ()
    enabled = _merge_names(out, None, "enabledMcpjsonServers", (SERVER_KEY,), ours_enabled, created)
    _prune_created(out, [*_names(record, "local_created"), *created])
    return LocalMergeResult(out, out != before, tuple(sorted(dict.fromkeys(denied))), bool(enabled),
                            _created(out, _names(record, "local_created"), [c for c in created if _present(out, c)]))


def unmerge_claude_local(settings: Mapping[str, Any], record: Mapping[str, Any] | None
                         ) -> tuple[dict[str, Any], bool, list[str]]:
    """`.claude/settings.local.json` 해제: 기록에 있는 deny 이름과(우리가 더했으면) `enabledMcpjsonServers`의 `matfit`만
    지우고, 우리가 만든 컨테이너가 비면(지울 우리 이름이 없었어도) 지운다. 돌려주는 값 = (설정, 바뀜, 다시 켠 내장 도구)."""
    out = copy.deepcopy(dict(settings))
    before = copy.deepcopy(out)
    created = set(_names(record, "local_created"))
    ours = set(_names(record, "excluded_builtin"))
    perms = out.get("permissions")
    deny = perms.get("deny") if isinstance(perms, dict) else None
    restored = [n for n in deny if isinstance(n, str) and n in ours] if isinstance(deny, list) else []
    _unmerge_names(out, "permissions", "deny", ours, created)
    if (record or {}).get("enabled_mcpjson") is True:
        _unmerge_names(out, None, "enabledMcpjsonServers", {SERVER_KEY}, created)
    _prune_created(out, sorted(created))
    return out, out != before, restored


def mcpjson_disabled(settings: Mapping[str, Any]) -> bool:
    """`disabledMcpjsonServers`에 `matfit`이 있다(전에 '사용 안 함'을 골랐음 — Claude Code가 서버를 켜지 않는다)."""
    names = settings.get("disabledMcpjsonServers")
    return isinstance(names, list) and SERVER_KEY in names


def claude_snippets(entry: Mapping[str, Any], denied: Sequence[str]) -> str:
    """Claude 설정을 자동으로 고칠 수 없을 때 사람이 넣을 조각(두 파일)."""
    local: dict[str, Any] = {"enabledMcpjsonServers": [SERVER_KEY]}
    if denied:
        local = {"permissions": {"deny": list(denied)}, **local}
    return (f"{CLAUDE_MCP_REL}:\n" + json.dumps({"mcpServers": {SERVER_KEY: dict(entry)}}, ensure_ascii=False, indent=2)
            + f"\n{CLAUDE_LOCAL_REL}:\n" + json.dumps(local, ensure_ascii=False, indent=2))
