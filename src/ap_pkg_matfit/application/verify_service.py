"""가상검증 서비스(단계 19 V1 §4.1·§5.3): 설정 저장·미리보기·제출과 V2 화면이 부를 조회 API.

실행은 RunService와 같은 RunStore·분리 worker(`RunExecutor._run_verify`)가 한다. 워커 기동은 호출자가
`run_service.ensure_worker()`로 한다. 이 모듈은 `pipeline`·`virtual_test_service`를 import하지 않는다(README §6.3).
"""
from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import COMPRESSION_TESTS, TAPE_TESTS, is_specimen, package_test_issue
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.refs import ArtifactRef, RunId, WorkspaceRef
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.verify import (
    CardOverride,
    VerifyStudy,
    VerifyVariant,
    default_metrics,
    normalized,
    study_hash,
    study_issues,
)

from ._codec import decode
from ._snapshot import load_verify_plan, run_dir, run_mode, write_verify_snapshot
from .events import TERMINAL, MessageCode, RunEvent, RunStatus
from .material_card_library import CardEntry, copy_project_card
from .ports import (
    Clock,
    ExecutionProfile,
    JobState,
    ProfileCatalog,
    ProjectFiles,
    ReportRenderer,
    RunStore,
)
from .project_service import ProjectService, dataset_meta_path, load_observation
from .recipe_links import link_for
from .registry import Registry
from .verify_plan import (
    VariantMaterial,
    VerifyCompiler,
    VerifyPlan,
    card_source,
    copy_source,
    package_materials,
    runnable_issues,
    variant_rows,
)
from .verify_run import (
    WRITTEN,
    VerifyCellResult,
    VerifyRunResult,
    job_id,
    read_cell,
    read_result,
)

STUDY_FILE = "verify/study.json"
_IN_FLIGHT = (JobState.STARTING, JobState.RUNNING, JobState.QUEUED, JobState.UNKNOWN)


def _run_id(now_utc: str) -> str:
    """RunService와 같은 식: `run-<시각 숫자>Z-<6자>`."""
    digits = now_utc[:19].replace("-", "").replace(":", "")
    return f"run-{digits}Z-{uuid.uuid4().hex[:6]}"


# ---------------------------------------------------------------- 미리보기 DTO(§4.1)

@dataclass(frozen=True, slots=True)
class VariantRow:
    variant_id: str
    label: str
    package_id: str
    materials: tuple[VariantMaterial, ...]
    error: str = ""


@dataclass(frozen=True, slots=True)
class CaseRow:
    case_id: str
    test_id: str
    test_label: str
    condition_id: str | None
    load: tuple[tuple[str, float], ...]
    dataset_id: str | None
    has_data: bool
    metrics: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PreviewCell:
    variant_id: str
    case_id: str
    runnable: bool
    combo: str
    combo_state: str
    code: str
    reason: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VerifyPreview:
    study_hash: str
    profile_id: str
    issues: tuple[Issue, ...]
    variants: tuple[VariantRow, ...]
    cases: tuple[CaseRow, ...]
    cells: tuple[PreviewCell, ...]
    runnable: int
    excluded: int


# ---------------------------------------------------------------- 조회 DTO(§5.3)

@dataclass(frozen=True, slots=True)
class VerifyRunRow:
    run_id: str
    status: str
    created_utc: str
    done: int
    planned: int
    n_variants: int
    n_cases: int
    excluded: int
    profile_id: str


@dataclass(frozen=True, slots=True)
class CellState:
    """격자 칸 상태: excluded·ok·failed·running·waiting_license·cancelled·not_run·pending."""
    variant_id: str
    case_id: str
    state: str
    headline: tuple[str, float | None] | None
    error_code: str | None
    reason: str
    attempt: int
    job_id: str


@dataclass(frozen=True, slots=True)
class VerifyGrid:
    run_id: str
    status: str
    done: int
    planned: int
    variants: tuple[tuple[str, str], ...]          # (variant_id, label) 설계안 순
    cases: tuple[str, ...]                        # 케이스 순
    cells: tuple[CellState, ...]                  # 설계안 순 × 케이스 순(제외 칸 포함)


@dataclass(frozen=True, eq=False, slots=True)
class CellCurve:
    """겹쳐 그리기 곡선: source "sim"(칸 주 곡선) | "observed"(시험 데이터 target, variant_id "")."""
    variant_id: str
    label: str
    source: str
    x: np.ndarray
    y: np.ndarray
    x_kind: AxisKind
    x_unit: str
    y_unit: str


class VerifyService:
    def __init__(self, registry: Registry, files: ProjectFiles, store: RunStore, catalog: ProfileCatalog,
                 projects: ProjectService, links: Any, clock: Clock, default_profile: str | None = None,
                 renderer: ReportRenderer | None = None) -> None:
        self._reg = registry
        self._files = files
        self._store = store
        self._catalog = catalog
        self._projects = projects
        self._links = links
        self._clock = clock
        self._default_profile = default_profile
        self._renderer = renderer

    # -------------------------------------------------------------- 설정

    def load_study(self) -> VerifyStudy:
        """저장 설정. 없으면 기본값: 설계안 1개(`base`, "기본", 첫 PKG) × 시험 레시피 연결 종류가 있는 케이스 전부. 테이프·
        압축 시편과 그 케이스는 가상검증에 쓰지 않아 뺀다(가상검증은 PKG 설계안 비교)."""
        if self._files.exists(STUDY_FILE):
            return decode(VerifyStudy, self._files.read_json(STUDY_FILE))  # type: ignore[no-any-return]
        project = self._projects.load()
        pkg = next((p.package_id for p in project.packages if not is_specimen(p)), "")
        cases = tuple(c.case_id for c in project.cases if link_for(c) is not None and c.test_id not in TAPE_TESTS
                      and c.test_id not in COMPRESSION_TESTS)
        return VerifyStudy(variants=(VerifyVariant("base", "기본", pkg),), case_ids=cases)

    def check(self, study: VerifyStudy) -> tuple[Issue, ...]:
        """실행할 수 있는가: `_known_issues` + 시편 케이스. 시편 케이스는 칸마다 NOT_FOUND로 실패하므로 실행하기 전에 막는다."""
        project = self._projects.load()
        coupons = [cid for cid in study.case_ids if (c := project.case(cid)) is not None
                   and c.test_id in (*TAPE_TESTS, *COMPRESSION_TESTS)]
        told = Issue(ErrorCode.INVALID_INPUT, "case_ids",
                     f"가상검증은 PKG 설계안을 견주는 곳이라 테이프·압축 시편의 케이스({', '.join(coupons)})는 쓸 수 없습니다 — "
                     "굽힘·충격 케이스를 고르세요")
        return (*self._known_issues(study), *((told,) if coupons else ()))

    def _known_issues(self, study: VerifyStudy) -> tuple[Issue, ...]:
        """구조 검사 + 프로젝트 대조(알 수 없는 PKG·케이스·재료 모델·메쉬·프로필·솔버, PKG에 없는 덮어쓰기 재료 키)."""
        out = list(study_issues(study))
        project = self._projects.load()

        def nf(path: str, msg: str) -> None:
            out.append(Issue(ErrorCode.NOT_FOUND, path, msg))

        for v in study.variants:
            pkg = project.package(v.package_id) if isinstance(v.package_id, str) and v.package_id else None
            if pkg is None:
                if v.package_id:
                    nf(f"variants.{v.variant_id}.package_id", f"알 수 없는 패키지: {v.package_id}")
                continue
            mats = set(package_materials(pkg))
            for o in v.overrides:
                if o.material not in mats:
                    out.append(Issue(ErrorCode.INVALID_INPUT, f"variants.{v.variant_id}.overrides.{o.material}",
                                     f"재료 이름 {o.material}가 PKG {pkg.package_id}에 없다"))
            if is_specimen(pkg):        # 가져온 모델은 지금처럼 맞지 않는 칸만 뺀다(조합 검사)
                cases = (project.case(cid) for cid in study.case_ids)
                unfit = dict.fromkeys(package_test_issue(pkg, c.test_id) for c in cases if c is not None)
                out += [Issue(i.code, f"variants.{v.variant_id}.package_id", i.message) for i in unfit if i is not None]
        for cid in study.case_ids:
            if project.case(cid) is None:
                nf("case_ids", f"알 수 없는 케이스: {cid}")
        if study.material_model not in self._reg.refs("material"):
            nf("material_model", f"등록되지 않은 재료 모델: {study.material_model}")
        try:
            self._catalog.mesh(study.mesh_id)  # type: ignore[attr-defined]
        except MatfitError as e:
            nf("mesh_id", e.message)
        if study.profile_id:
            out.extend(self._profile_issues(study.profile_id))
        return tuple(out)

    def _profile_issues(self, profile_id: str) -> tuple[Issue, ...]:
        try:
            profile = self._catalog.execution(profile_id)
        except MatfitError as e:
            return (Issue(ErrorCode.NOT_FOUND, "profile_id", e.message),)
        if profile.solver_ref not in self._reg.refs("solver"):
            return (Issue(ErrorCode.NOT_FOUND, "profile_id", f"등록되지 않은 솔버: {profile.solver_ref}"),)
        return ()

    def save_study(self, study: VerifyStudy) -> VerifyStudy:
        study = normalized(study)
        errors = tuple(i for i in self._known_issues(study) if i.severity == "error")     # 시편 케이스는 탭이 열 때 알리고 뺀다
        if errors:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"가상검증 설정 오류 {len(errors)}건: {errors[0].message}",
                              issues=errors)
        self._files.write_json_atomic(STUDY_FILE, study, kind="verify_study")
        return study

    def variant_materials(self, package_id: str,
                          overrides: Sequence[CardOverride] | Mapping[str, str] = ()) -> tuple[VariantMaterial, ...]:
        """설계안 재료 표(재료 키 | PKG 기본 | 이 설계안). 쓰기 없음. 못 읽은 카드는 name = card_id, kind = ""."""
        project = self._projects.load()
        pkg = project.package(package_id)
        if pkg is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 패키지: {package_id}")
        pairs = overrides.items() if isinstance(overrides, Mapping) else ((o.material, o.card_id) for o in overrides)
        src = card_source(self._files, self._projects.material_cards)
        entries: dict[str, CardEntry | str] = {}
        for m, cid in pairs:
            try:
                entries[m] = src(cid)[0]
            except MatfitError:
                entries[m] = cid
        return variant_rows(self._files, project, pkg, entries)

    # -------------------------------------------------------------- 미리보기·제출

    def _resolve_profile(self, study: VerifyStudy, profile_id: str | None) -> ExecutionProfile:
        pid = profile_id or study.profile_id or self._projects.load().default_profile or self._default_profile
        if not pid:
            raise MatfitError(ErrorCode.INVALID_INPUT, "솔버 실행 설정이 정해지지 않았다")
        bad = self._profile_issues(pid)
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, bad[0].message, issues=bad)
        return self._catalog.execution(pid)

    def _case_rows(self, study: VerifyStudy) -> tuple[CaseRow, ...]:
        project = self._projects.load()
        rows = []
        for cid in study.case_ids:
            c = project.case(cid)
            if c is None:
                continue
            kind = TEST_KINDS.get(c.test_id)
            try:
                ms = default_metrics(c.test_id)
            except MatfitError:
                ms = ()
            has = bool(c.dataset_id) and self._files.exists(dataset_meta_path(str(c.dataset_id)))
            rows.append(CaseRow(c.case_id, c.test_id, kind.label if kind is not None else c.test_id, c.condition_id,
                                c.load, c.dataset_id, has, ms))
        return tuple(rows)

    def preview(self, study: VerifyStudy, profile_id: str | None = None) -> VerifyPreview:
        """쓰기 없음. 구조 오류가 있으면 issues만 준다(설계안·케이스·칸 빈 값)."""
        study = normalized(study)
        sh = study_hash(study)
        issues = self.check(study)
        try:
            profile = self._resolve_profile(study, profile_id)
        except MatfitError as e:
            issues = issues + (e.issues or (Issue(e.code, "profile_id", e.message),))
            profile = None
        if profile is None or any(i.severity == "error" for i in issues):
            return VerifyPreview(sh, profile.profile_id if profile else (profile_id or study.profile_id or ""),
                                 issues, (), (), (), 0, 0)
        project = self._projects.load()
        compiler = VerifyCompiler(self._reg, project, self._catalog, self._files, self._links,
                                  card_source(self._files, self._projects.material_cards), preview=True)
        plan = compiler.compile(study, profile)
        variants = tuple(VariantRow(v.variant_id, v.label, v.package.package_id, v.materials, v.error)
                         for v in plan.variants)
        cells_by = {(c.variant_id, c.case.case_id): c for c in plan.cells}
        excl_by = {(x.variant_id, x.case_id): x for x in plan.excluded}
        cells: list[PreviewCell] = []
        for v in plan.variants:
            for c in plan.cases:
                key = (v.variant_id, c.case_id)
                info = compiler.cell_info.get(key)
                state = info.combo_state if info else ""
                warns = info.warnings if info else ()
                if key in cells_by:
                    cp = cells_by[key]
                    cells.append(PreviewCell(v.variant_id, c.case_id, True, cp.combo, state, "", "",
                                             warns + ((cp.note,) if cp.note else ())))
                else:
                    x = excl_by[key]
                    cells.append(PreviewCell(v.variant_id, c.case_id, False, x.combo, state, x.code, x.reason, warns))
        return VerifyPreview(sh, profile.profile_id, issues, variants, self._case_rows(study), tuple(cells),
                             len(plan.cells), len(plan.excluded))

    def submit(self, study: VerifyStudy, profile_id: str | None = None) -> RunId:
        """검사 → 저장 → 덮어쓰기 카드 사본 → 프로필 → 컴파일(실행 칸 0이면 INVALID_INPUT) → 스냅샷 → 실행 행."""
        study = normalized(study)
        errors = tuple(i for i in self.check(study) if i.severity == "error")
        if errors:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"가상검증 설정 오류 {len(errors)}건: {errors[0].message}",
                              issues=errors)
        study = self.save_study(study)
        library = self._projects.material_cards
        copy_errors: dict[str, MatfitError] = {}
        for cid in sorted({o.card_id for v in study.variants for o in v.overrides}):
            try:
                copy_project_card(self._files, library, cid)
            except MatfitError as e:
                copy_errors[cid] = e
        profile = self._resolve_profile(study, profile_id)
        project = self._projects.load()
        compiler = VerifyCompiler(self._reg, project, self._catalog, self._files, self._links,
                                  copy_source(self._files, copy_errors))
        plan = compiler.compile(study, profile)
        if not plan.cells:
            raise MatfitError(ErrorCode.INVALID_INPUT, "풀 칸이 없다: 모든 칸이 제외됐다", issues=runnable_issues(plan))
        now = self._clock.now_utc()
        run_id = _run_id(now)
        sh = study_hash(study)
        ph = plan.plan_hash()
        write_verify_snapshot(self._files, run_id, study=study, study_hash=sh, plan=plan, profile=profile,
                              project=project, created_utc=now)
        self._store.create_run(run_id, ph, content_hash({"study_hash": sh, "project": project, "plan_hash": ph}),
                               None)
        return RunId(run_id)

    # -------------------------------------------------------------- 조회(§5.3)

    def _manifest(self, run_id: str) -> dict[str, Any]:
        rel = f"{run_dir(run_id)}/manifest.json"
        try:
            data = self._files.read_json(rel) if self._files.exists(rel) else {}
        except (MatfitError, ValueError):
            data = {}
        return data if isinstance(data, dict) else {}

    def _plan(self, run_id: str) -> VerifyPlan:
        return load_verify_plan(self._files, run_id, self._store.load(run_id).plan_hash)

    def runs(self) -> tuple[VerifyRunRow, ...]:
        """가상검증 실행만(제출 순)."""
        out = []
        for s in self._store.list_runs():
            if run_mode(self._files, s.run_id) != "verify":
                continue
            m = self._manifest(s.run_id)
            planned = int(m.get("cells", 0) or 0)
            out.append(VerifyRunRow(s.run_id, str(s.status), str(m.get("created_utc", "")),
                                    min(int(s.done_count), planned) if planned else int(s.done_count), planned,
                                    int(m.get("variants", 0) or 0), int(m.get("cases", 0) or 0),
                                    int(m.get("excluded", 0) or 0), str(m.get("profile_id", ""))))
        return tuple(out)

    def grid(self, run_id: RunId | str) -> VerifyGrid:
        """칸 상태(실행 중에도). 끝난 실행은 `verify/result.json`이 단일 출처다(19b §6: 계획 해시가 맞고 그 칸이 있으면
        결과 칸 status·지표·오류를 그대로 쓰고 잡 행·예전 칸 파일은 보지 않는다).
        그 밖의 우선순위: 계획 제외 → 칸 결과 파일(ok·failed) → 잡 행 → 종료면 not_run, 아니면 pending.
        끝나지 않은 실행에서 다시 도는 잡(재개)과 취소된 잡은 예전 칸 파일보다 잡 행을 먼저 본다. 끝났는데 결과 칸이
        없고(예전 worker 실패 등) 잡 행이 아직 진행 상태면 실행이 취소됐으면 cancelled, 아니면 not_run이다."""
        rid = str(run_id)
        st = self._store.load(rid)
        plan = load_verify_plan(self._files, rid, st.plan_hash)
        status = RunStatus(str(st.status))
        terminal = status in TERMINAL
        jobs = {j.job_id: j for j in st.jobs}
        excl = {(x.variant_id, x.case_id): x for x in plan.excluded}
        final = self._final_cells(rid, st.plan_hash) if terminal else {}
        cells: list[CellState] = []
        for v in plan.variants:
            for c in plan.cases:
                x = excl.get((v.variant_id, c.case_id))
                if x is not None:
                    cells.append(CellState(v.variant_id, c.case_id, "excluded", None, x.code, x.reason, 0, ""))
                    continue
                jid = job_id(rid, v.variant_id, c.case_id)
                rec = jobs.get(jid)
                attempt = rec.attempt if rec is not None else 0
                fin = final.get((v.variant_id, c.case_id))
                if fin is not None:
                    head = fin.metrics[0] if fin.status == "ok" and fin.metrics else None
                    cells.append(CellState(v.variant_id, c.case_id, fin.status, head, fin.error_code,
                                           fin.detail or fin.note, attempt, jid))
                    continue
                # 잡 행이 칸 파일보다 새것: 끝나지 않은 실행에서 다시 도는 잡, 취소된 잡(파일이 있으면 이전 시도의 failed)
                live = rec is not None and (rec.state == JobState.CANCELLED or (
                    not terminal and rec.state in (*_IN_FLIGHT, JobState.WAITING_LICENSE)))
                res = None if live else read_cell(self._files, rid, v.variant_id, c.case_id)
                if res is not None and res.status in WRITTEN:
                    head = res.metrics[0] if res.status == "ok" and res.metrics else None
                    cells.append(CellState(v.variant_id, c.case_id, res.status, head, res.error_code,
                                           res.detail or res.note, attempt, jid))
                    continue
                if rec is None:
                    state = "not_run" if terminal else "pending"
                elif terminal and rec.state in (*_IN_FLIGHT, JobState.WAITING_LICENSE):
                    state = "cancelled" if status == RunStatus.CANCELLED else "not_run"
                elif rec.state in _IN_FLIGHT:
                    state = "running"
                elif rec.state == JobState.WAITING_LICENSE:
                    state = "waiting_license"
                elif rec.state == JobState.FINISHED:
                    state = "ok"
                elif rec.state == JobState.CANCELLED:
                    state = "cancelled"
                else:
                    state = "failed"
                code = rec.error_code if rec is not None and state in ("failed", "cancelled") else None
                cells.append(CellState(v.variant_id, c.case_id, state, None, code, "", attempt, jid))
        done = sum(1 for c in cells if c.state in ("ok", "failed"))
        return VerifyGrid(rid, str(st.status), done, len(plan.cells),
                          tuple((v.variant_id, v.label) for v in plan.variants),
                          tuple(c.case_id for c in plan.cases), tuple(cells))

    def _final_cells(self, rid: str, plan_hash: str | None) -> dict[tuple[str, str], VerifyCellResult]:
        """끝난 실행의 result.json 칸(계획 해시가 같을 때만). 없거나 읽을 수 없으면 빈 사전."""
        try:
            res = read_result(self._files, rid)
        except (MatfitError, ValueError, KeyError, TypeError):
            return {}
        if res is None or res.plan_hash != plan_hash:
            return {}
        return {(c.variant_id, c.case_id): c for c in res.cells}

    def result(self, run_id: RunId | str) -> VerifyRunResult | None:
        self._store.summary(str(run_id))      # 없으면 NOT_FOUND
        return read_result(self._files, str(run_id))

    def cell_curves(self, run_id: RunId | str, case_id: str) -> tuple[CellCurve, ...]:
        """그 케이스의 ok 칸 주 곡선(설계안 순) + 시험 데이터 target(있고 sha가 맞으면, variant_id "")."""
        rid = str(run_id)
        plan = self._plan(rid)
        labels = {v.variant_id: v.label for v in plan.variants}
        out: list[CellCurve] = []
        obs = None
        for cell in plan.cells:
            if cell.case.case_id != case_id:
                continue
            obs = obs or cell.observation
            res = read_cell(self._files, rid, cell.variant_id, case_id)
            if res is None or res.status != "ok" or not res.curve_file or not res.primary_curve:
                continue
            try:
                data = self._files.read_bytes(f"{run_dir(rid)}/{res.curve_file}", res.curve_sha256)
            except MatfitError:
                continue
            got = _csv_curve(data, res.primary_curve)
            if got is None:
                continue
            x, y, xu, yu = got
            kind = TEST_KINDS.match(cell.case.test_id)
            xk = AxisKind.TIME if kind is not None and kind.x_axis == "time" else AxisKind.DISPLACEMENT
            out.append(CellCurve(cell.variant_id, labels.get(cell.variant_id, ""), "sim", x, y, xk, xu, yu))
        if obs is not None:
            try:
                t = load_observation(self._files, obs.path, obs.sha256).target
            except MatfitError:
                t = None
            if t is not None:
                out.append(CellCurve("", "시험", "observed", np.asarray(t.x), np.asarray(t.y), t.x_kind, t.x_unit,
                                     t.y_unit))
        return tuple(out)

    def report(self, run_id: RunId | str) -> ArtifactRef:
        """가상검증 HTML 리포트 `runs/<id>/verify/report.html`(19b §8.2): 표 + 케이스별 겹친 곡선 + 제외 사유. 부를 때마다 다시
        쓴다(같은 결과면 같은 바이트). 끝나지 않은 실행이거나 result.json이 없으면 INVALID_STATE, 렌더러가 없으면 NOT_FOUND."""
        rid = str(run_id)
        res = self.result(rid)
        running = RunStatus(str(self._store.summary(rid).status)) not in TERMINAL
        if res is None or running:
            raise MatfitError(ErrorCode.INVALID_STATE,
                              "가상검증 결과가 아직 없다 — 실행이 끝나면 리포트를 만들 수 있다(진행은 5번 › 가상검증)")
        if self._renderer is None:
            raise MatfitError(ErrorCode.NOT_FOUND, "리포트 렌더러가 연결되지 않았다")
        curves = {c.case_id: self.cell_curves(rid, c.case_id) for c in res.cases}
        refs = self._renderer.render_verify(res, curves, WorkspaceRef(f"{run_dir(rid)}/verify"))
        return refs[0]

    def cell_events(self, run_id: RunId | str, variant_id: str, case_id: str) -> tuple[RunEvent, ...]:
        """그 칸 job_id 이벤트 + 그 설계안 STAGE_STARTED(seq 순)."""
        rid = str(run_id)
        self._store.summary(rid)
        jid = job_id(rid, variant_id, case_id)
        out: list[RunEvent] = []
        seq = 0
        while True:
            page = list(self._store.events(rid, seq))
            if not page:
                break
            for e in page:
                if e.job_id == jid or (e.message_code == MessageCode.STAGE_STARTED and e.stage_id == variant_id
                                       and e.job_id is None):
                    out.append(e)
            seq = page[-1].seq
        return tuple(out)

    def card_usage(self) -> dict[str, tuple[str, ...]]:
        """저장 설정에서 카드를 덮어쓰기로 쓰는 설계안 label(card_id → label, 설계안 순). 설정이 없으면 {}."""
        if not self._files.exists(STUDY_FILE):
            return {}
        try:
            study = decode(VerifyStudy, self._files.read_json(STUDY_FILE))
        except (MatfitError, ValueError):
            return {}
        out: dict[str, list[str]] = {}
        for v in study.variants:
            for o in v.overrides:
                out.setdefault(o.card_id, []).append(v.label)
        return {k: tuple(v) for k, v in out.items()}


def _csv_curve(data: bytes, name: str) -> tuple[np.ndarray, np.ndarray, str, str] | None:
    xs: list[float] = []
    ys: list[float] = []
    xu = yu = ""
    reader = csv.reader(io.StringIO(data.decode("utf-8")))
    next(reader, None)
    for row in reader:
        if len(row) >= 5 and row[0] == name:
            xs.append(float(row[1]))
            ys.append(float(row[2]))
            xu, yu = row[3], row[4]
    if not xs:
        return None
    return np.asarray(xs), np.asarray(ys), xu, yu


__all__ = [
    "STUDY_FILE",
    "CaseRow",
    "CellCurve",
    "CellState",
    "PreviewCell",
    "VariantRow",
    "VerifyCellResult",
    "VerifyGrid",
    "VerifyPreview",
    "VerifyRunResult",
    "VerifyRunRow",
    "VerifyService",
]
