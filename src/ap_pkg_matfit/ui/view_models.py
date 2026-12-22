"""화면 입력 초안과 표시용 변환. Qt에 의존하지 않는다(단위 시험 가능)."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

import yaml

from ap_pkg_matfit.application.events import TERMINAL, MessageCode, RunEvent, RunStatus
from ap_pkg_matfit.application.ports import RunSummary
from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

STATUS_LABELS: Mapping[str, str] = {
    "queued": "대기 중", "running": "실행 중", "waiting_license": "라이선스 대기", "interrupted": "중단됨",
    "succeeded": "성공", "completed_with_warnings": "경고와 함께 완료", "gate_blocked": "게이트 차단",
    "failed": "실패", "cancelled": "취소됨", "awaiting_lock": "Lock 확정 대기",
}
APPROVAL_LABELS: Mapping[str, str] = {
    "pending": "승인 대기", "none": "해당 없음", "approved": "승인됨", "held": "보류", "rejected": "반려",
}
MESSAGE_LABELS: Mapping[str, str] = {
    "RUN_QUEUED": "실행 대기열 등록", "RUN_STARTED": "실행 시작", "MODEL_WRITTEN": "모델 작성",
    "STAGE_STARTED": "단계 시작", "BATCH_PROPOSED": "후보 제안", "JOB_STARTED": "잡 시작", "JOB_REUSED": "잡 재사용",
    "JOB_FINISHED": "잡 완료", "JOB_FAILED": "잡 실패", "LICENSE_WAIT": "라이선스 대기",
    "CHECKPOINT_COMMITTED": "체크포인트 기록", "GATE_DECIDED": "게이트 판정", "LOCK_WRITTEN": "Lock 기록",
    "STAGE_FINISHED": "단계 완료", "VALIDATION_FINISHED": "검증 완료", "RUN_FINISHED": "실행 종료",
    "RUN_CANCELLED": "실행 취소", "RUN_INTERRUPTED": "실행 중단", "REPORT_WRITTEN": "리포트 작성",
    "APPROVAL_RECORDED": "승인 기록", "PUBLISHED": "발행 완료",
    "LOCK_AWAITING": "Lock 확정 대기", "LOCK_CONFIRMED": "Lock 확정",
    "LSDYNA_CHECK_STARTED": "LS-DYNA 검증 시작", "LSDYNA_CHECK_FINISHED": "LS-DYNA 검증 (GPU 대비)",
    "SEARCH_SHIFTED": "탐색 범위", "PLAUSIBILITY_CHECKED": "물리 타당성 판정",
    "REMOTE_WATCH": "HPC 감시",
}

_FALLBACK_ID = "stage"


def status_label(status: str) -> str:
    return STATUS_LABELS.get(str(status), str(status))


def message_label(code: MessageCode | str) -> str:
    return MESSAGE_LABELS.get(str(code), str(code))


def is_terminal(status: str) -> bool:
    return RunStatus(status) in TERMINAL


def format_event(ev: RunEvent) -> str:
    planned = "?" if ev.planned_count is None else ev.planned_count
    where = " ".join(x for x in (ev.stage_id, ev.job_id) if x)
    parts = [f"[{ev.seq}]", message_label(ev.message_code), f"({status_label(ev.state)})", f"{ev.done_count}/{planned}"]
    if where:
        parts.append(where)
    if ev.detail:
        parts.append(ev.detail)
    return " ".join(parts)


def format_summary(s: RunSummary) -> str:
    planned = "?" if s.planned_count is None else s.planned_count
    txt = f"{status_label(s.status)} · 진행 {s.done_count}/{planned}"
    if s.stage_id:
        txt += f" · 단계 {s.stage_id}"
    if s.error_code:
        txt += f" · 오류 {s.error_code}"
    return txt


def format_issue(i: Issue) -> str:
    return f"[{i.severity}] {i.path}: {i.message}"


def quality_text(n_nodes: Any, n_elements: Any, min_sj: Any, max_ar: Any) -> str:
    """메쉬 품질 한 줄(2단계 메쉬 검사 요약 줄, 시험 공통)."""
    def num(v: Any, f: str) -> str:
        try:
            return format(float(v), f)
        except (TypeError, ValueError):
            return "-"
    def count(v: Any) -> str:
        try:
            return f"{int(v):,}"
        except (TypeError, ValueError):
            return "-"
    return (f"절점 {count(n_nodes)} · 요소 {count(n_elements)} · 최소 야코비안(Jacobian) {num(min_sj, '.3f')} · "
            f"최대 종횡비 {num(max_ar, '.2f')}")


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, MatfitError):
        lines = [f"{exc.code}: {exc.message}"] + [f"  {i.path}: {i.message}" for i in exc.issues
                                                  if i.message not in exc.message]   # 본문에 이미 쓴 항목은 다시 안 씀
        return "\n".join(lines)
    return f"{ErrorCode.INTERNAL}: {type(exc).__name__}: {exc}"


def to_project_relative(root: Path, path: str) -> str:
    """사용자가 고른 경로를 프로젝트 상대 POSIX로 바꾼다. 프로젝트 밖이면 `INVALID_INPUT`."""
    p = Path(path)
    if not p.is_absolute():
        return PurePosixPath(*p.parts).as_posix()
    try:
        return PurePosixPath(*p.resolve().relative_to(Path(root).resolve()).parts).as_posix()
    except ValueError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"프로젝트 폴더 밖의 파일이다: {path}") from e


# ------------------------------------------------------------------ 레시피 초안

@dataclass(frozen=True, slots=True)
class RecipeDraft:
    """수동 피팅 화면 입력: 기존 레시피의 한 단계만 골라 일부를 덮어쓴 초안."""
    source_path: str
    stage_id: str
    case_ids: tuple[str, ...] = ()
    material_keys: tuple[str, ...] = ()
    max_evaluations: int | None = None

    @property
    def target_path(self) -> str:
        return f"recipes/_fit_{self.stage_id}.yaml"


def load_recipe_dict(text: str) -> dict[str, Any]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"레시피 YAML 오류: {e}") from e
    if not isinstance(data, dict):
        raise MatfitError(ErrorCode.INVALID_INPUT, "레시피는 객체여야 한다")
    return data


def stage_ids(recipe: Mapping[str, Any]) -> list[str]:
    return [str(s.get("id", _FALLBACK_ID)) for s in recipe.get("stages", []) if isinstance(s, dict)]


def build_stage_recipe(recipe: Mapping[str, Any], draft: RecipeDraft) -> dict[str, Any]:
    """레시피에서 `draft.stage_id` 한 단계만 남기고(검증 단계 제외) 입력값을 덮어쓴다."""
    stage = next((dict(s) for s in recipe.get("stages", []) if isinstance(s, dict) and s.get("id") == draft.stage_id),
                 None)
    if stage is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"레시피에 단계가 없다: {draft.stage_id}")
    if draft.case_ids:
        stage["cases"] = list(draft.case_ids)
    if draft.material_keys:
        stage["material_keys"] = list(draft.material_keys)
    if draft.max_evaluations is not None:
        opt = dict(stage.get("optimizer", {}))
        opt["max_evaluations"] = int(draft.max_evaluations)
        stage["optimizer"] = opt
    out = {k: v for k, v in recipe.items() if k not in ("stages", "validation")}
    out["id"] = f"fit_{draft.stage_id}"[:64]
    out["stages"] = [stage]
    return out


def dump_recipe(recipe: Mapping[str, Any]) -> str:
    return yaml.safe_dump(dict(recipe), allow_unicode=True, sort_keys=False)


# ------------------------------------------------------------------ 리포트 CSV

def parse_csv(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def best_candidate_errors(rows: Sequence[Mapping[str, str]]) -> list[tuple[str, str, float]]:
    """metrics.csv 행 → 단계별로 평균 |상대오차|가 가장 작은 후보의 (단계, `case:metric`, rel_error_pct)."""
    by: dict[tuple[str, str], list[tuple[str, float]]] = {}
    for r in rows:
        try:
            err = float(r.get("rel_error_pct", ""))
        except ValueError:
            continue
        by.setdefault((r["stage_id"], r["candidate_id"]), []).append((f"{r['case_id']}:{r['metric']}", err))
    best: dict[str, tuple[float, str]] = {}
    for (stage, cand), items in by.items():
        score = sum(abs(e) for _, e in items) / len(items)
        if stage not in best or (score, cand) < best[stage]:
            best[stage] = (score, cand)
    out: list[tuple[str, str, float]] = []
    for stage in sorted(best):
        out += [(stage, label, e) for label, e in by[(stage, best[stage][1])]]
    return out


# ------------------------------------------------------------------ 설계안 비교 입력

def parse_study_spec(data: object) -> DesignStudySpec:
    try:
        d = dict(data)  # type: ignore[call-overload]
        variants = tuple(DesignVariant(str(v["variant_id"]), tuple(v["card_ids"]), str(v.get("label", "")),
                                       None if v.get("package_id") is None else str(v["package_id"]))
                         for v in d["variants"])
        return DesignStudySpec(
            study_id=d["study_id"], test_id=d["test_id"], case_ids=tuple(d["case_ids"]), package_id=d["package_id"],
            mesh_id=d["mesh_id"], variants=variants, metrics=tuple(d["metrics"]),
            objective_id=d.get("objective_id"), profile_id=d.get("profile_id"))
    except (KeyError, TypeError, ValueError) as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"설계안 비교 입력 형식 오류: {e!r}") from e
