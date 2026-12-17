"""도구 묶음 하위 호환 검사(A3 §10): 기능을 더해도 이미 연결한 MCP 클라이언트·저장된 프롬프트가 깨지지 않게
도구·입력 필드·enum·오류 코드는 **추가만** 허용한다.

`snapshot(registry)` = 비교용 요약(JSON). `compat_issues(old, new)` = 금지 변경 목록(빈 목록 = 통과):
도구 삭제·이름 변경(= 삭제), 등급·since 변경, 입력 필드 삭제, 필수 필드 추가, 타입 변경, enum 값 삭제, 자유 문자열에
enum 추가, 범위 좁힘(minimum↑·maximum↓·maxLength↓·maxItems↓), default 변경, 오류 코드 삭제, `deprecated_by` 해제.
`version_issues(old, new)`: 바뀐 것이 있으면 `TOOLSET_VERSION`은 마이너 이상 올라야 하고(추가 = 마이너), 내려가면 안 된다.

스냅샷 다시 쓰기(추가를 확인한 뒤): `python -m ap_pkg_matfit.agent.compat > tests/fixtures/agent_toolset_snapshot.json`
"""
from __future__ import annotations

import json
import sys
from typing import Any, Mapping

from ap_pkg_matfit.domain.errors import ErrorCode

from . import TOOLSET_VERSION
from .registry import ToolRegistry

SNAPSHOT_VERSION = 1
_NARROW_UP = ("minimum",)                       # 값이 커지면 좁아지는 키
_NARROW_DOWN = ("maximum", "maxLength", "maxItems")  # 값이 작아지면 좁아지는 키


def _shape(node: object) -> object:
    """비교할 스키마 모양: 설명(description)은 빼고(문구 수정은 호환 변경이 아니다) 나머지는 그대로."""
    if isinstance(node, Mapping):
        return {k: _shape(v) for k, v in node.items() if k != "description"}
    if isinstance(node, (list, tuple)):
        return [_shape(v) for v in node]
    return node


def snapshot(registry: ToolRegistry) -> dict[str, Any]:
    return {
        "snapshot_version": SNAPSHOT_VERSION, "toolset_version": TOOLSET_VERSION,
        "error_codes": sorted(str(c) for c in ErrorCode),
        "tools": {s.name: {"tier": s.tier.name, "since": s.since, "core": bool(s.core),
                           "deprecated_by": s.deprecated_by,
                           "input_schema": _shape(json.loads(json.dumps(s.input_schema)))}
                  for s in registry.specs()}}


def _schema_issues(old: Mapping[str, Any], new: Mapping[str, Any], path: str, out: list[str]) -> None:
    if old.get("type") != new.get("type"):
        out.append(f"{path}: 타입 변경 {old.get('type')} → {new.get('type')}")
        return
    if "enum" in old:
        if "enum" not in new:
            pass                                 # enum을 없애면 넓어진다(허용)
        else:
            gone = [v for v in old["enum"] if v not in new["enum"]]
            if gone:
                out.append(f"{path}: enum 값 삭제 {gone}")
    elif "enum" in new:
        out.append(f"{path}: 자유 값에 enum 추가(좁힘)")
    for k in _NARROW_UP:
        if k in new and (k not in old or new[k] > old[k]):
            out.append(f"{path}: {k} 좁힘 {old.get(k)} → {new[k]}")
    for k in _NARROW_DOWN:
        if k in new and (k not in old or new[k] < old[k]):
            out.append(f"{path}: {k} 좁힘 {old.get(k)} → {new[k]}")
    if "default" in old and old.get("default") != new.get("default"):
        out.append(f"{path}: default 변경 {old.get('default')!r} → {new.get('default')!r}")
    if old.get("type") == "object":
        op, np_ = old.get("properties") or {}, new.get("properties") or {}
        for name in op:
            if name not in np_:
                out.append(f"{path}.{name}: 입력 필드 삭제")
            else:
                _schema_issues(op[name], np_[name], f"{path}.{name}", out)
        added_required = sorted(set(new.get("required") or []) - set(old.get("required") or []))
        if added_required:
            out.append(f"{path}: 필수 필드 추가 {added_required}")
    if old.get("type") == "array" and isinstance(old.get("items"), Mapping) and isinstance(new.get("items"), Mapping):
        _schema_issues(old["items"], new["items"], f"{path}[]", out)


def compat_issues(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    gone_codes = sorted(set(old.get("error_codes") or []) - set(new.get("error_codes") or []))
    if gone_codes:
        out.append(f"오류 코드 삭제 {gone_codes}")
    ot, nt = old.get("tools") or {}, new.get("tools") or {}
    for name, o in sorted(ot.items()):
        n = nt.get(name)
        if n is None:
            out.append(f"{name}: 도구 삭제·이름 변경(새 이름은 <이름>_v2로 추가하고 옛 도구는 deprecated_by로 남긴다)")
            continue
        for k in ("tier", "since"):
            if o.get(k) != n.get(k):
                out.append(f"{name}: {k} 변경 {o.get(k)} → {n.get(k)}")
        if o.get("deprecated_by") and o.get("deprecated_by") != n.get("deprecated_by"):
            out.append(f"{name}: deprecated_by 변경 {o.get('deprecated_by')} → {n.get('deprecated_by')}")
        _schema_issues(o.get("input_schema") or {}, n.get("input_schema") or {}, name, out)
    return out


def _semver(v: str) -> tuple[int, ...]:
    return tuple((*(int(x) for x in str(v).split(".")), 0, 0, 0)[:3])


def version_issues(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    ov, nv = _semver(old.get("toolset_version", "0.0.0")), _semver(new.get("toolset_version", "0.0.0"))
    if nv < ov:
        return [f"TOOLSET_VERSION이 내려갔다 {old.get('toolset_version')} → {new.get('toolset_version')}"]
    strip = ("toolset_version",)
    same = {k: v for k, v in old.items() if k not in strip} == {k: v for k, v in new.items() if k not in strip}
    if not same and nv[:2] <= ov[:2]:
        return [f"도구 묶음이 바뀌었는데 TOOLSET_VERSION 마이너가 그대로다({new.get('toolset_version')}): 추가 = 마이너 올림"]
    return []


def main() -> int:
    from .toolset import build_toolset

    text = json.dumps(snapshot(build_toolset()), ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    sys.stdout.buffer.write(text.encode("utf-8"))      # Windows 콘솔 코드 페이지와 무관하게 UTF-8
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
