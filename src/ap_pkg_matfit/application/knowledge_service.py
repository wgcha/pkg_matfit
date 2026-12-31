"""재료 지식 서비스(단계 22 K1 §3.7): 카탈로그 층 읽기·병합(캐시), 분류·별칭 제안, 카탈로그 한계 기본값,
물리 타당성 판정(계획 근거·지금 근거 + 원인).

판정 근거(§5.4): worker는 계획에 얼린 근거(`RunPlan.knowledge`), 사람 결정 지점(Lock 확정·승인·발행·리포트)은 지금
근거 — 지금 manifest 분류(없으면 계획 분류)와 지금 병합 카탈로그, 상자·하드 범위는 계획 것."""
from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

from ap_pkg_matfit.domain.cohesive import COH_REQUIRED
from ap_pkg_matfit.domain.hardening import RATE_KEYS, RateStart
from ap_pkg_matfit.domain.digest import flag_name
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.knowledge.catalog import (
    LAYER_KO, MODEL_ID, AliasEntry, Catalog, Family, KnowledgeBasis, MaterialFamily, ParsedLayer,
    alias_form, basis_from, exact_alias, merge, parse_layer,
)
from ap_pkg_matfit import __version__ as APP_BUILD
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.knowledge.history import (  # 피팅 이력(단계 22 K4)
    HISTORY_KINDS, MAX_LINE_BYTES, HistoryStat, aggregate, history_line, is_human, material_decisions, project_key,
    with_range,
)
from ap_pkg_matfit.domain.knowledge.plausibility import (
    GRADE_KO, GUARD_GRADES, CauseFacts, Grade, SearchedKey, Verdict, check, explain, grade_rank, record_of,
    summary_text,
)
from ap_pkg_matfit.domain.materials import LockedMaterialSet, ParameterSet, ParameterSpec
from ap_pkg_matfit.domain.optimization import SearchSpace
from ap_pkg_matfit.domain.prescale import METRIC_SCALING, STOP_RATIO
from ap_pkg_matfit.domain.tape_coupon import ARM_DEFAULTS, TapeCoupon
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from ._codec import decode
from ._snapshot import run_dir
from .example_mark import is_virtual
from .ports import KnowledgeSource, ProjectFiles

ALIAS_WRITE_TRIES = 8          # 별칭 파일 다시 읽기·합치기·쓰기 시도(그 사이 다른 쓰기가 있으면 다시)
from .project_service import ProjectManifest, ProjectService
from .registry import Registry
from .run_reader import RunReader

PLAUSIBILITY_FILE = "plausibility.json"
TAPE_FAMILY = "polymer.psa"         # 테이프 시편의 테이프 재료 처음 값을 읽는 참고값표 종류
MAX_ALIASES = 5000
_log = logging.getLogger(__name__)
GUARD_NOTE_REQUIRED = "물리 타당성 주의: 확정 이유를 적어 주세요"
PREAUTH_HELD = "물리 타당성 주의 — 사람 승인 필요"
UNPHYSICAL_GUIDE = ("물리적으로 불가능한 값은 확정할 수 없습니다. 값이 맞다고 판단하면 내 참고값표(설정 폴더 "
                    "knowledge/catalog.local.yaml)에서 그 한계를 이유·출처와 함께 바꾼 뒤 다시 여세요. 아니면 실행을 "
                    "취소하고 범위·모델·데이터를 확인하세요.")
BASELINE_OUT_OF_LIMIT = "기준값이 물리 한계 밖 — 이 값으로는 결과를 확정·승인할 수 없습니다"


@dataclass(frozen=True, slots=True)
class LayerStatus:
    layer: str
    label: str
    loaded: bool
    issues: tuple[str, ...] = ()
    n_families: int = 0
    present: bool = False          # 파일이 있다(없으면 빈 층)


@dataclass(frozen=True, slots=True)
class CatalogLimit:
    lo: float
    hi: float
    layer: str
    src: tuple[str, ...]
    family_id: str
    basis: tuple[str, str] = ("source", "source")      # (하한, 상한) 근거: source | rule(규칙 한계 표시)

    @property
    def pair(self) -> tuple[float, float]:
        return (self.lo, self.hi)


@dataclass(frozen=True, slots=True)
class PlausibilityReport:
    """리포트 "물리 타당성" 절(§5.7): 실행 판정(지금 근거) 요약, Stage별 판정, 실행 때와 달라진 줄."""
    summary: str
    verdict: Verdict
    stages: tuple[tuple[str, Verdict], ...] = ()
    changes: tuple[str, ...] = ()
    temperature_note: str = "참고값표 값은 상온 기준입니다"


# ---------------------------------------------------------------- 공용 계산(파이프라인·서비스)

def searched_keys(search: SearchSpace | None, box: Mapping[str, tuple[float, float]] | None = None
                  ) -> tuple[SearchedKey, ...]:
    """계획 탐색 공간 → 판정용 탐색 키(상자 = 마지막 DOE 상자, 없으면 계획 상자; 하드 = 계획 hard_*)."""
    if search is None:
        return ()
    n = len(search.keys)
    hl = search.hard_lower if len(search.hard_lower) == n else search.lower
    hh = search.hard_upper if len(search.hard_upper) == n else search.upper
    logs = search.log_mask()
    origins = search.limit_origins if len(search.limit_origins) == n else (("", ""),) * n
    box = box or {}
    out = []
    for i, k in enumerate(search.keys):
        b = box.get(k) or (search.lower[i], search.upper[i])
        out.append(SearchedKey(k, (float(b[0]), float(b[1])), (float(hl[i]), float(hh[i])), bool(logs[i]),
                               (str(origins[i][0]), str(origins[i][1]))))
    return tuple(out)


def materials_of(keys: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted({k.partition(".")[0] for k in keys}))


def param_units(units: Iterable[Sequence[str]]) -> dict[str, str]:
    """계획 units (키, 단위) → 파라미터 이름 → 단위."""
    out: dict[str, str] = {}
    for k, u in units:
        out.setdefault(str(k).partition(".")[2], str(u))
    return out


def stage_verdict(basis: KnowledgeBasis | None, search: SearchSpace | None, values: Mapping[str, float],
                  units: Mapping[str, str], *, box: Mapping[str, tuple[float, float]] | None = None,
                  basis_kind: str = "plan") -> Verdict:
    """Stage 판정: 범위 = 그 Stage 탐색 키의 재료들, 상자 판정은 탐색 키만."""
    keys = search.keys if search is not None else ()
    return check(basis, values, scope_materials=materials_of(keys), searched=searched_keys(search, box),
                 units=units, basis_kind=basis_kind)


def stage_values(baseline: ParameterSet, lock: ParameterSet | None, best: ParameterSet | None) -> ParameterSet:
    """Stage 끝 판정 값(§5.4 계획 근거): 계획 기준값 ← 앞 Stage Lock ← 이 Stage 최선(worker·다시 판정 공용)."""
    values = baseline.merged(lock) if lock is not None else baseline
    return values.merged(best) if best is not None else values


def plan_guard_verdict(basis: KnowledgeBasis, search: SearchSpace, baseline: ParameterSet, lock: ParameterSet | None,
                       best: ParameterSet | None, units: Mapping[str, str],
                       box: Mapping[str, tuple[float, float]] | None) -> Verdict:
    """auto Lock Stage를 실행 자료(계획 근거·기준값·앞 Lock·이 Stage 최선·탐색 상자)로 다시 낸 판정. 판정 파일
    (`plausibility.json`)은 보지 않는다 — worker의 Stage 끝 판정과 같은 계산."""
    return stage_verdict(basis, search, stage_values(baseline, lock, best).as_dict(), units, box=box)


def plan_guard_mode(basis: KnowledgeBasis, search: SearchSpace, baseline: ParameterSet, lock: ParameterSet | None,
                    best: ParameterSet | None, units: Mapping[str, str],
                    box: Mapping[str, tuple[float, float]] | None) -> str:
    """`plan_guard_verdict`의 `lock_mode`(`"auto"` | `"manual_by_guard"`)."""
    from ap_pkg_matfit.domain.knowledge.plausibility import lock_mode
    return lock_mode(plan_guard_verdict(basis, search, baseline, lock, best, units, box), "auto")


def join_needs(*needs: str | None) -> str | None:
    """확정 요구 합치기(§5.6): None = 요구 없음. 남은 요구 중 가장 나쁜 등급 — 요구하지만 등급을 모르면(판정할 수
    없음·판정 파일 못 읽음) 주의로 본다."""
    out: str | None = None
    for g in needs:
        if g is None:
            continue
        g = str(g) if g in GUARD_GRADES else str(Grade.CAUTION)
        if out is None or grade_rank(g) > grade_rank(out):
            out = g
    return out


def carried_record_need(files: ProjectFiles | None, run_id: str, result_dir: str, stage_id: str) -> str | None:
    """추가 탐색에서 가져온 Stage의 판정 파일(조상 실행이 그 Stage 끝에 쓴 것의 사본, `_carry_in`)이 더하는 확정 요구
    (§5.6 — 더하기만 하는 신호: 고치거나 지워도 요구가 줄지 않고, 실행 자료 다시 판정이 따로 정한다). 파일 없음(판정
    없이 만든 조상) → None. `worst`가 주의 이상이면 그 등급, `lock_mode`가 `manual_by_guard`면 적어도 주의. 못 읽음·
    객체 아님·다른 Stage·모르는 `lock_mode` → 주의(fail closed). 그 밖 None."""
    if files is None:
        return str(Grade.CAUTION)
    try:
        rec = read_record(files, run_id, result_dir)
    except MatfitError:
        return str(Grade.CAUTION)
    if rec is None:
        return None
    mode = rec.get("lock_mode")
    if rec.get("stage_id") != stage_id or mode not in ("auto", "manual_by_guard"):
        return str(Grade.CAUTION)
    worst = rec.get("worst")
    return join_needs(str(worst) if isinstance(worst, str) and worst in GUARD_GRADES else None,
                      str(Grade.CAUTION) if mode == "manual_by_guard" else None)


LOCKED_MATERIAL_FILE = "locked_material.json"


def read_received_lock(files: ProjectFiles, run_id: str, kind: str, ref: str, sha256: str | None,
                       result_dir_of: Mapping[str, str], lock_sha: Mapping[str, str]) -> LockedMaterialSet:
    """Stage가 받은 Lock(`lock_from`)을 sha 검사로 읽는다 — 파이프라인(`_load_lock`·Wave 경계 다시 판정)과 서비스
    (확정 줄·확정 창·승인 판정)가 같이 쓰는 하나의 구현(단계 22 K1 §5.11). internal(`<stage>.<output>`) = 같은 실행의
    만든 Stage `locked_material.json`, sha = 실행이 기록한 그 Lock의 sha(`lock_sha[ref]`); project = 계획의 파일·sha
    (`lock_from: project:…#sha256=`). 기록이 없거나 파일이 없거나 sha가 다르거나 형식이 틀리면 MatfitError
    (판정하는 쪽은 "판정할 수 없음" = 확정 필요로 본다)."""
    if kind == "internal":
        sid = str(ref).partition(".")[0]
        rd, sha = result_dir_of.get(sid), lock_sha.get(str(ref))
        if not rd or not sha:
            raise MatfitError(ErrorCode.LOCK_MISMATCH, f"받은 확정값 {ref}의 파일 식별값 기록이 없다")
        raw = files.read_bytes(f"{run_dir(run_id)}/{rd}/{LOCKED_MATERIAL_FILE}", sha)
    elif kind == "project":
        raw = files.read_bytes(str(ref), sha256 or None)
    else:
        raise MatfitError(ErrorCode.LOCK_MISMATCH, f"모르는 확정값 출처: {kind}")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise TypeError("객체가 아님")
        return LockedMaterialSet.from_json(data)
    except MatfitError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise MatfitError(ErrorCode.LOCK_MISMATCH, f"받은 확정값 {ref} 형식 오류({type(e).__name__})") from e


def record_json(stage_id: str, verdict: Verdict, plan_lock: str) -> dict[str, Any]:
    """`plausibility.json` 내용(§5.5). 원인은 저장하지 않는다."""
    from ap_pkg_matfit.domain.hashing import to_jsonable
    return to_jsonable(record_of(stage_id, verdict, plan_lock))  # type: ignore[return-value]


def read_record(files: ProjectFiles, run_id: str, result_dir: str) -> dict[str, Any] | None:
    """Stage 판정 파일(`plausibility.json`). 없으면 None. 있는데 못 읽거나 객체가 아니면 MatfitError(INVALID_STATE) —
    멈춤을 정하는 쪽(`pipeline.guard_lock_stages`)은 이것을 "확정 필요"로 다룬다(fail closed)."""
    rel = f"{run_dir(run_id)}/{result_dir}/{PLAUSIBILITY_FILE}"
    try:
        if not files.exists(rel):
            return None
        d = files.read_json(rel)
    except Exception as e:  # noqa: BLE001
        raise MatfitError(ErrorCode.INVALID_STATE, f"물리 타당성 판정 파일을 읽지 못했다: {rel} ({type(e).__name__})") from e
    if not isinstance(d, dict):
        raise MatfitError(ErrorCode.INVALID_STATE, f"물리 타당성 판정 파일 형식 오류(객체가 아님): {rel}")
    return d


def confirmation_block(verdict: Verdict) -> dict[str, Any]:
    """Lock 확정 파일에 더하는 `plausibility` 칸(판정이 있을 때만)."""
    return {"worst": str(verdict.worst), "keys": list(verdict.flagged()),
            "catalog_fingerprint": verdict.catalog_fingerprint, "limit_layers": list(verdict.limit_layers())}


def guard_denial(verdict: Verdict | None, reviewer: str, note: str, *, what: str = "결과 확정") -> MatfitError | None:
    """사람 결정 지점 규칙(§5.6): 비물리 → APPROVAL_DENIED, 주의·한계에 붙음 + 에이전트 → APPROVAL_DENIED
    PLAUSIBILITY_HUMAN_ONLY, 주의·한계에 붙음 + 이유 없음 → INVALID_INPUT(note). 문제없으면 None."""
    if verdict is None:
        return None
    keys = ",".join(verdict.flagged())
    if verdict.worst == Grade.UNPHYSICAL:
        return MatfitError(ErrorCode.APPROVAL_DENIED,
                           f"물리 타당성: 물리적으로 불가능한 값은 {what}할 수 없습니다({keys}). {UNPHYSICAL_GUIDE}",
                           detail=(("reason", "PLAUSIBILITY"), ("worst", str(verdict.worst)), ("keys", keys)))
    if verdict.worst in (Grade.CAUTION, Grade.AT_LIMIT):
        if reviewer.strip().startswith("agent:"):
            return MatfitError(ErrorCode.APPROVAL_DENIED,
                               f"물리 타당성 {verdict.worst}: 사람만 {what}할 수 있습니다({keys})",
                               detail=(("reason", "PLAUSIBILITY_HUMAN_ONLY"), ("worst", str(verdict.worst)),
                                       ("keys", keys)))
        if not note.strip():
            from ap_pkg_matfit.domain.errors import Issue
            return MatfitError(ErrorCode.INVALID_INPUT, GUARD_NOTE_REQUIRED,
                               issues=(Issue(ErrorCode.INVALID_INPUT, "note", GUARD_NOTE_REQUIRED),),
                               detail=(("reason", "PLAUSIBILITY_NOTE"), ("worst", str(verdict.worst)), ("keys", keys)))
    return None


# ---------------------------------------------------------------- 서비스

# 탄성계수가 변형률 속도에 거의 따르지 않는 재료 분류(결정·유리·순금속과 합금). 솔더는 실온에서도 크리프가 커서 넣지 않는다
STEADY_E = ("semiconductor.", "ceramic_glass.", "metal.copper", "metal.aluminum", "metal.stainless_steel")


class KnowledgeService:
    def __init__(self, source: KnowledgeSource, projects: ProjectService, reader: RunReader,
                 registry: Registry, files: ProjectFiles | None = None) -> None:
        self._source = source
        self._projects = projects
        self._reader = reader
        self._registry = registry
        # 받은 Lock sha 검사 읽기(`read_received_lock`)용 프로젝트 파일. 없으면 판독기의 것
        self._files: ProjectFiles | None = files if files is not None else getattr(reader, "_files", None)
        self._hist_key: tuple[str, str] | None = None          # 피팅 이력 집계 캐시(K4): (이력 stamp, 카탈로그 지문)
        self._hist_stats: dict[str, tuple[HistoryStat, ...]] = {}
        self._history_warnings: tuple[str, ...] = ()
        self._stamp: str | None = None
        self._catalog: Catalog | None = None
        self._status: tuple[LayerStatus, ...] = ()
        self._aliases: dict[str, str] = {}
        self._user_aliases: tuple[AliasEntry, ...] = ()
        self._user_alias_error = ""          # 사용자 별칭 파일을 못 읽음(이유) → 쓰지 않는다(파일을 지킨다)
        self._alias_write_error = ""         # 마지막 별칭 파일 쓰기 실패(사용자 층 상태 이슈로 보인다, 성공하면 지움)
        self._proposals: Any = None          # 에이전트 재료 제안함(단계 22 K5 §9.4, ports.ProposalInbox)

    # -------------------------------------------------------------- 에이전트 재료 제안함(단계 22 K5 §9.4)

    def attach_proposals(self, inbox: Any) -> None:
        """에이전트 재료 제안함(`ports.ProposalInbox`)을 연결한다(bootstrap). 없으면 알림 띠가 늘 0건."""
        self._proposals = inbox

    def agent_proposals(self, package_id: str | None = None) -> list[dict[str, Any]]:
        """이 프로젝트(그 PKG)의 처리 전 에이전트 재료 제안 요청(최신 먼저). 제안함이 없거나 못 읽으면 빈 목록.
        내용은 신뢰하지 않는 입력이다 — 적용하는 쪽(`MaterialAdvisor.agent_proposal`)이 지금 카탈로그·프로젝트로 다시
        검사한다."""
        if self._proposals is None:
            return []
        try:
            return list(self._proposals.pending(package_id))
        except Exception:  # noqa: BLE001 - 알림 보조: 못 읽으면 0건
            return []

    def mark_proposal(self, request_id: str, state: str) -> None:
        """사람이 제안을 처리했다(applied | dismissed). 제안함이 없으면 아무것도 안 함."""
        if self._proposals is not None:
            self._proposals.mark(request_id, state)

    # -------------------------------------------------------------- 카탈로그

    def specs(self) -> dict[str, ParameterSpec]:
        try:
            model = self._registry.get("material", MODEL_ID)
            return {s.name: s for s in model.parameters()}  # type: ignore[attr-defined]
        except MatfitError:
            return self._projects.material_specs()

    def _load(self) -> None:
        stamp = self._source.stamp()
        if self._catalog is not None and stamp == self._stamp:
            return
        specs = self.specs()
        tests = TEST_KINDS.ids()
        parsed: list[ParsedLayer | None] = []
        status: list[LayerStatus] = []
        layers = self._source.layers()
        for lay in layers:
            issues = list(lay.read_issues)
            pl: ParsedLayer | None = None
            if not issues and lay.catalog is not None:
                pl, li = _parse_isolated(lay.catalog, lay.layer, specs, tests, lay.label)
                issues += li
            if lay.layer == "builtin" and (pl is None or issues):
                raise MatfitError(ErrorCode.INTERNAL, "기본 참고값표 오류(프로그램 오류): " + "; ".join(issues[:5]))
            parsed.append(pl)
            status.append(LayerStatus(lay.layer, lay.label, pl is not None, tuple(issues), 0,
                                      lay.catalog is not None or bool(lay.read_issues)))
        cat, merge_issues = merge(parsed, specs)
        builtin_bad = [i for i in merge_issues if i.layer == "builtin"]
        if builtin_bad:
            raise MatfitError(ErrorCode.INTERNAL, "기본 참고값표 오류(프로그램 오류): "
                              + "; ".join(i.message for i in builtin_bad[:5]))
        by_label: dict[str, list[str]] = {}
        for i in merge_issues:
            by_label.setdefault(i.label, []).append(i.message)
        out: list[LayerStatus] = []
        for st, pl in zip(status, parsed):
            extra = tuple(by_label.get(st.label, ()))
            loaded = st.loaded and not extra
            n = len(pl.families) + len(pl.overrides) if (pl is not None and loaded) else 0
            out.append(replace(st, loaded=loaded, issues=st.issues + extra, n_families=n))
        aliases: dict[str, str] = {}
        user_entries: list[AliasEntry] = []
        user_error = ""
        for lay, st_i in zip(layers, range(len(out))):
            if lay.layer == "user" and lay.aliases is None and lay.stamp == "error":
                user_error = "; ".join(lay.read_issues) or "사용자 층을 읽지 못함"   # 층 읽기 실패: 별칭 파일 상태 모름
            if lay.aliases is None or lay.layer == "builtin":
                continue
            try:
                entries, bad = _parse_aliases(lay.aliases)
            except Exception as e:  # noqa: BLE001 - 별칭 파일 오류는 그 별칭만 버린다
                entries, bad = [], f"{type(e).__name__}: {e}"
            if bad:
                out[st_i] = replace(out[st_i], issues=out[st_i].issues + (f"다른 이름 파일: {bad}",))
                if lay.layer == "user":
                    user_error = bad
                continue
            for e in entries:
                aliases[e.name] = e.family
            if lay.layer == "user":
                user_entries = list(entries)
        self._catalog, self._status, self._stamp = cat, tuple(out), stamp
        self._aliases, self._user_aliases = aliases, tuple(user_entries)
        self._user_alias_error = user_error

    def catalog(self) -> Catalog:
        self._load()
        assert self._catalog is not None
        return self._catalog

    def layers_status(self) -> tuple[LayerStatus, ...]:
        self._load()
        if not self._alias_write_error:
            return self._status
        return tuple(replace(s, issues=s.issues + (self._alias_write_error,)) if s.layer == "user" else s
                     for s in self._status)

    def families(self) -> tuple[Family, ...]:
        return self.catalog().families

    def family(self, family_id: str) -> Family | None:
        return self.catalog().family(family_id)

    def family_ids(self) -> set[str]:
        return {f.family_id for f in self.families()}

    def user_catalog_path(self) -> str:
        return self._source.user_catalog_path()

    def status_line(self) -> tuple[str, str]:
        """PKG 표 아래 줄(§5.7): ("카탈로그 값은 상온 기준입니다 · 카탈로그: 기본 + 팀 n + 사용자 (…오류 — 무시됨)", 툴팁)."""
        st = self.layers_status()
        teams = [s for s in st if s.layer == "team" and s.loaded and s.present]
        user = next((s for s in st if s.layer == "user"), None)
        text = "참고값표 값은 상온 기준입니다 · 참고값표: 기본"
        if teams:
            text += f" + 팀 {len(teams)}"
        if user is not None and user.loaded and user.present:
            text += " + 사용자"
        bad = [s for s in st if s.layer != "builtin" and s.issues]
        tips = [f"{s.label}: {m}" for s in bad for m in s.issues]
        if any(s.layer == "user" and not s.loaded for s in bad):
            text += " (내 참고값표 오류 — 무시됨)"
        elif any(s.layer == "team" and not s.loaded for s in bad):
            text += " (팀 참고값표 오류 — 무시됨)"
        return text, "\n".join(tips)

    def validate_file(self, path: str, layer: str = "user") -> list[str]:
        """로컬 카탈로그 파일 하나를 그 층 자리에 넣어 검사한 오류(빈 목록 = 정상)."""
        lay = self._source.read_file(path, layer)  # type: ignore[attr-defined]
        if lay.read_issues:
            return list(lay.read_issues)
        if lay.catalog is None:
            return ["파일이 없다"]
        specs = self.specs()
        pl, issues = _parse_isolated(lay.catalog, layer, specs, TEST_KINDS.ids(), lay.label)
        if pl is None:
            return issues
        _, more = merge([*self._parsed_lower(layer), pl], specs)
        return [i.message for i in more if i.layer == layer]

    def _parsed_lower(self, layer: str) -> list[ParsedLayer | None]:
        """`layer` 자리 아래 층들(user → builtin + 팀, team → builtin)의 해석 결과(오류·빈 층은 뺀다)."""
        specs, tests = self.specs(), TEST_KINDS.ids()
        out: list[ParsedLayer | None] = []
        for lay in self._source.layers():
            if lay.layer == "user" or (layer == "team" and lay.layer == "team"):
                break
            if lay.catalog is None or lay.read_issues:
                continue
            pl, _ = _parse_isolated(lay.catalog, lay.layer, specs, tests, lay.label)
            out.append(pl)
        return out

    # -------------------------------------------------------------- 분류·별칭

    def assigned(self, manifest: ProjectManifest | None = None) -> dict[str, MaterialFamily]:
        m = manifest or self._projects.load()
        return {f.material: f for f in m.material_families}

    def aliases(self) -> dict[str, str]:
        self._load()
        return dict(self._aliases)

    def alias_suggestion(self, material: str, manifest: ProjectManifest | None = None) -> str | None:
        """정확한 별칭 일치로 보이는 family(표시용 "제안 — 확인 필요"). 이미 확정된 재료는 None."""
        m = manifest or self._projects.load()
        if any(f.material == material for f in m.material_families):
            return None
        names = [material]
        for p in m.packages:
            names += [la.name for la in p.layers if la.material == material]
        return exact_alias(self.catalog(), self.aliases(), names)

    def steady_materials(self, manifest: ProjectManifest) -> frozenset[str]:
        """탄성계수가 속도에 따라 변하지 않는다고 보는 재료(확정한 분류, 없으면 이름으로 본 분류가 `STEADY_E`): 충격 시험의 기본 피팅
        변수에서 탄성계수를 뺀다(`fit_keys.suggest_keys`). 분류를 모르는 재료는 넣지 않는다."""
        names = {la.material for p in manifest.packages for la in p.layers if la.material}
        return frozenset(n for n in names
                         if (manifest.family_of(n) or self.alias_suggestion(n, manifest) or "").startswith(STEADY_E))

    def remember_aliases(self, pairs: Iterable[tuple[str, str]]) -> None:
        """사람이 GUI에서 확정한 분류만(재료 키 → family) 사용자 별칭 파일에 기억한다(같은 이름은 마지막이 이긴다).
        사용자 별칭 파일을 읽지 못했으면(형식·yaml 오류, 항목 하나라도 틀림, 파일 자리가 폴더 등) 쓰지 않고 INVALID_STATE
        — 파일 전체를 바꿔 쓰므로 못 읽은 파일을 덮으면 그 안의 맞는 항목까지 잃는다(단계 22 K2 검증 수정).
        쓰기 직전에 파일을 다시 읽어 합치고, 바꾸기 바로 전에 파일 표시(inode·mtime·크기)가 읽은 때와 다르면 다시 읽어
        합친다(`ALIAS_WRITE_TRIES`번, 넘으면 CONFLICT) — 그 사이 다른 창·프로세스가 기억한 이름을 잃지 않게. 잠금 파일은
        없어 표시 확인과 `os.replace` 사이의 아주 짧은 틈에 겹친 쓰기는 여전히 한쪽을 잃을 수 있다. 빈 파일(0바이트·
        공백·주석만)은 빈 별칭, 맨 위의 모르는 키는 그대로 두고 다시 쓴다(주석·항목 안의 모르는 키는 남지 않는다). 쓰기
        실패(OS 오류)는 임시 파일을 지우고 사용자 층 상태에 이슈를 남긴 뒤(다음 성공 때 지움) INVALID_STATE."""
        self._load()
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        known = self.family_ids()
        todo = [(alias_form(name), fid) for name, fid in pairs]
        todo = [(key, fid) for key, fid in todo if key and fid in known]
        if not todo:
            return
        if self._user_alias_error:
            raise self._alias_refusal(self._user_alias_error)
        for attempt in range(ALIAS_WRITE_TRIES):
            if attempt:
                time.sleep(0.005 * attempt)                    # 동시 쓰기와 엇갈리게
            data, err, mark = self._source.read_aliases()      # 쓰기 직전 다시 읽기(그 사이 바뀐 파일과 합친다)
            entries: list[AliasEntry] = []
            if not err and data is not None:
                entries, err = _parse_aliases(data)
            if err:
                self._stamp = None                             # 다음 읽기에서 층 상태에 오류가 보이게
                raise self._alias_refusal(err)
            cur = {e.name: e for e in entries}
            changed = False
            for key, fid in todo:
                if key in cur and cur[key].family == fid:
                    continue
                cur.pop(key, None)
                cur[key] = AliasEntry(key, fid, now, "user")
                changed = True
            if not changed:
                return
            if not mark:                                       # 읽는 사이 파일이 바뀜: 다시 읽는다
                continue
            extra = ({k: v for k, v in data.items() if k not in ("schema", "aliases")}
                     if isinstance(data, Mapping) else {})
            try:
                done = self._source.write_aliases(tuple(list(cur.values())[-MAX_ALIASES:]), extra, expect=mark)
            except OSError as e:
                self._alias_write_error = (f"다른 이름 파일 쓰기 실패: {type(e).__name__}"
                                           f"{f' ({e.strerror})' if e.strerror else ''}")
                raise MatfitError(ErrorCode.INVALID_STATE,
                                  "사용자 다른 이름 파일(사용자 설정 폴더 knowledge/aliases.local.yaml)을 쓰지 못해 이름을 "
                                  f"기억하지 않았습니다 — 파일은 그대로 둡니다: {self._alias_write_error}") from e
            if done:
                self._alias_write_error = ""
                self._stamp = None
                return
        raise MatfitError(ErrorCode.CONFLICT, "다른 창·프로세스가 사용자 다른 이름 파일을 계속 바꾸고 있어 이름을 기억하지 "
                          "않았습니다 — 잠시 뒤 다시 저장하세요")

    @staticmethod
    def _alias_refusal(why: str) -> MatfitError:
        return MatfitError(ErrorCode.INVALID_STATE,
                           "사용자 다른 이름 파일(사용자 설정 폴더 knowledge/aliases.local.yaml)을 읽지 못해 이름을 기억하지 "
                           f"않았습니다 — 파일은 그대로 둡니다. 파일을 고친 뒤 다시 저장하세요: {why}")

    def default_limits(self, families: Mapping[str, str]) -> dict[str, CatalogLimit]:
        """재료 → family 지정에서 탐색 절대 한계 기본값(키 → 카탈로그 limit). 비 항목·추정 항목·없는 family는 뺀다
        (추정 항목의 limit은 재료 모델 입력 범위일 뿐 카탈로그 한계가 아니다 — 단계 22 §3.10)."""
        cat = self.catalog()
        out: dict[str, CatalogLimit] = {}
        for mat, fid in families.items():
            fam = cat.family(fid)
            if fam is None:
                continue
            for p in fam.params:
                if p.ratio_to or p.estimate:
                    continue
                out[f"{mat}.{p.name}"] = CatalogLimit(p.limit[0], p.limit[1], p.limit_layer, p.limit_src or p.src,
                                                      fid, (str(p.limit_basis[0]), str(p.limit_basis[1])))
        return out

    def rate_starts(self, manifest: ProjectManifest) -> dict[str, RateStart]:
        """분류된 재료의 속도 항 참고값 {`<재료>.cs_c`: RateStart}(계열의 추정 항목 typical·range, 계약 stage29 §17). 재료 값에 넣지
        않는다: 속도 항을 찾는 단계의 시작값·범위와 함께 맞춤에서 고정하는 짝의 값으로만 쓴다(`RecipeCompiler`)."""
        cat = self.catalog()
        out: dict[str, RateStart] = {}
        for f in manifest.material_families:
            fam = cat.family(f.family_id)
            for p in (fam.param(name) for name in RATE_KEYS) if fam is not None else ():
                if p is not None and not p.ratio_to:
                    out[f"{f.material}.{p.name}"] = RateStart(float(p.typical), float(p.range[0]), float(p.range[1]), fam.label_ko)
        return out

    def coupon_defaults(self, coupon: TapeCoupon) -> dict[str, dict[str, float]]:
        """테이프 시편의 재료 이름 → 기준값이 없는 칸에 보일 처음 값: 판 = 알루미늄, 테이프 = 참고값표 점접착제의 대표값.
        참고값표에 없는 값(파괴에너지 II)은 넣지 않는다."""
        fam = self.family(TAPE_FAMILY)
        names = ("rho", "nu", "static_e", *COH_REQUIRED)
        tape = {p.name: float(p.typical) for p in fam.params if p.name in names and not p.ratio_to} if fam else {}
        return {coupon.arm_material: dict(ARM_DEFAULTS), coupon.tape_material: tape}

    def manifest_default_limits(self, manifest: ProjectManifest) -> dict[str, tuple[float, float]]:
        return {k: v.pair for k, v in self.default_limits(
            {f.material: f.family_id for f in manifest.material_families}).items()}

    def basis_for(self, manifest: ProjectManifest | None, materials: Iterable[str] | None = None
                  ) -> KnowledgeBasis | None:
        """manifest 확정 분류(재료 `materials`만, None이면 전부)로 만든 계획 근거. 분류가 하나도 없으면 None."""
        m = manifest or self._projects.load()
        mats = None if materials is None else set(materials)
        fams = [f for f in m.material_families if mats is None or f.material in mats]
        if not fams:
            return None
        return basis_from(self.catalog(), fams, self.specs())

    # -------------------------------------------------------------- 판정

    def _units(self) -> dict[str, str]:
        return {n: s.unit for n, s in self.specs().items()}

    def check_values(self, families: Mapping[str, str], values: Mapping[str, float], *,
                     specs: Mapping[str, ParameterSpec] | None = None,
                     materials: Iterable[str] | None = None) -> Verdict:
        """저장 전 값(PKG 표)에도 쓰는 지금 근거 판정. `materials` = 판정 범위(없으면 값·분류의 재료 전부)."""
        cat = self.catalog()
        fams = [MaterialFamily(m, f) for m, f in sorted(families.items()) if f]
        basis = basis_from(cat, fams, dict(specs) if specs else self.specs())
        scope = set(materials) if materials is not None else (
            {k.partition(".")[0] for k in values} | set(families))
        units = {n: s.unit for n, s in (specs or self.specs()).items()}
        return check(basis, values, scope_materials=scope, units=units, basis_kind="current")

    def check_baseline(self, manifest: ProjectManifest | None = None) -> Verdict:
        """기준값 판정: PKG의 모든 재료."""
        m = manifest or self._projects.load()
        mats: set[str] = set()
        for p in m.packages:
            mats |= {la.material for la in p.layers if la.material}
            imp = getattr(p, "imported", None)
            if imp is not None:
                mats |= {lk.material for lk in imp.links if getattr(lk, "material", None)}
        return self.check_values({f.material: f.family_id for f in m.material_families}, m.baseline.as_dict(),
                                 materials=mats)

    # ---- 실행 읽기(표시용 판독: 못 읽으면 None)

    def _plan(self, run_id: str) -> dict[str, Any]:
        p = self._reader.plan(str(run_id))
        return p if isinstance(p, dict) else {}

    @staticmethod
    def _stages(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
        return sorted([s for s in plan.get("stages") or [] if isinstance(s, dict)], key=lambda s: s.get("index", 0))

    @staticmethod
    def _plan_basis(plan: Mapping[str, Any]) -> KnowledgeBasis | None:
        raw = plan.get("knowledge")
        if not isinstance(raw, dict):
            return None
        try:
            return decode(KnowledgeBasis, raw)
        except MatfitError:
            return None

    def _read(self, rel: str) -> Any:
        return self._reader.read_json(rel)

    def _stage_best(self, run_id: str, st: Mapping[str, Any]) -> ParameterSet | None:
        d = self._read(f"{run_dir(run_id)}/{st.get('result_dir')}/stage_result.json")
        if not isinstance(d, dict) or not d.get("best_parameters"):
            return None
        try:
            return decode(ParameterSet, d["best_parameters"])
        except MatfitError:
            return None

    def _lock_shas(self, run_id: str) -> dict[str, str]:
        """실행이 기록한 Lock sha(`<stage>.<output>` → sha): 마지막 체크포인트의 `locks`(파이프라인 재개 상태와 같은 곳),
        그 밖은 고정 결과(`results/frozen_result.json`)의 `locks`. 못 읽으면 빈 dict."""
        out: dict[str, str] = {}
        try:
            _, last = self._reader._jobs(str(run_id))      # run_reader는 K3 소유 — 내부 판독기를 그대로 쓴다
            cp = self._read(f"{run_dir(run_id)}/checkpoints/{last:06d}.json") if last else None
        except (MatfitError, AttributeError, TypeError, ValueError, KeyError):
            cp = None
        for row in (cp.get("locks") if isinstance(cp, dict) else None) or []:
            if isinstance(row, (list, tuple)) and len(row) == 3:
                out[str(row[0])] = str(row[2])
        fr = self._read(f"{run_dir(run_id)}/results/frozen_result.json")
        for row in (fr.get("locks") if isinstance(fr, dict) else None) or []:
            if isinstance(row, dict) and row.get("output") and row.get("sha256"):
                out.setdefault(str(row["output"]), str(row["sha256"]))
        return out

    def _lock_read(self, run_id: str, plan: Mapping[str, Any], st: Mapping[str, Any]
                   ) -> tuple[ParameterSet | None, str]:
        """(Stage가 받은 Lock 값, 못 읽은 이유). 파이프라인과 같은 `read_received_lock`(sha 검사). Lock을 받지 않는
        Stage는 (None, "")."""
        src = st.get("lock_source")
        if not isinstance(src, dict):
            return None, ""
        ref = str(src.get("ref", ""))
        try:
            if self._files is None:
                raise MatfitError(ErrorCode.INVALID_STATE, "프로젝트 파일을 읽을 수 없다")
            kind = str(src.get("kind", ""))
            dirs = {str(s.get("stage_id")): str(s.get("result_dir")) for s in self._stages(plan)}
            lock = read_received_lock(self._files, str(run_id), kind, ref, src.get("sha256") or None, dirs,
                                      self._lock_shas(run_id) if kind == "internal" else {})
            return lock.values, ""
        except Exception as e:  # noqa: BLE001 - 못 읽으면 판정할 수 없음
            why = e.message if isinstance(e, MatfitError) else type(e).__name__
            return None, f"받은 확정값 {ref}을 확인할 수 없음({why})"

    def received_values(self, run_id: str, stage_id: str) -> tuple[ParameterSet | None, str]:
        """그 단계가 받은 앞 단계의 확정값과 못 읽은 까닭(파일 식별값을 확인한다). 받지 않는 단계는 (None, "")."""
        plan = self._plan(run_id)
        st = next((s for s in self._stages(plan) if s.get("stage_id") == stage_id), None)
        return (None, "") if st is None else self._lock_read(run_id, plan, st)

    def _lock_values(self, run_id: str, plan: Mapping[str, Any], st: Mapping[str, Any]) -> ParameterSet | None:
        return self._lock_read(run_id, plan, st)[0]

    @staticmethod
    def _baseline(plan: Mapping[str, Any]) -> ParameterSet:
        try:
            return decode(ParameterSet, plan.get("baseline") or {"values": []})
        except MatfitError:
            return ParameterSet(())

    def _box(self, run_id: str, stage_id: str) -> dict[str, tuple[float, float]]:
        """판정 상자: 그 Stage의 마지막 탐색 상자(`run_view.last_box` — K3 공개 판독 `RunReader.doe_data(...).search_box`).
        추가 탐색에서 가져온 Stage는 그 결과를 만든 조상 실행의 마지막 체크포인트 상자(`_origin_box` — 파이프라인 Wave
        경계 다시 판정과 같음, §5.6). 못 읽으면 빈 dict(계획 상자)."""
        if self._is_carried(self._plan(run_id), stage_id):
            box = self._origin_box(run_id, stage_id)
            return {} if box is None else box
        try:
            return dict(self._reader.doe_data(str(run_id), stage_id).search_box)
        except (MatfitError, AttributeError, TypeError, ValueError, KeyError):
            return {}

    @staticmethod
    def _is_carried(plan: Mapping[str, Any], stage_id: str) -> bool:
        cont = plan.get("continuation")
        return isinstance(cont, dict) and any(
            isinstance(c, (list, tuple)) and c and c[0] == stage_id for c in cont.get("carried") or [])

    def _origin_box(self, run_id: str, stage_id: str) -> dict[str, tuple[float, float]] | None:
        """가져온 Stage의 판정 상자(`pipeline.carried_box`): 결과를 만든 조상 실행의 마지막 체크포인트 상자. 못 찾으면 None."""
        from .pipeline import carried_box          # pipeline이 이 모듈을 가져온다(순환 import 피함)
        store = getattr(self._reader, "_store", None)      # run_reader는 K3 소유 — 내부 저장소를 그대로 쓴다
        if self._files is None or store is None:
            return None
        try:
            return carried_box(self._files, store, str(run_id), stage_id)
        except Exception:  # noqa: BLE001 - 못 읽으면 판정할 수 없음
            return None

    def _current_basis(self, plan_basis: KnowledgeBasis | None, materials: Iterable[str]) -> KnowledgeBasis | None:
        """지금 근거: 재료마다 지금 manifest 분류, 없으면 계획 분류. 지금 카탈로그에 그 family가 없으면 계획 항목."""
        mats = sorted(set(materials))
        cur = self.assigned()
        fams: list[MaterialFamily] = []
        for m in mats:
            if m in cur:
                fams.append(cur[m])
            elif plan_basis is not None and plan_basis.family_of(m):
                fams.append(MaterialFamily(m, plan_basis.family_of(m) or ""))
        if not fams:
            return None
        cat = self.catalog()
        basis = basis_from(cat, fams, self.specs())
        missing = [f for f in fams if cat.family(f.family_id) is None]
        if missing and plan_basis is not None:
            extra = tuple(e for e in plan_basis.entries if e.key.partition(".")[0] in {f.material for f in missing}
                          and e.family_id == next(f.family_id for f in missing
                                                  if f.material == e.key.partition(".")[0]))
            if basis is None:
                basis = replace(plan_basis, families=tuple(missing), entries=extra,
                                relations=tuple(r for r in plan_basis.relations
                                                if r.material in {f.material for f in missing}))
            else:
                basis = replace(basis, families=tuple(sorted((*basis.families, *missing), key=lambda f: f.material)),
                                entries=tuple(sorted((*basis.entries, *extra), key=lambda e: e.key)),
                                labels=tuple(sorted(set(basis.labels) | set(plan_basis.labels))))
        return basis

    def _has_any(self, plan_basis: KnowledgeBasis | None) -> bool:
        return plan_basis is not None or bool(self._projects.load().material_families)

    def _facts(self, run_id: str, stage_id: str, search: SearchSpace | None, st: Mapping[str, Any]) -> CauseFacts:
        try:
            dg = self._reader.stage_digest(str(run_id), stage_id, goals=False)
        except (MatfitError, KeyError, TypeError, ValueError, AttributeError):
            dg = {}
        ident = dg.get("identifiability") or {}
        corr = tuple((str(a), str(b), float(r)) for a, b, r in ident.get("correlated") or [] if r is not None)
        flat = tuple(str(k) for k in ident.get("flat_keys") or [])
        flags = tuple(flag_name(str(f)) for f in dg.get("flags") or [])
        return CauseFacts(corr, flat, flags, self._input_scale(run_id, search, st))

    def _input_scale(self, run_id: str, search: SearchSpace | None, st: Mapping[str, Any]) -> tuple[tuple[str, float], ...]:
        """초기점(첫 후보) 평가의 지표비 max(r, 1/r) ≥ STOP_RATIO이고 지표 종류 = 키 scale_kind인 키."""
        if search is None or len(search.kinds) != len(search.keys):
            return ()
        d = self._read(f"{run_dir(run_id)}/{st.get('result_dir')}/stage_result.json")
        cands = (d or {}).get("candidates") if isinstance(d, dict) else None
        if not cands:
            return ()
        first = min((c for c in cands if isinstance(c, dict)), key=lambda c: str(c.get("candidate_id")), default=None)
        worst: dict[str, float] = {}
        for ev in (first or {}).get("evaluations") or []:
            for mr in ev.get("metrics") or [] if isinstance(ev, dict) else []:
                name, o, s = mr.get("name"), mr.get("observed"), mr.get("simulated")
                if name not in METRIC_SCALING or not isinstance(o, (int, float)) or not isinstance(s, (int, float)):
                    continue
                if o <= 0 or s <= 0 or not math.isfinite(o / s):
                    continue
                r = max(o / s, s / o)
                kind = METRIC_SCALING[name][0]
                worst[kind] = max(worst.get(kind, 0.0), r)
        out = []
        for k, kind in zip(search.keys, search.kinds):
            r = worst.get(kind)
            if r is not None and r >= STOP_RATIO:
                out.append((k, r))
        return tuple(out)

    def check_stage(self, run_id: str, stage_id: str, *, with_causes: bool = True) -> Verdict | None:
        """Stage 판정(지금 근거 + 원인). 분류가 하나도 없는(지금·계획 모두) 실행이나 fit이 아닌 Stage는 None."""
        plan = self._plan(run_id)
        st = next((s for s in self._stages(plan) if s.get("stage_id") == stage_id), None)
        if st is None or st.get("kind") != "fit" or not isinstance(st.get("search"), dict):
            return None
        pb = self._plan_basis(plan)
        if not self._has_any(pb):
            return None
        search = SearchSpace.from_jsonable(st["search"])
        values = self._baseline(plan)
        lock = self._lock_values(run_id, plan, st)
        if lock is not None:
            values = values.merged(lock)
        best = self._stage_best(run_id, st)
        if best is not None:
            values = values.merged(best)
        basis = self._current_basis(pb, materials_of(search.keys))
        v = stage_verdict(basis, search, values.as_dict(), param_units(plan.get("units") or []),
                          box=self._box(run_id, stage_id), basis_kind="current")
        return explain(v, self._facts(run_id, stage_id, search, st)) if with_causes else v

    def check_run(self, run_id: str) -> Verdict | None:
        """실행 판정(지금 근거): 모든 Stage 탐색 키의 재료, 값 = 승인 병합(기준값 ← Lock ← 각 Stage 최선)."""
        plan = self._plan(run_id)
        pb = self._plan_basis(plan)
        if not self._has_any(pb):
            return None
        fits = [s for s in self._stages(plan) if s.get("kind") == "fit" and isinstance(s.get("search"), dict)]
        if not fits:
            return None
        values = self._baseline(plan)
        searched: list[SearchedKey] = []
        keys: list[str] = []
        causes = []
        for st in fits:
            lock = self._lock_values(run_id, plan, st)
            if lock is not None:
                values = values.merged(lock)
            best = self._stage_best(run_id, st)
            if best is not None:
                values = values.merged(best)
            sp = SearchSpace.from_jsonable(st["search"])
            keys += sp.keys
            searched += searched_keys(sp, self._box(run_id, str(st.get("stage_id"))))
        basis = self._current_basis(pb, materials_of(keys))
        v = check(basis, values.as_dict(), scope_materials=materials_of(keys), searched=searched,
                  units=param_units(plan.get("units") or []), basis_kind="current")
        for st in fits:
            sp = SearchSpace.from_jsonable(st["search"])
            causes += [c for c in explain(v, self._facts(run_id, str(st.get("stage_id")), sp, st)).causes
                       if c.keys and c.keys[0] in sp.keys]
        seen: set[tuple[str, tuple[str, ...], str]] = set()
        uniq = []
        for c in causes:
            sig = (c.code, c.keys, c.text)
            if sig not in seen:
                seen.add(sig)
                uniq.append(c)
        return replace(v, causes=tuple(uniq))

    def report(self, run_id: str) -> PlausibilityReport | None:
        """리포트 절 자료. 분류가 하나도 없는 실행은 None(절 없음 — 예전 HTML 바이트 불변)."""
        v = self.check_run(run_id)
        if v is None:
            return None
        plan = self._plan(run_id)
        stages: list[tuple[str, Verdict]] = []
        changes: list[str] = []
        recs = self.plan_records(run_id)
        for st in self._stages(plan):
            if st.get("kind") != "fit":
                continue
            sid = str(st.get("stage_id"))
            sv = self.check_stage(run_id, sid)
            if sv is None:
                continue
            stages.append((sid, sv))
            rec = recs.get(sid)
            if rec is not None and str(rec.get("worst")) != str(sv.worst):
                was = GRADE_KO.get(str(rec.get("worst")), str(rec.get("worst")))
                why = _change_reason(rec, sv)
                changes.append(f"{sid} 실행 때: {was} → 지금: {GRADE_KO[sv.worst]}{why}")
        return PlausibilityReport(summary_text(v), v, tuple(stages), tuple(changes))

    def plan_records(self, run_id: str) -> dict[str, dict[str, Any]]:
        """실행 때 판정(Stage별 `plausibility.json`, 표시용)."""
        plan = self._plan(run_id)
        out = {}
        for st in self._stages(plan):
            d = self._read(f"{run_dir(run_id)}/{st.get('result_dir')}/{PLAUSIBILITY_FILE}")
            if isinstance(d, dict):
                out[str(st.get("stage_id"))] = d
        return out

    def grade_values(self, run_id: str, stage_id: str, values: Mapping[str, float]) -> dict[str, Grade]:
        """모니터 실행 중 값의 등급(계획 근거, 원인 없음). 계획 근거가 없으면 빈 dict."""
        plan = self._plan(run_id)
        pb = self._plan_basis(plan)
        st = next((s for s in self._stages(plan) if s.get("stage_id") == stage_id), None)
        if pb is None or st is None or not isinstance(st.get("search"), dict):
            return {}
        search = SearchSpace.from_jsonable(st["search"])
        merged = self._baseline(plan).as_dict()
        merged.update({k: float(v) for k, v in values.items()})
        v = stage_verdict(pb, search, merged, param_units(plan.get("units") or []), box=self._box(run_id, stage_id))
        kg = v.key_grades()
        return {k: kg[k] for k in values if k in kg}

    def grade_details(self, run_id: str, stage_id: str, values: Mapping[str, float]) -> Verdict | None:
        """`grade_values`와 같은 계산의 판정 전체(툴팁용)."""
        plan = self._plan(run_id)
        pb = self._plan_basis(plan)
        st = next((s for s in self._stages(plan) if s.get("stage_id") == stage_id), None)
        if pb is None or st is None or not isinstance(st.get("search"), dict):
            return None
        search = SearchSpace.from_jsonable(st["search"])
        merged = self._baseline(plan).as_dict()
        merged.update({k: float(v) for k, v in values.items()})
        return stage_verdict(pb, search, merged, param_units(plan.get("units") or []), box=self._box(run_id, stage_id))

    def judge_stage(self, run_id: str, stage_id: str) -> tuple[Verdict | None, str]:
        """사람 확정 지점의 판정 하나(§5.6 "판정 불가" 단일 상태 — `RunService.confirm_lock`·`lock_note_reason` 공용):
        (지금 근거 판정 `check_stage`, 판정할 수 없는 이유). 판정 계산이 실패한 모든 경로 — 받은 Lock·이 Stage 최선을
        못 읽음(`judge_problem`), 지금 근거 판정 오류(`check_stage` 예외), auto Lock Stage의 계획 근거 다시 판정 오류
        (`plan_guard_mode` 예외·가져온 Stage의 조상 상자 못 읽음) — 는 이유가 비지 않는다(이유 필수 + 사람만, manual
        Stage도 같음). 계산된 판정은 같이 돌려준다(비물리 거부는 그대로). 판정 대상이 아니면(분류 없는 실행·fit 아닌
        Stage) (None, "")."""
        problems: list[str] = []
        try:
            problems.append(self.judge_problem(run_id, stage_id))
        except Exception as e:  # noqa: BLE001 - 판정할 수 없음
            problems.append(f"판정 중 오류({type(e).__name__})")
        verdict: Verdict | None = None
        try:
            verdict = self.check_stage(run_id, stage_id)
        except Exception as e:  # noqa: BLE001 - 판정할 수 없음
            problems.append(f"지금 근거 판정 중 오류({type(e).__name__})")
        try:
            problems.append(self._plan_guard(run_id, stage_id)[1])
        except Exception as e:  # noqa: BLE001 - 판정할 수 없음
            problems.append(f"계획 근거 다시 판정 중 오류({type(e).__name__})")
        return verdict, "; ".join(dict.fromkeys(p for p in problems if p))

    def plan_guard_required(self, run_id: str, stage_id: str) -> bool:
        """worker가 Stage 끝에 낸 판정(계획 근거, 값 = 기준값 ← 앞 Lock ← 이 Stage 최선)을 실행 자료로 다시 내, auto Lock
        Stage가 사람 확정이 필요한가(`lock_mode == "manual_by_guard"`). 판정 파일을 고치거나 못 읽어도 확정 필요가 빠지지
        않게 한다(§5.6, fail closed). 계획 근거가 없거나 auto Lock fit Stage가 아니면 False, 다시 내다 오류면 True."""
        return self._plan_guard(run_id, stage_id)[0]

    def plan_guard_grade(self, run_id: str, stage_id: str) -> str | None:
        """`plan_guard_required`의 요구 등급(주의 이상, 판정할 수 없으면 주의). 요구가 없으면 None. 조상 실행 확정 기록이
        이 등급 이상의 판정으로 한 것인지 볼 때 쓴다(`pipeline.confirmation_valid(…, need_grade=)`)."""
        return self._plan_guard_need(run_id, stage_id)[0]

    def _plan_guard(self, run_id: str, stage_id: str) -> tuple[bool, str]:
        """(`plan_guard_required`, 다시 판정 계산 오류의 이유 — 못 읽은 자료는 `judge_problem`이 말함)."""
        need, why = self._plan_guard_need(run_id, stage_id)
        return need is not None, why

    def _plan_guard_need(self, run_id: str, stage_id: str) -> tuple[str | None, str]:
        """(요구 등급 또는 None, 판정할 수 없는 이유). 파이프라인 `_guard_recheck`와 같은 계산: 계획 근거 다시 판정. 추가
        탐색에서 가져온 Stage는 결과를 만든 조상 실행의 마지막 체크포인트 상자로 판정하고(`_origin_box`, 못 찾으면
        판정할 수 없음), 가져온 판정 파일이 주의 이상·`manual_by_guard`면 요구를 더한다(`carried_record_need`)."""
        plan = self._plan(run_id)
        pb = self._plan_basis(plan)
        st = next((s for s in self._stages(plan) if s.get("stage_id") == stage_id), None)
        if (pb is None or st is None or st.get("kind") != "fit" or not st.get("lock_output")
                or st.get("lock_confirmation", "auto") != "auto"):
            return None, ""
        carried = self._is_carried(plan, stage_id)
        rec = carried_record_need(self._files, str(run_id), str(st.get("result_dir")), stage_id) if carried else None
        try:
            lock, best = self._lock_values(run_id, plan, st), self._stage_best(run_id, st)
            if best is None or (isinstance(st.get("lock_source"), dict) and lock is None):
                return join_needs(rec, ""), ""      # 판정할 자료(이 Stage 최선·앞 Lock)를 못 읽음 → 확정 필요
            box = self._origin_box(run_id, stage_id) if carried else self._box(run_id, stage_id)
            if box is None:
                return join_needs(rec, ""), "가져온 단계의 결과를 만든 실행에서 탐색 범위를 읽지 못함"
            args = (pb, SearchSpace.from_jsonable(st["search"]), self._baseline(plan), lock, best,
                    param_units(plan.get("units") or []), box)
            need = None
            if plan_guard_mode(*args) == "manual_by_guard":
                need = str(plan_guard_verdict(*args).worst)      # 요구 등급(주의 미만이면 join_needs가 주의로)
        except Exception as e:  # noqa: BLE001 - 다시 낼 수 없으면 확정 필요
            return join_needs(rec, ""), f"계획 근거 다시 판정 중 오류({type(e).__name__})"
        return join_needs(rec, need), ""

    def judge_problem(self, run_id: str, stage_id: str) -> str:
        """사람 확정 지점에서 이 Stage 값을 판정할 수 없는 이유(§5.6: 이유 필수·사람만). 받은 Lock을 sha 검사로 못
        읽음(파이프라인 다시 판정과 같은 읽기) 또는 이 Stage 최선을 못 읽음. 판정할 수 있거나, 근거가 하나도 없는
        (분류 없는) 실행이거나, fit Stage가 아니면 ""."""
        plan = self._plan(run_id)
        st = next((s for s in self._stages(plan) if s.get("stage_id") == stage_id), None)
        if st is None or st.get("kind") != "fit" or not isinstance(st.get("search"), dict):
            return ""
        if not self._has_any(self._plan_basis(plan)):
            return ""
        _, why = self._lock_read(run_id, plan, st)
        if why:
            return why
        if self._stage_best(run_id, st) is None:
            return "이 단계 최적 결과(stage_result.json)를 읽지 못함"
        return ""

    # -------------------------------------------------------------- 피팅 이력(단계 22 K4 §8)

    @property
    def last_history_warnings(self) -> tuple[str, ...]:
        """마지막 `record_decision`·이력 읽기의 경고(쓰기 실패 등 — 결정 자체는 성공)."""
        return self._history_warnings

    def record_decision(self, kind: str, run_id: str, stage_id: str | None, reviewer: str, *,
                        decision_id: str | None = None) -> tuple[str, ...]:
        """사람이 확정한 결정을 사용자 설정 폴더 `knowledge/history.jsonl`에 재료마다 한 줄씩 붙인다(§8.2).

        - `lock`: `RunService.confirm_lock` 성공 뒤(확정 파일을 K1 `confirmation_valid`로 다시 확인 — Lock ID·sha·run_id·
          조상 사슬·이유, 검토자가 같은 사람), 그 Stage Lock 키의 재료마다.
        - `approval`: `ApprovalService.record`의 수동(`manual`) 승인(`approved`) 뒤(결정 파일·승인 물성 파일로 다시 확인),
          승인 병합에서 피팅한 키의 재료마다.
        - 쓰지 않음: 검토자가 사람이 아님(`agent:`·`policy:`), 사전 승인·보류·반려, 분류 없는 재료, 지금 판정에서 비물리인
          재료, 가상 시험 데이터(예제)에 맞춘 실행. 검토자 이름·경로·프로젝트 이름은 줄에 없다.
        결정은 이미 기록됐다: 여기서 난 오류는 모두 경고(반환값·`last_history_warnings`·로그)로만 남기고 예외를 내지 않는다."""
        self._history_warnings = ()
        if kind not in HISTORY_KINDS or not is_human(reviewer):
            return ()
        warns: list[str] = []
        try:
            lines, skipped, warns = self._decision_lines(kind, str(run_id), stage_id, reviewer, decision_id)
        except Exception as e:  # noqa: BLE001 - 이력은 보조 기록: 결정을 막지 않는다
            lines, skipped = [], ()
            warns.append(f"피팅 이력을 만들지 못했습니다({type(e).__name__}: {e}) — 결정은 그대로 기록됐습니다")
        for text in lines:
            try:
                self._source.append_history(text)  # type: ignore[attr-defined]
            except Exception as e:  # noqa: BLE001
                warns.append(f"피팅 이력을 쓰지 못했습니다({type(e).__name__}: {e}) — 결정은 그대로 기록됐습니다")
                break
        if lines:
            self._hist_key = None
        for w in warns:
            _log.warning("%s", w)
        _log.debug("피팅 이력 %s %s: %d줄, 건너뜀 %s", kind, run_id, len(lines), list(skipped))
        self._history_warnings = tuple(warns)
        return self._history_warnings

    def _decision_lines(self, kind: str, run_id: str, stage_id: str | None, reviewer: str,
                        decision_id: str | None) -> tuple[list[str], tuple[str, ...], list[str]]:
        """결정 하나의 이력 줄(JSON 문자열), 건너뛴 이유, 경고. 결정 기록을 다시 읽어 사람 결정인지 확인한다(아니면
        줄 없음)."""
        plan = self._plan(run_id)
        stages = self._stages(plan)
        if self._files is not None and is_virtual(self._files, {str(r.get("path")) for s in stages
                                                                for r in s.get("observations") or ()}):
            return [], ("가상 시험 데이터(예제)로 맞춘 값",), []       # 다른 과제의 시작값 제안에 섞이지 않게 한다
        baseline = self._baseline(plan).as_dict()
        if kind == "lock":
            st = next((s for s in stages if s.get("stage_id") == stage_id), None)
            conf = self._read(f"{run_dir(run_id)}/locks/{stage_id}.confirmed.json")
            if (st is None or st.get("kind") != "fit" or not st.get("lock_output") or not isinstance(conf, dict)
                    or str(conf.get("reviewer", "")) != reviewer or not is_human(str(conf.get("reviewer", "")))):
                return [], ("결과 확정 기록 없음",), []
            lock, why = self._confirmed_lock(run_id, plan, st, conf)
            if lock is None:
                return [], (why,), []
            fitted = lock.values.as_dict()
            time_utc = str(conf.get("time_utc") or "")
            verdict = self.check_stage(run_id, str(stage_id), with_causes=False)
            tests = {k.partition(".")[0]: (str(st.get("test_id") or ""),) for k in fitted}
        else:
            dec = self._decision_record(run_id, decision_id)
            if (dec is None or dec.get("mode") != "manual" or dec.get("verdict") != "approved"
                    or str(dec.get("reviewer", "")) != reviewer or not is_human(str(dec.get("reviewer", "")))):
                return [], ("수동 승인 기록 없음",), []
            appr = self._read(f"{run_dir(run_id)}/publish/approved_material.json")
            if not isinstance(appr, dict) or appr.get("decision_id") != dec.get("decision_id"):
                return [], ("승인 물성 파일 없음",), []
            approved = decode(ParameterSet, appr.get("parameters") or {"values": []}).as_dict()
            fitted, tests_l = {}, {}
            for st in stages:
                if st.get("kind") != "fit" or not isinstance(st.get("search"), dict):
                    continue
                for k in SearchSpace.from_jsonable(st["search"]).keys:
                    if k in approved:
                        fitted[k] = approved[k]
                        tests_l.setdefault(k.partition(".")[0], set()).add(str(st.get("test_id") or ""))
            baseline = approved
            time_utc = str(dec.get("time_utc") or "")
            verdict = self.check_run(run_id)
            tests = {m: tuple(sorted(t)) for m, t in tests_l.items()}
            stage_id = None
        if not fitted or not time_utc or verdict is None:
            return [], ("피팅 값·시각·판정 없음",), []
        mats = {k.partition(".")[0] for k in fitted}
        present: dict[str, set[str]] = {}
        for k in (*baseline, *fitted):
            m, _, p = k.partition(".")
            present.setdefault(m, set()).add(p)
        modes = {str(m): str(md) for m, md in plan.get("material_modes") or [] if m in mats}
        decisions, skipped = material_decisions(verdict, fitted, self._assignments(self._plan_basis(plan), mats),
                                                modes=modes, present=present, test_ids=tests)
        project_id = self._projects.load().project_id
        pkg = plan.get("package")
        pkg_hash = content_hash(pkg)[:16] if isinstance(pkg, dict) else ""
        out: list[str] = []
        more = list(skipped)
        warns: list[str] = []
        for d in decisions:
            line = history_line(kind, d, time_utc=time_utc, run_id=run_id, stage_id=stage_id,
                                project_key=project_key(project_id), package_hash=pkg_hash, app_build=APP_BUILD)
            text = json.dumps(line, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if len(text.encode("utf-8")) > MAX_LINE_BYTES:
                warns.append(f"피팅 이력 줄이 {MAX_LINE_BYTES} B를 넘어 쓰지 않습니다: {d.material}")
                more.append(f"{d.material}: 줄 길이")
                continue
            out.append(text)
        return out, tuple(more), warns

    def _confirmed_lock(self, run_id: str, plan: Mapping[str, Any], st: Mapping[str, Any],
                        conf: Mapping[str, Any]) -> tuple[LockedMaterialSet | None, str]:
        """(사람이 유효하게 확정한 그 Stage Lock, 아니면 건너뛴 이유). 확정 기록은 파이프라인 Wave 경계·`confirm_lock`
        다시 큐 조건과 같은 K1 검사(`pipeline.confirmation_valid`)로 본다: 실행이 기록한 Lock ID·sha와 같고, `run_id`가
        이 실행(가져온 Stage는 조상 실행 — `pipeline.run_ancestors`)이며, auto Lock Stage(물리 타당성 guard·파이프라인
        대기 때문에만 사람 확정 대상 — K1이 사람·이유를 요구)는 `run_id`·이유·사람 검토자가 있어야 하고, 가져온 Stage의
        조상 기록은 기록 당시 판정이 지금 요구 등급(`plan_guard_grade` — `confirm_lock` 다시 큐 조건과 같음, 없으면 주의)
        이상이어야 한다. Lock 값은 실행이 기록한 sha로 검사해 읽는다(`read_received_lock`)."""
        # pipeline이 이 모듈을 가져온다(순환 import 피함)
        from .pipeline import confirmation_valid, run_ancestors

        sid, out = str(st.get("stage_id")), str(st.get("lock_output"))
        if self._files is None:
            return None, "프로젝트 파일 없음"
        shas = self._lock_shas(run_id)
        sha = shas.get(f"{sid}.{out}")
        if not sha:
            return None, "확정값 파일 식별값 기록 없음"
        try:
            lock = read_received_lock(self._files, run_id, "internal", f"{sid}.{out}", None,
                                      {sid: str(st.get("result_dir"))}, shas)
        except MatfitError:
            return None, "확정값 파일이 없거나 확정 당시와 다름"
        cont = plan.get("continuation")
        carried = isinstance(cont, dict) and any(
            isinstance(c, (list, tuple)) and c and c[0] == sid for c in cont.get("carried") or [])
        store = getattr(self._reader, "_store", None)          # run_reader는 K3 소유 — 내부 저장소를 그대로 쓴다
        ancestors = run_ancestors(self._files, store, run_id) if carried and store is not None else ()
        need_reason = st.get("lock_confirmation", "auto") != "manual"
        grade = self.plan_guard_grade(run_id, sid) if need_reason and ancestors else None
        if not confirmation_valid(conf, run_id=run_id, stage_id=sid, lock_id=lock.lock_id, sha256=sha,
                                  need_reason=need_reason, ancestors=ancestors, need_grade=grade):
            return None, "유효한 결과 확정 아님"
        return lock, ""

    def _decision_record(self, run_id: str, decision_id: str | None) -> dict[str, Any] | None:
        """승인 결정 기록(`publish/reviews/<id>.json`). id가 없으면 기록 순서의 마지막."""
        if not decision_id:
            idx = self._read(f"{run_dir(run_id)}/publish/reviews/index.json")
            ids = idx.get("decisions") if isinstance(idx, dict) else None
            if not ids:
                return None
            decision_id = str(ids[-1])
        d = self._read(f"{run_dir(run_id)}/publish/reviews/{decision_id}.json")
        return d if isinstance(d, dict) else None

    def _assignments(self, plan_basis: KnowledgeBasis | None, materials: Iterable[str]) -> dict[str, tuple[str, str]]:
        """재료 → (family ID, by): 지금 manifest 분류, 없으면 계획 분류(`_current_basis`와 같은 선택)."""
        cur = self.assigned()
        out: dict[str, tuple[str, str]] = {}
        for m in sorted(set(materials)):
            if m in cur:
                out[m] = (cur[m].family_id, cur[m].by)
            elif plan_basis is not None:
                f = next((x for x in plan_basis.families if x.material == m), None)
                if f is not None:
                    out[m] = (f.family_id, f.by)
        return out

    def _history_all(self) -> dict[str, tuple[HistoryStat, ...]]:
        """이력 전체 집계(family → 사전값, 제안 범위 포함). 이력 파일·카탈로그가 그대로면 캐시."""
        hist_stamp = getattr(self._source, "history_stamp", None)
        if hist_stamp is None:
            return {}
        cat = self.catalog()
        key = (str(hist_stamp()), cat.fingerprint)
        if self._hist_key == key:
            return self._hist_stats
        lines: list[object] = []
        for text in self._source.history_lines():  # type: ignore[attr-defined]
            if len(text) > MAX_LINE_BYTES or len(text.encode("utf-8")) > MAX_LINE_BYTES:
                continue                         # 쓰기 상한(§8.1 4 KiB)보다 긴 줄은 이 프로그램이 쓴 줄이 아니다
            try:
                lines.append(json.loads(text))
            except (ValueError, RecursionError):
                continue                         # 깨진 줄(깊게 중첩된 줄 포함)은 그 줄만 건너뛴다(고쳐 쓰지 않음)
        specs = self.specs()
        limits: dict[tuple[str, str], tuple[float, float]] = {}
        for fam in cat.families:
            for e in fam.params:
                if not e.ratio_to:
                    limits[(fam.family_id, e.name)] = (float(e.limit[0]), float(e.limit[1]))
        fractions = {n for n, sp in specs.items() if sp.bound_rule == "fraction"}
        out: dict[str, list[HistoryStat]] = {}
        for stat in aggregate(lines, fractions=fractions, limits=limits):
            sp = specs.get(stat.param)
            hard = (float(sp.floor), float(sp.upper)) if sp is not None else None
            out.setdefault(stat.family_id, []).append(
                with_range(stat, limit=limits.get((stat.family_id, stat.param)), hard=hard))
        self._hist_stats = {f: tuple(v) for f, v in out.items()}
        self._hist_key = key
        return self._hist_stats

    def history_stats(self, family_id: str) -> tuple[HistoryStat, ...]:
        """그 family의 피팅 이력 사전값(n ≥ 3, 파라미터 정렬). 제안 값·제안 범위(K2)와 고정값(K3)에만 쓴다 — 가드의
        `range`·`limit`은 바꾸지 않는다. 이력 파일을 못 읽으면 빈 튜플 + 경고(`last_history_warnings`)."""
        try:
            return self._history_all().get(str(family_id), ())
        except MatfitError:
            raise
        except Exception as e:  # noqa: BLE001 - 이력은 제안 보조: 못 읽으면 카탈로그만
            self._history_warnings = (f"피팅 이력을 읽지 못했습니다({type(e).__name__}: {e})",)
            _log.warning("%s", self._history_warnings[0])
            return ()


def _change_reason(rec: Mapping[str, Any], now: Verdict) -> str:
    """실행 때 판정과 지금 판정이 다른 이유(괄호 문구)."""
    layers = {f.limit_layer for f in now.findings if f.limit_layer in ("user", "team")}
    if rec.get("catalog_fingerprint") != now.catalog_fingerprint:
        if "user" in layers:
            return "(내 참고값표 한계 변경)"
        if "team" in layers:
            return "(팀 참고값표 한계 변경)"
        return "(참고값표 변경)"
    return "(재료 종류 바꾸기)"


def _parse_isolated(data: Any, layer: str, specs: Mapping[str, ParameterSpec], tests: Iterable[str],
                    label: str) -> tuple[ParsedLayer | None, list[str]]:
    """`parse_layer` + 예상 못 한 오류 격리(§3.1): 로컬 층은 그 층 이슈가 되고(층 거부), 기본 층은 프로그램 오류."""
    try:
        pl, issues = parse_layer(data, layer, specs, tests, label=label)  # type: ignore[arg-type]
    except Exception as e:  # noqa: BLE001
        if layer == "builtin":
            raise MatfitError(ErrorCode.INTERNAL, f"기본 참고값표 오류(프로그램 오류): {type(e).__name__}: {e}") from e
        return None, [f"검사 중 오류 {type(e).__name__}: {e}"]
    return pl, [i.message for i in issues]


def _parse_aliases(data: Any) -> tuple[list[AliasEntry], str]:
    """별칭 파일 내용 → (항목, 오류). 빈 파일(0바이트·공백·주석만 → 빈 객체)은 빈 별칭이다(쓰기 허용). 맨 위의 모르는
    키는 읽을 때 무시하고 다시 쓸 때 보존한다(`remember_aliases`)."""
    if isinstance(data, Mapping) and data.get("_error"):
        return [], str(data["_error"])
    if isinstance(data, Mapping) and not data:
        return [], ""
    if not isinstance(data, Mapping) or data.get("schema") != 1 or not isinstance(data.get("aliases", []), list):
        return [], "형식 오류({schema: 1, aliases: [...]})"
    items = data.get("aliases") or []
    if len(items) > MAX_ALIASES:
        return [], f"다른 이름이 {MAX_ALIASES}개를 넘는다"
    out: dict[str, AliasEntry] = {}
    for it in items:
        if not isinstance(it, Mapping) or not isinstance(it.get("name"), str) or not isinstance(it.get("family"), str):
            return [], "항목에 name·family가 필요하다"
        name = alias_form(it["name"])
        if not name:
            return [], f"이름이 비었다: {it['name']!r}"
        out.pop(name, None)
        out[name] = AliasEntry(name, str(it["family"]), str(it.get("added_utc") or ""), str(it.get("by") or "user"))
    return list(out.values()), ""


def layer_label(layer: str) -> str:
    return LAYER_KO.get(layer, layer)

