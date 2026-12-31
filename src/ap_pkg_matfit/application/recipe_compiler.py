"""레시피 → 불변 실행 계획(RunPlan). 모드 차이는 StagePlan 행으로 표현한다(README §6.2)."""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Sequence

from ap_pkg_matfit import __version__ as APP_BUILD
from ap_pkg_matfit.domain.chit_spec import RigRecipe
from ap_pkg_matfit.domain.curves import CurveSeries, detect_failure
from ap_pkg_matfit.domain.dupont_shear_spec import TapeShearRecipe
from ap_pkg_matfit.domain.dupont_spec import TapeImpactRecipe
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.first_failure import first_failure
from ap_pkg_matfit.domain.fit_goals import goal_of
from ap_pkg_matfit.domain.friction import friction_issues
from ap_pkg_matfit.domain.geometry import (
    BALL_BEND_TESTS_MSG, BLOCK_BEND_TESTS_MSG, FRAME_TESTS, PackageSpec, is_compression, is_specimen, mixed_package_text,
    mixed_plan_text, package_test_issue, tape_material_of,
)
from ap_pkg_matfit.domain.goal_advice import (
    FAILURE_NOT_SEARCHED, NO_FAILURE_IN_DATA, SLOPE_HINT, advise_before, used_material_names,
)
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash, derive_seed, sha256_bytes
from ap_pkg_matfit.domain.knowledge.catalog import LAYER_KO, KnowledgeBasis
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, check
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, MIN_SOLDER_E
from ap_pkg_matfit.domain.cohesive import uses_param
from ap_pkg_matfit.domain.dupont_identify import STATIC
from ap_pkg_matfit.domain.hardening import RATE_EXAMPLE, RATE_KEYS, RATE_PAIR_MSG, RATE_WHERE, RateStart
from ap_pkg_matfit.domain.material_cards import effective_material_modes
from ap_pkg_matfit.domain.material_modes import BRITTLE, MODE_KO, failure_keys, is_static_strength, mode_uses
from ap_pkg_matfit.domain.materials import (
    LockedMaterialSet, MaterialModel, ParameterSet, RawMaterialCard, check_key_overlap, verify_lock,
)
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.objectives import ComparisonSet, GatePolicy, ObjectiveSpec, RankEntry, judges_failure
from ap_pkg_matfit.domain.optimization import SearchSpace
from ap_pkg_matfit.domain.search_bounds import KeyBounds, check_bounds, key_bounds, limit_side, model_lower
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_case import empty_value_text
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind
from ap_pkg_matfit.domain.tests import auto_end_time_s

from . import dupont_fit, example_mark
from .material_card_library import CardEntry, read_project_card
from .ports import ExecutionProfile, ProfileCatalog, ProjectFiles, PublishSpec, RecipeSpec, StageSpec
from .project_service import (
    EROSION_PARAMS, ProjectManifest, dataset_meta_path, fit_key_conflicts, load_observation,
)
from .bend_recipes import BLOCK_BEND_WARNING  # noqa: F401 - 예전 경로(recipe_compiler.BLOCK_BEND_WARNING) 유지
from .evaluations import material_rate, stage_rate
from .recipe_combos import check_combo_compile, linked_combo, specimen_package
from .recipe_links import (
    RECIPE_LINKS, CompileScope, LinkEnv, SnapshotKey, link_for, plan_link_snapshots, plan_order, snapshot_key,
)
from .registry import Registry
from .speed_plan import JOINT, joint_rate_count, not_faster, speed_groups, speeds_text
from .speed_scope import REFERENCE_RATES, FitStage, borrowed_rates, one_speed_kinds, unused_rates, used_speeds
from .tape_fit import KIND_TEXT, LABELS, is_fit_param, missing_coupon
from .tape_recipes import TapeRecipe
from .compression_recipes import CompressionRecipe

VALIDATION_STAGE_ID = "validation"
# 이 PC에서 해석을 돌리는 솔버 실행 설정(local_process)에 실행 명령이 없으면 모든 후보가 시작부터 실패한다 — 실행 전에 막는다
NO_SOLVER_MSG = ("솔버 실행 설정 '{}'에 LS-DYNA 실행 명령(솔버 경로)이 없어 해석을 시작할 수 없습니다 — "
                 "1. 환경 > 솔버 실행 설정에서 실행 파일을 등록하세요(이 PC 설정)")
# 파손 지점의 값도 견주는 시험(3점 굽힘의 파손 변위)은 시험과 해석에 모두 파손이 있어야 점수가 나온다 — 없으면 모든 후보가 계산 못 함으로
# 끝나므로 돌리기 전에 알린다. 곡선만 보려고 돌릴 수도 있어 막지는 않는다
NO_FAILURE_VALUE_MSG = ("파손 값이 없어 이대로 실행하면 점수를 내지 못하고 멈춥니다 — 파손 변위도 견주는 시험인데 재료 {}로는 해석에 파손이 "
                        "나오지 않습니다. 2. 모델 > 시편 설계의 재료 표에서 깨지는 재료의 인장 파단변형률을 넣거나(재료 모델은 '자동'이나 "
                        "'탄소성+파단'), 소성 없이 깨지는 재료면 모델을 '탄성+파단(취성)'으로 바꾸고 인장 파단응력을 넣으세요")
NO_FAILURE_DATA_MSG = ("케이스 {} 데이터에 파손이 없어 이대로 실행하면 점수를 내지 못하고 멈춥니다 — 파손 변위도 견주는 시험입니다. 하중이 뚝 "
                       "떨어지는 곳까지 잰 데이터를 3. 시험 케이스·데이터에서 등록하세요")
# 파손 전까지만 견주는 단계('기울기만'·'기울기와 강도')는 해석에서 파손을 끈다. 원본 카드는 글자 그대로 쓰므로 끌 수 없다
FAILURE_OFF_MSG = ("이 단계의 '맞출 목표'는 해석에서 파손을 끄고 파손 전까지만 견주어 이 값을 찾을 수 없습니다 — '맞출 목표'를 '파손까지'로 "
                   "바꾸거나 찾을 변수에서 빼세요")
RAW_EROSION_MSG = ("재료 {}의 원본 카드에 파손 조건(*MAT_ADD_EROSION)이 있어 이 단계의 해석에서 파손을 끌 수 없습니다 — 해석이 시험보다 "
                   "먼저 깨지면 그 앞까지의 곡선으로만 기울기를 견줍니다")
BALL_SOFT_MSG = (f"{{}} MPa는 솔더 합금의 E보다 훨씬 작습니다 — 재료 모델 '{MODE_KO[BALL_LAYER]}'은 채움 비율로 강성을 낮추므로, 이미 낮춘 "
                 "값을 넣으면 두 번 낮아집니다. 솔더 본래 값(약 50000 MPa)을 넣으세요")
BALL_GPU_MSG = (f"재료 {{}}의 모델 '{MODE_KO[BALL_LAYER]}'은 방향별 재료 카드(*MAT_ORTHOTROPIC_ELASTIC)를 씁니다. GPU Dyna가 이 카드를 "
                "푸는지는 확인하지 못했으니 LS-DYNA 결과와 먼저 견주세요")
BALL_ARRAY_GPU_MSG = ("볼 배열은 볼 하나가 요소 하나라 완전 적분 요소(ELFORM -1)로 풀어야 하는데, GPU Dyna가 이 요소를 푸는지는 확인하지 "
                      "못했습니다(굽힘은 1점 적분으로 풉니다). LS-DYNA 결과와 먼저 견주세요")
FAILURE_MARGIN = 1.05       # 파손 전까지만 견주는 단계는 시험의 첫 파손 변위의 이 배까지만 푼다
REPLAY_REF = "replay@1"     # 이전 실행의 후보를 그대로 내놓는 최적화기(다시 고르기). 계획 파일에는 쓸 수 없다
# 다단 블록 PKG를 받는 시험 레시피 연결 종류: 굽힘(bend, 단계 16 PR A)·CHIT 시험기(rig, 단계 16 PR B)
BLOCK_LINK_KINDS: tuple[str, ...] = ("bend", "rig")
# 레시피에 validation이 없을 때 케이스 역할(role=validation)로 만드는 비교 세트 ID 접두(`role.<test_id>`, 한 시험 안에서
# 서로 견줄 수 없는 케이스가 있으면 묶음마다 `role.<test_id>/<묶음>` — `RecipeLink.rank_group`)
ROLE_SET_PREFIX = "role."
# 이 단계에서 찾을 수 없는 변수의 종류(`ParameterSpec.role`) → 까닭과 고칠 법. 단계는 확정값을 받으면 dynamic, 아니면 static만 찾는다
_WRONG_ROLE = {
    "static": "정적 시험으로 정하는 값이라 앞 단계의 확정값을 받는 이 단계에서는 찾을 수 없습니다 — 찾을 변수에서 빼고, 필요하면 앞의 "
              "정적 단계에서 찾으세요",
    "dynamic": "빠른 시험으로 정하는 값이라 앞 단계의 확정값을 받지 않는 이 단계에서는 찾을 수 없습니다 — 찾을 변수에서 빼거나, 이 단계가 "
               "앞 정적 단계의 확정값을 받게 하세요",
    "fixed": "피팅하지 않고 넣어 주는 값입니다 — 찾을 변수에서 빼고 재료 값에 직접 넣으세요"}
# 역할 기반 검증의 비교 지표는 시험 종류별(TestKind.role_metric: 굽힘 최대 하중, 충격 최대 힘). 높을수록 우세, 동률 허용 3 %.


def end_at_failure(case: CaseSpec, curve: CurveSeries, drop: float) -> CaseSpec:
    """시험의 첫 파손 변위(× `FAILURE_MARGIN`)까지만 풀게 종료 시간을 줄인 케이스. 늘리지 않고, 종료 시간을 직접 정한 케이스와
    변위로 종료 시간을 정하지 않는 시험은 그대로 둔다."""
    kind, load = TEST_KINDS.match(case.test_id), dict(case.load)
    now, speed = load.get("end_time"), load.get("velocity")
    if case.end_time_manual or kind is None or not kind.goals or now is None or speed is None:
        return case
    try:
        end = auto_end_time_s(kind.jig_kind, float(curve.x[0]), first_failure(curve, drop).x * FAILURE_MARGIN, float(speed), 0.0)
    except MatfitError:
        return case
    return replace(case, load=tuple((k, min(v, end) if k == "end_time" else v) for k, v in case.load))


def in_comparison_set(case: CaseSpec, group: ComparisonSet) -> bool:
    """케이스가 비교 세트에 드는가: `role.<test_id>`는 그 시험의 검증 역할 케이스(`/<묶음>`이 붙으면 그 가운데 세트에 적힌
    케이스), 그 밖은 comparison_group."""
    if not group.set_id.startswith(ROLE_SET_PREFIX):
        return case.comparison_group == group.set_id
    test, split, _name = group.set_id[len(ROLE_SET_PREFIX):].partition("/")
    return (case.role == "validation" and case.test_id == test
            and (not split or any(e.specimen_id == case.case_id for e in group.entries)))


def rank_label(case: CaseSpec, set_id: str) -> str:
    """순위 비교 항목 이름(`RankEntry.specimen_id`): 역할 세트(`role.…`)는 케이스 ID(3단계가 케이스를 한 시편에
    모아 두면 시편 ID로는 'spec_a vs spec_a'가 된다), 그 밖(comparison_group 세트)은 시편 ID."""
    return case.case_id if set_id.startswith(ROLE_SET_PREFIX) else case.specimen_id


def stage_waves(stages: Sequence[StageSpec]) -> tuple[int, ...]:
    """Stage별 Wave 번호(순수): 첫 Stage 0, `parallel`이면 앞 Stage와 같은 Wave, 아니면 +1.

    직렬·병렬 차이는 이 표 하나로만 표현한다(UI Wave 미리보기와 컴파일러가 같이 쓴다)."""
    out: list[int] = []
    for i, st in enumerate(stages):
        out.append(0 if i == 0 else (out[-1] if st.parallel else out[-1] + 1))
    return tuple(out)


@dataclass(frozen=True, slots=True)
class LockSource:
    kind: Literal["internal", "project"]
    ref: str
    sha256: str | None


@dataclass(frozen=True, slots=True)
class ReusePolicy:
    models: bool = True
    jobs: bool = True


@dataclass(frozen=True, eq=False, slots=True)
class StagePlan:
    stage_id: str
    index: int
    kind: Literal["model", "fit", "validate", "compare"]
    test_id: str
    cases: tuple[CaseSpec, ...]
    observations: tuple[ArtifactRef, ...]
    search: SearchSpace | None
    optimizer_ref: str | None
    max_evaluations: int
    batch_size: int
    seed: int
    objective: ObjectiveSpec | None
    gate: GatePolicy | None
    lock_output: str | None
    lock_source: LockSource | None
    result_dir: str
    reuse: ReusePolicy = ReusePolicy()
    wave: int = 0
    lock_confirmation: Literal["auto", "manual"] = "auto"
    # 빈 칸 바로 채우기(단계 36): 계획 파일에 '한 회차의 해석 수'(batch_size)가 없으면 True — 최적화기가 다음 결과
    # 없이 낼 수 있는 후보를 한 번에 받아, 해석 하나가 끝나면 동시 해석 칸이 비지 않게 다음 후보를 바로 넣는다.
    # 후보 값·순서·결과는 같다(후보는 라운드 시작 때 정해지고, 범위 이동·조기 종료는 라운드 끝에서만 판단).
    fill_slots: bool = field(default=False, metadata={OMIT_DEFAULT: True})
    # 해석에서 파손을 끈다(계약 stage38-bend-goals §4): 시험이 파손하기 전까지만 견주는 단계. 해석 입력의 침식 필드만 빼고, 찾는
    # 값·확정값·내보내는 카드의 파손값은 그대로 둔다.
    no_failure: bool = field(default=False, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class Continuation:
    """추가 탐색 실행(stage17 B): 이전 실행의 한 fit Stage를 새 범위로 이어서 탐색한다.

    `carried` Stage(앞 Wave 전부 + 같은 Wave의 다른 Stage)는 다시 풀지 않고 이전 실행 결과·Lock을 그대로 가져온다
    (실행 시작 때 결과 파일을 이 실행 폴더로 복사). `stage_id`의 첫 후보(c0001) = 이전 최선 후보이고, 해석 입력이 같으면
    이전 해석 결과를 재사용한다.

    `repick`(다시 고르기, 계약 stage38-bend-goals §6): 같은 `carried` 규칙으로, `stage_id`는 이전 실행이 푼 후보를 목표만 바꿔 다시
    계산한다. 그 단계의 해석은 새로 내지 않는다. `parent_candidate_id`는 이전 최적 후보(없던 실행이면 "")."""
    parent_run_id: str
    stage_id: str
    parent_candidate_id: str
    carried: tuple[tuple[str, str], ...]      # (stage_id, 이전 실행의 result_dir)
    notes: tuple[str, ...] = ()               # 새 범위 판정(모니터·리포트 "탐색 범위")
    repick: bool = field(default=False, metadata={OMIT_DEFAULT: True})

    def carried_ids(self) -> frozenset[str]:
        return frozenset(sid for sid, _d in self.carried)


@dataclass(frozen=True, eq=False, slots=True)
class RunPlan:
    mode: Literal["recipe", "model_only", "verify"]          # verify(단계 19): 칸 컴파일 결과만 쓰고 저장하지 않는다
    recipe_id: str
    recipe_revision: int
    recipe_sha256: str
    seed: int
    profile: ExecutionProfile
    package: PackageSpec
    mesh: MeshSpec
    material_model_ref: str
    baseline: ParameterSet
    units: tuple[tuple[str, str], ...]
    stages: tuple[StagePlan, ...]
    comparison_sets: tuple[ComparisonSet, ...]
    validation_required: bool
    publish: PublishSpec
    plugin_refs: tuple[str, ...]
    app_build: str
    material_modes: tuple[tuple[str, str], ...] = ()
    rig_recipes: tuple[RigRecipe, ...] = ()            # 시험기 레시피 연결("rig") 케이스의 확정 스냅샷(recipe_hash 정렬)
    # GPU 프로필 최적화의 확정 카드 LS-DYNA 검증 프로필(없으면 검증 안 함). 기본값이면 해시에서 빠진다.
    verify_profile: ExecutionProfile | None = field(default=None, metadata={OMIT_DEFAULT: True})
    # 추가 탐색 실행(stage17 B). 기본값이면 해시에서 빠진다.
    continuation: Continuation | None = field(default=None, metadata={OMIT_DEFAULT: True})
    # 원본 재료카드(단계 18): 컴파일 때 프로젝트 사본을 읽어 넣는다(재료 키 정렬). 비면 해시에서 빠진다.
    raw_cards: tuple[RawMaterialCard, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 물리 타당성 계획 근거(단계 22 K1): 확정 분류가 있는 재료의 카탈로그 값. 없으면 해시에서 빠진다.
    knowledge: KnowledgeBasis | None = field(default=None, metadata={OMIT_DEFAULT: True})
    # 테이프 시험 레시피 연결("tape") 케이스의 확정본(단계 27c, recipe_hash 정렬). 없으면 해시에서 빠진다.
    tape_recipes: tuple[TapeRecipe, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 테이프 고속 시험 레시피 연결("tape_impact") 케이스의 확정본(단계 28, recipe_hash 정렬). 없으면 해시에서 빠진다.
    tape_impact_recipes: tuple[TapeImpactRecipe, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 테이프 고속 전단 시험 레시피 연결("tape_shear") 케이스의 확정본(단계 30, recipe_hash 정렬). 없으면 해시에서 빠진다.
    tape_shear_recipes: tuple[TapeShearRecipe, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 압축 시험 레시피 연결("compression") 케이스의 확정본(단계 29, recipe_hash 정렬). 없으면 해시에서 빠진다.
    compression_recipes: tuple[CompressionRecipe, ...] = field(default=(), metadata={OMIT_DEFAULT: True})

    def plan_hash(self) -> str:
        return content_hash(self)

    def link_snapshots(self) -> dict[SnapshotKey, Any]:
        """모델을 스냅샷에서 만드는 시험 레시피 연결(`RecipeLink.plan_field`)의 확정 스냅샷, 키 (recipe_id, recipe_hash)."""
        return plan_link_snapshots(self)

    def carried_ids(self) -> frozenset[str]:
        """추가 탐색 실행에서 이전 실행 결과를 그대로 쓰는 Stage(없으면 빈 집합)."""
        return self.continuation.carried_ids() if self.continuation is not None else frozenset()


def _friction_of(case: CaseSpec, snapshot: Any | None) -> tuple[Any, Any, Any]:
    """케이스가 쓰는 지그↔시편 마찰(μs, μd, DC): 스냅샷이 모델을 정하면(CHIT) 그 `chit.contacts`, 아니면 케이스 칸(굽힘)."""
    contacts = getattr(getattr(snapshot, "chit", None), "contacts", None)
    if contacts is not None:
        return contacts.friction, contacts.friction_dynamic, contacts.friction_decay
    return case.friction_static, case.friction_dynamic, case.friction_decay


def _single_code(issues: Sequence[Issue]) -> ErrorCode:
    codes = {i.code for i in issues if i.severity == "error"}
    return next(iter(codes)) if len(codes) == 1 else ErrorCode.INVALID_INPUT


BASELINE_OUT_OF_LIMIT = "기준값이 물리 한계 밖 — 이 값으로는 결과를 확정·승인할 수 없습니다"


def _empty_text(package: PackageSpec, key: str) -> str | None:
    """테이프 시편 재료의 빈 기준값 `<재료>.<이름>`을 채우라는 글. 이 시편이 꼭 필요로 하는 값이 아니면 None."""
    if package.tape is not None:
        return empty_value_text(package.tape, key)
    return None if package.frame is None else dupont_fit.empty_value_text(package.frame, key)


def _fit_stages(recipe: RecipeSpec) -> list[FitStage]:
    """한 속도 시험을 가리는 데 쓰는 단계의 칸(`speed_scope`)."""
    return [(st.test, st.lock_from, st.material_keys) for st in recipe.stages]


def _no_reference_rate(key: str, rate: str, use: str = "찾으려면") -> str:
    """속도 계수 `key`의 기준 속도 `rate`가 비어 있다는 글."""
    return f"{key}를 {use} 기준 변형률 속도 {rate}가 있어야 합니다 — 재료 값에 넣으세요"


def _fast_test_lock(stage: StageSpec, source: StageSpec) -> str:
    """단계마다 속도 항을 켜고 끄는 시험(`TestKind.rate_by_stage`)이 그런 다른 시험의 확정값을 받으면 고칠 곳을 알리는 글, 아니면 "".
    받으면 이 시험의 정적 값이 없는 채로 속도 항이 켜진다."""
    kind, other = TEST_KINDS.get(stage.test), TEST_KINDS.get(source.test)
    if kind is None or other is None or kind is other or not (kind.rate_by_stage and other.rate_by_stage):
        return ""
    static = next((f"{k.label} 단계나 " for k in TEST_KINDS.all() if k.family == kind.family and k.rate == "static"), "")
    return (f"단계 {stage.id}({kind.label})가 다른 고속 시험의 단계 {source.id}({other.label})의 확정값을 받습니다 — '앞 단계 확정값 "
            f"받기' 칸에서 {static}{kind.label} 시험의 저속 단계를 고르세요")


def _slow_base(recipe: RecipeSpec, stage: StageSpec) -> bool:
    """이 단계가 같은 시험의 앞 단계(느린 속도)의 확정값을 받는가."""
    return any(st.test == stage.test and stage.lock_from == f"{st.id}.{dict(st.outputs).get('lock')}" for st in recipe.stages)


def _table_rates(recipe: RecipeSpec) -> dict[str, str]:
    """이 시험의 느린 단계를 바탕으로 속도 항을 찾는 계획에서, 찾을 수 없어(`TestKind.slow_base_unseen`) 어느 단계도 찾지 않는 속도 값과 그
    까닭. 재료 표에 값이 있으면 확인되지 않은 채 카드에 들어간다."""
    searched, out = {k for st in recipe.stages for k in st.material_keys}, {}
    for st in recipe.stages:
        kind = TEST_KINDS.get(st.test)
        if kind is not None and kind.slow_base_unseen and _slow_base(recipe, st):
            own = {f"{m}.{name}" for m in dict.fromkeys(k.partition(".")[0] for k in st.material_keys) for name in kind.slow_base_unseen}
            out.update({k: kind.slow_base_reason for k in sorted(own - searched)})
    return out


def _unlocked_static(stage: StageSpec, lock_keys: Sequence[str], baseline: ParameterSet) -> str:
    """듀폰 지그의 속도 단계가 받는 확정값에 이 시험의 정적 값(노멀 T0·G1C, 전단 S0·G2C)이 빠져 있으면 알리는 글, 다 있으면 "".
    빠진 값은 맞추지 않은 재료 표의 값으로 굳어, 찾는 고속 값이 그 차이를 메운다(DCB만 맞춘 정적 단계를 전단이 받을 때 등)."""
    side = next(s for s in dupont_fit.SIDES.values() if s.test.test_id == stage.test)
    tapes = dict.fromkeys(k.partition(".")[0] for k in stage.material_keys if is_fit_param(k))
    lost = [k for m in tapes for k in (f"{m}.{side.params[name]}" for name in STATIC) if k not in {*lock_keys, *stage.material_keys}]
    if not lost:
        return ""
    table = baseline.as_dict()
    values = ", ".join(f"{label} {table[k]:g}" if k in table else label for k in lost for label in (LABELS[k.partition(".")[2]],))
    coupon = KIND_TEXT[next(kind for kind in ("dcb", "enf") if not missing_coupon(lost[0], (kind,)))]
    return (f"앞 단계의 확정값에 이 시험이 쓰는 값이 없어 맞추지 않은 재료 표의 값({values})으로 고정합니다. 이 값이 틀리면 여기서 찾는 고속 "
            f"값도 틀리니, 앞 단계에 {coupon} 시편 케이스와 이 값을 넣어 함께 찾으세요")


def _static_rivals(recipe: RecipeSpec, stage: StageSpec) -> tuple[str, ...]:
    """확정값을 받지 않아 정적 값을 찾는 단계(`TestKind.rate_by_stage`)와 같은 값을 찾는 같은 계열의 정적 시험 단계."""
    kind = TEST_KINDS.get(stage.test)
    if kind is None or not kind.rate_by_stage or stage.lock_from is not None:
        return ()
    return tuple(st.id for st in recipe.stages if (k := TEST_KINDS.get(st.test)) is not None and k.family == kind.family
                 and k.rate == "static" and set(st.material_keys) & set(stage.material_keys))


def _project_lock_keys(files: ProjectFiles, stages: Sequence[StageSpec]) -> set[str]:
    """계획이 받는 프로젝트 확정값 파일(`lock_from: project:…`)의 키. 읽지 못하는 파일은 건너뛴다(단계 검사가 알린다)."""
    out: set[str] = set()
    for st in stages:
        if st.lock_from is None or not st.lock_from.startswith("project:"):
            continue
        rel, _, sha = st.lock_from[len("project:"):].partition("#sha256=")
        try:
            if files.exists(rel):
                out.update(LockedMaterialSet.from_json(json.loads(files.read_bytes(rel, sha))).keys)
        except (MatfitError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return out


def _restrict(basis: KnowledgeBasis | None, materials: Sequence[str]) -> KnowledgeBasis | None:
    """근거를 이 패키지 재료로 줄인다(분류된 재료가 하나도 없으면 None — 계획 바이트 불변)."""
    if basis is None:
        return None
    mats = set(materials)
    fams = tuple(f for f in basis.families if f.material in mats)
    if not fams:
        return None
    fids = {f.family_id for f in fams}
    return replace(basis, families=fams,
                   entries=tuple(e for e in basis.entries if e.key.partition(".")[0] in mats),
                   relations=tuple(r for r in basis.relations if r.material in mats),
                   labels=tuple(lb for lb in basis.labels if lb[0] in fids))


def _catalog_note(basis: KnowledgeBasis | None, key: str, origin: tuple[str, str], msg: str) -> str:
    """카탈로그 한계가 걸린 범위 오류 끝 문구(§5.6)."""
    if basis is None or "catalog" not in origin or "절대 한계" not in msg:
        return ""
    e = basis.entry(key)
    if e is None:
        return ""
    return (f" (참고값표 한계: {basis.label(e.family_id)}, {LAYER_KO.get(e.limit_layer, e.limit_layer)} — "
            "바꾸려면 절대 하한·상한 칸에 직접 입력)")


def _baseline_out_of_limit(basis: KnowledgeBasis, values: Mapping[str, float], materials: Sequence[str],
                           searched: set[str]) -> list[str]:
    """탐색하지 않는 키 중 기준값이 카탈로그 물리 한계 밖인 키."""
    v = check(basis, values, scope_materials=materials)
    return sorted({f.key for f in v.findings if f.grade == Grade.UNPHYSICAL and f.rule == "limit"
                   and f.key not in searched})


class RecipeCompiler:
    def __init__(self, registry: Registry, project: ProjectManifest, catalog: ProfileCatalog,
                 files: ProjectFiles, link_services: Mapping[str, object] | None = None,
                 card_reader: Callable[[str, str], tuple[CardEntry, str]] | None = None,
                 knowledge: KnowledgeBasis | None = None,
                 rate_starts: Mapping[str, RateStart] | None = None) -> None:
        # link_services: 시험 레시피 연결 종류 → 확정 서비스(예: "rig" → RigRecipeService). 있으면 연결 검사가
        # 서비스 상태(예: 확정 뒤 시험기 설정 변경)도 오류로 본다(`RecipeLink.check_compile`).
        # card_reader: (card_id, sha256) → (card.json, card.k). None이면 프로젝트 사본(`read_project_card`) — 가상검증
        # 미리보기만 라이브러리 카드를 읽는다(단계 19 §3.3).
        self._link_services = dict(link_services or {})
        self._card_reader = card_reader
        self._reg = registry
        self._project = project
        self._catalog = catalog
        self._files = files
        # 물리 타당성 근거(단계 22 K1): 분류된 재료의 카탈로그 한계가 탐색 절대 한계 기본값이 된다(사용자 한계가 이긴다)
        self._knowledge = knowledge
        # 속도 항(cs_c·cs_p)의 참고값(분류된 재료 계열의 추정 항목, `KnowledgeService.rate_starts`): 재료 값이 없을 때 찾는 단계의
        # 시작값·탐색 범위와, 함께 맞춤에서 고정하는 짝의 값이 된다. 찾거나 고정하지 않으면 계획에 나타나지 않는다
        self._rate_starts = dict(rate_starts or {})
        self.warnings: tuple[Issue, ...] = ()       # 마지막 compile의 경고(오류 아님)

    def _targets(self, package: PackageSpec | None, recipe: RecipeSpec, case_ids: Sequence[str]) -> tuple[PackageSpec, ...]:
        """재료 이름·모드·단위를 모을 대상: 계획의 PKG, 테이프 시편이면 계획의 케이스가 연결된 같은 테이프의 확정 시편까지(금속
        이름은 시편마다 다를 수 있다). 읽을 수 없는 확정본은 연결 검사가 따로 알린다."""
        if package is None:
            return ()
        tape = tape_material_of(package)
        if tape is None:
            return (package,)
        want = {cid for st in recipe.stages for cid in st.cases} | set(case_ids)
        tests = {st.test for st in recipe.stages}
        sets = set(recipe.validation.comparison_sets) if recipe.validation is not None else set()
        out = [package]
        for c in self._project.cases:
            link = link_for(c)
            pair = link.linked(c) if link is not None and link.by_materials else None
            if pair is None or not (c.case_id in want or c.comparison_group in sets
                                    or (c.role == "validation" and c.test_id in tests)):
                continue
            try:
                own: PackageSpec = link.load(self._files, *pair).package       # type: ignore[union-attr]
            except MatfitError:
                continue
            if tape_material_of(own) == tape:
                out.append(own)
        return tuple(out)

    def _with_plan_rates(self, recipe: RecipeSpec, materials: Sequence[str], bad: Callable[[str, str], None],
                         warn: Callable[[str, str], None]) -> ProjectManifest:
        """이 계획이 쓰는 속도 값으로 바꾼 프로젝트(계약 stage28-tape-impact §9.1, stage30-tape-shear §7). 같은 시험의 느린 단계가 넘긴
        정적 값에 속도 항을 더하는 단계가 있으면 기준 속도를 그 느린 단계의 속도로 바꾸고(그 단계보다 빠르지 않은 케이스는 알린다), 한
        속도 시험이 있으면 재료 표에서 쓰지 않는 속도 값을 뺀다. 바꾼 기준 속도를 대신 쓰던 다른 시험에는 재료 표의 값을 제자리에 옮겨
        적는다. 찾지 않는 속도 항 짝은 참고값으로 채운다(`_fixed_rate_pairs`). 다른 계획은 그대로."""
        base, table, stages = self._project.baseline, self._project.baseline.as_dict(), _fit_stages(recipe)
        kinds = {st.test for st in recipe.stages if (k := TEST_KINDS.get(st.test)) is not None and k.rate_by_stage}
        for st in recipe.stages:
            kind, link, out = TEST_KINDS.get(st.test), link_for(st.test), f"{st.id}.{dict(st.outputs).get('lock')}"
            rated = [(i, o) for i, o in enumerate(recipe.stages) if o.test == st.test and o.lock_from == out]
            if kind is None or not kind.rate_by_stage or st.lock_from is not None or not rated:
                continue
            slow = self._stage_cases(st)
            for i, o in rated:
                self._check_faster(o, st, slow, f"stages[{i}].cases", bad, warn)
            found = {} if link is None else link.base_rates(LinkEnv(self._files, self._reg, self._project, self._link_services), slow)
            old = base.as_dict()
            if changed := {k: v for k, v in found.items() if old.get(k) != v}:
                before = ", ".join(dict.fromkeys(f"{old[k]:g}" for k in changed if k in old))
                warn("baseline", (f"{kind.label}: " if len(kinds) > 1 else "") + f"기준 속도를 저속 단계의 {kind.rate_name} "
                     f"{', '.join(dict.fromkeys(f'{v:g}' for v in changed.values()))} /s로 씁니다"
                     + (f"(재료 표의 값 {before} /s 대신)" if before else ""))
                base = base.merged(ParameterSet.of(changed))
        rates = base.as_dict()
        for key, (own, lent) in borrowed_rates(stages, rates, materials).items():
            if rates[lent] == table.get(lent):
                continue
            if lent in table:
                base = base.merged(ParameterSet.of({own: table[lent]}))
            elif searching := [i for i, st in enumerate(recipe.stages) if key in st.material_keys]:
                for i in searching:
                    bad(f"stages[{i}].material_keys", _no_reference_rate(key, own))
            else:
                bad(f"baseline.{own}", _no_reference_rate(key, own, "쓰려면"))
        if gone := unused_rates(stages, base.as_dict(), materials):
            if given := dict.fromkeys(text for k, text in gone.items() if k in table):
                one = one_speed_kinds(stages)
                why = f"{', '.join(k.label for k in one)} 시험은 속도 항 없이 맞추므로" if len(one) < len(kinds) else "한 속도 카드라서"
                warn("baseline", f"{why} 재료 표의 속도 값({', '.join(given)})은 쓰지 않습니다")
            base = ParameterSet(tuple((k, v) for k, v in base.values if k not in gone))
        for key, why in _table_rates(recipe).items():
            if value := base.as_dict().get(key):
                warn("baseline", f"{key}는 찾지 않고 재료 표의 값 {value:g}로 고정되어 카드에 남습니다 — {why}. 이 값을 확인하지 않았으면 재료 "
                                 "표에서 지우세요")
        if fixed := self._fixed_rate_pairs(recipe, set(base.as_dict())):
            for key, (value, label) in fixed.items():
                warn("baseline", f"{key}는 찾지 않고 참고값표 {label}의 추정값 {value:g}로 고정합니다(재료 값이 없어서) — {RATE_WHERE}에 "
                                 "넣으면 그 값을 씁니다")
            base = base.merged(ParameterSet.of({k: v for k, (v, _label) in fixed.items()}))
        return self._project if base is self._project.baseline else replace(self._project, baseline=base)

    def _rate_start(self, key: str, spec: Any, kb: KeyBounds, project: ProjectManifest,
                    default_limit: tuple[float, float] | None, path: str, warn: Callable[[str, str], None]) -> KeyBounds:
        """재료 값과 직접 정한 범위가 없는 속도 항 키의 탐색 범위: 참고값(`rate_starts`)이 있으면 시작값 = 대표값, 범위 = 일반 범위
        (출처 표시 "reference"), 없으면 모델 범위 그대로. 어느 쪽이든 알린다."""
        start = self._rate_starts.get(key)
        if start is None:
            warn(path, f"{key}의 시작값이 비어 있어 모델 범위 전체에서 찾습니다 — {RATE_WHERE}에 시작값(예: {RATE_EXAMPLE})을 넣거나 "
                       "탐색 범위를 직접 정하세요")
            return kb
        typical, lo, hi, label = start
        warn(path, f"{key}의 시작값이 비어 있어 참고값표 {label}의 추정값 {typical:g}(범위 {lo:g} ~ {hi:g})에서 찾습니다 — {RATE_WHERE}에 "
                   "시작값을 넣거나 탐색 범위를 직접 정하면 그 값을 씁니다")
        return replace(key_bounds(spec, typical, (lo, hi), project.limits().get(key), default_limit), source="reference")

    def _check_joint(self, kind: TestKind, stage: StageSpec, cases: Sequence[CaseSpec], path: str,
                     bad: Callable[[str, str], None], warn: Callable[[str, str], None]) -> None:
        """함께 맞춤 단계의 속도 수: 속도가 다른 곡선이 2개 미만이면 오류(한 곡선으로는 정적 값과 속도 항이 서로 메워진다), 찾는 속도
        값이 `joint_rate_count`보다 많으면 경고."""
        n = len(speed_groups(cases, stage.test))
        found = [k for k in stage.material_keys if k.partition(".")[2] in kind.rate_params]
        if n < 2:
            bad(path, f"{', '.join(found)}: 앞 단계 확정값 없이 속도 항을 찾으려면 속도가 다른 곡선이 2개 이상 있어야 합니다 — 한 속도의 "
                      "곡선으로는 항복 응력과 속도 항이 서로 메워집니다. 속도가 다른 케이스를 넣거나, 정적 단계의 확정값을 받게 하거나, "
                      "속도 항을 찾을 변수에서 빼세요")
        elif len({k.partition(".")[2] for k in found}) > (most := joint_rate_count(n, kind)):
            names = ", ".join(kind.rate_labels[kind.rate_params.index(k.partition(".")[2])] for k in found)
            warn(path, f"속도 {n}개의 곡선으로 {names}를 정적 값과 함께 찾습니다 — 값이 서로 메워질 수 있어 속도 값은 {most}개까지 "
                       "권합니다(나머지는 찾을 변수에서 빼면 재료 값으로 고정)")

    def _fixed_rate_pairs(self, recipe: RecipeSpec, given: set[str]) -> dict[str, tuple[float, str]]:
        """찾는 단계가 속도 항 짝(`RATE_KEYS`)의 한쪽만 찾고 다른 쪽이 재료 값에 없을 때 참고값으로 채울 {키: (값, 계열 이름)}(함께
        맞춤의 "속도 2개면 p 고정"). 참고값이 없으면 채우지 않는다 — 짝 검사가 그 키 탓으로 막는다."""
        out: dict[str, tuple[float, str]] = {}
        for st in recipe.stages:
            kind = TEST_KINDS.get(st.test)
            if kind is None or not kind.rate_by_stage:
                continue
            for mat in dict.fromkeys(k.partition(".")[0] for k in st.material_keys if k.partition(".")[2] in RATE_KEYS):
                for name in RATE_KEYS:
                    k = f"{mat}.{name}"
                    if k not in st.material_keys and k not in given and (start := self._rate_starts.get(k)) is not None:
                        out[k] = (start[0], start[3])
        return out

    def _mixed_targets(self, recipe: RecipeSpec, case_ids: Sequence[str]) -> str:
        """계획 케이스의 시편 대상에 압축 시편과 PKG(가져온 상세 모델 포함)가 섞였으면 안내 글(`mixed_package_text`, 4번 탭
        경고·확정 PKG 맞춤과 같은 판정), 아니면 "". 계획 하나는 대상 하나만 해석해 다른 쪽 케이스는 모두 실패한다."""
        want = dict.fromkeys([*(cid for st in recipe.stages for cid in st.cases), *case_ids])
        of = {cid: self._project.package(specimen_package(self._project, c) or "")
              for cid in want if (c := self._project.case(cid)) is not None}
        text = mixed_package_text(p for p in of.values() if p is not None)
        if not text:
            return ""
        spec = ", ".join(cid for cid, p in of.items() if p is not None and is_compression(p))
        other = ", ".join(cid for cid, p in of.items() if p is not None and not is_specimen(p))
        return f"{text} (압축 시편 케이스: {spec} · PKG 케이스: {other})"

    def _stage_cases(self, stage: StageSpec) -> list[CaseSpec]:
        return [c for cid in stage.cases if (c := self._project.case(cid)) is not None and c.test_id == stage.test]

    def _observed(self, cases: Sequence[CaseSpec], refs: Sequence[ArtifactRef]) -> dict[str, CurveSeries]:
        """케이스마다의 시험 곡선. 읽지 못한 데이터는 뺀다(다른 검사가 알린다)."""
        out, have = {}, {ref.path for ref in refs}
        for c in cases:
            if c.dataset_id is None or (rel := dataset_meta_path(c.dataset_id)) not in have:
                continue
            try:
                out[c.case_id] = load_observation(self._files, rel).target
            except MatfitError:
                continue
        return out

    def _check_faster(self, stage: StageSpec, base: StageSpec, slow: Sequence[CaseSpec], path: str,
                      bad: Callable[[str, str], None], warn: Callable[[str, str], None]) -> None:
        """같은 시험의 앞 단계 `base`(케이스 `slow`)의 정적 값에 속도 항을 더하는 단계의 케이스가 그보다 빠른가."""
        groups, every = not_faster(self._stage_cases(stage), slow)
        if not groups:
            return
        have, under = speeds_text(groups), used_speeds(slow, base.test)
        if every:
            bad(path, f"단계 {stage.id}의 속도({have})가 앞 단계 {base.id}의 속도({under})보다 빠르지 않아 속도에 따른 변화를 찾을 수 "
                      f"없습니다 — 속도 항까지를 다시 고르거나, 앞 단계 {base.id}에 가장 느린 속도의 케이스를 넣으세요")
        else:
            warn(path, f"단계 {stage.id}의 케이스 가운데 {have}는 앞 단계 {base.id}의 속도({under})보다 빠르지 않습니다 — 속도 항까지를 "
                       f"다시 고르거나, 앞 단계 {base.id}에 가장 느린 속도의 케이스를 넣고 이 단계에는 더 빠른 케이스만 두세요")

    def compile(self, recipe: RecipeSpec, profile: ExecutionProfile, *, recipe_sha256: str,
                mode: Literal["recipe", "model_only", "verify"] = "recipe",
                case_ids: Sequence[str] = ()) -> RunPlan:
        # 대상이 하나로 정해지지 않아 나머지 검사는 뜻이 없다: PKG 시험·테이프 시험, 압축 시편·PKG(가져온 상세 모델 포함) 케이스
        if mixed := mixed_plan_text(st.test for st in recipe.stages) or self._mixed_targets(recipe, case_ids):
            self.warnings = ()
            raise MatfitError(ErrorCode.INVALID_INPUT, f"계획 파일 {recipe.id} 컴파일 실패: {mixed}",
                              issues=(Issue(ErrorCode.INVALID_INPUT, "stages", mixed),))
        issues: list[Issue] = []
        warnings: list[Issue] = []
        link_snaps: dict[str, dict[SnapshotKey, Any]] = {}     # 연결 종류 → 스냅샷 키 → 플랜에 실을 스냅샷
        link_checked: set[str] = set()

        def bad(path: str, msg: str, code: ErrorCode = ErrorCode.INVALID_INPUT) -> None:
            issues.append(Issue(code, path, msg))

        def warn(path: str, msg: str) -> None:
            w = Issue(ErrorCode.INVALID_INPUT, path, msg, "warning")
            if w not in warnings:
                warnings.append(w)

        def lookup(fn, path: str):  # 카탈로그 조회 오류를 Issue로 모은다
            try:
                return fn()
            except MatfitError as e:
                bad(path, e.message, e.code)
                return None

        reg = self._reg
        pi = recipe.project_inputs
        plugin_refs: set[str] = {profile.solver_ref, pi.material_model}
        if profile.solver_ref not in reg.refs("solver"):
            bad("execution_profile.solver_ref", f"등록되지 않은 솔버: {profile.solver_ref}", ErrorCode.NOT_FOUND)
        if mode == "recipe" and profile.executor == "local_process" and not profile.solver_command:
            bad("execution_profile.solver_command", NO_SOLVER_MSG.format(profile.profile_id))   # 모든 후보가 시작부터 실패한다
        model: MaterialModel | None = None
        if pi.material_model in reg.refs("material"):
            model = reg.get("material", pi.material_model)  # type: ignore[assignment]
        else:
            bad("project_inputs.material_model", f"등록되지 않은 재료 모델: {pi.material_model}",
                ErrorCode.NOT_FOUND)
        package = self._project.package(pi.package)
        if package is None:
            bad("project_inputs.package", f"알 수 없는 패키지: {pi.package}")
        mesh = lookup(lambda: self._catalog.mesh(pi.mesh), "project_inputs.mesh")
        targets = self._targets(package, recipe, case_ids)
        materials = sorted({la.material for p in targets for la in p.layers})
        project = self._with_plan_rates(recipe, materials, bad, warn)
        specs = {s.name: s for s in model.parameters()} if model else {}
        basis = _restrict(self._knowledge, materials)
        origin_of = project.origins()
        mode_of: dict[str, str] = {}
        for p in targets:
            try:
                mode_of.update(effective_material_modes(p, project.material_cards))
            except MatfitError as e:
                for i in e.issues or (Issue(e.code, "package", e.message),):
                    bad(i.path, i.message, i.code)
        modes = tuple(sorted(mode_of.items()))
        base_keys = set(project.baseline.as_dict())
        # 그 모드가 쓰는 파라미터(점착 요소 `coh_*`는 cohesive 재료에만)와 기준값에 있는 키: `coh_*`가 없는 예전 계획의
        # 단위 표·해시 불변. 속도 항(`cs_c`·`cs_p`, 계약 stage29 §17)은 기준값에 있거나, 어느 단계가 찾거나, 받는 프로젝트
        # 확정값 파일에 있을 때만 넣는다(실행이 확정값을 만들 때 찾은 키의 단위를 이 표에서 꺼낸다) — 같은 까닭으로 해시 불변
        rate_used = {k for st in recipe.stages for k in st.material_keys} | _project_lock_keys(self._files, recipe.stages)
        units = tuple(sorted((f"{m}.{n}", s.unit) for m in materials for n, s in specs.items()
                             if (uses_param(mode_of.get(m, "auto"), n) and (n not in RATE_KEYS or f"{m}.{n}" in rate_used))
                             or f"{m}.{n}" in base_keys))
        # 재료카드(단계 18): 프로젝트 사본 확인, 원본 카드는 계획에 싣는다. 원본 카드 재료 → 카드 이름(탐색 금지 안내)
        raw_cards: list[RawMaterialCard] = []
        raw_names: dict[str, str] = {}
        for lk in project.material_cards:
            if lk.material not in materials:
                continue
            try:
                entry, text = (self._card_reader(lk.card_id, lk.sha256) if self._card_reader is not None
                               else read_project_card(self._files, lk.card_id, lk.sha256))
            except MatfitError as e:
                bad(f"material_cards.{lk.material}", e.message, e.code)
                continue
            if lk.kind == "raw":
                raw_cards.append(entry.raw_card(lk.material, text))
                raw_names[lk.material] = entry.name

        def raw_key(k: str) -> str:
            name = raw_names.get(k.partition(".")[0])
            return "" if name is None else f"{k}: 원본 카드 고정({name}) — 탐색·확정값 변수로 쓸 수 없다(연결 해제 후 입력)"
        for mat, md in modes:
            if (md in ("plastic", "plastic_erosion") and f"{mat}.sigma_y" not in base_keys
                    and f"{mat}.swift_k" not in base_keys):
                bad(f"baseline.{mat}.sigma_y",
                    f"재료 모드 {md}에는 baseline {mat}.sigma_y 또는 경화식 계수(swift_k 등)가 필요하다")
            if md == "plastic_erosion" and not any(f"{mat}.{n}" in base_keys for n in EROSION_PARAMS):
                bad(f"baseline.{mat}", f"재료 모드 plastic_erosion에는 baseline 침식 키가 하나 이상 필요하다: "
                                       f"{', '.join(EROSION_PARAMS)}")
        balls = [mat for mat, md in modes if md == BALL_LAYER]
        for mat in balls:
            e = project.baseline.get(f"{mat}.static_e")
            if e is not None and e < MIN_SOLDER_E:
                warn(f"baseline.{mat}.static_e", BALL_SOFT_MSG.format(f"{e:g}"))
        if balls and profile.solver_mode == "gpu":
            warn("execution_profile.solver_mode", BALL_GPU_MSG.format(", ".join(balls)))
        if package is not None and package.balls is not None and profile.solver_mode == "gpu":
            warn("execution_profile.solver_mode", BALL_ARRAY_GPU_MSG)
        # 속도 항 짝의 한쪽만 재료 값에 있고 다른 쪽을 단계가 찾으면(함께 맞춤의 p 고정) 기준값만으로는 짝이 비어도 실행에서는 찬다
        searched_rates = {k for st in recipe.stages for k in st.material_keys if k.partition(".")[2] in RATE_KEYS} \
            if mode == "recipe" else set()
        if model is not None:
            try:
                model.resolve(project.baseline, modes)
            except MatfitError as e:
                for i in e.issues or (Issue(e.code, "baseline", e.message),):
                    if i.message == RATE_PAIR_MSG and any(f"{i.path.partition('.')[0]}.{n}" in searched_rates for n in RATE_KEYS):
                        continue
                    empty = next(filter(None, (_empty_text(p, i.path) for p in targets)), None)
                    bad(f"baseline.{i.path}", empty if empty and i.path not in base_keys else i.message, i.code)

        for metal in dict.fromkeys(p.frame.panel_material for p in targets if p.frame is not None):
            # 값이 하나도 없는 재료는 위의 검사가 넘어간다
            if metal not in raw_names and not any(k.startswith(f"{metal}.") for k in base_keys):
                bad(f"baseline.{metal}", f"창판 재료 {metal}의 탄성계수·푸아송비·밀도 값이 없습니다 — 시편 설계 탭에서 넣으세요")

        def material_fields(rate: str) -> dict[str, dict[str, float]] | None:
            """기준값으로 푼 이 계획의 재료 필드. 풀 수 없으면 None(빠진 값은 위에서 알렸다)."""
            try:
                state = model.resolve(project.baseline, modes, rate) if model is not None else None
            except MatfitError:
                return None
            return None if state is None else {m.material: dict(m.fields) for m in state.materials if m.material in materials}

        scope = CompileScope(LinkEnv(self._files, reg, project, self._link_services), package, mesh, profile,
                             mode, bad, warn, material_fields)

        def resolve_case(cid: str, path: str) -> CaseSpec | None:
            c = project.case(cid)
            if c is None:
                bad(path, f"알 수 없는 케이스: {cid}")
            return c

        def check_case(c: CaseSpec, path: str, test_ref: str | None, rate: str | None = None) -> None:
            if test_ref is not None and c.test_id != test_ref:
                is_, want = (k.label if (k := TEST_KINDS.get(t)) is not None else t for t in (c.test_id, test_ref))
                bad(path, f"케이스 {c.case_id}: {is_} 시험인데 이 단계는 {want} 시험입니다 — 이 케이스를 단계에서 빼거나 단계의 "
                          "시험을 바꾸세요")
            if c.test_id not in reg.refs("test"):
                bad(path, f"등록되지 않은 시험: {c.test_id}", ErrorCode.NOT_FOUND)
                return
            plugin_refs.add(c.test_id)
            link = link_for(c)
            combo = linked_combo(self._files, link, c) if link is not None else None   # 조합 연결(단계 18)
            # 시편 패키지 ≠ 계획 파일의 패키지: 경고만 한다. 3단계는 새 케이스 시편을 첫 PKG로 자동 지정하고 설계안별
            # PKG 레시피가 같은 케이스를 다른 PKG로 돌리므로 오류로 막으면 정상 흐름이 막힌다. 모델을 시험 레시피
            # 스냅샷에서 만드는 케이스(예: chit)는 그 연결의 PKG 형상 검사(check_compile)가 따로 막는다.
            # 조합(<방법>--<PKG>)에 연결된 케이스는 조합 검사가 오류로 막는다(check_combo_compile).
            spec_pkg = next((s.package_id for s in project.specimens if s.specimen_id == c.specimen_id), None)
            if package is not None and spec_pkg is not None and spec_pkg != package.package_id \
                    and not (link is not None and link.builds_model) and combo is None:
                warn(path, f"케이스 {c.case_id}의 시편 {c.specimen_id}는 패키지 {spec_pkg} — 계획 파일의 패키지 "
                           f"{package.package_id}로 해석한다(그 PKG 시험이 맞는지 확인하세요)")
            # 테이프 시편은 한 계획에 여럿일 수 있다(정적 DCB + 고속 프레임): 시험에 맞는지는 케이스의 시편으로 본다
            own = project.package(spec_pkg) if package is not None and tape_material_of(package) and spec_pkg else None
            judged = own if own is not None and tape_material_of(own) else package
            unfit = package_test_issue(judged, c.test_id) if judged is not None else None
            if unfit is not None:
                bad(unfit.path, f"케이스 {c.case_id}({c.test_id}): {unfit.message}")
            if package is not None and package.blocks and (link is None or link.kind not in BLOCK_LINK_KINDS):
                # 다단 블록 PKG는 굽힘(연결 종류 bend)과 CHIT(rig)만 지원(단계 16 PR B): 그 밖(간이 충격 등)은 거절
                bad("package.blocks", f"케이스 {c.case_id}({c.test_id}): {BLOCK_BEND_TESTS_MSG}")
            elif package is not None and package.balls is not None and (link is None or link.kind not in BLOCK_LINK_KINDS):
                bad("package.balls", f"케이스 {c.case_id}({c.test_id}): {BALL_BEND_TESTS_MSG}")
            for i in reg.get("test", c.test_id).validate(c):  # type: ignore[attr-defined]
                bad(f"{path}.{i.path}", i.message, i.code)
            if model is not None and profile.solver_ref in reg.refs("solver"):
                for i in reg.check_combination(profile.solver_ref, c.test_id, pi.material_model):
                    bad(f"{path}.{i.path}", i.message, i.code)
            if link is not None and c.case_id not in link_checked:
                # 시험 레시피 연결 검사(연결 종류별 어댑터: 굽힘 형상·레시피, 시험기 레시피·메쉬 등)
                link_checked.add(c.case_id)
                snap = link.check_compile(replace(scope, rate=rate or material_rate(c.test_id)), c, path)
                if snap is not None and link.plan_field:
                    link_snaps.setdefault(link.kind, {})[snapshot_key(snap)] = snap
                check_combo_compile(scope, link, c, combo, spec_pkg)   # 조합 PKG·조건 일치(단계 18)
                for i in friction_issues(*_friction_of(c, snap), f"cases.{c.case_id}.friction"):
                    if i.severity == "warning":                        # 마찰 경고(단계 18 D2, 오류는 validate·스냅샷)
                        warn(i.path, f"케이스 {c.case_id}: {i.message}")

        virtual_cases: dict[str, None] = {}              # 가상 시험 데이터를 쓰는 케이스(계획에 나온 순서)

        def observation_ref(c: CaseSpec, path: str) -> ArtifactRef | None:
            if c.dataset_id is None or not self._files.exists(dataset_meta_path(c.dataset_id)):
                bad(path, f"케이스 {c.case_id}의 관측 시험 데이터 없음")
                return None
            rel = dataset_meta_path(c.dataset_id)
            data = self._files.read_bytes(rel)
            meta = json.loads(data)
            if meta.get("synthetic"):
                virtual_cases.setdefault(c.case_id)
            qc = meta.get("qc")
            if qc is not None and qc.get("verdict") == "fail":
                bad(path, f"시험 데이터 {c.dataset_id} 장비 QC 실패: {qc.get('reason', '')}")
            link = link_for(c)
            if link is not None and link.auto_velocity:      # 하중을 데이터 끝 변위에서 정하는 연결: 끝이 0 이하면 처음 값이 남는다
                try:
                    curve = load_observation(self._files, rel).target
                    end, peak = float(curve.x[-1]), float(max(curve.y, key=abs))
                except MatfitError as e:
                    bad(path, f"케이스 {c.case_id}의 시험 데이터를 읽지 못했습니다: {e.message}", e.code)
                else:
                    if not end > 0:
                        bad(path, f"케이스 {c.case_id}: 데이터의 끝 변위가 {end:g} mm라 하중을 정할 수 없습니다 — 변위가 0보다 커지게 "
                                  "'3. 시험 케이스·데이터'에서 'x 부호 반전'을 켜고 다시 등록하세요")
                    if peak < 0:                         # 압축을 음수로 적는 장비: 해석 하중은 양수라 비교할 수 없다
                        bad(path, f"케이스 {c.case_id}: 데이터의 하중이 음수라(최대 크기 {peak:g} N) 해석과 비교할 수 없습니다 — 하중이 "
                                  "0보다 커지게 '3. 시험 케이스·데이터'에서 '하중 부호 반전'을 켜고 다시 등록하세요")
            return ArtifactRef(c.dataset_id, rel, "dataset_meta", 1, sha256_bytes(data))

        stages: list[StagePlan] = []
        seen: dict[str, int] = {}
        waves = stage_waves(recipe.stages)
        lock_outputs: dict[str, tuple[int, tuple[str, ...]]] = {}  # "stage.output" → (index, keys)
        fit_case_ids: set[str] = set()
        all_stage_cases: list[str] = []
        for si, st in enumerate(recipe.stages):
            path = f"stages[{si}]"
            if st.id in seen:
                bad(f"{path}.id", f"단계 ID 중복: {st.id}")
            seen[st.id] = si
            if st.test not in reg.refs("test"):
                bad(f"{path}.test", f"등록되지 않은 시험: {st.test}", ErrorCode.NOT_FOUND)
            if st.optimizer.id == REPLAY_REF:
                bad(f"{path}.optimizer.id", f"{REPLAY_REF}은 끝난 실행을 다시 고를 때만 쓰는 탐색 방법입니다 — 다른 탐색 방법을 고르세요")
            elif st.optimizer.id not in reg.refs("optimizer"):
                bad(f"{path}.optimizer.id", f"등록되지 않은 탐색 방법: {st.optimizer.id}", ErrorCode.NOT_FOUND)
            plugin_refs.update({st.test, st.optimizer.id})
            if not st.cases:
                bad(f"{path}.cases", "케이스가 없다")
            cases: list[CaseSpec] = []
            obs: list[ArtifactRef] = []
            for ci, cid in enumerate(st.cases):
                c = resolve_case(cid, f"{path}.cases[{ci}]")
                if c is None:
                    continue
                cases.append(c)
                all_stage_cases.append(cid)
                fit_case_ids.add(cid)
                if c.role == "validation" and mode == "recipe":
                    warn(f"{path}.cases[{ci}]", f"케이스 {cid}는 검증 역할인데 피팅 단계 {st.id}에 들어 있어 피팅에 "
                                                f"쓰인다(3. 시험 케이스·데이터 탭에서 역할을 피팅으로 바꾸거나 단계에서 빼세요)")
                check_case(c, f"{path}.cases[{ci}]", st.test,
                           stage_rate(c.test_id, st.lock_from, st.material_keys) if mode == "recipe" else None)
                if mode == "recipe":
                    ref = observation_ref(c, f"{path}.cases[{ci}]")
                    if ref is not None:
                        obs.append(ref)
            if any(k.test_id == st.test for k in one_speed_kinds(_fit_stages(recipe))) and "," in (speeds := used_speeds(cases, st.test)):
                warn(f"{path}.cases", f"속도가 다른 곡선({speeds})을 속도 항 없이 함께 맞춥니다. 절충한 값이 나오니 한 속도만 고르거나 "
                                      "속도 항까지를 고르세요")
            # Lock 원천
            lock_source: LockSource | None = None
            lock_keys: tuple[str, ...] = ()
            mixed_rate = ""
            if st.lock_from is not None:
                if st.lock_from.startswith("project:"):
                    body = st.lock_from[len("project:"):]
                    rel, _, sha = body.partition("#sha256=")
                    lock_source = LockSource("project", rel, sha)
                    if not self._files.exists(rel):
                        bad(f"{path}.lock_from", f"확정값 파일 없음: {rel}", ErrorCode.NOT_FOUND)
                    else:
                        try:
                            raw = self._files.read_bytes(rel, sha)
                            lock = LockedMaterialSet.from_json(json.loads(raw))
                            lock_keys = lock.keys
                            for k in lock_keys:
                                if raw_key(k):
                                    bad(f"{path}.lock_from", raw_key(k))
                            if model is not None:
                                lock_issues = verify_lock(lock, model, dict(units))
                                for i in lock_issues:
                                    bad(f"{path}.lock_from.{i.path}", i.message, i.code)
                                if not lock_issues:
                                    try:
                                        model.resolve(project.baseline.merged(lock.values), modes)
                                    except MatfitError as e:
                                        for i in e.issues or (Issue(e.code, "lock", e.message),):
                                            bad(f"{path}.lock_from.{i.path}", i.message, i.code)
                        except MatfitError as e:
                            bad(f"{path}.lock_from", e.message, e.code)
                else:
                    src = lock_outputs.get(st.lock_from)
                    if src is None:
                        bad(f"{path}.lock_from", f"선행 단계의 outputs.lock이 아니다: {st.lock_from}")
                    else:
                        lock_keys = src[1]
                        if mixed_rate := _fast_test_lock(st, recipe.stages[src[0]]):
                            bad(f"{path}.lock_from", mixed_rate)
                    lock_source = LockSource("internal", st.lock_from, None)
                for i in check_key_overlap(
                        LockedMaterialSet("", "", "", "", "", "", 0, "", (), lock_keys, ParameterSet(()), ""),
                        st.material_keys):
                    bad(f"{path}.material_keys.{i.path}", i.message, i.code)
            # 탐색 키. 함께 맞춤(`TestKind.rate_base` "joint"): 확정값 없는 단계가 정적 값과 함께 그 시험의 속도 값도 찾는다
            want_role = "dynamic" if st.lock_from is not None else "static"
            test_kind = TEST_KINDS.get(st.test)
            joint = (want_role == "static" and test_kind is not None and test_kind.rate_base == JOINT
                     and test_kind.finds_rates(st.material_keys))
            joint_ok = set(test_kind.rate_params) if joint and test_kind is not None else set()
            lower: list[float] = []
            upper: list[float] = []
            hard_lo: list[float] = []
            hard_hi: list[float] = []
            kunits: list[str] = []
            initial: list[float] = []
            logs: list[bool] = []
            sources: list[str] = []
            kinds: list[str] = []
            limited: list[str] = []
            limit_origins: list[tuple[str, str]] = []
            origins: list[str] = []
            if not st.material_keys:
                bad(f"{path}.material_keys", "탐색 변수가 없다")
            for k in st.material_keys:
                mat, _, name = k.partition(".")
                if raw_key(k):
                    bad(f"{path}.material_keys", raw_key(k))
                    continue
                if mode_of.get(mat) == "elastic":
                    bad(f"{path}.material_keys", f"elastic 모드 재료의 키는 탐색할 수 없다: {k}")
                spec = specs.get(name)
                if model is not None and (spec is None or mat not in materials):
                    bad(f"{path}.material_keys", f"모델 파라미터가 아니다: {k}")
                    continue
                if spec is None:
                    continue
                if (k not in lock_keys and spec.role != want_role and name not in joint_ok
                        and not (want_role == "static" and is_static_strength(
                            mode_of.get(mat, "auto"), name, test_kind.family if test_kind is not None else ""))):
                    bad(f"{path}.material_keys", f"{k}: {_WRONG_ROLE[spec.role]}")
                kb = project.key_bounds(k, spec, basis.limit_for(k) if basis is not None else None)
                if name in RATE_KEYS and k not in base_keys and k not in project.manual_bounds():
                    kb = self._rate_start(k, spec, kb, project, basis.limit_for(k) if basis is not None else None,
                                          f"{path}.material_keys", warn)
                entry = basis.entry(k) if basis is not None else None
                for msg in check_bounds(k, spec, kb, ", ".join(entry.limit_src) if entry is not None else ""):
                    bad(f"{path}.material_keys", msg + _catalog_note(basis, k, kb.limit_origin, msg))
                lo, hi = kb.lower, kb.upper
                lower.append(float(lo))
                upper.append(float(hi))
                x0 = kb.initial if kb.initial is not None else (
                    math.sqrt(lo * hi) if kb.log and lo > 0 else (lo + hi) / 2)
                initial.append(float(min(max(x0, lo), hi)))
                logs.append(kb.log)
                sources.append(kb.source)
                kinds.append(spec.scale_kind)
                # 최적화기가 상자를 옮겨도 넘지 않는 선 = 유효 한계(모델 ∩ 사용자 절대 한계, stage17)
                hard_lo.append(max(model_lower(spec, kb.limit, kb.initial), float(kb.hard_lower)))
                hard_hi.append(min(float(spec.upper), float(kb.hard_upper)))
                limited.append(limit_side(spec, kb))
                limit_origins.append(kb.limit_origin)
                origins.append(origin_of.get(k, ""))
                kunits.append(spec.unit)
            if model is not None and len(lower) == len(st.material_keys):
                base_d = project.baseline.as_dict()
                probe = {k: base_d.get(k, (lo_ + hi_) / 2.0)
                         for k, lo_, hi_ in zip(st.material_keys, lower, upper)}
                for k, why in fit_key_conflicts(model, project.baseline, mode_of, st.material_keys,
                                                probe).items():
                    bad(f"{path}.material_keys", f"{k}: {why} — 이 키를 탐색하면 실행에서 실패하거나 효과가 없다")
            if joint and test_kind is not None:
                self._check_joint(test_kind, st, cases, f"{path}.material_keys", bad, warn)
            slow_unseen = test_kind.slow_base_unseen if test_kind is not None and _slow_base(recipe, st) else ()
            for k in st.material_keys:
                mat, _, name = k.partition(".")
                ref_rates = REFERENCE_RATES.get(name, ())
                if ref_rates and not any(f"{mat}.{r}" in base_keys for r in ref_rates):
                    bad(f"{path}.material_keys", _no_reference_rate(k, f"{mat}.{ref_rates[0]}"))
                elif test_kind is not None and name in slow_unseen:
                    warn(f"{path}.material_keys", f"{k}: {test_kind.slow_base_reason}")
                elif ref_rates and st.test in FRAME_TESTS and k not in {*base_keys, *project.manual_bounds()}:
                    warn(f"{path}.material_keys", f"{k}의 시작값이 비어 있어 모델 범위 전체에서 찾습니다 — 시편 설계 탭의 "
                                                  "[초기값 추정]으로 먼저 넣으세요")
                if test_kind is not None and name in test_kind.unseen_keys:
                    bad(f"{path}.material_keys", f"{k}: {test_kind.unseen_reason}")
            if lock_keys and not mixed_rate and st.test in FRAME_TESTS and (
                    lacking := _unlocked_static(st, lock_keys, project.baseline)):
                warn(f"{path}.lock_from", lacking)
            search = SearchSpace(tuple(st.material_keys), tuple(lower), tuple(upper), tuple(kunits),
                                 tuple(hard_lo), tuple(hard_hi), tuple(initial), tuple(logs), tuple(sources),
                                 tuple(kinds) if any(kinds) else (), tuple(limited) if any(limited) else (),
                                 tuple(limit_origins) if any("catalog" in o for o in limit_origins) else (),
                                 tuple(origins) if any(origins) else ()) \
                if len(lower) == len(st.material_keys) else None
            objective = lookup(lambda: self._catalog.objective(st.objective), f"{path}.objective")
            gate = lookup(lambda: self._catalog.gate(st.gate.profile, st.gate.policy), f"{path}.gate")
            if gate is not None:     # '경고만 하고 계속'이 넘기는 미달 사유는 `check_gate`가 정한다(실제·가상 데이터 같음)
                gate = replace(gate, policy=st.gate.policy)
            goals = test_kind.goals if test_kind is not None else ()
            before_failure = mode == "recipe" and objective is not None and objective.compare_range == "before_failure"
            judged = mode == "recipe" and objective is not None and judges_failure(objective)
            curves = self._observed(cases, obs) if judged or before_failure or (mode == "recipe" and goals) else {}
            told: set[str] = set()                # 아래 경고가 이미 말한 제안(같은 뜻을 두 번 알리지 않는다)
            if judged:
                hint = f". {SLOPE_HINT}" if goals else ""
                used = {f"{m}.{n}" for m in materials for n in EROSION_PARAMS if mode_uses(mode_of.get(m, "auto"), n)}
                if not raw_names and used.isdisjoint(
                        (*base_keys, *lock_keys, *st.material_keys)):
                    warn(f"{path}.material_keys", NO_FAILURE_VALUE_MSG.format(", ".join(materials)) + hint)
                    told.add(FAILURE_NOT_SEARCHED)
                for cid, curve in curves.items():
                    if not detect_failure(curve, objective.failure_rule)[0]:
                        warn(f"{path}.cases", NO_FAILURE_DATA_MSG.format(cid) + hint)
                        told.add(NO_FAILURE_IN_DATA)
            if mode == "recipe" and goals:
                names = None if raw_names else used_material_names(materials, mode_of, (*base_keys, *lock_keys, *st.material_keys))
                for a in advise_before(test_kind, goal_of(goals, st.objective, st.gate.profile), st.material_keys, names, curves):
                    if a.code not in told:
                        warn(f"{path}.objective", a.message)
            if before_failure:
                for k in failure_keys(st.material_keys):      # 다른 모델은 전에 받던 계획이라 알리기만 한다
                    tell = bad if mode_of.get(k.partition(".")[0]) == BRITTLE else warn
                    tell(f"{path}.material_keys", f"{k}: {FAILURE_OFF_MSG}")
                cases = [c if (seen_curve := curves.get(c.case_id)) is None else
                         end_at_failure(c, seen_curve, objective.failure_rule.drop_fraction) for c in cases]
                for card in raw_cards:
                    if "*MAT_ADD_EROSION" in card.text.upper():
                        warn(f"{path}.objective", RAW_EROSION_MSG.format(card.material))
            lock_output = dict(st.outputs).get("lock")
            if st.lock_confirmation not in ("auto", "manual"):
                bad(f"{path}.lock_confirmation", f"알 수 없는 결과 확정 방식: {st.lock_confirmation!r}")
            elif st.lock_confirmation == "manual" and lock_output is None:
                bad(f"{path}.lock_confirmation", "검토 후 확정(manual)에는 넘길 값 이름(outputs.lock)이 필요하다")
            if lock_output is not None:
                lock_outputs[f"{st.id}.{lock_output}"] = (si, tuple(st.material_keys))
            batch = st.optimizer.batch_size or profile.max_parallel_jobs
            stages.append(StagePlan(
                stage_id=st.id, index=si, kind="fit", test_id=st.test, cases=tuple(cases),
                observations=tuple(obs), search=search, optimizer_ref=st.optimizer.id,
                max_evaluations=st.optimizer.max_evaluations, batch_size=max(1, int(batch)),
                seed=derive_seed(recipe.seed, st.id), objective=objective, gate=gate,
                lock_output=lock_output, lock_source=lock_source, result_dir=f"results/stage{si + 1}",
                wave=waves[si], lock_confirmation=st.lock_confirmation,
                fill_slots=st.optimizer.batch_size is None, no_failure=before_failure,
            ))
        # Wave 검사: 같은 Wave 안 Lock 참조·탐색 키 겹침 금지
        for si, st in enumerate(recipe.stages):
            path = f"stages[{si}]"
            if si == 0 and st.parallel:
                bad(f"{path}.parallel", "첫 단계는 parallel일 수 없다")
            if st.lock_from is not None and not st.lock_from.startswith("project:"):
                src_id = st.lock_from.partition(".")[0]
                src_i = seen.get(src_id)
                if src_i is not None and src_i < si and waves[src_i] == waves[si]:
                    bad(f"{path}.lock_from", f"같은 실행 차례의 단계 확정값은 참조할 수 없다: {st.lock_from}")
            if rivals := ", ".join(_static_rivals(recipe, st)):
                bad(f"{path}.material_keys", f"정적 단계 {rivals}도 같은 값을 찾습니다 — 한 속도 카드로 하려면 그 단계를 지우고, 속도 "
                                             f"항까지 하려면 앞 단계 확정값으로 {rivals}를 고르세요")
            for sj in range(si):
                if waves[sj] != waves[si]:
                    continue
                common = sorted(set(recipe.stages[sj].material_keys) & set(st.material_keys))
                if common:
                    bad(f"{path}.material_keys",
                        f"같은 실행 차례의 단계 {recipe.stages[sj].id}와 탐색 변수 겹침: {', '.join(common)}")

        # 독립 검증
        comparison_sets: list[ComparisonSet] = []
        validation_required = False
        if recipe.validation is not None and mode == "recipe":
            v = recipe.validation
            validation_required = v.required_for_release
            vp = lookup(lambda: self._catalog.validation(v.profile), "validation.profile")
            vcases: list[CaseSpec] = []
            vobs: list[ArtifactRef] = []
            for si, set_id in enumerate(v.comparison_sets):
                members = [c for c in project.cases if c.comparison_group == set_id]
                if not members:
                    bad(f"validation.comparison_sets[{si}]", f"비교 세트 케이스 없음: {set_id}")
                for c in members:
                    if c.case_id in fit_case_ids:
                        bad(f"validation.comparison_sets[{si}]", f"검증 케이스가 피팅 케이스와 겹침: {c.case_id}")
                    check_case(c, f"validation.{set_id}.{c.case_id}", None)
                    ref = observation_ref(c, f"validation.{set_id}.{c.case_id}")
                    if ref is not None and c not in vcases:
                        vcases.append(c)
                        vobs.append(ref)
                if vp is not None:
                    comparison_sets.append(ComparisonSet(
                        set_id=set_id, condition_id=set_id, metric=vp.metric, better=vp.better,
                        entries=tuple(RankEntry(c.specimen_id, None, None) for c in members),
                        tie_tolerance=vp.tie_tolerance))
            if vcases:
                stages.append(StagePlan(
                    stage_id=VALIDATION_STAGE_ID, index=len(stages), kind="validate",
                    test_id=vcases[0].test_id, cases=tuple(vcases), observations=tuple(vobs),
                    search=None, optimizer_ref=None, max_evaluations=1, batch_size=1,
                    seed=derive_seed(recipe.seed, VALIDATION_STAGE_ID), objective=None, gate=None,
                    lock_output=None, lock_source=None, result_dir="results/validation",
                    wave=(waves[-1] + 1) if waves else 0))

        elif mode == "recipe":
            # 레시피에 validation이 없으면 케이스 역할로 검증 단계를 만든다: 피팅 Stage 시험의 검증 역할 케이스(피팅
            # Stage에 들지 않은 것)를 최종(최적·Lock) 파라미터로 한 번씩 풀어 시험 종류별 지표로 순위를 비교한다.
            fit_tests = list(dict.fromkeys(st.test for st in recipe.stages))
            vcases = []
            vobs = []
            for c in project.cases:
                if c.role != "validation" or c.test_id not in fit_tests or c.case_id in fit_case_ids:
                    continue
                vpath = f"validation.{c.case_id}"
                before = len(issues)
                check_case(c, vpath, None)
                ref = observation_ref(c, vpath)
                if len(issues) > before:          # 검증 케이스 문제는 피팅 실행을 막지 않는다: 경고로 돌리고 뺀다
                    why = "; ".join(i.message for i in issues[before:])
                    del issues[before:]
                    warn(vpath, f"검증 케이스 {c.case_id}는 검증 단계에서 뺐다: {why}")
                    continue
                vcases.append(c)
                vobs.append(ref)
            groups: dict[tuple[str, str], list[CaseSpec]] = {}     # (시험, 그 안에서 견줄 수 있는 묶음) → 케이스
            for c in sorted(vcases, key=lambda c: fit_tests.index(c.test_id)):
                link = link_for(c)
                snap = None if link is None else link_snaps.get(link.kind, {}).get(link.linked(c) or ("", ""))
                group = link.rank_group(snap) if link is not None and snap is not None else ""
                groups.setdefault((c.test_id, group), []).append(c)
            for (test, group), members in groups.items():
                comparison_sets.append(ComparisonSet(
                    set_id=f"{ROLE_SET_PREFIX}{test}" + (f"/{group}" if group else ""), condition_id=test,
                    metric=TEST_KINDS.resolve(test).role_metric, better="higher",
                    entries=tuple(RankEntry(c.case_id, None, None) for c in members), tie_tolerance=0.03))
            if vcases:
                stages.append(StagePlan(
                    stage_id=VALIDATION_STAGE_ID, index=len(stages), kind="validate",
                    test_id=vcases[0].test_id, cases=tuple(vcases), observations=tuple(vobs),
                    search=None, optimizer_ref=None, max_evaluations=1, batch_size=1,
                    seed=derive_seed(recipe.seed, VALIDATION_STAGE_ID), objective=None, gate=None,
                    lock_output=None, lock_source=None, result_dir="results/validation",
                    wave=(waves[-1] + 1) if waves else 0))

        if mode in ("model_only", "verify"):           # verify: 케이스마다 모델 행(관측·검증 행 없음, 단계 19)
            wanted = list(case_ids) if case_ids else list(dict.fromkeys(all_stage_cases))
            model_rows: list[StagePlan] = []
            for ci, cid in enumerate(wanted):
                c = resolve_case(cid, f"case_ids[{ci}]")
                if c is None:
                    continue
                if case_ids:
                    check_case(c, f"case_ids[{ci}]", None)
                model_rows.append(StagePlan(
                    stage_id=f"model-{cid}", index=ci, kind="model", test_id=c.test_id, cases=(c,),
                    observations=(), search=None, optimizer_ref=None, max_evaluations=0, batch_size=1,
                    seed=derive_seed(recipe.seed, f"model-{cid}"), objective=None, gate=None,
                    lock_output=None, lock_source=None, result_dir="models", wave=ci))
            stages = model_rows

        if basis is not None and mode == "recipe":
            searched = {k for st in recipe.stages for k in st.material_keys}
            for k in _baseline_out_of_limit(basis, project.baseline.as_dict(), materials, searched):
                warn(f"knowledge.{k}", BASELINE_OUT_OF_LIMIT)
        if virtual_cases and not profile.synthetic_allowed:
            warn("execution_profile", example_mark.compile_warning(tuple(virtual_cases), profile.profile_id))
        self.warnings = tuple(warnings)
        if issues:
            raise MatfitError(_single_code(issues), f"계획 파일 {recipe.id} 컴파일 실패 ({len(issues)}건)",
                              issues=tuple(issues))
        snapshots: dict[str, tuple[Any, ...]] = {}       # RunPlan 칸 → 쓰는 케이스의 스냅샷(`plan_order`)
        for link in RECIPE_LINKS.all():
            if link.plan_field:
                used = {link.linked(c) or ("", "") for st in stages for c in st.cases if link.handles(c)}
                snapshots[link.plan_field] = plan_order(link_snaps.get(link.kind, {}), used)
        return RunPlan(
            mode=mode, recipe_id=recipe.id, recipe_revision=recipe.revision, recipe_sha256=recipe_sha256,
            seed=recipe.seed, profile=profile, package=package, mesh=mesh,  # type: ignore[arg-type]
            material_model_ref=pi.material_model, baseline=project.baseline, units=units,
            stages=tuple(stages), comparison_sets=tuple(comparison_sets),
            validation_required=validation_required, publish=recipe.publish,
            plugin_refs=tuple(sorted(plugin_refs)), app_build=APP_BUILD, material_modes=modes,
            raw_cards=tuple(sorted(raw_cards, key=lambda c: c.material)),
            knowledge=basis if mode == "recipe" else None,
            **snapshots,  # type: ignore[arg-type]
        )
