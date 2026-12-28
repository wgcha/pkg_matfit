"""프로젝트에 시험을 더하고 빼기([+ 시험]). 화면 없이 부를 수 있다.

더하기는 두 걸음이다. 시편은 `first_specimens.add_test`가, 시험 레시피는 여기 `add_first_recipe`가 만든다. 시험마다 만들 레시피는
설명서(`TestKind.first_recipe`)에 내장 라이브러리의 기본 시험 레시피 ID로 적는다. 값이 한 곳에만 있어 [라이브러리에서 불러오기]로
넣은 것과 같은 레시피가 된다. 그 시험의 시험 레시피가 이미 있으면 만들지 않는다. 케이스는 만들지 않고 확정도 하지 않는다: 하중과
확정은 사람이 정한다.

빼기(`remove_test`)는 케이스도 계획 단계도 없는 시험만 된다. 그 시험의 시험 레시피는 함께 지우고, 시편은 다른 시험이 쓸 수 있으므로
남긴다(시편 설계 탭의 [삭제]).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from .recipe_library import LoadPick, LoadResult

if TYPE_CHECKING:
    from .project_service import ProjectService
    from .recipe_library import RecipeLibraryService
    from .recipe_links import RecipeLinkService

FIRST_REV = 1                       # 내장 기본 시험 레시피는 늘 v1이다(라이브러리에 새 버전을 등록했어도 처음 값에서 시작한다)


def add_first_recipe(links: "RecipeLinkService", library: "RecipeLibraryService", tab: str,
                     targets: Callable[[str], Sequence[str]]) -> LoadResult | None:
    """시험 탭 `tab`의 시험 레시피가 하나도 없으면 기본 시험 레시피를 만들어 저장한다. `targets(방법 ID)` = 처음 켤 PKG·시편 ID.
    만들지 않는 시험이거나 이미 있으면 None. 만들지 못했으면 결과의 `error`에 까닭이 있다."""
    kind = TEST_KINDS.first_recipe(tab)
    service: Any = links.service(kind.recipe_link) if kind is not None and kind.recipe_link else None
    if kind is None or service is None or service.methods():
        return None
    pick = LoadPick(kind.first_recipe, FIRST_REV)
    return library.load(str(kind.recipe_link), [pick], targets(kind.first_recipe))[0]


def recipes_of(links: "RecipeLinkService", tab: str) -> tuple[tuple[str, str], ...]:
    """이 탭의 시험만 쓰는 시험 레시피의 (연결 종류, 방법 ID)."""
    tabs: dict[str, set[str]] = {}
    for k in TEST_KINDS.all():
        if k.recipe_link:
            tabs.setdefault(k.recipe_link, set()).add(k.model_tab)
    services: list[tuple[str, Any]] = [(kind, links.service(kind)) for kind, where in tabs.items() if where == {tab}]
    return tuple((kind, mid) for kind, svc in services if svc is not None for mid in svc.methods())


def removable_tests(projects: "ProjectService") -> tuple[str, ...]:
    """뺄 수 있는 시험 탭: 프로젝트에 들었지만 케이스도 계획 단계도 쓰지 않는 시험."""
    used = projects.tests_in_use()
    return tuple(t for t in projects.project_tests() if t not in used)


def remove_test(projects: "ProjectService", links: "RecipeLinkService", tab: str) -> tuple[str, ...]:
    """시험 탭을 빼고 그 시험의 시험 레시피를 지운다(시편은 남긴다). 케이스나 계획 단계가 쓰는 시험, 끝나지 않은 실행이 쓰는 시험
    레시피가 있는 시험은 INVALID_INPUT. 반환 = 지운 시험 레시피 ID."""
    with projects.hold_lock():
        projects.check_disable_test(tab)
        gone = recipes_of(links, tab)
        for kind, mid in gone:
            links.service(kind).delete_method(mid)  # type: ignore[union-attr]
        projects.disable_test(tab)
    return tuple(mid for _kind, mid in gone)


__all__ = ["add_first_recipe", "recipes_of", "removable_tests", "remove_test"]
