"""도구 묶음(명시적 등록 목록, 단계 20 §1). 새 도구는 여기에 더한다(추가만 — 이름 변경·삭제는 A3 하위 호환 규칙).

`build_toolset("core")`는 `ToolSpec.core`인 도구만 등록한다(`matfit mcp --toolset core`, 모델별 도구 선택 정확도
비교용). 목록은 계약 `stage20-agent-tools.md` §10.3·§10.4(프로그램 단위 도구 project_recent·project_open, 둘 다 core)와
A2 §9.3(0.5.0: 모델·데이터·계획·실행·사람 요청·`project_create` 25개, 그중 core 8개 → full 42 / core 22), 단계 22 K5
§9.1(0.6.0: 재료 지식 4개, 그중 core 2개 `plausibility_check`·`material_propose` → full 46 / core 24), 단계 25
`stage25-recipe-library.md` §10(0.7.0: 시험 레시피 라이브러리 2개, core 없음 → full 48 / core 24). 단계 27 T2-1
`stage27b-coupon-tab.md` §6(0.8.0)은 `package_patch`의 선택 필드 `tape`만 더했고, 단계 27 T2-2
`stage27c-tape-tab.md` §9(0.9.0)는 `method_get`·`method_patch`·`case_add` 3개다(core 없음 → full 51 / core 24). 단계 28(0.12.0)은
`package_patch`의 선택 필드 `frame`만 더했다."""
from __future__ import annotations

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from .registry import ToolRegistry
from .tools.data import DATA_TOOLS
from .tools.human import HUMAN_TOOLS
from .tools.journal import JOURNAL_TOOLS
from .tools.knowledge import KNOWLEDGE_TOOLS
from .tools.model import MODEL_TOOLS
from .tools.plan import PLAN_TOOLS
from .tools.project import PROJECT_TOOLS, PROJECT_WRITE_TOOLS
from .tools.recipe_library import RECIPE_LIBRARY_TOOLS
from .tools.results import RESULT_TOOLS
from .tools.run import RUN_TOOLS
from .tools.status import STATUS_TOOLS, server_info_spec
from .tools.wait import RUN_WAIT

TOOLSETS = ("full", "core")


def build_toolset(toolset: str = "full") -> ToolRegistry:
    if toolset not in TOOLSETS:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"도구 묶음은 {', '.join(TOOLSETS)} 중 하나: {toolset!r}")
    reg = ToolRegistry()
    for spec in (server_info_spec(lambda: len(reg)), *PROJECT_TOOLS, *STATUS_TOOLS, RUN_WAIT, *RESULT_TOOLS,
                 *JOURNAL_TOOLS,
                 # A2(§9.3, since 0.5.0)
                 *PROJECT_WRITE_TOOLS, *MODEL_TOOLS, *DATA_TOOLS, *PLAN_TOOLS, *RUN_TOOLS, *HUMAN_TOOLS,
                 # 단계 22 K5(§9.1, since 0.6.0)
                 *KNOWLEDGE_TOOLS,
                 # 단계 25 §10(since 0.7.0)
                 *RECIPE_LIBRARY_TOOLS):
        if toolset == "full" or spec.core:
            reg.register(spec)
    return reg
