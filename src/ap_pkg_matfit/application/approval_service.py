"""승인 기록 (수동 기본, 레시피 옵션으로 사전 승인 정책). 실행 상태와 승인 상태는 독립이다."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Callable, Literal

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash, sha256_bytes
from ap_pkg_matfit.domain.knowledge.plausibility import GRADE_KO, Grade, Verdict, verdict_lines
from ap_pkg_matfit.domain.materials import LockedMaterialSet, MaterialModel, ParameterSet
from ap_pkg_matfit.domain.objectives import GateDecision, RankSummary
from ap_pkg_matfit.domain.refs import RunId
from ap_pkg_matfit.domain.results import StageResult

from . import estimate_check
from ._codec import decode
from ._snapshot import POLICY_DIR, load_plan, run_dir  # noqa: F401  (POLICY_DIR: 기존 공개 이름 유지)
from .events import MessageCode, NewEvent, RunStatus
from .example_mark import DEMO_TEXT, is_example
from .ports import Clock, ProfileCatalog, ProjectFiles, RunStore, RunUpdate
from .recipe_compiler import RunPlan
from .registry import Registry
from .speed_scope import material_notes, speed_scope

FROZEN = "results/frozen_result.json"
APPROVED_FILE = "publish/approved_material.json"
REVIEWS_DIR = "publish/reviews"
REVIEW_INDEX = "publish/reviews/index.json"
PREAUTH_HELD = "물리 타당성 주의 — 사람 승인 필요"
_APPROVABLE = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS)


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    decision_id: str
    run_id: str
    mode: Literal["manual", "preauthorized"]
    verdict: Literal["approved", "held", "rejected"]
    reviewer: str
    time_utc: str
    reason: str
    result_hash: str
    policy_id: str | None = None
    warnings: tuple[str, ...] = ()
    # 물리 타당성(단계 22 K1): 주의 이상 키 "<grade>:<key>"(정렬). 비면 JSON에서 빠진다.
    plausibility: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class ApprovedMaterialSet:
    run_id: str
    decision_id: str
    model_ref: str
    unit_system: str
    parameters: ParameterSet
    units: tuple[tuple[str, str], ...]
    lock_ids: tuple[str, ...]
    result_hash: str
    warnings: tuple[str, ...]
    material_modes: tuple[tuple[str, str], ...] = ()   # 동결 플랜의 층별 재료 모드(발행 카드·라이브러리가 같은 모드)


@dataclass(frozen=True, slots=True)
class ApprovedCard:
    """승인·발행된 물성 카드(`publish/material.k`) 바이트(19b §8.1, 재료카드 라이브러리 등록용).
    `fit_values` = 같은 결정의 승인 물성(`publish/approved_material.json`, 발행 매니페스트 sha 확인) 파라미터
    `<재료 키>.<이름>` — 카드에 E가 하나만 남는 정적·동적 E를 라이브러리에 함께 보관한다(단계 27 결정 1). 못 읽으면 빈 값.
    `notes` = (재료 키, 라이브러리 메모에 남길 글): 예제 결과라는 표시, 한 속도 카드면 어느 속도에서 맞는지
    (`speed_scope.material_notes`). `example` = 예제 결과(라이브러리 이름에도 표시한다)."""
    run_id: str
    decision_id: str
    data: bytes
    fit_values: tuple[tuple[str, float], ...] = ()
    notes: tuple[tuple[str, str], ...] = ()
    example: bool = False


NO_APPROVED_CARD = "승인 뒤 내보낸 물성 카드가 없습니다 — [승인] 뒤 [물성 카드 내보내기]를 먼저 누르세요"
PUBLISH_MANIFEST = "publish/manifest.json"
PUBLISHED_CARD = "publish/material.k"


def make_decision_id(time_utc: str, body: object) -> str:
    """`dec-<YYYYMMDDTHHMMSSZ>-<content_hash 앞 8자>` (README §4)."""
    stamp = time_utc[:19].replace("-", "").replace(":", "")
    return f"dec-{stamp}Z-{content_hash(body)[:8]}"


class ApprovalService:
    def __init__(self, files: ProjectFiles, store: RunStore, registry: Registry, catalog: ProfileCatalog,
                 clock: Clock) -> None:
        self._files = files
        self._store = store
        self._registry = registry
        self._catalog = catalog
        self._clock = clock
        self._plausibility: Callable[[str], Verdict | None] | None = None
        self._history: Callable[..., object] | None = None

    def attach_plausibility(self, fn: Callable[[str], Verdict | None]) -> None:
        """실행 물리 타당성 판정(지금 근거) 함수(단계 22 K1, bootstrap이 KnowledgeService.check_run으로 연결)."""
        self._plausibility = fn

    def attach_history(self, fn: Callable[..., object]) -> None:
        """사람의 수동 승인 뒤 피팅 이력 쓰기(단계 22 K4 §8.2, bootstrap이 KnowledgeService.record_decision으로 연결).
        `fn("approval", run_id, None, reviewer, decision_id=…)`. 이력 쓰기 오류는 결정을 바꾸지 않는다."""
        self._history = fn

    def plausibility(self, run_id: str) -> Verdict | None:
        return self._plausibility(str(run_id)) if self._plausibility is not None else None

    def _guard(self, run_id: str, decision: ApprovalDecision) -> ApprovalDecision:
        """승인 결정에 물리 타당성 규칙을 적용한다(§5.6): approved + 비물리 → APPROVAL_DENIED, approved(manual) +
        주의 이상 + 이유 없음 → INVALID_INPUT, approved(preauthorized) + 주의 이상 → APPROVAL_DENIED. 판정을 기록에 붙인다."""
        v = self.plausibility(run_id)
        if v is None:
            return decision
        if decision.verdict == "approved":
            keys = ",".join(v.flagged())
            if v.worst == Grade.UNPHYSICAL:
                raise MatfitError(ErrorCode.APPROVAL_DENIED,
                                  f"물리 타당성: 물리적으로 불가능한 값은 승인할 수 없습니다({keys}) — 보류·반려는 할 수 있습니다",
                                  detail=(("reason", "PLAUSIBILITY"), ("worst", str(v.worst)), ("keys", keys)))
            if v.worst in (Grade.CAUTION, Grade.AT_LIMIT):
                if decision.mode == "preauthorized":
                    raise MatfitError(ErrorCode.APPROVAL_DENIED, f"물리 타당성 주의 — 사람 승인 필요({keys})",
                                      detail=(("reason", "PLAUSIBILITY_HUMAN_ONLY"), ("worst", str(v.worst)),
                                              ("keys", keys)))
                if not decision.reason.strip():
                    from ap_pkg_matfit.domain.errors import Issue
                    msg = "물리 타당성 주의: 승인 이유를 적어 주세요"
                    raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "reason", msg),))
        lines = [f"물리 타당성 {GRADE_KO[v.worst]}: {t}" for t in verdict_lines(v)]
        if v.unclassified:
            lines.append(f"물리 타당성 판정 못 함(종류 미지정 재료 {len(v.unclassified)}개: {', '.join(v.unclassified)})")
        warnings = tuple(dict.fromkeys((*decision.warnings, *lines)))
        return replace(decision, warnings=warnings, plausibility=v.flagged())

    # -------------------------------------------------------------- 조회

    def _path(self, run_id: str, rel: str) -> str:
        return f"{run_dir(run_id)}/{rel}"

    def frozen_result_hash(self, run_id: RunId) -> str:
        rel = self._path(run_id, FROZEN)
        if not self._files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"고정 결과 없음: {rel}")
        return sha256_bytes(self._files.read_bytes(rel))

    def _plan(self, run_id: str) -> RunPlan:
        st = self._store.load(run_id)
        return load_plan(self._files, self._registry, self._catalog, run_id, st.plan_hash)

    def _frozen(self, run_id: str) -> dict:
        return json.loads(self._files.read_bytes(self._path(run_id, FROZEN)))  # type: ignore[no-any-return]

    def _denials(self, run_id: str) -> list[str]:
        """approved 조건 미충족 사유(빈 목록이면 승인 가능)."""
        reasons: list[str] = []
        st = self._store.load(run_id)
        if st.status not in _APPROVABLE:
            reasons.append(f"실행 상태 {st.status.value}")
        frozen = self._frozen(run_id)
        gates = [decode(GateDecision, g) for g in frozen.get("gate_decisions", [])]
        for g in gates:
            if g.outcome == "stop":
                reasons.append(f"합격 판정 멈춤: {g.stage_id}")
        if frozen.get("validation_required"):
            ranks = [decode(RankSummary, r) for r in frozen.get("rank_summaries", [])]
            if not ranks:
                reasons.append("필수 독립 검증 결과 없음")
            for r in ranks:
                if r.status != "evaluated":
                    reasons.append(f"필수 독립 검증 판정 못 함: {r.set_id}")
        return reasons

    def _snapshot_policy(self, run_id: str, policy_id: str) -> tuple[dict | None, str | None]:
        """제출 때 실행 스냅샷에 복사·해시 고정한 정책(프로젝트의 현재 정책 파일은 보지 않는다)."""
        manifest = self._files.read_json(self._path(run_id, "manifest.json"))
        entry = manifest.get("preauthorization_policy") if isinstance(manifest, dict) else None
        if not entry:
            return None, f"자동 승인 기준 없음(실행 당시 사본): {policy_id}"
        if entry.get("policy_id") != policy_id:
            return None, f"자동 승인 기준 ID가 맞지 않음: {entry.get('policy_id')} != {policy_id}"
        try:
            raw = self._files.read_bytes(entry["path"], entry["sha256"])
            policy = json.loads(raw)
        except MatfitError as e:
            return None, f"자동 승인 기준 검사 실패({e.code}): {policy_id}"
        except json.JSONDecodeError:
            return None, f"자동 승인 기준 JSON 오류: {policy_id}"
        if not isinstance(policy, dict):
            return None, f"자동 승인 기준 형식 오류: {policy_id}"
        return policy, None

    def _policy_denials(self, run_id: str, policy_id: str | None) -> list[str]:
        """사전 승인 정책 자체의 조건(스냅샷 정책 존재·해시·allow_warnings) 미충족 사유."""
        if not policy_id:
            return ["preauthorization_policy 미지정"]
        policy, reason = self._snapshot_policy(run_id, policy_id)
        if policy is None:
            return [reason or f"자동 승인 기준 없음: {policy_id}"]
        if not policy.get("allow_warnings", False) and self._store.load(run_id).status != RunStatus.SUCCEEDED:
            return [f"자동 승인 기준 {policy_id}: 경고가 있는 완료는 승인하지 않음"]
        return []

    def _warnings(self, run_id: str, plan: RunPlan) -> list[str]:
        frozen = self._frozen(run_id)
        out = []
        for g in (decode(GateDecision, g) for g in frozen.get("gate_decisions", [])):
            if g.outcome == "continue_with_warning":
                out += [f"{g.stage_id}:{r.code}:{r.case_id}" for r in g.reasons]
        if is_example(self._files, plan):
            out.append(DEMO_TEXT)
        if scope := speed_scope(plan):
            out.append(scope)
        return out + list(estimate_check.run_notes(self._files, run_id, plan))

    def _approved_set(self, run_id: str, decision: ApprovalDecision) -> ApprovedMaterialSet:
        """최종 병합 파라미터 = baseline ← Lock ← 각 fit 단계 최적(순서대로)."""
        plan = self._plan(run_id)
        frozen = self._frozen(run_id)
        locks = {d["output"]: (d["lock_id"], d["sha256"]) for d in frozen.get("locks", [])}
        model: MaterialModel = self._registry.get("material", plan.material_model_ref)  # type: ignore[assignment]
        final = plan.baseline
        lock_warnings: list[str] = []
        for st in plan.stages:
            if st.kind != "fit":
                continue
            if st.lock_source is not None:
                if st.lock_source.kind == "internal":
                    sid = st.lock_source.ref.split(".", 1)[0]
                    src = next(s for s in plan.stages if s.stage_id == sid)
                    _, sha = locks[st.lock_source.ref]
                    raw = self._files.read_bytes(self._path(run_id, f"{src.result_dir}/locked_material.json"), sha)
                else:
                    raw = self._files.read_bytes(st.lock_source.ref, st.lock_source.sha256)
                lock = LockedMaterialSet.from_json(json.loads(raw))
                final = final.merged(lock.values)
                lock_warnings += list(lock.warnings)
            rel = self._path(run_id, f"{st.result_dir}/stage_result.json")
            result = decode(StageResult, json.loads(self._files.read_bytes(rel)))
            if result.best_parameters is None:
                raise MatfitError(ErrorCode.APPROVAL_DENIED, f"단계 {st.stage_id}에 최적 파라미터가 없다")
            final = final.merged(result.best_parameters)
        modes = tuple(plan.material_modes)
        state = model.resolve(final, modes)  # 범위·조합 검증
        units = dict(plan.units)
        return ApprovedMaterialSet(
            run_id=run_id, decision_id=decision.decision_id, model_ref=plan.material_model_ref,
            unit_system=state.unit_system, parameters=final,
            units=tuple(sorted((k, units[k]) for k, _ in final.values if k in units)),
            lock_ids=tuple(sorted(lid for lid, _ in locks.values())), result_hash=decision.result_hash,
            warnings=tuple(sorted(set(self._warnings(run_id, plan) + lock_warnings + list(decision.warnings)))),
            material_modes=modes,
        )

    def approved_card(self, run_id: RunId | str) -> ApprovedCard:
        """승인·발행된 물성 카드(19b §8.1). 검사는 `LocalMaterialLibrary.register_approved`와 같다: 최신 결정이 approved이고 그
        result_hash가 지금 `frozen_result.json` sha와 같으며, 발행 매니페스트의 decision_id가 그 결정이고 `material.k` 항목이
        있어야 한다(그 sha로 읽는다). 물리 타당성(단계 22 K1)이 지금 근거로 비물리면 거부한다(승인 뒤 카탈로그가 바뀐 경우).
        어긋나면 APPROVAL_DENIED. 쓰기 없음."""
        rid = str(run_id)
        latest = _latest_decision(self._files, rid)
        frozen = self._path(rid, FROZEN)
        current = sha256_bytes(self._files.read_bytes(frozen)) if self._files.exists(frozen) else ""
        if latest is None or latest.verdict != "approved" or not current or latest.result_hash != current:
            why = "승인 결정 없음" if latest is None else (
                f"최신 결정 {latest.verdict}" if latest.verdict != "approved" else "결정 뒤 결과가 바뀜")
            raise MatfitError(ErrorCode.APPROVAL_DENIED, f"{NO_APPROVED_CARD} ({why})",
                              detail=(("reason", "NOT_APPROVED"),))
        man_rel, card_rel = self._path(rid, PUBLISH_MANIFEST), self._path(rid, PUBLISHED_CARD)
        entry = None
        listed: list = []
        if self._files.exists(man_rel) and self._files.exists(card_rel):
            try:
                man = self._files.read_json(man_rel)["manifest"]  # type: ignore[index]
                if man.get("decision_id") == latest.decision_id:
                    listed = list(man.get("files", ()))
                    entry = next((f for f in listed if f.get("path") == card_rel), None)
            except (KeyError, TypeError, AttributeError, ValueError):
                entry = None
        if entry is None:
            raise MatfitError(ErrorCode.APPROVAL_DENIED, f"{NO_APPROVED_CARD} (내보내기 전)",
                              detail=(("reason", "NOT_PUBLISHED"),))
        v = self.plausibility(rid)
        if v is not None and v.worst == Grade.UNPHYSICAL:
            keys = ",".join(v.flagged())
            raise MatfitError(ErrorCode.APPROVAL_DENIED,
                              f"물리 타당성: 물리적으로 불가능한 값은 재료카드 라이브러리에 등록할 수 없습니다({keys})",
                              detail=(("reason", "PLAUSIBILITY"), ("keys", keys)))
        try:
            data = self._files.read_bytes(card_rel, str(entry.get("sha256") or "-"))
        except MatfitError as e:
            if e.code != ErrorCode.HASH_MISMATCH:
                raise
            raise MatfitError(ErrorCode.APPROVAL_DENIED, f"{NO_APPROVED_CARD} (내보낸 뒤 material.k가 바뀜)",
                              detail=(("reason", "CARD_CHANGED"),)) from e
        try:
            plan = self._plan(rid)
        except MatfitError:                                       # 메모는 보조다: 계획을 읽지 못해도 카드는 쓸 수 있다
            notes, example = {}, False
        else:
            notes, example = dict(material_notes(plan)), is_example(self._files, plan)
        if example:
            materials = {k.partition(".")[0] for k, _v in plan.baseline.values}
            notes = {m: " / ".join(filter(None, (DEMO_TEXT, notes.get(m)))) for m in materials}
        return ApprovedCard(rid, latest.decision_id, data, self._approved_values(rid, listed, latest, current),
                            tuple(sorted(notes.items())), example)

    def _approved_values(self, run_id: str, listed: list, latest: ApprovalDecision, result_hash: str
                         ) -> tuple[tuple[str, float], ...]:
        """발행 매니페스트에 든 `publish/approved_material.json`(그 sha로 읽음)이 최신 결정·지금 결과의 승인 물성이면 그
        파라미터, 아니면 빈 값(등록은 카드 값만으로 계속한다)."""
        rel = self._path(run_id, APPROVED_FILE)
        ref = next((f for f in listed if isinstance(f, dict) and f.get("path") == rel), None)
        if ref is None:
            return ()
        try:
            approved = decode(ApprovedMaterialSet, json.loads(self._files.read_bytes(rel, str(ref.get("sha256") or "-"))))
        except (MatfitError, ValueError, TypeError, KeyError, AttributeError):
            return ()
        if approved.decision_id != latest.decision_id or approved.result_hash != result_hash:
            return ()
        return tuple(approved.parameters.values)

    # -------------------------------------------------------------- 기록

    def record(self, run_id: RunId, decision: ApprovalDecision) -> ApprovalDecision:
        if decision.run_id != run_id:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"결정의 실행 ID가 다르다: {decision.run_id} != {run_id}")
        if decision.verdict not in ("approved", "held", "rejected") or decision.mode not in ("manual",
                                                                                            "preauthorized"):
            raise MatfitError(ErrorCode.INVALID_INPUT, "알 수 없는 판정·모드")
        if not decision.reviewer:
            raise MatfitError(ErrorCode.INVALID_INPUT, "검토자가 없다")
        if decision.result_hash != self.frozen_result_hash(run_id):
            raise MatfitError(ErrorCode.HASH_MISMATCH, "승인한 결과가 확정된 결과와 다릅니다")
        if decision.mode == "preauthorized":   # 정책 승인은 레시피가 지정한 정책으로만(수동 우회 차단)
            pub = self._plan(run_id).publish
            if pub.approval_mode != "preauthorized" or decision.policy_id != pub.preauthorization_policy:
                raise MatfitError(ErrorCode.APPROVAL_DENIED,
                                  "자동 승인 결정은 계획 파일의 자동 승인(preauthorized) 방식·지정 기준과 일치해야 한다")
        decision = self._guard(str(run_id), decision)
        approved: ApprovedMaterialSet | None = None
        if decision.verdict == "approved":
            denials = self._denials(run_id)
            if decision.mode == "preauthorized":
                denials += self._policy_denials(run_id, decision.policy_id)
            if denials:
                raise MatfitError(ErrorCode.APPROVAL_DENIED, "승인 조건 미충족: " + "; ".join(denials))
            approved = self._approved_set(run_id, decision)
        self._files.write_json_atomic(self._path(run_id, f"{REVIEWS_DIR}/{decision.decision_id}.json"), decision,
                                      kind="approval_decision")
        idx = self._path(run_id, REVIEW_INDEX)
        ids = list(self._files.read_json(idx)["decisions"]) if self._files.exists(idx) else []  # type: ignore[index]
        ids = [i for i in ids if i != decision.decision_id] + [decision.decision_id]
        self._files.write_json_atomic(idx, {"decisions": ids}, kind="approval_index")
        if approved is not None:
            self._files.write_json_atomic(self._path(run_id, APPROVED_FILE), approved, kind="approved_material")
        st = self._store.load(run_id)
        summ = self._store.summary(run_id)
        self._store.commit(run_id, RunUpdate(
            st.generation, approval_state=decision.verdict,
            events=(NewEvent(None, None, st.status.value, summ.done_count, summ.planned_count,
                             MessageCode.APPROVAL_RECORDED,
                             f"{decision.decision_id} {decision.mode} {decision.verdict}"),)))
        if self._history is not None and decision.mode == "manual" and decision.verdict == "approved":
            try:          # 피팅 이력(K4): 사람 검토자만(서비스가 다시 거른다), 실패는 경고만 — 결정은 이미 기록됨
                self._history("approval", str(run_id), None, decision.reviewer, decision_id=decision.decision_id)
            except Exception:  # noqa: BLE001
                pass
        return decision

    def evaluate_preauthorization(self, run_id: RunId) -> ApprovalDecision:
        # 고정 결과가 없는 실행(실패·취소·계획 변조 등)은 계획을 읽기 전에 대상에서 뺀다
        if not self._files.exists(self._path(run_id, FROZEN)):
            raise MatfitError(ErrorCode.INVALID_STATE, "확정된 결과가 없는 실행은 자동 승인 검토 대상이 아니다")
        plan = self._plan(run_id)
        pub = plan.publish
        if pub.approval_mode != "preauthorized":
            raise MatfitError(ErrorCode.INVALID_STATE, "계획 파일의 승인 방식이 자동 승인(preauthorized)이 아니다(검토 후 승인)")
        result_hash = self.frozen_result_hash(run_id)
        policy_id = pub.preauthorization_policy
        reasons = self._policy_denials(run_id, policy_id)
        if policy_id and self._snapshot_policy(run_id, policy_id)[0] is not None:
            reasons = self._denials(run_id) + reasons
        pv = self.plausibility(str(run_id))
        if pv is not None and pv.worst in (Grade.CAUTION, Grade.AT_LIMIT, Grade.UNPHYSICAL):
            reasons.append(PREAUTH_HELD)
        now = self._clock.now_utc()
        verdict = "held" if reasons else "approved"
        body = {"run_id": run_id, "mode": "preauthorized", "verdict": verdict, "time_utc": now,
                "result_hash": result_hash, "policy_id": policy_id}
        decision = ApprovalDecision(
            decision_id=make_decision_id(now, body), run_id=run_id, mode="preauthorized",
            verdict=verdict,  # type: ignore[arg-type]
            reviewer=f"policy:{policy_id or '-'}", time_utc=now,
            reason="; ".join(reasons) if reasons else f"자동 승인 기준 {policy_id} 조건 충족",
            result_hash=result_hash, policy_id=policy_id,
            warnings=tuple(self._warnings(run_id, plan)) + ((PREAUTH_HELD,) if PREAUTH_HELD in reasons else ()))
        return self.record(run_id, decision)


def _latest_decision(files: ProjectFiles, run_id: str) -> ApprovalDecision | None:
    """기록 순서(`publish/reviews/index.json`)의 마지막 결정. 없으면 None."""
    idx = f"{run_dir(run_id)}/{REVIEW_INDEX}"
    if not files.exists(idx):
        return None
    ids = files.read_json(idx)["decisions"]  # type: ignore[index]
    if not ids:
        return None
    return decode(ApprovalDecision, files.read_json(f"{run_dir(run_id)}/{REVIEWS_DIR}/{ids[-1]}.json"))
