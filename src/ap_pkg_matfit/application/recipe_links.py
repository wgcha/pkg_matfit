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
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind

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
        env = self.env()
        case = env.project.case(case_id)
        link = link_for(case) if case is not None else None
        return link.autolink_new_case(env, self._projects, case_id) if link is not None else ""


__all__ = ["RecipeLink", "RecipeLinkCatalog", "RECIPE_LINKS", "LinkEnv", "CompileScope", "RecipeLinkService",
           "link_kind", "link_for", "link_of_kind", "builds_model", "case_card_context", "shared_card_context"]
