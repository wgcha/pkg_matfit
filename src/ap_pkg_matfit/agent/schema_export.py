"""도구 정의를 클라이언트 형식으로 바꾸고 검사한다(A3 §10 스키마 변환).

- MCP `tools/list`의 Tool(JSON Schema 그대로, §4 부분집합).
- Gemini 함수 선언(OpenAPI 3.0 부분집합): Gemini CLI처럼 `$schema`·`additionalProperties`를 지운다. 이름은
  `mcp_<서버>_<도구>`(63자 이하).
- OpenAI 함수(비-strict). strict 모드는 모든 필드 필수를 요구해 선택 필드와 충돌하므로 쓰지 않는다(서버 검증이 기준).

검사 함수는 위반 문장 목록을 돌려준다(빈 목록 = 통과). 시험이 모든 등록 도구에 대해 확인한다.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Mapping

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .schema_rules import schema_issues
from .spec import Tier, ToolSpec

MAX_TOOL_NAME = 50                                  # Gemini FQN `mcp_matfit_<도구>` ≤ 63자를 지키는 도구 이름 상한
CLIENT_NAME_RE = re.compile(r"^[A-Za-z0-9_\-.:]+$")  # MCP 클라이언트들이 받는 도구 이름 글자
GEMINI_SERVER = "matfit"                            # Gemini CLI 서버 이름(밑줄 없음: FQN을 밑줄로 나눈다)
GEMINI_FQN_MAX = 63
GEMINI_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:\-]*$")
# Gemini 함수 선언 Schema(OpenAPI 3.0 부분집합)가 받는 키. anyOf는 받지만 §4가 금지한다.
GEMINI_KEYWORDS = frozenset({"type", "format", "title", "description", "nullable", "enum", "maxItems", "minItems",
                             "properties", "required", "minProperties", "maxProperties", "minLength", "maxLength",
                             "pattern", "example", "propertyOrdering", "default", "items", "minimum", "maximum"})
GEMINI_DROPPED = ("$schema", "additionalProperties")
SCHEMA_TYPES = frozenset({"string", "number", "integer", "boolean", "array", "object"})
OPENAI_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
OPENAI_MAX_DESCRIPTION = 1024                       # 보수적 상한(함수 설명)
OPENAI_TOP_FORBIDDEN = ("anyOf", "oneOf", "allOf", "enum", "not")


# ---------------------------------------------------------------- MCP

def mcp_tool(spec: ToolSpec) -> dict[str, Any]:
    """MCP `tools/list` 항목(wire 이름: inputSchema·annotations.readOnlyHint …)."""
    read_only = spec.tier == Tier.R0
    return {"name": spec.name, "title": spec.title, "description": spec.description,
            "inputSchema": copy.deepcopy(dict(spec.input_schema)),
            "annotations": {"title": spec.title, "readOnlyHint": read_only, "destructiveHint": False,
                            "idempotentHint": read_only, "openWorldHint": False}}


def _check_schema(schema: Mapping[str, Any], where: str) -> list[str]:
    try:
        Draft202012Validator.check_schema(dict(schema))
    except SchemaError as e:
        return [f"{where}: JSON Schema 아님: {e.message}"]
    return []


def mcp_issues(tool: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    name = str(tool.get("name", ""))
    if not CLIENT_NAME_RE.fullmatch(name) or len(name) > MAX_TOOL_NAME:
        out.append(f"{name}: 도구 이름은 ^[A-Za-z0-9_\\-.:]+$, {MAX_TOOL_NAME}자 이하")
    schema = tool.get("inputSchema")
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        return [*out, f"{name}: inputSchema는 type object"]
    out += _check_schema(schema, name)
    out += [f"{name}: {m}" for m in schema_issues(schema)]
    return out


# ---------------------------------------------------------------- Gemini

def gemini_schema(node: object) -> object:
    """Gemini CLI가 하는 것처럼 `$schema`·`additionalProperties`를 지운 사본(중첩 포함)."""
    if isinstance(node, Mapping):
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in GEMINI_DROPPED:
                continue
            if k == "properties" and isinstance(v, Mapping):
                out[k] = {name: gemini_schema(sub) for name, sub in v.items()}
            else:
                out[k] = gemini_schema(v) if isinstance(v, (Mapping, list)) and k != "enum" else copy.deepcopy(v)
        return out
    if isinstance(node, list):
        return [gemini_schema(v) for v in node]
    return node


def gemini_declaration(spec: ToolSpec, server: str = GEMINI_SERVER) -> dict[str, Any]:
    return {"name": f"mcp_{server}_{spec.name}", "description": spec.description,
            "parameters": gemini_schema(spec.input_schema)}


def _gemini_walk(node: object, path: str, out: list[str]) -> None:
    if not isinstance(node, Mapping):
        out.append(f"{path}: 스키마는 객체")
        return
    for k in node:
        if k not in GEMINI_KEYWORDS:
            out.append(f"{path}: Gemini 함수 선언에 없는 키 {k}")
    t = node.get("type")
    if not isinstance(t, str) or t not in SCHEMA_TYPES:
        out.append(f"{path}: type은 단일 문자열({', '.join(sorted(SCHEMA_TYPES))})")
    if "enum" in node and (t != "string" or not all(isinstance(v, str) for v in node["enum"])):
        out.append(f"{path}: enum은 string 타입의 문자열 목록만")
    if t == "object":
        props = node.get("properties") or {}
        for r in node.get("required") or []:
            if r not in props:
                out.append(f"{path}: required {r}가 properties에 없다")
        for name, sub in props.items():
            _gemini_walk(sub, f"{path}.{name}", out)
    if t == "array":
        _gemini_walk(node.get("items"), f"{path}[]", out)


def gemini_issues(decl: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    name = str(decl.get("name", ""))
    if not GEMINI_NAME_RE.fullmatch(name) or len(name) > GEMINI_FQN_MAX:
        out.append(f"{name}: Gemini 함수 이름 규칙(글자·숫자·_.:-, 첫 글자 영문/_, {GEMINI_FQN_MAX}자 이하)")
    params = decl.get("parameters")
    if not isinstance(params, Mapping) or params.get("type") != "object":
        return [*out, f"{name}: parameters는 type object"]
    _gemini_walk(params, name, out)
    return out


# ---------------------------------------------------------------- OpenAI(비-strict)

def openai_function(spec: ToolSpec) -> dict[str, Any]:
    return {"type": "function", "function": {"name": spec.name, "description": spec.description,
                                             "parameters": copy.deepcopy(dict(spec.input_schema))}}


def openai_issues(tool: Mapping[str, Any]) -> list[str]:
    fn = tool.get("function") or {}
    name = str(fn.get("name", ""))
    out: list[str] = []
    if tool.get("type") != "function":
        out.append(f"{name}: type은 function")
    if not OPENAI_NAME_RE.fullmatch(name):
        out.append(f"{name}: OpenAI 함수 이름 ^[A-Za-z0-9_-]{{1,64}}$")
    if len(str(fn.get("description", ""))) > OPENAI_MAX_DESCRIPTION:
        out.append(f"{name}: 설명 {OPENAI_MAX_DESCRIPTION}자 초과")
    if fn.get("strict"):
        out.append(f"{name}: strict 모드는 쓰지 않는다")
    params = fn.get("parameters")
    if not isinstance(params, Mapping) or params.get("type") != "object":
        return [*out, f"{name}: parameters는 type object"]
    out += [f"{name}: 최상위 {k} 금지" for k in OPENAI_TOP_FORBIDDEN if k in params]
    out += _check_schema(params, name)
    return out
