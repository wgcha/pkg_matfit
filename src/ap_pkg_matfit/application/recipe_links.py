"""시험 레시피 연결(RecipeLink): 2단계에서 확정한 모델 조건 스냅샷(ID + 해시)에 3단계 케이스를 묶는 공통 인터페이스.

흐름은 시험 종류와 무관하다: 2단계 확정 → 불변 스냅샷(id + hash) → 케이스 연결 → 확정 뒤 조건이 바뀌면 재확정
안내(stale) → 컴파일러가 연결·해시를 검사 → 모델을 스냅샷에서 만드는 연결이면 평가·S9·발행이 스냅샷으로 형상을
다시 만든다. 시험 종류 설명서의 `TestKind.recipe_link`(예: "bend"·"rig")가 어댑터를 고르고, 컴파일러·평가·발행·
설계안 비교·프로젝트 서비스·3번 레시피 상태 열·4번 재확정 경고는 시험 ID로 분기하지 않고 이 등록부를 읽는다.

케이스 저장 칸은 연결 종류마다 그대로다(굽힘 `bend_recipe_*`, 시험기 `test_recipe_*`): 어댑터가 자기 칸을 읽고 쓴다.
기본 어댑터는 `bend_recipes.BendRecipeLink`·`rig_recipes.RigRecipeLink`(처음 조회할 때 등록).
계약: docs/contracts/test-kind.md §5
"""
from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind

from .recipe_combos import (
    COMBO_SEP, ComboResult, ComboStatus, case_combo, combo_id, condition_method, specimen_package, split_combo,
    sync_targets,
)

ASSIGN_LINKED = "조합 {rid}에 연결했습니다."
ASSIGN_REDO = "조합 {rid} 재확정 필요 — [시험 레시피 확정]"
ASSIGN_TODO = "조합 {rid} 미확정 — [시험 레시피 확정]"
ASSIGN_KEPT = "조합 {rid} 확정본과 케이스 조건이 달라 연결하지 않았습니다"

_log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.geometry import PackageSpec
    from ap_pkg_matfit.domain.mesh import MeshSpec
    from ap_pkg_matfit.domain.rig import RigScene
    from ap_pkg_matfit.domain.tests import MetricProfile, TestSetup

    from .evaluations import BuiltModel, ModelBuilder
    from .ports import CardContext, ExecutionProfile, ProjectFiles
    from .project_service import ProjectManifest
    from .registry import Registry


@dataclass(frozen=True, slots=True)
class LinkEnv:
    """어댑터가 읽는 프로젝트 환경. `services` = 연결 종류 → 그 종류의 확정 서비스(예: "rig" → RigRecipeService).
    서비스가 없으면 그 서비스가 필요한 검사(예: 확정 뒤 시험기 설정 변경)는 건너뛴다."""
    files: "ProjectFiles"
    registry: "Registry | None"
    project: "ProjectManifest"
    services: Mapping[str, object] = field(default_factory=dict)

    def service(self, kind: str) -> object | None:
        return self.services.get(kind)


@dataclass(frozen=True, slots=True)
class CompileScope:
    """컴파일러가 케이스 연결 검사(`RecipeLink.check_compile`)에 넘기는 값.
    `bad(path, msg[, code])` = 오류, `warn(path, msg)` = 경고. mode = "recipe"(최적화) | "model_only"([모델 생성])."""
    env: LinkEnv
    package: "PackageSpec | None"
    mesh: "MeshSpec | None"
    profile: "ExecutionProfile"
    mode: str
    bad: Callable[..., None]
    warn: Callable[[str, str], None]


class RecipeLink:
    """시험 레시피 연결 어댑터 기본형. 새 연결은 이 클래스를 이어 받아 칸 이름·스냅샷 판독을 정하고 필요한 메서드만
    바꾼 뒤 `RECIPE_LINKS.register`한다(설명서 `TestKind.recipe_link`에 같은 `kind`)."""

    kind: str = ""                       # TestKind.recipe_link 값
    label: str = "시험 레시피"            # 메시지 이름(예: "굽힘 시험 레시피")
    case_label: str = ""                 # 연결할 수 있는 케이스 이름(연결 오류 글, 예: "굽힘 케이스")
    id_field: str = ""                   # CaseSpec 칸(저장 스키마 그대로)
    hash_field: str = ""
    builds_model: bool = False           # 모델(형상·메쉬)을 확정 스냅샷에서 만든다: 플랜에 스냅샷을 싣고 평가·발행·S9가 쓴다
    plan_field: str | None = None        # builds_model: 스냅샷을 싣는 RunPlan 칸(recipe_hash 정렬)
    recompute_end_time: bool = False     # 연결하면 데이터가 있는 케이스의 종료 시간을 다시 계산(스냅샷이 초기 간극을 정한다)

    # -------------------------------------------------------------- 케이스 칸

    def handles(self, case: CaseSpec | str) -> bool:
        """이 연결을 쓰는 시험의 케이스(또는 시험 ID)인가."""
        return link_kind(case) == self.kind

    def fields(self, case: CaseSpec) -> tuple[str | None, str | None]:
        """케이스에 저장된 (레시피 ID, 해시). 연결이 반쪽이어도 그대로 돌려준다."""
        return getattr(case, self.id_field, None), getattr(case, self.hash_field, None)

    def linked(self, case: CaseSpec) -> tuple[str, str] | None:
        """(레시피 ID, 해시)가 둘 다 있으면 그 쌍, 아니면 None."""
        rid, h = self.fields(case)
        return (rid, h) if rid and h else None

    def with_link(self, case: CaseSpec, recipe_id: str | None, recipe_hash: str | None) -> CaseSpec:
        """연결 칸만 바꾼 케이스(다른 칸은 그대로)."""
        return dataclasses.replace(case, **{self.id_field: recipe_id, self.hash_field: recipe_hash})

    def link_case(self, case: CaseSpec, snapshot: Any | None) -> CaseSpec:
        """케이스를 확정 스냅샷에 연결(None이면 연결 해제)할 때 케이스에 하는 일. 기본은 칸만 바꾼다."""
        if snapshot is None:
            return self.with_link(case, None, None)
        return self.with_link(case, snapshot.recipe_id, snapshot.recipe_hash)

    def status(self, case: CaseSpec, stale: Iterable[str] = ()) -> str:
        """3·4번 레시피 상태 한 줄: '✓ id@hash8' / '⚠ 재확정 필요 id@hash8' / '미연결'."""
        pair = self.linked(case)
        if pair is None:
            return "미연결"
        label = f"{pair[0]}@{pair[1][:8]}"
        return f"⚠ 재확정 필요 {label}" if case.case_id in set(stale) else f"✓ {label}"

    # -------------------------------------------------------------- 확정 스냅샷(어댑터가 정한다)

    def latest_hash(self, files: "ProjectFiles", recipe_id: str) -> str | None:
        raise NotImplementedError

    def load(self, files: "ProjectFiles", recipe_id: str, recipe_hash: str) -> Any:
        """확정 스냅샷(`recipe_id`·`recipe_hash` 속성). 없음 → NOT_FOUND, 변조 → HASH_MISMATCH."""
        raise NotImplementedError

    # -------------------------------------------------------------- 재확정·컴파일

    def stale(self, env: LinkEnv) -> dict[str, str]:
        """확정 때와 조건이 달라져 다시 확정해야 하는 연결 케이스 → 사유(한국어 한 줄). 없음·변조 스냅샷은 빼고
        (컴파일 검사가 따로 알린다) 매니페스트 케이스 순서로."""
        return {}

    def check_compile(self, scope: CompileScope, case: CaseSpec, path: str) -> Any | None:
        """케이스 연결 검사(오류·경고는 scope.bad/warn). builds_model이면 플랜에 실을 스냅샷, 아니면 None."""
        return None

    # -------------------------------------------------------------- 모델·카드(builds_model)

    def build_model(self, builder: "ModelBuilder", case: CaseSpec, setup: "TestSetup",
                    profile: "MetricProfile") -> "BuiltModel":
        raise NotImplementedError(f"{self.kind}: 모델을 스냅샷에서 만들지 않는 연결")

    def card_context(self, base: "CardContext", snapshot: Any | None) -> "CardContext":
        """케이스 재료 카드 컨텍스트(예: 스냅샷의 MID 기저). 기본은 base 그대로."""
        return base

    def preview_scene(self, snapshot: Any) -> "RigScene | None":
        """모델 미리보기에 함께 그릴 시험기·지그 장면(예: 시험기 fixed 파트 외곽). 기본 없음."""
        return None

    def package_of(self, snapshot: Any) -> str | None:
        """확정 스냅샷이 쓴 패키지 ID(모르면 None). 4번 계획 PKG를 연결 케이스의 확정 PKG로 맞출 때 쓴다(이슈 76)."""
        pid = getattr(snapshot, "package_id", None)
        return str(pid) if pid else None

    def initial_gap(self, files: "ProjectFiles", case: CaseSpec) -> float | None:
        """종료 시간 공식의 초기 간극 [mm]. None = 지그 표준 간극."""
        return None

    def for_package(self, service: object, case: CaseSpec, package_id: str) -> tuple[CaseSpec, Any]:
        """S9 설계안별 패키지: 같은 조건으로 그 패키지 스냅샷을 (파생·)확정해 연결한 케이스와 스냅샷."""
        raise NotImplementedError(f"{self.kind}: 설계안별 패키지 파생 없음")

    # -------------------------------------------------------------- 3번 새 케이스

    def new_case_orientation(self, env: LinkEnv) -> str | None:
        """새 케이스 기본 방향. None = 화면 기본(front)."""
        return None

    def autolink_new_case(self, env: LinkEnv, projects: Any, case_id: str) -> str:
        """새 케이스를 바로 연결할 수 있으면 연결한다. 화면 안내에 덧붙일 글(없으면 "")."""
        return ""

    # -------------------------------------------------------------- 2단계 확정 목록(두 시험 같은 표)

    def snapshot_file(self, recipe_id: str, recipe_hash: str) -> str | None:
        """확정 스냅샷의 표지 파일(프로젝트 상대 경로). 확정 목록의 '확정 시각' = 이 파일의 수정 시각. None = 모름."""
        return None

    def summary(self, files: "ProjectFiles", recipe_id: str, recipe_hash: str, service: object | None = None) -> str:
        """확정 목록 '조건' 칸 한 줄(예: 굽힘 "2개(전면·후면)", 시험기 "압축 · 후면"). 기본은 확정 서비스가 돌려준
        스냅샷의 조건 수("N개"), 모르면 "-". 어댑터는 표시용이라 표지 파일만 가볍게 읽는다."""
        try:
            n = len(service.confirmed(recipe_id, recipe_hash).conditions)  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - 표시는 보조
            return "-"
        return f"{n}개"


class RecipeLinkCatalog:
    """연결 종류 → 어댑터. 같은 어댑터 재등록은 무시, 같은 종류에 다른 어댑터는 REGISTRY_CONFLICT.
    `builtins`는 처음 조회할 때 한 번 불러 등록한다(어댑터 모듈이 평가·컴파일 모듈을 쓰므로 import 순환을 피한다)."""

    def __init__(self, builtins: Callable[[], Iterable[RecipeLink]] | None = None) -> None:
        self._links: dict[str, RecipeLink] = {}
        self._builtins = builtins

    def _ready(self) -> dict[str, RecipeLink]:
        if self._builtins is not None:
            load, self._builtins = self._builtins, None
            for link in load():
                self.register(link)
        return self._links

    def register(self, link: RecipeLink) -> None:
        links = self._ready()
        if not isinstance(link, RecipeLink) or not link.kind:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"RecipeLink가 아니거나 연결 종류가 없다: {link!r}")
        old = links.get(link.kind)
        if old is not None and old is not link:
            raise MatfitError(ErrorCode.REGISTRY_CONFLICT, f"이미 다른 어댑터로 등록된 시험 레시피 연결: {link.kind}")
        links[link.kind] = link

    def unregister(self, kind: str) -> None:
        """등록을 지운다(시험·확장용). 없으면 아무것도 하지 않는다."""
        self._ready().pop(kind, None)

    def get(self, kind: str | None) -> RecipeLink | None:
        return self._ready().get(kind) if kind else None

    def require(self, kind: str) -> RecipeLink:
        link = self.get(kind)
        if link is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"등록되지 않은 시험 레시피 연결: {kind!r}")
        return link

    def all(self) -> tuple[RecipeLink, ...]:
        return tuple(self._ready().values())

    def kinds(self) -> tuple[str, ...]:
        return tuple(self._ready())


def _builtin_links() -> tuple[RecipeLink, ...]:
    from .bend_recipes import BEND_LINK
    from .rig_recipes import RIG_LINK

    return (BEND_LINK, RIG_LINK)


# 프로그램 전체가 읽는 연결 등록부. 기본 연결: "bend"(굽힘 3점·4점), "rig"(CHIT 시험기)
RECIPE_LINKS = RecipeLinkCatalog(_builtin_links)


def _test_id(case: CaseSpec | str) -> str:
    return case if isinstance(case, str) else case.test_id


def link_kind(case: CaseSpec | str) -> str | None:
    """케이스(또는 시험 ID)의 연결 종류(`TestKind.recipe_link`). 등록되지 않은 시험이면 None."""
    k = TEST_KINDS.get(_test_id(case))
    return k.recipe_link if k is not None else None


def link_for(case: CaseSpec | str) -> RecipeLink | None:
    """케이스(또는 시험 ID)의 연결 어댑터. 연결이 없는 시험·등록되지 않은 연결이면 None."""
    return RECIPE_LINKS.get(link_kind(case))


def link_of_kind(kind: TestKind | None) -> RecipeLink | None:
    """시험 종류 설명서의 연결 어댑터(같은 계열로 고른 설명서에도 쓴다)."""
    return RECIPE_LINKS.get(kind.recipe_link) if kind is not None else None


def builds_model(case: CaseSpec | str) -> bool:
    """모델(형상·메쉬)을 확정 스냅샷에서 만드는 연결의 케이스인가."""
    link = link_for(case)
    return link is not None and link.builds_model


SIDE_NAMES = {"front": "전면", "rear": "후면"}       # 케이스 방향(orientation)·레시피 side 표시 이름


def side_name(side: str | None) -> str:
    """'front' → '전면', 'rear' → '후면'(모르는 값은 그대로)."""
    return SIDE_NAMES.get(str(side), str(side))


@dataclass(frozen=True, slots=True)
class LinkTarget:
    """이번 확정으로 연결될 케이스 후보 하나(2단계 확정 목록 탭의 체크 목록 한 줄)."""
    case_id: str
    current: str | None         # 지금 연결 'id@hash8'(없으면 None)
    default: bool               # 기본 체크(공통 규칙)
    note: str                   # 상태 글(화면 표시)


def plan_package_message(case_id: str, recipe_id: str, recipe_package: str, plan_package: str) -> str:
    """계획 패키지(project_inputs.package)와 시험 레시피 확정 패키지의 ID가 다를 때 컴파일 오류 글(이슈 76).
    형상이 바뀐 것이 아니라 다른 PKG를 가리키므로 '재확정'이 아니라 계획 패키지를 바꾸라고 안내한다."""
    return (f"케이스 {case_id}: 시험 레시피 {recipe_id}는 패키지 {recipe_package}로 확정됐는데 이 계획의 패키지"
            f"(project_inputs.package)는 {plan_package}다 — 계획 패키지를 {recipe_package}로 바꾸세요"
            f"(4. 해석 계획에서 불러오거나 저장하면 자동으로 맞춰진다)")


@dataclass(frozen=True, slots=True)
class PlanPackage:
    """계획(4번)이 쓸 패키지: Stage 케이스에 연결된 확정 시험 레시피의 PKG(이슈 76).
    `cases` = PKG ID → 그 PKG로 확정한 레시피에 연결된 케이스(매니페스트 순서). 연결이 없는 케이스는 빠진다."""
    package_id: str | None              # 연결 PKG가 하나이고 프로젝트에 있으면 그 ID, 아니면 None(맞추지 않음)
    cases: Mapping[str, tuple[str, ...]]

    @property
    def conflict(self) -> bool:
        """연결 케이스들이 서로 다른 PKG로 확정됐다(한 계획은 PKG 하나만 쓴다)."""
        return len(self.cases) > 1


def plan_package(env: LinkEnv, case_ids: Iterable[str]) -> PlanPackage:
    """케이스에 연결된 확정 시험 레시피의 PKG. 없음·변조 스냅샷은 빼고(컴파일 검사가 따로 알린다) 모은다."""
    want = set(case_ids)
    by: dict[str, list[str]] = {}
    for c in env.project.cases:
        if c.case_id not in want:
            continue
        link = link_for(c)
        pair = link.linked(c) if link is not None else None
        if link is None or pair is None:
            continue
        try:
            pid = link.package_of(link.load(env.files, *pair))
        except MatfitError:
            continue
        if pid:
            by.setdefault(pid, []).append(c.case_id)
    only = next(iter(by)) if len(by) == 1 else None
    if only is not None and env.project.package(only) is None:
        only = None                     # 확정 뒤 PKG를 지웠다: 맞출 곳이 없다(컴파일 검사가 알린다)
    return PlanPackage(only, MappingProxyType({k: tuple(v) for k, v in by.items()}))


def link_targets(link: RecipeLink, cases: Iterable[CaseSpec], recipe_id: str,
                 candidates: Iterable[str]) -> tuple[LinkTarget, ...]:
    """이번 확정으로 연결될 케이스(모든 시험 같은 규칙). 후보 = 이 레시피가 적용되는 이 시험의 케이스(굽힘: 레시피에
    넣을 조건 케이스, 시험기(CHIT): 같은 방향 케이스 — 패널이 정해 넘긴다). 기본 체크 = 후보 중 미연결이거나 같은
    레시피 ID의 확정본(새 확정 전이라 모두 예전 확정본)에 연결된 케이스. 다른 레시피에 연결된 케이스는 체크하지 않고
    보이기만 한다(사용자가 체크하면 옮긴다). 확정하면 체크한 케이스만 연결한다. 매니페스트 순서."""
    want = set(candidates)
    out: list[LinkTarget] = []
    for c in cases:
        if c.case_id not in want or not link.handles(c):
            continue
        pair = link.linked(c)
        if pair is None:
            out.append(LinkTarget(c.case_id, None, True, "미연결"))
            continue
        cur = f"{pair[0]}@{pair[1][:8]}"
        if pair[0] == recipe_id:
            out.append(LinkTarget(c.case_id, cur, True, f"{cur} → 새 확정본"))
        else:
            out.append(LinkTarget(c.case_id, cur, False, f"다른 레시피 {cur}에 연결됨(체크하면 옮김)"))
    return tuple(out)


@dataclass(frozen=True, slots=True)
class ConfirmedRow:
    """2단계 확정 목록 표 한 행(두 시험 같은 열: 시험 레시피 / 해시 / 확정 시각 / 조건 / 연결 케이스)."""
    recipe_id: str
    recipe_hash: str
    latest: bool                    # 그 레시피의 최신 확정본
    snapshot_file: str | None       # 확정 시각을 읽을 표지 파일(프로젝트 상대)
    summary: str                    # 조건 한 줄(`RecipeLink.summary`)
    cases: tuple[str, ...]          # 이 확정본에 연결된 케이스


def confirmed_rows(link: RecipeLink, files: "ProjectFiles | None", service: object | None,
                   cases: Iterable[CaseSpec]) -> tuple[ConfirmedRow, ...]:
    """확정 서비스 `list()`의 확정본(레시피마다 최신부터) → 확정 목록 행. 조건 글은 어댑터(`summary`)가 정한다."""
    if service is None:
        return ()
    cases = tuple(cases)
    out: list[ConfirmedRow] = []
    for s in service.list():  # type: ignore[attr-defined]
        for h in reversed(tuple(s.confirmed)):
            try:
                text = link.summary(files, s.recipe_id, h, service)  # type: ignore[arg-type]
            except Exception:  # noqa: BLE001 - 표시는 보조
                text = "-"
            used = tuple(c.case_id for c in cases if link.handles(c) and link.fields(c) == (s.recipe_id, h))
            out.append(ConfirmedRow(s.recipe_id, h, h == s.latest_hash, link.snapshot_file(s.recipe_id, h), text,
                                    used))
    return tuple(out)


def case_card_context(base: "CardContext", case: CaseSpec, snapshots: Mapping[str, Any]) -> "CardContext":
    """케이스 카드 컨텍스트: 모델을 스냅샷에서 만드는 연결이면 그 스냅샷 기준(`RecipeLink.card_context`), 아니면 base.
    `snapshots` = recipe_hash → 스냅샷(`RunPlan.link_snapshots`)."""
    link = link_for(case)
    if link is None or not link.builds_model:
        return base
    return link.card_context(base, snapshots.get(link.fields(case)[1] or ""))


def shared_card_context(base: "CardContext", cases: Sequence[CaseSpec],
                        snapshots: Mapping[str, Any]) -> "CardContext":
    """발행 카드 컨텍스트: 케이스가 모두 같은 연결(모델을 스냅샷에서 만드는)의 같은 스냅샷이면 그 기준, 아니면 base."""
    links = {link_for(c) for c in cases}
    if not cases or len(links) != 1:
        return base
    link = next(iter(links))
    if link is None or not link.builds_model:
        return base
    hashes = {link.fields(c)[1] for c in cases}
    if len(hashes) != 1:
        return base
    return link.card_context(base, snapshots.get(next(iter(hashes)) or ""))


class RecipeLinkService:
    """화면·실행이 쓰는 연결 조회: 등록된 모든 연결의 재확정 상태(3번 상태 열·4번 ⚠), 새 케이스 기본 방향·자동 연결.
    `services`(연결 종류 → 확정 서비스)는 bootstrap이 붙인다(`attach`)."""

    def __init__(self, files: "ProjectFiles", registry: "Registry | None", projects: Any,
                 services: Mapping[str, object] | None = None) -> None:
        self._files = files
        self._registry = registry
        self._projects = projects
        self._services: dict[str, object] = dict(services or {})

    def attach(self, kind: str, service: object) -> None:
        self._services[kind] = service

    def service(self, kind: str) -> object | None:
        return self._services.get(kind)

    @property
    def services(self) -> Mapping[str, object]:
        return MappingProxyType(dict(self._services))

    def env(self) -> LinkEnv:
        return LinkEnv(self._files, self._registry, self._projects.load(), self.services)

    def kinds(self) -> tuple[str, ...]:
        return RECIPE_LINKS.kinds()

    def stale(self, kind: str | None = None) -> dict[str, str]:
        """재확정이 필요한 케이스 → 사유. kind를 주면 그 연결만, 아니면 등록된 모든 연결."""
        env = self.env()
        links = (RECIPE_LINKS.require(kind),) if kind is not None else RECIPE_LINKS.all()
        out: dict[str, str] = {}
        for link in links:
            out.update(link.stale(env))
        return out

    def stale_cases(self, kind: str | None = None) -> tuple[str, ...]:
        return tuple(self.stale(kind))

    def status(self, case: CaseSpec, stale: Iterable[str] = ()) -> str:
        link = link_for(case)
        return link.status(case, stale) if link is not None else "-"

    def new_case_orientation(self, test_id: str) -> str:
        link = link_for(test_id)
        side = link.new_case_orientation(self.env()) if link is not None else None
        return side or "front"

    def autolink_new_case(self, case_id: str) -> str:
        """새 케이스 자동 연결. 조건(condition_id)이 있으면 그 조합이 확정일 때 확정본에 연결하고(B3, 단계 18 E), 아니면
        "조합 m--p 미확정 — [시험 레시피 확정]" 안내. 조건이 없으면 연결 어댑터 규칙. 화면 안내에 덧붙일 글(앞 공백)."""
        env = self.env()
        case = env.project.case(case_id)
        link = link_for(case) if case is not None else None
        if link is None or case is None:
            return ""
        if case.condition_id and callable(getattr(self.service(link.kind), "combo_status", None)):
            msg = self._link_condition_case(link, env.project, case)
            return f" {msg}" if msg else ""
        return link.autolink_new_case(env, self._projects, case_id)

    def _link_condition_case(self, link: RecipeLink, project: Any, case: CaseSpec) -> str:
        """조건 케이스의 조합이 확정이면 확정본을 읽어 `autolink_combo`로 연결하고 안내 글을, 아니면 재확정·미확정 안내."""
        rid = case_combo(project, case)
        p = specimen_package(project, case)
        svc = self.service(link.kind)
        if rid is None or p is None or svc is None:
            return ""
        try:
            st = svc.combo_status(condition_method(case.condition_id or ""), p)  # type: ignore[attr-defined]
        except MatfitError:
            return ASSIGN_TODO.format(rid=rid)
        if st.state == "확정" and st.recipe_hash:
            snap = svc.confirmed(rid, st.recipe_hash)  # type: ignore[attr-defined]
            linked = svc.autolink_combo(snap)  # type: ignore[attr-defined]
            now = self._projects.load().case(case.case_id)
            if case.case_id in linked or (now is not None and link.linked(now) == (rid, st.recipe_hash)):
                return ASSIGN_LINKED.format(rid=rid)
            return ASSIGN_KEPT.format(rid=rid)
        return (ASSIGN_REDO if st.state == "재확정 필요" else ASSIGN_TODO).format(rid=rid)

    def plan_package(self, case_ids: Iterable[str]) -> PlanPackage:
        """4번 계획 PKG: 케이스에 연결된 확정 시험 레시피의 PKG(`plan_package`)."""
        return plan_package(self.env(), case_ids)

    def confirmed_rows(self, kind: str) -> tuple[ConfirmedRow, ...]:
        """2단계 확정 목록 표(그 연결 종류의 확정 서비스가 없으면 빈 표)."""
        return confirmed_rows(RECIPE_LINKS.require(kind), self._files, self.service(kind), self._projects.load().cases)

    def link_targets(self, kind: str, recipe_id: str, candidates: Iterable[str]) -> tuple[LinkTarget, ...]:
        """이번 확정으로 연결될 케이스 후보와 기본 체크(공통 규칙 `link_targets`)."""
        return link_targets(RECIPE_LINKS.require(kind), self._projects.load().cases, recipe_id, candidates)

    # -------------------------------------------------------------- 시험 레시피(방법) × PKG 조합(단계 18 D1)

    def _combo_source(self, kind: str) -> Any:
        """조합 확정 서비스(`recipe_combos.ComboSource`). 연결 종류가 없거나 서비스가 조합을 모르면 NOT_FOUND."""
        RECIPE_LINKS.require(kind)
        svc = self.service(kind)
        if svc is None or not callable(getattr(svc, "combo_status", None)):
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험 레시피 조합 서비스가 없는 연결 종류: {kind!r}")
        return svc

    def _combo_kinds(self, kind: str | None) -> tuple[str, ...]:
        if kind is not None:
            self._combo_source(kind)
            return (kind,)
        return tuple(k for k in RECIPE_LINKS.kinds() if callable(getattr(self.service(k), "combo_status", None)))

    def combo_table(self, kind: str | None = None) -> tuple[ComboStatus, ...]:
        """조합 표: 연결 종류마다 방법(ID 정렬) × 적용 PKG(저장 순서)의 상태. 상태를 계산할 수 없는 칸은 미확정 + 사유.
        목록에 있는데 읽을 수 없는 방법(method.json 없음·형식 오류)은 package_id·combo_id가 빈 행 하나(미확정 + 사유)."""
        out: list[ComboStatus] = []
        for k in self._combo_kinds(kind):
            svc = self._combo_source(k)
            for m in svc.methods():
                try:
                    pkgs = svc.applies_to(m)
                except MatfitError as e:     # 읽을 수 없는 방법도 표에서 빠지지 않게(사유 = 판독 오류)
                    out.append(ComboStatus(k, m, "", "", "미확정", f"시험 레시피 {m}을 읽을 수 없다: {e.message}",
                                           None, ()))
                    continue
                for p in pkgs:
                    try:
                        out.append(svc.combo_status(m, p))
                    except MatfitError as e:
                        out.append(ComboStatus(k, m, p, f"{m}{COMBO_SEP}{p}", "미확정", e.message, None, ()))
        return tuple(out)

    def combo_status(self, kind: str, method_id: str, package_id: str) -> ComboStatus:
        """조합 (방법 m, PKG p) 상태 한 칸(그 종류 확정 서비스의 `combo_status`, 쓰기 없음). 서비스가 없으면 NOT_FOUND."""
        return self._combo_source(kind).combo_status(method_id, package_id)  # type: ignore[no-any-return]

    def set_applies_to(self, kind: str, method_id: str, package_ids: Sequence[str]) -> tuple[str, ...]:
        """방법의 적용 PKG 바꾸기(서비스 `set_applies_to`: 빼는 PKG에 케이스가 있으면 INVALID_INPUT)."""
        return tuple(self._combo_source(kind).set_applies_to(method_id, package_ids))

    def confirm_combos(self, kind: str, method_id: str, package_ids: Sequence[str]) -> tuple[ComboResult, ...]:
        """PKG마다 confirm_combo → sync_cases → autolink_combo. 하나가 실패해도 나머지는 계속한다(실패 = error).
        = `link_combos(kind, confirm_snapshots(kind, m, pkgs))`(화면은 앞은 배경 작업, 뒤는 UI 스레드에서 부른다)."""
        return self.link_combos(kind, self.confirm_snapshots(kind, method_id, package_ids))

    def confirm_snapshots(self, kind: str, method_id: str, package_ids: Sequence[str]) -> tuple[ComboResult, ...]:
        """조합 확정 1단계: PKG마다 confirm_combo만(스냅샷 쓰기, project.json은 쓰지 않음 — 배경 작업 스레드용).
        결과 linked는 비어 있다. 하나가 실패해도 나머지는 계속한다(실패 = error, snapshot None)."""
        svc = self._combo_source(kind)
        out: list[ComboResult] = []
        for p in dict.fromkeys(package_ids):
            rid = f"{method_id}{COMBO_SEP}{p}"
            try:
                rid = combo_id(method_id, p)
                snap = svc.confirm_combo(method_id, p)
            except Exception as e:  # noqa: BLE001 - 한 조합의 예외가 다른 조합으로 번지지 않게
                out.append(ComboResult(rid, None, self._combo_error(rid, e), ()))
                continue
            out.append(ComboResult(rid, snap, None, ()))
        return tuple(out)

    def link_combos(self, kind: str, results: Sequence[ComboResult]) -> tuple[ComboResult, ...]:
        """조합 확정 2단계: 성공한 1단계 결과마다 sync_cases → autolink_combo(케이스 조건 사본·연결 = project.json 쓰기,
        화면은 UI 스레드에서 부른다). 실패한 결과는 그대로, 이 단계에서 실패하면 그 결과에 error(snapshot은 남김)."""
        svc = self._combo_source(kind)
        out: list[ComboResult] = []
        for r in results:
            if r.error is not None or r.snapshot is None:
                out.append(r)
                continue
            method_id, package_id = split_combo(r.combo_id) or ("", "")
            try:
                svc.sync_cases(method_id, package_id)
                linked = tuple(svc.autolink_combo(r.snapshot))
            except Exception as e:  # noqa: BLE001
                out.append(ComboResult(r.combo_id, r.snapshot, self._combo_error(r.combo_id, e), ()))
                continue
            out.append(ComboResult(r.combo_id, r.snapshot, None, linked))
        return tuple(out)

    def unlinked_cases(self, statuses: Iterable[ComboStatus]) -> dict[str, tuple[str, ...]]:
        """확정 조합인데 그 확정본에 아직 연결되지 않은 조건 케이스(조합 ID → 케이스 ID, 매니페스트 순서). 확정 2단계
        (`link_combos`)가 돌기 전에 앱이 닫혔거나 그 단계가 실패하면 남는다(스냅샷은 있고 케이스는 미연결·옛 해시).
        대상은 확정 2단계와 같다(`sync_targets`: 미연결이거나 같은 조합에 연결된 케이스). 쓰기 없음."""
        done = [s for s in statuses if s.state == "확정" and s.recipe_hash and s.package_id]
        if not done:
            return {}
        project = self._projects.load()
        out: dict[str, tuple[str, ...]] = {}
        for s in done:
            link = RECIPE_LINKS.get(s.kind)
            if link is None:
                continue
            ids = tuple(c.case_id for c in sync_targets(link, project, s.method_id, s.package_id)
                        if link.linked(c) != (s.combo_id, s.recipe_hash))
            if ids:
                out[s.combo_id] = ids
        return out

    def relink_combos(self, kind: str, combo_ids: Iterable[str]) -> tuple[ComboResult, ...]:
        """이미 확정인 조합의 확정본을 다시 읽어 확정 2단계(`link_combos`)만 한다 — 스냅샷은 쓰지 않는다(UI 스레드용,
        `unlinked_cases`를 잇는다). 확정이 아니게 된 조합은 오류 결과(INVALID_STATE)."""
        svc = self._combo_source(kind)
        out: list[ComboResult] = []
        for rid in dict.fromkeys(combo_ids):
            try:
                parts = split_combo(rid)
                if parts is None:
                    raise MatfitError(ErrorCode.INVALID_INPUT, f"조합 ID가 아니다: {rid}")
                st = svc.combo_status(*parts)
                if st.state != "확정" or not st.recipe_hash:
                    raise MatfitError(ErrorCode.INVALID_STATE, f"조합 {rid}은(는) {st.state} — [시험 레시피 확정]으로 확정하세요")
                out.append(ComboResult(rid, svc.confirmed(rid, st.recipe_hash), None, ()))
            except Exception as e:  # noqa: BLE001 - 한 조합의 예외가 다른 조합으로 번지지 않게
                out.append(ComboResult(rid, None, self._combo_error(rid, e), ()))
        return self.link_combos(kind, out)

    @staticmethod
    def _combo_error(rid: str, e: Exception) -> Issue:
        if isinstance(e, MatfitError):
            return Issue(e.code, f"combos.{rid}", e.message)
        _log.exception("조합 %s 확정 중 예기치 않은 오류", rid)     # 추적 정보는 로그에 남긴다
        return Issue(ErrorCode.INTERNAL, f"combos.{rid}", f"{type(e).__name__}: {e}")

    def case_combo(self, case: CaseSpec) -> str | None:
        """케이스의 조합 = combo_id(조건의 방법, 케이스 시편 PKG). 조건이 없거나 정할 수 없으면 None."""
        return case_combo(self._projects.load(), case)

    def case_status(self, case: CaseSpec, stale: Iterable[str] = ()) -> str:
        """3·4번 상태 글: 연결 케이스는 지금 status. 미연결이고 조건이 있으면 그 조합 상태에 따라
        "⚠ 재확정 필요 <조합>" 또는 "미확정 <조합>"(조합이 확정이면 지금 status = "미연결")."""
        link = link_for(case)
        if link is None:
            return "-"
        if link.linked(case) is not None or not case.condition_id:
            return link.status(case, stale)
        project = self._projects.load()
        p = specimen_package(project, case)
        rid = case_combo(project, case)
        svc = self.service(link.kind)
        if p is None or rid is None or not callable(getattr(svc, "combo_status", None)):
            return link.status(case, stale)
        try:
            st = svc.combo_status(condition_method(case.condition_id), p)  # type: ignore[union-attr]
        except MatfitError:
            return f"미확정 {rid}"
        if st.state == "재확정 필요":
            return f"⚠ 재확정 필요 {rid}"
        if st.state == "미확정":
            return f"미확정 {rid}"
        return link.status(case, stale)

    def save_method(self, kind: str, method: Any) -> tuple[str, ...]:
        """방법 저장 + 적용 PKG마다 조건 사본 쓰기(B1, 단계 18 E: 화면의 방법 저장은 이것만 부른다). 반환 = 갱신한 케이스."""
        svc = self._combo_source(kind)
        svc.save_method(method)
        mid = method.method_id
        out: list[str] = []
        for p in svc.applies_to(mid):
            out += [cid for cid in svc.sync_cases(mid, p) if cid not in out]
        return tuple(out)

    def assign_case(self, case_id: str, condition_id: str, package_id: str) -> str:
        """케이스를 방법 조건 × PKG에 맞춘다(B2, 단계 18 E): 시편 = 그 PKG의 시편(`specimen_for`), 조건 사본(굽힘 조건 칸,
        CHIT 방향)과 condition_id를 쓰고, 조합이 바뀌었으면 연결을 푼 뒤 저장한다. 그 조합이 확정이면 확정본에 연결한다.
        PKG가 그 방법의 적용 PKG가 아니면 INVALID_INPUT. 반환 = 안내 한 줄(연결함 / 재확정 필요 / 미확정)."""
        project = self._projects.load()
        case = project.case(case_id)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스: {case_id}")
        link = link_for(case)
        if link is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case_id}: 시험 레시피 연결이 없는 시험이다")
        svc = self._combo_source(link.kind)
        m = condition_method(condition_id)
        if package_id not in svc.applies_to(m):
            msg = f"PKG {package_id}는 시험 레시피 {m}의 적용 PKG가 아니다 — 적용 PKG 탭에서 먼저 켜세요"
            raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "package_id", msg),))
        rid = combo_id(m, package_id)
        spec = self._projects.specimen_for(package_id)
        base = dataclasses.replace(case, specimen_id=spec)
        apply = getattr(svc, "apply_condition", None)
        if callable(apply):
            new = apply(condition_id, base)
        else:                       # CHIT: 조건 사본 = 방향(방법 side)
            fresh = svc.case_for_condition(condition_id, case_id, spec)
            new = dataclasses.replace(base, orientation=fresh.orientation, condition_id=fresh.condition_id)
        pair = link.linked(case)
        if (pair is not None and pair[0] != rid) or (pair is None and any(link.fields(case))):
            new = link.with_link(new, None, None)       # 다른 조합·레시피에 연결돼 있었다: 연결을 푼다
        if new != case:
            self._projects.update_case(new)
        return self._link_condition_case(link, self._projects.load(), new)

    def case_for_condition(self, kind: str, condition_id: str, case_id: str, specimen_id: str) -> CaseSpec:
        """방법 조건의 새 케이스(저장 안 함, 미연결): 굽힘 = 조건 사본 칸, CHIT = 방법 방향. 하중 = 시험 종류 기본."""
        svc = self._combo_source(kind)
        return svc.case_for_condition(condition_id, case_id, specimen_id)  # type: ignore[no-any-return]


__all__ = ["ASSIGN_LINKED", "ASSIGN_REDO", "ASSIGN_TODO", "ASSIGN_KEPT", "RecipeLink", "RecipeLinkCatalog", "RECIPE_LINKS", "LinkEnv", "CompileScope", "RecipeLinkService",
           "ComboStatus", "ComboResult",
           "ConfirmedRow", "LinkTarget", "PlanPackage", "SIDE_NAMES", "confirmed_rows", "link_kind", "link_for",
           "link_of_kind", "link_targets", "plan_package", "plan_package_message", "side_name",
           "builds_model", "case_card_context", "shared_card_context"]
