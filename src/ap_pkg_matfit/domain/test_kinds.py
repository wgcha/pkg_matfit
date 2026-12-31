"""시험 종류 설명서(TestKind)와 카탈로그: 시험 하나가 화면·서비스·솔버 목록에 나타나는 데 필요한 데이터를 한곳에 둔다.

시험 플러그인(`TestDefinition`)은 검증·셋업·지표를, 설명서는 "어디에 어떤 이름으로 보이고 무엇이 기본값인가"를 가진다.
3번 시험 목록, 4번 시험 콤보·기본 목적함수, 2번 모델 하위 탭·[+ 시험] 메뉴, 지그·하중 편집기, 솔버 지원 목록,
종료 시간 공식은 시험 ID로 분기하지 않고 이 카탈로그를 읽는다. 새 시험은 `BUILTIN_TEST_KINDS`에 설명서 하나를 더하고
(또는 `TEST_KINDS.register`) 시험 플러그인을 bootstrap에 등록한다. 계약: docs/contracts/test-kind.md
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Literal

from .curves import ABSORBED_ENERGY
from .errors import ErrorCode, MatfitError
from .fit_goals import BEND_GOALS, FitGoal

# 종료 시간 공식: (x_first, x_last, velocity_mm_s, initial_gap_mm) -> 해석 종료 시간 [s]
EndTimeRule = Callable[[float, float, float, float], float]

_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+@[0-9]+$")


def end_time_by_displacement(x_first: float, x_last: float, velocity_mm_s: float, initial_gap_mm: float) -> float:
    """준정적 시험(x = 변위 mm): x_last / v."""
    return x_last / velocity_mm_s


# 충격 시험 해석 창 배율(이슈 88): 시험 데이터는 트리거 뒤 펄스만 잘려 있고, 해석 센서 하중은 팁 간극 비행 + 시험기
# 전달 지연 뒤에 시작한다. 지연을 모르므로 시험 길이의 1.5배를 해석해 펄스가 끝까지 나오게 한다(잘리면 평가에
# sim_pulse_incomplete가 남는다 → 종료 시간을 직접 늘린다).
IMPACT_WINDOW_FACTOR = 1.5


def end_time_by_duration(x_first: float, x_last: float, velocity_mm_s: float, initial_gap_mm: float) -> float:
    """충격 시험(x = 시간 s): 1.5 × (x_last − x_first) + gap / v."""
    return IMPACT_WINDOW_FACTOR * (x_last - x_first) + initial_gap_mm / velocity_mm_s


@dataclass(frozen=True, slots=True)
class TestKind:
    """시험 종류 하나의 설명서. 시험 플러그인의 `test_ref`와 `test_id`가 같다."""
    __test__ = False                                  # pytest 수집 대상 아님

    test_id: str                                      # `<계열>.<이름>@<버전>`
    label: str                                        # 표시 이름(3번 케이스 표·추가 콤보)
    model_tab: str                                    # 2. 모델 하위 탭 키(여러 시험이 한 탭을 나눠 쓸 수 있다)
    model_tab_label: str                              # 그 탭 이름(탭 제목·[+ 시험] 메뉴)
    jig_kind: str                                     # `JigProfile.kind`
    default_jig: str                                  # 새 케이스 지그 프로필 ID
    x_axis: Literal["displacement", "time"]           # 시험 곡선 x 종류(데이터 등록 기본·종료 시간 검사)
    rate: Literal["static", "dynamic"]                # 재료 속도 구분(static_e/dynamic_e)·피팅 키 경고 규칙·충격체 허용
    load_defaults: tuple[tuple[str, float], ...]      # 새 케이스 `load` 초깃값(키 정렬)
    end_time: EndTimeRule                             # 종료 시간 공식(`auto_end_time_s`)
    curve_label: str                                  # 진행 그림 Stage 부제(예: "굽힘 F–δ")
    fit_keys: tuple[tuple[str, ...], tuple[str, ...]]  # 피팅 키 기본 체크 제안: (항상, 기준값이 있으면)
    objective: str                                    # 4번 새 Stage 목적함수 기본
    gate_profile: str                                 # 4번 새 Stage 게이트 프로필 기본
    role_metric: str                                  # 역할 기반 검증(role.<test_id>) 비교 지표
    input_panel: str = "jig"                          # 2단계 입력 화면: "jig" = 공용 지그·하중 편집기, 그 밖 = 전용 패널
    jig_title: str = ""                               # 공용 지그 편집기 묶음 제목(빈 문자열 = 지그 칸 없음)
    jig_fields: tuple[tuple[str, str], ...] = ()      # 공용 지그 편집기 칸: (덮어쓰기 키, 라벨)
    placement: bool = False                           # 굽힘선·스팬 이동(bend_line·span_offset_mm) 허용
    elastic_jig: bool = False                         # 지그 탄성 재질(support/punch_material) 허용
    impactor: bool = False                            # 충격체 재질 편집 칸
    legacy: bool = False                              # 예전 프로젝트용: 읽기·실행은 그대로, 새 프로젝트·[+ 시험]에서 숨김
    recipe_link: str | None = None                    # 시험 레시피 연결 종류("bend"|"rig"|"tape"|"tape_impact"|"tape_shear"|"compression"): application/recipe_links 어댑터
    mass_scaling: bool = False                        # 케이스 하중 `dt2ms`(Time step, *CONTROL_TIMESTEP DT2MS)를 덱에 반영
    data_note: str = ""                               # 3번 데이터 등록 자리의 한 줄 안내(빈 글 = 안내 없음)
    rate_by_stage: bool = False                       # 앞 단계 확정값이 없는 피팅 단계는 "static"으로 푼다(stage_rate)
    impact_record: bool = False                       # 데이터를 등록할 때 충격 기록으로 정리하고 검사한다(`domain/impact_record`), 점은 줄이지 않는다
    lowpass_hz: float = 0.0                           # 목적함수가 데이터를 거르는 주파수(0 = 거르지 않음). 충격 기록을 검사할 때 쓴다
    toe: bool = False                                 # 데이터를 등록할 때 처음 휜 구간을 찾아 없앨 수 있다(`domain/toe`)
    unseen_keys: tuple[str, ...] = ()                 # 이 시험의 곡선에 나타나지 않아 찾을 수 없는 재료 값(후보로 고르면 컴파일 오류)
    unseen_reason: str = ""                           # 그 까닭과 고치는 방법(사용자 글)
    rate_params: tuple[str, ...] = ()                 # rate_by_stage: 속도에 따른 변화를 적는 재료 값. 한 속도 카드는 이 값을 쓰지 않는다
    rate_labels: tuple[str, ...] = ()                 # rate_params의 이름(사용자 글, 같은 순서)
    speed_values: tuple[str, str] = ("", "")          # rate_by_stage: 속도 고르기의 설명에 적는 (한 속도에서 정하는 것, 속도 항까지에서 더 찾는 것)
    rate_name: str = ""                               # rate_by_stage: 기준 속도와 견주는, 재료가 변형하는 속도의 이름(사용자 글)
    # rate_by_stage: 같은 계열 정적 시험의 데이터가 없을 때 "속도 항까지"를 만드는 방식. "slowest" = 가장 느린 속도의 단계가 바탕이고
    # 뒤 단계가 그 확정값을 받아 속도 항만 찾는다(기준 속도에서 속도 항이 0인 식). "joint" = 한 단계가 모든 속도의 곡선으로 정적 이름
    # 값과 속도 항을 함께 찾는다(어느 속도에서도 강도를 올리는 식이라 가장 느린 곡선에도 속도 효과가 섞인다)
    rate_base: Literal["slowest", "joint"] = "slowest"
    # rate_by_stage: 바탕이 정적 시험이 아니라 이 시험의 느린 단계일 때 찾을 수 없는 속도 값과 그 까닭(사용자 글)
    slow_base_unseen: tuple[str, ...] = ()
    slow_base_reason: str = ""
    # 6번 결과 탭 지표 카드(시험 플러그인이 재는 지표 가운데). 빈 튜플 = 곡선 x 축으로 정한다(`run_data.card_metrics`): 시간이면
    # 최대 충격력·충격량·접촉 시간, 변위면 5대 지표. 파괴 지표 대신 흡수 에너지를 재는 시험(테이프 정적·준정적 압축)이 채운다
    kpi_metrics: tuple[str, ...] = ()
    start_estimate: bool = False                      # 시편 설계 탭의 [초기값 추정]으로 곡선에서 시작값을 어림한다(테이프 정적·고속·고속 전단)
    # 방법 화면 [하중 추가]가 짓는 새 케이스 ID의 방식 기호(연결의 `new_case_id == "target_tag"`일 때: `<시편>_<기호><번호>`, 예: 압축
    # 준정적 cyl_s1·충격 cyl_i1). 빈 글 = 기호 없이 `<시편>_<번호>`
    case_tag: str = ""
    # [+ 시험]으로 추가할 때 쓸 시편이 하나도 없으면 함께 만드는 처음 시편의 이름(`application/first_specimens.FIRST`). 같은 탭의
    # 시험들은 합쳐서 본다. 빈 튜플 = 만들지 않음
    first_specimens: tuple[str, ...] = ("pkg",)
    # [+ 시험]으로 추가할 때 이 연결의 시험 레시피가 하나도 없으면 함께 만드는 기본 시험 레시피의 ID(내장 라이브러리
    # `resources/test_recipes/builtin.yaml`). 탭마다 하나만 적는다. 빈 글 = 만들지 않음
    first_recipe: str = ""
    # 시험 데이터의 하중 최고점 뒤 급락을 시편 파손으로 읽어 3번 데이터 미리보기·등록 글에 보이는가(굽힘 등). 파손이 없는 시험(압축:
    # 충격의 하중 최고점은 위 평판이 되튀기 시작한 곳)은 끈다
    shows_failure: bool = True
    # 재는 하중이 곧 소재에 가해진 하중인가(누르개가 시편을 직접 누르는 시험). 시험기를 지나 센서에 닿는 시험은 끈다: 리포트의
    # '소재에 가해진 하중'이 시편에 닿은 면의 접촉력을 따로 읽어 센서 하중과 나란히 보인다(계약 stage33-specimen-load)
    load_at_specimen: bool = True
    # 4번 탭에서 고르는 '맞출 목표'(목적함수와 합격 기준의 짝, 계약 stage38-bend-goals). 빈 튜플 = 고르지 않는다: `objective`·
    # `gate_profile`만 쓴다. 있으면 `objective`·`gate_profile`과 같은 짝이 하나 들어 있어야 한다
    goals: tuple[FitGoal, ...] = ()

    @property
    def family(self) -> str:
        """시험 계열(ID의 첫 마디, 예: bending·impact)."""
        return self.test_id.partition(".")[0]

    def finds_rates(self, keys: Iterable[str]) -> bool:
        """찾는 키(`<재료>.<이름>`) 가운데 이 시험의 속도 값(`rate_params`)이 있는가."""
        return any(str(k).partition(".")[2] in self.rate_params for k in keys)


class TestKindCatalog:
    """등록 순서를 지키는 TestKind 목록. 같은 설명서를 다시 등록하면 무시, 다른 설명서로 같은 ID면 충돌."""
    __test__ = False

    def __init__(self, kinds: tuple[TestKind, ...] = ()) -> None:
        self._kinds: dict[str, TestKind] = {}
        for k in kinds:
            self.register(k)

    def register(self, kind: TestKind) -> None:
        if not isinstance(kind, TestKind):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"TestKind가 아니다: {kind!r}")
        if not _ID_RE.fullmatch(kind.test_id):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"시험 ID 형식 오류: {kind.test_id!r}")
        old = self._kinds.get(kind.test_id)
        if old is not None and old != kind:
            raise MatfitError(ErrorCode.REGISTRY_CONFLICT, f"이미 다른 설명서로 등록된 시험: {kind.test_id}")
        self._kinds[kind.test_id] = kind

    def unregister(self, test_id: str) -> None:
        """등록을 지운다(시험·확장용). 없으면 아무것도 하지 않는다."""
        self._kinds.pop(test_id, None)

    def all(self, include_legacy: bool = True) -> tuple[TestKind, ...]:
        return tuple(k for k in self._kinds.values() if include_legacy or not k.legacy)

    def ids(self, include_legacy: bool = True) -> tuple[str, ...]:
        return tuple(k.test_id for k in self.all(include_legacy))

    def get(self, test_id: str) -> TestKind | None:
        return self._kinds.get(test_id)

    def require(self, test_id: str) -> TestKind:
        k = self._kinds.get(test_id)
        if k is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"등록되지 않은 시험 종류: {test_id!r}")
        return k

    def match(self, test_id: str) -> TestKind | None:
        """정확히 같은 ID, 없으면 같은 계열(`<계열>` 또는 `<계열>.…`)의 첫 설명서, 그것도 없으면 None."""
        k = self._kinds.get(test_id)
        if k is not None:
            return k
        return next((k for k in self._kinds.values()
                     if test_id == k.family or test_id.startswith(k.family + ".")), None)

    def resolve(self, test_id: str) -> TestKind:
        """`match`, 없으면 첫 등록 설명서(기본 시험)."""
        k = self.match(test_id)
        if k is not None:
            return k
        if not self._kinds:
            raise MatfitError(ErrorCode.NOT_FOUND, "등록된 시험 종류가 없다")
        return next(iter(self._kinds.values()))

    def by_jig_kind(self, jig_kind: str) -> TestKind | None:
        return next((k for k in self._kinds.values() if k.jig_kind == jig_kind), None)

    def model_tabs(self, include_legacy: bool = False) -> tuple[tuple[str, str], ...]:
        """2. 모델 하위 탭 (키, 이름), 첫 등장 순서. 이름은 그 탭의 첫 설명서에서."""
        out: dict[str, str] = {}
        for k in self.all(include_legacy):
            out.setdefault(k.model_tab, k.model_tab_label)
        return tuple(out.items())

    def model_tab_of(self, test_id: str) -> str | None:
        """시험 ID(또는 같은 계열) → 모델 하위 탭 키. 모르는 시험이면 None."""
        k = self.match(test_id)
        return k.model_tab if k is not None else None

    def first_recipe(self, model_tab: str) -> TestKind | None:
        """그 모델 하위 탭을 추가할 때 함께 만들 시험 레시피(`TestKind.first_recipe`)를 적은 설명서. 없으면 None."""
        return next((k for k in self.all(False) if k.model_tab == model_tab and k.first_recipe), None)

    def input_panel(self, test_id: str) -> str:
        """케이스의 2단계 입력(지그·하중)을 가진 화면. 모르는 시험은 공용 편집기("jig")."""
        k = self._kinds.get(test_id)
        return k.input_panel if k is not None else "jig"


# ---------------------------------------------------------------- 기본 시험

_BEND_LOADS = (("end_time", 0.015), ("velocity", 100.0))
_STATIC_KEYS = (("static_e",), ("sigma_y", "etan"))
_DYNAMIC_KEYS = (("dynamic_e",), ("tens_stress", "tens_strain", "comp_pressure", "comp_strain"))
_BENDING_TAB = ("bending", "3점굽힘")
_ENERGY_CARDS = ("stiffness", "max_load", ABSORBED_ENERGY)     # 파괴 지표가 없는 변위 시험의 결과 카드
_IMPACT_TAB = ("impact", "소형충격")              # 소형충격 탭 = CHIT(예전 impact.compact@1 포함)

THREE_POINT = TestKind(
    test_id="bending.3point@1", label="3점 굽힘", model_tab=_BENDING_TAB[0], model_tab_label=_BENDING_TAB[1],
    jig_kind="three_point", default_jig="jig.3pt.std@1", x_axis="displacement", rate="static",
    load_defaults=_BEND_LOADS, end_time=end_time_by_displacement, curve_label="굽힘 F–δ", fit_keys=_STATIC_KEYS,
    objective="bending_stiffness_v1", gate_profile="bending_qualification_v1", role_metric="max_load",
    jig_title="3점 굽힘 지그",
    jig_fields=(("support_span_mm", "지지 스팬 [mm]"), ("support_radius_mm", "지지 R [mm]"),
                ("punch_radius_mm", "가압 R [mm]"), ("jig_length_mm", "지그 길이 [mm]")),
    placement=True, elastic_jig=True, recipe_link="bend", mass_scaling=True, first_recipe="bend3_std", goals=BEND_GOALS, toe=True,
)

FOUR_POINT = TestKind(
    test_id="bending.4point@1", label="4점 굽힘", model_tab=_BENDING_TAB[0], model_tab_label=_BENDING_TAB[1],
    jig_kind="four_point", default_jig="jig.4pt.std@1", x_axis="displacement", rate="static",
    load_defaults=_BEND_LOADS, end_time=end_time_by_displacement, curve_label="굽힘 F–δ", fit_keys=_STATIC_KEYS,
    objective="bending_stiffness_v1", gate_profile="bending_qualification_v1", role_metric="max_load",
    jig_title="4점 굽힘 지그",
    jig_fields=(("support_span_mm", "지지 스팬 [mm]"), ("load_span_mm", "가압 스팬 [mm]"),
                ("support_radius_mm", "지지 R [mm]"), ("punch_radius_mm", "가압 R [mm]"),
                ("jig_length_mm", "지그 길이 [mm]")),
    recipe_link="bend", mass_scaling=True, goals=BEND_GOALS, toe=True,
)

COMPACT_IMPACT = TestKind(
    test_id="impact.compact@1", label="소형 충격", model_tab=_IMPACT_TAB[0], model_tab_label=_IMPACT_TAB[1],
    jig_kind="compact_impact", default_jig="jig.impact.std@1", x_axis="time", rate="dynamic",
    load_defaults=(("end_time", 0.001), ("mass", 1e-5), ("velocity", 1000.0)), end_time=end_time_by_duration,
    curve_label="충격 F–t", fit_keys=_DYNAMIC_KEYS,
    objective="impact_curve_damage_v2", gate_profile="impact_qualification_v1", role_metric="peak_force",
    jig_title="소형 충격 지그·충격체",
    jig_fields=(("punch_radius_mm", "충격체 반경 R [mm]"), ("support_span_mm", "지지 스팬 [mm]"),
                ("support_radius_mm", "지지 R [mm]")),
    impactor=True, legacy=True, mass_scaling=True,
)

CHIT_IMPACT = TestKind(
    test_id="impact.chit@1", label="CHIT 충격", model_tab=_IMPACT_TAB[0], model_tab_label=_IMPACT_TAB[1],
    jig_kind="chit_impact", default_jig="jig.chit@1", x_axis="time", rate="dynamic",
    load_defaults=(("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0)), end_time=end_time_by_duration,
    curve_label="충격 F–t", fit_keys=_DYNAMIC_KEYS,
    objective="impact_curve_damage_v2", gate_profile="impact_qualification_v1", role_metric="peak_force",
    input_panel="chit",                               # 지그·팁 치수·하중은 시험기(CHIT) 패널·시험 레시피가 가진다
    recipe_link="rig", mass_scaling=True,             # Time step = 시험기 .k *CONTROL_TIMESTEP의 DT2MS 칸을 덮어씀
    first_recipe="comp_rear", load_at_specimen=False,
)

# 압축 정적(단계 29 C1, C3에서 BUILTIN_TEST_KINDS에 넣음). 하중 `mass`(위 평판 질량 t)는 기본값이 없다: 비우면 위 평판은 강
# 밀도다. 같은 압축 탭의 충격 압축과 나란히 서므로 표시 이름은 "준정적 압축"이다(탭 이름은 "압축").
COMPRESSION_STATIC = TestKind(
    test_id="compression.static@1", label="준정적 압축", model_tab="compression", model_tab_label="압축",
    jig_kind="compression_platen", default_jig="jig.compression.std@1", x_axis="displacement", rate="static",
    load_defaults=(("end_time", 0.03), ("velocity", 100.0)), end_time=end_time_by_displacement,
    curve_label="압축 F–δ", fit_keys=_STATIC_KEYS,
    objective="compression_curve_v1", gate_profile="compression_qualification_v1", role_metric="max_load",
    input_panel="compression", recipe_link="compression", mass_scaling=True, kpi_metrics=_ENERGY_CARDS, case_tag="s",
    shows_failure=False, first_specimens=("cylinder",), first_recipe="compression_std",
    data_note="하중은 아래 평판(로드셀) 값, 변위는 위 평판이 내려온 거리입니다. 장비가 휜 양이 섞이면 처음 기울기(탄성계수)가 "
              "작게 나옵니다",
)

# 충격 압축(단계 29 C1b, 계약 stage29-compression §16·§17). 같은 압축 탭·같은 시험 레시피(시편 × 방법 확정본)를 쓰고 케이스마다
# 준정적과 고른다. 위 평판(질량 m 필수)이 닿는 속도 v₀로 누르며 느려지다 되튄다. 지그 종류가 다른 까닭: 지그 종류로 설명서를 찾는
# 곳(종료 시간 식·Mock 출력)이 첫 설명서를 돌려준다. 속도 고르기는 테이프 고속과 같다(§17): 기본은 한 속도의 곡선으로 그 속도의
# 카드(σy·Etan, 속도 항 없음)를 정하고, 속도가 다른 곡선이 2개 이상이면 "속도 항까지"(Cowper–Symonds C·p)를 고를 수 있다. 바탕은
# 준정적 압축 단계이고, 준정적 곡선이 없으면 한 단계가 모든 속도로 σy·Etan·C(속도 3개 이상이면 p도)를 함께 찾는다(`rate_base`).
_IMPACT_COMPRESSION_KEYS: tuple[tuple[str, ...], tuple[str, ...]] = (("sigma_y", "etan", "cs_c", "cs_p"), ())
COMPRESSION_IMPACT = TestKind(
    test_id="compression.impact@1", label="충격 압축", model_tab="compression", model_tab_label="압축",
    jig_kind="compression_impact", default_jig="jig.compression.impact@1", x_axis="time", rate="dynamic",
    load_defaults=(("end_time", 1.5e-3), ("mass", 5.0e-3), ("velocity", 5000.0)), end_time=end_time_by_duration,
    curve_label="충격 압축 F–t", fit_keys=_IMPACT_COMPRESSION_KEYS,
    objective="compression_impact_v1", gate_profile="compression_impact_qualification_v1", role_metric="peak_force",
    input_panel="compression", recipe_link="compression", mass_scaling=True,
    data_note="하중은 아래 평판(하중계) 값, 가로축은 시간입니다. 첫 충격이 끝난 곳까지만 자른 곡선을 넣으세요(되튄 위 평판이 "
              "다시 떨어져 부딪힌 하중은 빼세요). 질량과 닿는 순간의 속도는 시험의 실제 값을 넣으세요",
    rate_by_stage=True, rate_params=("cs_c", "cs_p"), rate_labels=("속도 항 C", "속도 항 p"),
    speed_values=("항복 응력·경화 기울기(σy·Etan)", "속도 항 C·p"), rate_name="변형률 속도", rate_base="joint", case_tag="i",
    shows_failure=False, first_specimens=("cylinder",), load_at_specimen=False,
)

# 테이프 정적(단계 27c). 종료 시간은 연결 어댑터가 시편·지그의 진동 주기로 정한다(`RecipeLink.auto_load`): `end_time` 식은
# 필수 칸이라 채울 뿐이다.
TAPE_STATIC = TestKind(
    test_id="tape.static@1", label="테이프 정적", model_tab="tape", model_tab_label="테이프 정적",
    jig_kind="tape_static", default_jig="jig.tape.std@1", x_axis="displacement", rate="static",
    load_defaults=(("end_time", 0.03), ("velocity", 100.0)), end_time=end_time_by_displacement,
    curve_label="테이프 F–δ", fit_keys=(("coh_t0", "coh_g1c", "coh_s0", "coh_g2c"), ()),
    objective="tape_static_v1", gate_profile="tape_static_qualification_v1", role_metric="max_load",
    input_panel="tape", recipe_link="tape", mass_scaling=True, kpi_metrics=_ENERGY_CARDS, start_estimate=True,
    first_specimens=("dcb", "enf"), first_recipe="tape_static_std",
    data_note="하중은 시편 전체 폭 값, 변위는 하중점 사이가 벌어진 거리(DCB)·누른 거리(ENF)입니다. 장비가 휜 양이 섞이면 처음 기울기가 "
              "낮게 나옵니다",
)

# 테이프 고속(단계 28, 듀폰 지그). 저속 케이스도 이 시험으로 하고, 앞 단계 확정값이 없는 단계에서는 속도 항을 끈다. 피팅 후보 넷
# 가운데 단계의 속도 구분에 맞는 둘만 쓴다.
TAPE_IMPACT = TestKind(
    test_id="tape.impact@1", label="테이프 고속", model_tab="tape_impact", model_tab_label="테이프 고속",
    jig_kind="tape_impact", default_jig="jig.dupont.std@1", x_axis="time", rate="dynamic",
    load_defaults=(("end_time", 1.0e-3), ("mass", 5.0e-5), ("velocity", 2000.0)), end_time=end_time_by_duration,
    curve_label="테이프 F–t", fit_keys=(("coh_t0", "coh_g1c", "coh_t1", "coh_g1c_inf"), ()),
    objective="tape_impact_v1", gate_profile="tape_impact_qualification_v1", role_metric="peak_force",
    input_panel="tape_impact", recipe_link="tape_impact", mass_scaling=True, rate_by_stage=True, start_estimate=True,
    first_specimens=("dupont",), first_recipe="tape_impact_std", load_at_specimen=False,
    data_note="첫 충격이 끝난 곳까지만 자른 하중–시간 곡선을 넣으세요. 때리기 전 하중은 0이 되게 맞추고, 점 간격은 5 µs 이하(권장 1 µs)로 "
              "하세요.",
    impact_record=True,
    unseen_keys=("coh_s0", "coh_g2c", "coh_s1", "coh_g2c_inf"),
    unseen_reason="테이프를 두께 방향으로만 당기는 시험이라 전단 값은 찾을 수 없습니다 — 후보에서 빼세요(정적 전단 값은 테이프 "
                  "정적 시험의 ENF로 찾습니다)",
    rate_params=("coh_t1", "coh_s1", "coh_g1c_inf", "coh_g2c_inf", "coh_edot_t", "coh_edot_s", "coh_edot_g1", "coh_edot_g2"),
    rate_labels=("고속 강도 기울기", "고속 전단 강도 기울기", "고속 파괴에너지 I", "고속 파괴에너지 II",
                 "강도 기준 속도", "전단 강도 기준 속도", "파괴에너지 기준 속도", "파괴에너지 II 기준 속도"),
    speed_values=("수직 강도와 파괴 에너지", "속도에 따른 강도·파괴 에너지"), rate_name="테이프 속도",
)

# 테이프 고속 전단(단계 30, 세운 듀폰 지그). 하중·데이터·속도 고르기의 규칙과 결과 카드(하중–시간 지표)·[초기값 추정]은 노멀과 같다.
TAPE_SHEAR = replace(
    TAPE_IMPACT, test_id="tape.shear@1", label="테이프 고속 전단", model_tab="tape_shear", model_tab_label="테이프 고속 전단",
    jig_kind="tape_shear", default_jig="jig.dupont.shear@1", input_panel="tape_shear", recipe_link="tape_shear",
    load_defaults=(("end_time", 1.0e-3), ("mass", 2.0e-4), ("velocity", 2000.0)), curve_label="테이프 전단 F–t",
    fit_keys=(("coh_s0", "coh_g2c", "coh_s1", "coh_g2c_inf"), ()),
    objective="tape_shear_v1", gate_profile="tape_shear_qualification_v1", lowpass_hz=5000.0,
    first_specimens=("dupont_shear",), first_recipe="tape_shear_std",
    unseen_keys=("coh_t0", "coh_g1c", "coh_t1", "coh_g1c_inf"),
    unseen_reason="테이프를 옆으로 미는 시험이라 수직 값은 찾을 수 없습니다 — 후보에서 빼세요",
    speed_values=("전단 강도와 파괴 에너지 II", "속도에 따른 전단 강도·파괴 에너지 II"),
    slow_base_unseen=("coh_s1",),                     # 느린 곡선도 테이프 속도가 빨라 두 단계의 강도 차이가 곡선에 나타나지 않는다
    slow_base_reason="속도에 따른 전단 강도는 고속 전단 곡선끼리 견주어서는 찾기 어렵습니다. 필요하면 ENF 정적 시험을 더하세요",
)

BUILTIN_TEST_KINDS: tuple[TestKind, ...] = (THREE_POINT, FOUR_POINT, COMPACT_IMPACT, CHIT_IMPACT, TAPE_STATIC, TAPE_IMPACT,
                                            TAPE_SHEAR, COMPRESSION_STATIC, COMPRESSION_IMPACT)

# 프로그램 전체가 읽는 카탈로그(순서 = 화면 목록 순서). 첫 설명서가 기본 시험이다.
TEST_KINDS = TestKindCatalog(BUILTIN_TEST_KINDS)


__all__ = ["TestKind", "TestKindCatalog", "TEST_KINDS", "BUILTIN_TEST_KINDS", "EndTimeRule",
           "end_time_by_displacement", "end_time_by_duration",
           "THREE_POINT", "FOUR_POINT", "COMPACT_IMPACT", "CHIT_IMPACT", "TAPE_STATIC", "TAPE_IMPACT", "TAPE_SHEAR",
           "COMPRESSION_STATIC", "COMPRESSION_IMPACT"]
