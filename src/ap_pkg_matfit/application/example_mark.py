"""예제 표시: 가상 시험 데이터(예제 데이터, 예시 프로젝트의 데이터)나 시험용 가상 솔버로 얻은 결과는 실제 물성이 아니라고 알린다.

예제 데이터는 실제 솔버로도 끝까지 실행한다(기능 점검, 2026-12-28 사용자 결정): 실행·승인·물성 카드 내보내기·라이브러리 등록을 막지
않고, 그 결과가 남는 곳마다 표시를 붙인다 — 화면과 리포트의 띠(`domain.labels.DEMO_TEXT`), `material.k`의 주석(`CARD_NOTE`), 승인
물성의 경고, 재료카드 라이브러리의 이름과 메모. 가상 데이터로 맞춘 값은 다음 과제의 시작값을 제안하는 피팅 이력에 넣지 않는다.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from ap_pkg_matfit.domain.labels import DEMO_TEXT

from .ports import ProjectFiles

# 가상 데이터만 맞추는 단계에서 '기준 미달 시'가 '경고만 하고 계속'이면 넘어가는 미달 사유(풀린 후보가 하나도 없으면 늘 멈춘다). 내장
# 합격 기준은 실제 데이터의 미달을 넘기지 않지만(`preapproved_warnings`가 비어 있다), 예제는 실제 솔버로 정답을 되찾는다고 볼 수 없어 뒤
# 단계와 승인까지 써 보려면 넘어갈 수 있어야 한다
GATE_WARNINGS = ("METRIC_FAIL", "METRIC_NOT_EVALUATED", "R2_BELOW", "R2_NOT_EVALUATED", "FAILURE_MISMATCH")
CARD_NOTE = "EXAMPLE RUN (VIRTUAL TEST DATA OR MOCK SOLVER) - NOT REAL MATERIAL VALUES"      # 솔버 입력 파일은 영문만


def compile_warning(case_ids: Sequence[str], profile_id: str) -> str:
    """가상 시험 데이터를 실제 솔버로 돌리는 계획의 경고 한 줄(4번 탭 '검사')."""
    return (f"가상 시험 데이터라 결과에 예제 표시가 붙습니다(케이스 {', '.join(case_ids)}). 곡선은 시험용 가상 솔버로 계산한 것이라 "
            f"실제 솔버({profile_id})로는 정답 값에서도 다를 수 있습니다. 합격 기준에 못 미쳐 멈추면 '기준 미달 시'를 '경고만 하고 계속'으로 "
            "바꾸세요")


def is_virtual(files: ProjectFiles, meta_paths: Iterable[str]) -> bool:
    """시험 데이터(`meta.json` 경로) 가운데 가상 데이터가 있는가. 읽지 못하는 파일은 건너뛴다(표시는 보조 정보다)."""
    for path in meta_paths:
        try:
            meta = files.read_json(path)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(meta, dict) and meta.get("synthetic"):
            return True
    return False


def is_example(files: ProjectFiles, plan: Any) -> bool:
    """실행 계획(`RunPlan`)의 결과가 예제인가: 시험용 가상 솔버로 풀거나 가상 시험 데이터에 맞춘다."""
    return str(plan.profile.solver_ref).startswith("mock") or is_virtual(
        files, dict.fromkeys(r.path for st in plan.stages for r in st.observations))


__all__ = ["CARD_NOTE", "DEMO_TEXT", "GATE_WARNINGS", "compile_warning", "is_example", "is_virtual"]
