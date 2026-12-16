"""도구 묶음(명시적 등록 목록, 단계 20 §1). 새 도구는 여기에 더한다(추가만 — 이름 변경·삭제는 A3 하위 호환 규칙)."""
from __future__ import annotations

from .registry import ToolRegistry
from .tools.results import RESULT_TOOLS
from .tools.status import STATUS_TOOLS, server_info_spec


def build_toolset() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(server_info_spec(lambda: len(reg)))
    for spec in (*STATUS_TOOLS, *RESULT_TOOLS):
        reg.register(spec)
    return reg
