"""UI가 받는 `App`(bootstrap.App)의 구조적 타입. ui는 bootstrap을 import하지 않는다(__main__ 제외)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class AppLike(Protocol):
    project_root: Path
    project_service: Any
    run_service: Any
    worker: Any
    approval_service: Any
    publish_service: Any
    profile_catalog: Any        # ExecutionProfile 조회(실행 프로필·가상검증)
    rigs: Any                   # 단계 8: RigService(시험기 가져오기·역할·인터페이스), 없을 수 있음(None)
    rig_recipes: Any            # 단계 8: RigRecipeService(CHIT 시험 레시피 초안·생성·확정)
    standin_rig: Path           # 단계 8: 내장 대역 시험기 rig.k
    scatter: Any                # 단계 10: ScatterService(반복 시험 산포 분석), 없을 수 있음(None)
    verify: Any                 # 단계 19: VerifyService(가상검증 설정·미리보기·제출·격자·결과), 없을 수 있음(None)
    recipe_links: Any           # RecipeLinkService(시험 레시피 연결 공통: 재확정 상태·새 케이스 연결), 없을 수 있음(None)
    knowledge: Any              # 단계 22 K1: KnowledgeService(재료 분류·물리 타당성), 없을 수 있음(None)
    example_loads: Any          # ExampleLoadService(예제 하중·예제 시험 데이터), 없을 수 있음(None)
    matnexus_curves: Any        # 단계 32: MatNexusCurves(MatNexus의 시험 곡선 받기), 없을 수 있음(None)
    goal_advisor: Any           # 단계 38: GoalAdvisor(굽힘 '맞출 목표' 제안, 실행 전·후), 없을 수 있음(None)
    specimen_library: Any       # 단계 39: SpecimenLibraryService(시편 라이브러리), 없을 수 있음(None)
