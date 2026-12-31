"""결과 요약 읽기 도구(R0): result_run_digest, result_stage_digest, result_case_digest, result_compare,
result_diagnose (단계 20 §5·§6). 계산은 `application/run_reader.RunReader` + `domain/digest`."""
from __future__ import annotations

from types import MappingProxyType
from typing import Any, Mapping

from ..spec import Tier, ToolContext, ToolSpec
from .common import SOFT_RESULT_BYTES, fit_budget, id_prop, object_schema, service, size_of

SINCE = "0.1.0"
CURVE_POINTS = ("0", "16", "32")

_FLAGS_HELP = (
    "플래그: PLATEAU 개선 정체, NOT_CONVERGED 미수렴, "
    "AT_BOUND:<변수> 최적값이 탐색 범위 끝, SEARCH_STOPPED 첫 오차가 커서 탐색 중단, "
    ":<케이스>가 붙는 것(CURVE_TRUNCATED 해석 곡선이 짧음, POST_PEAK_MISMATCH 피크 뒤 불일치, "
    "FAILURE_MISMATCH 파손 불일치, METRIC_NOT_EVALUATED 지표 계산 못 함, TIME_SHIFT_LARGE 시작점 이동이 "
    "큼, KINETIC_ENERGY_HIGH 하중이 너무 빠름), ESTIMATE_DIFFERS:<변수> 어림값과 다름, "
    "SINGLE_SPEED 한 속도 카드, JOB_FAILURES:<코드>=<n> 해석 실패, FLAT_KEY_EST:<변수> 영향이 거의 없음, "
    "CORRELATED_KEYS_EST 효과가 겹치는 변수 쌍, RANK_INVERSIONS=<n> 검증 순위 뒤바뀜, LOCK_PENDING 결과 확정 대기, "
    "GOAL_LOWERED:<단계> 파손까지 푼 뒤 낮춘 목표, "
    "PLAUSIBILITY_CAUTION·AT_PHYSICAL_LIMIT·PLAUSIBILITY_UNPHYSICAL·PLAUSIBILITY_UNCLASSIFIED 물리 타당성 주의·"
    "한계에 닿음·불가능·종류 미지정(plausibility_check).")


def _hints(**by_code: tuple[str, ...]) -> Mapping[str, tuple[str, ...]]:
    return MappingProxyType(dict(by_code))


RUN_ID = id_prop("실행 ID(run-…)")
STAGE_ID = id_prop("단계 ID(run_status의 stages[].stage_id)")


def _run_digest(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    return fit_budget(service(ctx, "run_reader").run_digest(args["run_id"]), ("stages",))


def _stage_digest(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    data = service(ctx, "run_reader").stage_digest(args["run_id"], args["stage_id"])
    rows = data.get("strength") or []
    while len(rows) > 1 and size_of(data) > SOFT_RESULT_BYTES:      # 플래그·케이스보다 층별 강도의 뒤 케이스를 먼저 줄인다
        rows.pop()
        data["strength_more"] = int(data.get("strength_more") or 0) + 1
    return fit_budget(data, ("flags", "cases", "strength"))


def _case_digest(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    return service(ctx, "run_reader").case_digest(args["run_id"], args["stage_id"], args["case_id"],
                                                  int(args["curve_points"]))


def _compare(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    return fit_budget(service(ctx, "run_reader").compare(args["run_a"], args["stage_a"], args["run_b"],
                                                         args["stage_b"]), ("cases", "params"))


def _diagnose(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    return fit_budget(service(ctx, "run_reader").diagnose(args["run_id"]), ("gate_reasons", "job_failures"))


RESULT_RUN_DIGEST = ToolSpec(
    name="result_run_digest", title="실행 결과 요약", tier=Tier.R0, since=SINCE, handler=_run_digest, core=True,
    input_schema=object_schema({"run_id": RUN_ID}, ["run_id"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",)),
    description=(
        "화면: 6. 결과·리포트. 최적화 실행(mode recipe)의 단계별 한 줄 요약: status(completed 완료·running 진행 중·"
        "no_valid_candidate 쓸 수 있는 후보 없음·cancelled·failed·not_started), gate 합격 판정(passed 통과·"
        "continue_with_warning 경고 후 계속·stop 멈춤), best_loss 최적 후보의 목적함수 값, budget{used,max} 시도 횟수, "
        "flags. 결과를 읽기 시작할 때 부르고, 플래그가 있는 단계는 result_stage_digest로 들어간다. "
        "model_only(모델 생성만)·verify(가상검증) 실행은 INVALID_STATE. " + _FLAGS_HELP))

RESULT_STAGE_DIGEST = ToolSpec(
    name="result_stage_digest", title="단계 결과 요약", tier=Tier.R0, since=SINCE, handler=_stage_digest, core=True,
    input_schema=object_schema({"run_id": RUN_ID, "stage_id": STAGE_ID}, ["run_id", "stage_id"]),
    hints=_hints(NOT_FOUND=("result_run_digest",), INVALID_STATE=("run_status",)),
    description=(
        "화면: 6. 결과·리포트(진행 중이면 5). 단계 하나의 요약: 합격 판정·사유, 시도 횟수, 최적 후보(변수마다 값·탐색 범위 "
        "lo/hi·위치 pos 0~1·at_bound), 케이스(목적함수 큰 순 6개: R²·지표 오차 %·판정·피크 앞뒤 NRMSE), 수렴(마지막 20% 개선율·"
        "plateau), 영향 추정(estimate; basis lhs_all·initial_doe 첫 DOE·unknown, 표본 수 n, 부족하면 insufficient), flags, "
        "notes(경고 글). 굽힘만: goal 맞출 목표, goal_advice(뜻은 result_diagnose), strength 시험 하중에서 계산한 층별 응력"
        "(파손한 층은 사람이 고름). " + _FLAGS_HELP))

RESULT_CASE_DIGEST = ToolSpec(
    name="result_case_digest", title="케이스 결과 요약", tier=Tier.R0, since=SINCE, handler=_case_digest, core=True,
    input_schema=object_schema({
        "run_id": RUN_ID, "stage_id": STAGE_ID, "case_id": id_prop("케이스 ID"),
        "curve_points": {"type": "string", "enum": list(CURVE_POINTS), "default": "0",
                         "description": "곡선 점 수(0이면 곡선 없음, 16·32면 공통 가로축 구간을 등간격으로 다시 뽑음)"}},
        ["run_id", "stage_id", "case_id"]),
    hints=_hints(NOT_FOUND=("result_stage_digest",), INVALID_STATE=("run_status",)),
    description=(
        "화면: 6. 결과·리포트. 단계의 최적 후보에서 케이스 하나: 지표별 오차 %·판정, R², 목적함수 값, 파손 여부 일치, "
        "시작점 맞춤 이동량 time_shift_s, 피크 앞·뒤 NRMSE(segments), 케이스 플래그. curve_points가 16·32면 시험 대표 "
        "곡선(obs)과 해석 곡선(sim, 목적함수와 같은 시작점 맞춤)을 공통 가로축 구간에서 등간격으로 다시 뽑아 준다"
        "(x_unit·y_unit). 곡선 모양을 직접 봐야 할 때만 점을 요청한다."))

RESULT_COMPARE = ToolSpec(
    name="result_compare", title="두 단계 결과 비교", tier=Tier.R0, since=SINCE, handler=_compare,
    input_schema=object_schema({"run_a": RUN_ID, "stage_a": STAGE_ID, "run_b": RUN_ID, "stage_b": STAGE_ID},
                               ["run_a", "stage_a", "run_b", "stage_b"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",)),
    description=(
        "화면: 6. 결과·리포트. 두 실행(또는 같은 실행)의 단계별 최적 결과 비교: 변수 값 a·b와 차이 %((b−a)/|a|), "
        "케이스별 목적함수 값·지표 오차(a·b), 한쪽에만 있는 플래그. 추가 탐색 전후·계획 파일 변경 전후를 비교할 때 쓴다."))

RESULT_DIAGNOSE = ToolSpec(
    name="result_diagnose", title="실행 진단", tier=Tier.R0, since=SINCE, handler=_diagnose, core=True,
    input_schema=object_schema({"run_id": RUN_ID}, ["run_id"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",)),
    description=(
        "화면: 5·6. 실패·합격 기준 미달·정체 실행의 원인 확인: 실행 상태·오류 코드, 해석 실패를 코드별로 묶은 수와 최신 "
        "예(LICENSE_UNAVAILABLE 라이선스 없음·SOLVER_TIMEOUT 해석 시간 초과·NUMERICAL_FAILURE 수치 오류·"
        "OUTPUT_MISSING 결과 파일 없음·OTHER), 단계별 합격 판정 사유, 제안 코드(고정 규칙표: retry_resume 이어서 "
        "실행, increase_job_timeout, check_model_numerics, check_output_channels, inspect_job_logs, "
        "check_job_failures, review_bounds_or_budget, check_metric_definition, review_curve_fit, "
        "check_failure_model, widen_bounds, increase_budget, check_input_scale, extend_end_time, confirm_lock 결과 "
        "확정). 제안은 다음 도구를 고르는 데 쓰는 표지일 뿐 자동으로 실행하지 않는다. 굽힘을 '파손까지'로 맞춰 기울기가 치우친 단계는 "
        "시도 횟수를 늘려도 같으므로 다른 제안을 준다(result_stage_digest의 goal_advice와 같은 판정): repick_by_slope(REPICK) = 이미 "
        "푼 후보에 기울기가 맞는 것이 있어 해석 없이 다시 고르면 됨(5. 실행·진행 상황의 [기울기로 다시 고르기]), rerun_slope_goal"
        "(RERUN_SLOPE) = 맞는 후보가 없어 4. 해석 계획의 '맞출 목표'를 '기울기만'으로 바꿔 새로 실행해야 함. 둘 다 합격 기준을 바꾸는 "
        "일이라 사람만 한다: request_human_action(kind change_acceptance, run_id, stage_id)으로 부탁한다."))

RESULT_TOOLS: tuple[ToolSpec, ...] = (RESULT_RUN_DIGEST, RESULT_STAGE_DIGEST, RESULT_CASE_DIGEST, RESULT_COMPARE,
                                      RESULT_DIAGNOSE)
