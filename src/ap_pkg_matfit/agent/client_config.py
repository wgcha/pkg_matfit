"""MCP 클라이언트 설정 병합 규칙(A3 §10.1·§10.4·§10.6, 순수 함수 — 파일 읽기·쓰기는 진입점 `agent_connect`).

세 클라이언트(`CLIENTS`, 표 `CLIENT_SPECS`)를 같은 흐름에 태운다. 서버는 프로그램 단위라 프로젝트 없이 시작하고(args에
`--project` 없음, §10.4) 작업 폴더(workspace = 설치 폴더)의 클라이언트 설정만 쓴다. 무엇을 더했는지는 사용자 설정 폴더
`agent/connect_<client>.json` 기록에 남겨 해제 때 그것만 지운다(사용자가 원래 가진 항목·다른 서버·다른 키는 그대로).

- Gemini CLI: `<workspace>/.gemini/settings.json`에 `mcpServers.matfit`, 기본으로 내장 셸·파일 쓰기 도구를
  `tools.exclude`에 더한다. 예전 프로젝트 단위 연결(§10.1)의 기록은 `<project>/agent/connect_gemini.json`이었다.
- Codex CLI(§10.6): `<workspace>/.codex/config.toml` 파일 전체를 이 연결이 소유한다. TOML 쓰기 라이브러리 없이 고정
  틀을 쓰고 `tomllib`로 다시 읽어 확인한다(`codex_config_text`). 기본으로 `sandbox_mode = "read-only"`와
  `[features] shell_tool = false`·`unified_exec = false`.
- Claude Code(§10.6): `<workspace>/.mcp.json`에 `mcpServers.matfit`(type stdio), `.claude/settings.local.json`의
  `permissions.deny`에 내장 셸·파일 쓰기 도구, `enabledMcpjsonServers`에 `matfit`.
"""
from __future__ import annotations

import copy
import hashlib
import json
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
# Codex는 stdio 서버에 정해진 환경 변수만 넘긴다. GUI와 같은 사용자 설정·라이브러리를 보도록 프로그램이 읽는 위치
# 변수를 더 넘긴다(`env_vars`, 부모에 없으면 넘기지 않음). 토큰 변수는 넣지 않는다(§10.1 — 서버는 그런 변수에 기대지 않음).
CODEX_ENV_VARS = ("APPDATA", "LOCALAPPDATA", "AP_PKG_MATFIT_SETTINGS", "AP_PKG_MATFIT_MACHINE_PROFILE",
                  "AP_PKG_MATFIT_LIBRARY")
CODEX_HEADER = ("# pkg_matfit 연결이 쓴 Codex CLI 작업 폴더 설정입니다(matfit agent connect --client codex).\n"
                "# 이 파일을 고치면 다시 연결할 때 덮어쓰지 않고 해제할 때 지우지 않습니다. 되돌리기: disconnect_codex.bat\n")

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


def codex_file_state(current: bytes | None, text: str, record: Mapping[str, Any] | None) -> str:
    """`.codex/config.toml`을 바꿔도 되는가(§10.6 소유 규칙): `absent`(없음 → 만든다) · `same`(새로 쓸 글과 바이트가
    같음 → 쓰지 않음) · `ours`(지금 글의 sha256이 기록의 `written_sha256`과 같음 → 바꾼다) · `foreign`(사용자 파일이나
    사람이 고친 파일 → 쓰지 않는다)."""
    if current is None:
        return "absent"
    if current == text.encode("utf-8"):
        return "same"
    written = (record or {}).get("written_sha256")
    return "ours" if isinstance(written, str) and written == sha256_hex(current) else "foreign"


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


def merge_claude_local(settings: Mapping[str, Any], *, allow_shell: bool,
                       record: Mapping[str, Any] | None = None) -> LocalMergeResult:
    """`.claude/settings.local.json`: `permissions.deny`에 셸·파일 쓰기 도구 중 없는 것만 더하고(`--allow-shell`이면
    전에 우리가 더한 것만 뺌), `enabledMcpjsonServers`에 `matfit`이 없으면 더한다. 사용자가 원래 가진 항목은 관리
    목록에 넣지 않는다(해제해도 남음). 다른 키는 그대로."""
    before = copy.deepcopy(dict(settings))
    out = copy.deepcopy(dict(settings))
    created: list[str] = []
    denied = _merge_names(out, "permissions", "deny", () if allow_shell else CLAUDE_SHELL_WRITE_TOOLS,
                          _names(record, "excluded_builtin"), created)
    ours_enabled = (SERVER_KEY,) if (record or {}).get("enabled_mcpjson") is True else ()
    enabled = _merge_names(out, None, "enabledMcpjsonServers", (SERVER_KEY,), ours_enabled, created)
    return LocalMergeResult(out, out != before, tuple(sorted(dict.fromkeys(denied))), bool(enabled),
                            _created(out, _names(record, "local_created"), created))


def unmerge_claude_local(settings: Mapping[str, Any], record: Mapping[str, Any] | None
                         ) -> tuple[dict[str, Any], bool, list[str]]:
    """`.claude/settings.local.json` 해제: 기록에 있는 deny 이름과(우리가 더했으면) `enabledMcpjsonServers`의 `matfit`만
    지우고, 우리가 만든 컨테이너가 비면 지운다. 돌려주는 값 = (설정, 바뀜, 다시 켠 내장 도구)."""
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
