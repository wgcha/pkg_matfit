"""화면 입력 초안과 표시용 변환. Qt에 의존하지 않는다(단위 시험 가능)."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

import yaml

from ap_pkg_matfit.application.events import TERMINAL, MessageCode, RunEvent, RunStatus
from ap_pkg_matfit.application.ports import RunSummary
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.labels import APPROVAL_KO, ERROR_CODE_KO, MESSAGE_KO, RUN_STATUS_KO, SEVERITY_KO, error_text, label
from ap_pkg_matfit.domain.local_time import SEOUL

STATUS_LABELS: Mapping[str, str] = RUN_STATUS_KO
APPROVAL_LABELS: Mapping[str, str] = APPROVAL_KO
MESSAGE_LABELS: Mapping[str, str] = MESSAGE_KO

_FALLBACK_ID = "stage"


def status_label(status: str) -> str:
    return STATUS_LABELS.get(str(status), str(status))


def message_label(code: MessageCode | str) -> str:
    return MESSAGE_LABELS.get(str(code), str(code))


def is_terminal(status: str) -> bool:
    return RunStatus(status) in TERMINAL


def _local(utc_text: str, fmt: str) -> str:
    """UTC 시각 글 → 서울 시각 글('12-11 18:00'). PC 시간대 설정과 상관없이 서울 시간(`domain.local_time`)."""
    return datetime.strptime(utc_text + "+0000", fmt + "%z").astimezone(SEOUL).strftime("%m-%d %H:%M")


def run_time_text(utc: str, run_id: str) -> str:
    """'2026-12-11T09:00:00...Z'(UTC) → 서울 시각 '12-11 18:00'. 없으면 run_id의 시각 부분. 읽지 못하면 UTC 그대로.
    5번 실행 목록 두 모드와 6번 가상검증 실행 고르기가 같이 쓴다."""
    if len(utc) >= 16:
        try:
            return _local(utc[:16], "%Y-%m-%dT%H:%M")
        except ValueError:
            return f"{utc[5:10]} {utc[11:16]}"
    part = run_id.split("-")[1] if run_id.count("-") >= 2 else ""
    if len(part) >= 13:                                  # 20261211T090000Z
        try:
            return _local(part[:13], "%Y%m%dT%H%M")
        except ValueError:
            return f"{part[4:6]}-{part[6:8]} {part[9:11]}:{part[11:13]}"
    return run_id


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
        name = label(ERROR_CODE_KO, s.error_code)
        txt += f" · 오류 {name} ({s.error_code})" if name != str(s.error_code) else f" · 오류 {s.error_code}"
    return txt


_JOB_DONE = (MessageCode.JOB_FINISHED, MessageCode.JOB_REUSED)


def common_job_failure(events: Sequence[RunEvent]) -> str:
    """끝난 해석이 하나도 없고 마지막 시도의 실패(JOB_FAILED, 다시 시도할 것 빼고)가 모두 같은 오류면 그 오류를 그대로 담은 한 줄,
    아니면 "". 이벤트 detail = `<오류 코드> attempt=N[ retry][: 사유]`(`pipeline`). 5번 탭이 '합격 기준 미달'만 보이고 실제 원인
    (예: 솔버 시작 실패)을 숨기지 않게 한다."""
    jobs: set[str] = set()
    reasons: set[tuple[str, str]] = set()
    for e in events:
        if e.message_code in _JOB_DONE:
            return ""
        if e.message_code != MessageCode.JOB_FAILED:
            continue
        head, _, why = str(e.detail or "").partition(": ")
        words = head.split()
        if "retry" in words:
            continue
        code = words[0] if words and not words[0].startswith("attempt=") else ""
        reasons.add((code, why.strip()))
        jobs.add(str(e.job_id or e.seq))
    if len(reasons) != 1:
        return ""
    ((code, why),) = reasons
    text = why or (label(ERROR_CODE_KO, code) if code else "이유 없음")
    return f"후보 해석 {len(jobs)}개가 모두 같은 오류로 실패: {text}" + (f" ({code})" if code else "")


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
        lines = [error_text(exc.code, exc.message)] + [f"  {i.path}: {i.message}" for i in exc.issues
                                                  if i.message not in exc.message]   # 본문에 이미 쓴 항목은 다시 안 씀
        return "\n".join(lines)
    return error_text(ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}")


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
        raise MatfitError(ErrorCode.INVALID_INPUT, f"계획 파일 YAML 오류: {e}") from e
    if not isinstance(data, dict):
        raise MatfitError(ErrorCode.INVALID_INPUT, "계획 파일은 객체여야 한다")
    return data


def stage_ids(recipe: Mapping[str, Any]) -> list[str]:
    return [str(s.get("id", _FALLBACK_ID)) for s in recipe.get("stages", []) if isinstance(s, dict)]


def build_stage_recipe(recipe: Mapping[str, Any], draft: RecipeDraft) -> dict[str, Any]:
    """레시피에서 `draft.stage_id` 한 단계만 남기고(검증 단계 제외) 입력값을 덮어쓴다."""
    stage = next((dict(s) for s in recipe.get("stages", []) if isinstance(s, dict) and s.get("id") == draft.stage_id),
                 None)
    if stage is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"계획 파일에 단계가 없다: {draft.stage_id}")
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
