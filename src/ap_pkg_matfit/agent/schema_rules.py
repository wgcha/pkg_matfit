"""세 모델(Claude·GPT·Gemini) 공통 입력 스키마 부분집합 검사(단계 20 §4).

허용: `type`(단일 문자열), `properties`, `required`, `items`, `enum`(문자열만), `description`, `default`,
`additionalProperties`(object면 반드시 false), `minimum`·`maximum`·`maxItems`·`maxLength`. 최상위는 인자 객체
`{"type": "object", "properties": {…}, "required": [...], "additionalProperties": false}`. 깊이 ≤ 4.
"""
from __future__ import annotations

from typing import Any, Mapping

ALLOWED_KEYWORDS = frozenset({"type", "properties", "required", "items", "enum", "description", "default",
                              "additionalProperties", "minimum", "maximum", "maxItems", "maxLength"})
FORBIDDEN_KEYWORDS = frozenset({"$ref", "$defs", "definitions", "anyOf", "oneOf", "allOf", "not",
                                "patternProperties", "if", "then", "else", "const", "nullable"})
TYPES = frozenset({"string", "number", "integer", "boolean", "array", "object"})
MAX_DEPTH = 4
_PY_TYPES: Mapping[str, tuple[type, ...]] = {"string": (str,), "number": (int, float), "integer": (int,),
                                             "boolean": (bool,), "array": (list, tuple), "object": (dict,)}


def _type_ok(value: object, t: str) -> bool:
    if t in ("number", "integer") and isinstance(value, bool):
        return False
    return isinstance(value, _PY_TYPES.get(t, (object,)))


def _walk(node: object, path: str, depth: int, out: list[str]) -> None:
    if not isinstance(node, Mapping):
        out.append(f"{path}: 스키마는 객체여야 한다")
        return
    if depth > MAX_DEPTH:
        out.append(f"{path}: 깊이 {depth} > {MAX_DEPTH}")
    for k in node:
        if k in FORBIDDEN_KEYWORDS:
            out.append(f"{path}: 금지 키워드 {k}")
        elif k not in ALLOWED_KEYWORDS:
            out.append(f"{path}: 허용되지 않는 키워드 {k}")
    t = node.get("type")
    if isinstance(t, (list, tuple)):
        out.append(f"{path}: 타입 배열 금지 {list(t)}")
        t = None
    elif t is None:
        out.append(f"{path}: type 없음")
    elif t not in TYPES:
        out.append(f"{path}: 알 수 없는 type {t!r}")
        t = None
    if "description" in node and not isinstance(node["description"], str):
        out.append(f"{path}: description은 문자열")
    if "enum" in node:
        enum = node["enum"]
        if not isinstance(enum, (list, tuple)) or not enum:
            out.append(f"{path}: enum은 비지 않은 목록")
        elif not all(isinstance(v, str) for v in enum):
            out.append(f"{path}: enum은 문자열만")
        if t is not None and t != "string":
            out.append(f"{path}: enum은 string 타입에만")
    for k in ("minimum", "maximum"):
        if k in node and not _type_ok(node[k], "number"):
            out.append(f"{path}: {k}는 숫자")
    for k in ("maxItems", "maxLength"):
        if k in node and not (_type_ok(node[k], "integer") and node[k] >= 0):
            out.append(f"{path}: {k}는 0 이상 정수")
    if "default" in node and t is not None:
        d = node["default"]
        if not _type_ok(d, t):
            out.append(f"{path}: default 타입이 {t}가 아니다")
        elif isinstance(node.get("enum"), (list, tuple)) and d not in node["enum"]:
            out.append(f"{path}: default가 enum에 없다")
    if t == "object":
        props = node.get("properties")
        if not isinstance(props, Mapping):
            out.append(f"{path}: object에는 properties 객체가 필요하다")
            props = {}
        if node.get("additionalProperties") is not False:
            out.append(f"{path}: object는 additionalProperties: false여야 한다")
        req = node.get("required", [])
        if not isinstance(req, (list, tuple)) or not all(isinstance(r, str) for r in req):
            out.append(f"{path}: required는 문자열 목록")
        else:
            out += [f"{path}: required {r!r}가 properties에 없다" for r in req if r not in props]
        for name, sub in props.items():
            _walk(sub, f"{path}.{name}", depth + 1, out)
    else:
        for k in ("properties", "required", "additionalProperties"):
            if k in node:
                out.append(f"{path}: {k}는 object에만")
    if t == "array":
        if "items" not in node:
            out.append(f"{path}: array에는 items가 필요하다")
        else:
            _walk(node["items"], f"{path}[]", depth + 1, out)
    elif "items" in node:
        out.append(f"{path}: items는 array에만")


def schema_issues(schema: Any) -> tuple[str, ...]:
    """§4 부분집합 위반 목록(빈 튜플 = 통과). 최상위는 `required` 목록과 `additionalProperties: false`가 있는 object."""
    out: list[str] = []
    if not isinstance(schema, Mapping):
        return ("$: 스키마는 객체여야 한다",)
    if schema.get("type") != "object":
        out.append("$: 최상위 type은 object")
    if "properties" not in schema:
        out.append("$: 최상위 properties 없음(인자가 없으면 {})")
    if "required" not in schema:
        out.append("$: 최상위 required 없음(없으면 [])")
    _walk(schema, "$", 1, out)
    return tuple(dict.fromkeys(out))
