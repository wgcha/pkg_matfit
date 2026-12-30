"""화면·리포트·CLI가 함께 쓰는 코드 → 한글 표시 이름(순수 모듈, 단계 23).

저장 값(코드)은 바꾸지 않고 보이는 이름만 여기서 정한다. 모르는 코드는 코드 그대로 돌려준다.
"""
from __future__ import annotations

from typing import Mapping

# 결과·리포트·화면 배너·재료카드 메모가 함께 쓰는 예제 표시(한 곳에서만 정한다)
DEMO_TEXT = "예제 결과(가상 시험 데이터·가상 솔버) — 실제 물성 아님"

# 소형충격 하중 조건 "direct": 지그·PCB 없이 패키지를 시험기 충격면에 바로 놓는 시험(단계 33)
DIRECT_NAME = "직접 부착"
# 그때 패키지 ↔ 충격면(`ChitSpec.direct_contact`)
DIRECT_CONTACT_KO: Mapping[str, str] = {"tied": "TIED(붙임)", "automatic": "접촉만(닿아 있음)"}

RUN_STATUS_KO: Mapping[str, str] = {
    "queued": "대기 중", "running": "실행 중", "waiting_license": "라이선스 대기",
    "interrupted": "중간에 멈춤(이어서 실행 가능)", "succeeded": "성공",
    "completed_with_warnings": "완료(경고 있음)", "gate_blocked": "합격 기준 미달로 멈춤",
    "failed": "실패", "cancelled": "취소됨", "awaiting_lock": "결과 확정 대기",
}

MESSAGE_KO: Mapping[str, str] = {
    "RUN_QUEUED": "실행 대기열 등록", "RUN_STARTED": "실행 시작", "MODEL_WRITTEN": "해석 모델 생성",
    "STAGE_STARTED": "단계 시작", "BATCH_PROPOSED": "다음 시도값 생성", "JOB_STARTED": "해석 시작",
    "JOB_REUSED": "같은 입력의 이전 해석 재사용", "JOB_FINISHED": "해석 완료", "JOB_FAILED": "해석 실패",
    "LICENSE_WAIT": "라이선스 대기", "CHECKPOINT_COMMITTED": "중간 저장", "GATE_DECIDED": "합격 판정",
    "LOCK_WRITTEN": "결과 확정 기록", "STAGE_FINISHED": "단계 완료", "VALIDATION_FINISHED": "검증 완료",
    "RUN_FINISHED": "실행 종료", "RUN_CANCELLED": "실행 취소", "RUN_INTERRUPTED": "실행 중단",
    "REPORT_WRITTEN": "리포트 작성", "APPROVAL_RECORDED": "승인 기록", "PUBLISHED": "물성 카드 내보내기 완료",
    "LOCK_AWAITING": "결과 확정 대기", "LOCK_CONFIRMED": "결과 확정",
    "LSDYNA_CHECK_STARTED": "LS-DYNA 검증 시작", "LSDYNA_CHECK_FINISHED": "LS-DYNA 검증(GPU 대비)",
    "SEARCH_SHIFTED": "탐색 범위 조정", "PLAUSIBILITY_CHECKED": "물리 타당성 판정",
    "REMOTE_WATCH": "원격 HPC 감시", "METRIC_MISSING": "지표 계산 못 함",
}

APPROVAL_KO: Mapping[str, str] = {
    "pending": "승인 대기", "none": "해당 없음", "approved": "승인됨", "held": "보류", "rejected": "반려",
}

GATE_OUTCOME_KO: Mapping[str, str] = {"passed": "통과", "continue_with_warning": "경고 후 계속", "stop": "멈춤"}

GATE_POLICY_KO: Mapping[str, str] = {"stop": "멈춤", "continue_with_warning": "경고만 하고 계속"}

GATE_REASON_KO: Mapping[str, str] = {
    "NO_VALID_CANDIDATE": "쓸 수 있는 후보 없음", "METRIC_NOT_EVALUATED": "지표 계산 못 함",
    "METRIC_FAIL": "지표 오차 기준 초과", "R2_NOT_EVALUATED": "R² 계산 못 함",
    "R2_BELOW": "R² 기준 미달", "FAILURE_MISMATCH": "파손 여부 불일치",
}

RANK_OUTCOME_KO: Mapping[str, str] = {
    "agree": "일치", "inversion": "순서 뒤바뀜", "tie": "같음", "undetermined": "판정 못 함",
}

LOCK_MODE_KO: Mapping[str, str] = {"auto": "자동", "manual": "검토 후 확정"}

# 메쉬 검사 이름(`CheckResult.name`) → 오류 글에 쓰는 이름
MESH_CHECK_KO: Mapping[str, str] = {
    "scaled_jacobian": "요소 찌그러짐(야코비안)", "jacobian_positive": "요소 뒤집힘(야코비안 > 0)", "aspect_ratio": "종횡비",
    "id_range": "ID 범위", "unique_ids": "ID 중복", "unit_system": "단위계", "volume": "파트 부피",
    "min_inplane_size": "면내 최소 요소 폭", "shared_interface_nodes": "접합 경계 절점", "tied_interface": "블록 TIED 면",
    "tie_gap": "TIED 간격", "tip_gap": "팁 처음 틈", "penetration": "새로 만든 파트끼리 겹침", "rig_clearance": "시험기와 겹침",
    "rear_clearance": "후면 여유", "imported_volume": "가져온 메쉬의 요소 부피", "mount_segments": "가져온 메쉬의 붙임 면",
    "span_symmetry": "스팬 대칭", "mid_span_gap": "가압 간극", "initial_penetration": "초기 관통", "contact_sets": "접촉 세트",
    "roller_gap": "롤러 틈", "crack_faces_separate": "균열부 위아래 판 분리", "tape_one_element": "테이프 두께 방향 1요소",
}

SEVERITY_KO: Mapping[str, str] = {"error": "오류", "warning": "경고"}

REPORT_STATUS_KO: Mapping[str, str] = {"approved": "승인됨", "review": "검토 대기", "partial": "부분 결과"}

# 설계안 비교의 설계안·케이스 상태
VARIANT_STATUS_KO: Mapping[str, str] = {"ok": "성공", "partial": "일부 성공", "failed": "실패", "not_evaluated": "계산 못 함"}

ERROR_CODE_KO: Mapping[str, str] = {
    "INVALID_INPUT": "입력 오류", "NOT_FOUND": "찾을 수 없음", "REGISTRY_CONFLICT": "이미 등록된 이름",
    "INVALID_STATE": "지금 상태에서는 할 수 없음", "MESH_INVALID": "메쉬 검사 실패",
    "KEY_OVERLAP": "변수가 겹침", "LOCK_MISMATCH": "앞 단계 확정값과 맞지 않음",
    "HASH_MISMATCH": "확정 당시와 파일이 다름", "CARD_INVALID": "재료 카드 오류",
    "LICENSE_UNAVAILABLE": "라이선스 없음(잠시 뒤 다시 시도)", "SOLVER_TIMEOUT": "해석 시간 초과",
    "NUMERICAL_FAILURE": "해석 수치 오류(발산 등)", "OUTPUT_MISSING": "결과 파일 없음",
    "GATE_FAILED": "합격 기준 미달", "APPROVAL_DENIED": "승인 거절됨",
    "STALE_WORKER": "백그라운드 실행기가 이전 버전(다시 시작 필요)",
    "OFFLINE_CACHE_MISS": "오프라인이라 카드를 가져올 수 없음", "CANCELLED": "취소됨",
    "INTERNAL": "프로그램 내부 오류", "MIGRATION_REQUIRED": "예전 버전 프로젝트(변환 필요)",
    "CONFLICT": "다른 곳에서 먼저 바뀜(다시 읽기 필요)", "POLICY_DENIED": "허용되지 않은 작업",
    "NEEDS_APPROVAL": "사람 승인 필요",
}


def label(mapping: Mapping[str, str], code: object) -> str:
    """표시 이름. 없으면 코드 그대로."""
    return mapping.get(str(code), str(code))


def filtered_name(metric: str, lowpass_hz: float) -> str:
    """거른 곡선에서 잰 최대 충격력의 이름. 거르지 않았거나 다른 지표면 ""(원래 이름을 쓴다)."""
    return f"최대 충격력({lowpass_hz / 1000:g} kHz로 거른 값)" if lowpass_hz and metric == "peak_force" else ""


RAW_CURVE = "거르지 않은 곡선"


def filtered_curve(lowpass_hz: float, scored: bool = True) -> str:
    """그래프 범례에서 거른 곡선을 부르는 이름. `scored`가 아니면 지표만 재고 합격 판정에는 쓰지 않는 검증 케이스다."""
    return f"{lowpass_hz / 1000:g} kHz로 거른 곡선({'판정' if scored else '지표'}에 씀)"


def error_text(code: object, message: str) -> str:
    """`표시명: 메시지 (CODE)`. 표시명이 코드와 같으면 `CODE: 메시지`. 메시지가 이미 표시명으로 시작하면(`internal_error`
    문구) 머리말을 다시 붙이지 않는다."""
    name = label(ERROR_CODE_KO, code)
    if name == str(code):
        return f"{code}: {message}"
    if message.startswith(name):
        return f"{message} ({code})"
    return f"{name}: {message} ({code})"


def internal_error(detail: object) -> str:
    """사용자가 고칠 수 없는 내부 오류 문구(원문은 괄호에 남긴다)."""
    return f"프로그램 내부 오류입니다({detail}). 프로그램을 다시 시작하고, 계속되면 진행 로그와 함께 알려 주세요."
