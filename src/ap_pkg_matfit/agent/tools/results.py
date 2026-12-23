"""결과 요약 읽기 도구(R0): result_run_digest, result_stage_digest, result_case_digest, result_compare,
result_diagnose (단계 20 §5·§6). 계산은 `application/run_reader.RunReader` + `domain/digest`."""
from __future__ import annotations

from types import MappingProxyType
from typing import Any, Mapping

from ..spec import Tier, ToolContext, ToolSpec
from .common import fit_budget, id_prop, object_schema, service

SINCE = "0.1.0"
CURVE_POINTS = ("0", "16", "32")

_FLAGS_HELP = (
    "플래그(정렬된 고정 어휘): PLATEAU 개선 정체, NOT_CONVERGED 예산을 다 썼는데 정체 아님(예산 늘리기 검토), "
    "AT_BOUND:<키> 최선값이 탐색 범위 1% 안 경계, SEARCH_STOPPED 초기점 지표비가 커서 탐색 멈춤(입력 확인), "
    "CURVE_TRUNCATED:<케이스> 해석 곡선이 관측보다 짧음, POST_PEAK_MISMATCH:<케이스> 피크 뒤 곡선 불일치, "
    "FAILURE_MISMATCH:<케이스>, METRIC_NOT_EVALUATED:<케이스>, TIME_SHIFT_LARGE:<케이스>, "
    "JOB_FAILURES:<코드>=<n>, FLAT_KEY_EST:<키> loss에 영향이 거의 없어 보이는 키, CORRELATED_KEYS_EST 서로 맞바뀌어 "
    "보이는 키 쌍(둘 다 첫 DOE 표본으로 본 추정), "
    "RANK_INVERSIONS=<n> 검증 순위 역전, LOCK_PENDING 사람의 Lock 확정 대기, PLAUSIBILITY_CAUTION·AT_PHYSICAL_LIMIT·"
    "PLAUSIBILITY_UNPHYSICAL:<키>·PLAUSIBILITY_UNCLASSIFIED:<재료> 물리 타당성(plausibility_check).")


def _hints(**by_code: tuple[str, ...]) -> Mapping[str, tuple[str, ...]]:
    return MappingProxyType(dict(by_code))


RUN_ID = id_prop("실행 ID(run-…)")
STAGE_ID = id_prop("Stage ID(run_status의 stages[].stage_id)")


def _run_digest(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    return fit_budget(service(ctx, "run_reader").run_digest(args["run_id"]), ("stages",))


def _stage_digest(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    return fit_budget(service(ctx, "run_reader").stage_digest(args["run_id"], args["stage_id"]),
                      ("flags", "cases"))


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
        "단계: 6. 결과·리포트. 최적화 실행(mode recipe)의 Stage별 한 줄 요약: status(completed·running·"
        "no_valid_candidate·cancelled·failed·not_started), gate(passed·continue_with_warning·stop), best_loss, "
        "budget{used,max}, flags. 결과 판독을 시작할 때 부르고, 플래그가 있는 Stage는 result_stage_digest로 들어간다. "
        "model_only·verify 실행은 INVALID_STATE. " + _FLAGS_HELP))

RESULT_STAGE_DIGEST = ToolSpec(
    name="result_stage_digest", title="Stage 결과 요약", tier=Tier.R0, since=SINCE, handler=_stage_digest, core=True,
    input_schema=object_schema({"run_id": RUN_ID, "stage_id": STAGE_ID}, ["run_id", "stage_id"]),
    hints=_hints(NOT_FOUND=("result_run_digest",), INVALID_STATE=("run_status",)),
    description=(
        "단계: 6. 결과·리포트(진행 중이면 5). Stage 하나의 판독 요약: 게이트 결과·사유, 예산, 최선 후보(loss, 파라미터마다 "
        "값·마지막 탐색 상자 lo/hi·위치 pos 0~1·at_bound), 케이스(loss 큰 순 6개: R²·지표 오차 %·판정·파손 일치·시간 "
        "정렬·피크 앞뒤 NRMSE), 수렴(best-so-far 8점·마지막 20% 개선율·plateau), 식별성 추정(estimate: true; 공간을 고르게 채운 표본 basis — "
        "lhs_all 고정 상자 LHS 전부·initial_doe 적응형 탐색의 첫 DOE 라운드·unknown 그 밖의 최적화기, 표본 수 n, "
        "평평한 키·상관 키, 표본 부족이면 insufficient), 마지막 탐색 범위 기록, flags. 숫자는 유효숫자 4자리(비율 3, 상관 2). " + _FLAGS_HELP))

RESULT_CASE_DIGEST = ToolSpec(
    name="result_case_digest", title="케이스 결과 요약", tier=Tier.R0, since=SINCE, handler=_case_digest, core=True,
    input_schema=object_schema({
        "run_id": RUN_ID, "stage_id": STAGE_ID, "case_id": id_prop("케이스 ID"),
        "curve_points": {"type": "string", "enum": list(CURVE_POINTS), "default": "0",
                         "description": "곡선 점 수(0이면 곡선 없음, 16·32면 공통 x 구간 등간격 재표본)"}},
        ["run_id", "stage_id", "case_id"]),
    hints=_hints(NOT_FOUND=("result_stage_digest",), INVALID_STATE=("run_status",)),
    description=(
        "단계: 6. 결과·리포트. Stage 최선 후보의 케이스 하나: 지표별 오차 %·판정, R², loss, 파손 일치, 시간 정렬 이동량 "
        "time_shift_s, 피크 앞·뒤 NRMSE(segments), 케이스 플래그. curve_points가 16·32면 관측 대표 곡선(obs)과 해석 곡선"
        "(sim, 목적함수와 같은 시작점 정렬)을 공통 x 구간에서 등간격으로 다시 뽑아 준다(x_unit·y_unit). 곡선 모양을 "
        "직접 봐야 할 때만 점을 요청한다."))

RESULT_COMPARE = ToolSpec(
    name="result_compare", title="두 Stage 결과 비교", tier=Tier.R0, since=SINCE, handler=_compare,
    input_schema=object_schema({"run_a": RUN_ID, "stage_a": STAGE_ID, "run_b": RUN_ID, "stage_b": STAGE_ID},
                               ["run_a", "stage_a", "run_b", "stage_b"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",)),
    description=(
        "단계: 6. 결과·리포트. 두 실행(또는 같은 실행)의 Stage 최선 결과 비교: 파라미터 a·b와 차이 %((b−a)/|a|), "
        "케이스별 loss·지표 오차(a·b), 한쪽에만 있는 플래그. 추가 탐색 전후·레시피 변경 전후를 비교할 때 쓴다."))

RESULT_DIAGNOSE = ToolSpec(
    name="result_diagnose", title="실행 진단", tier=Tier.R0, since=SINCE, handler=_diagnose, core=True,
    input_schema=object_schema({"run_id": RUN_ID}, ["run_id"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",)),
    description=(
        "단계: 5·6. 실패·차단·정체 실행의 원인 판독: 실행 상태·오류 코드, 잡 실패를 코드별로 묶은 수와 최신 예"
        "(LICENSE_UNAVAILABLE·SOLVER_TIMEOUT·NUMERICAL_FAILURE·OUTPUT_MISSING·OTHER), Stage 게이트 사유, 제안 키"
        "(고정 규칙표: retry_resume 재개, increase_job_timeout, check_model_numerics, check_output_channels, "
        "inspect_job_logs, check_job_failures, review_bounds_or_budget, check_metric_definition, review_curve_fit, "
        "check_failure_model, widen_bounds, increase_budget, check_input_scale, extend_end_time, confirm_lock). "
        "제안은 사람이나 다음 도구 선택을 돕는 표지일 뿐 자동 실행하지 않는다."))

RESULT_TOOLS: tuple[ToolSpec, ...] = (RESULT_RUN_DIGEST, RESULT_STAGE_DIGEST, RESULT_CASE_DIGEST, RESULT_COMPARE,
                                      RESULT_DIAGNOSE)
