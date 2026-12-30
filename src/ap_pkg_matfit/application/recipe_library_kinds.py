"""시험 레시피 라이브러리의 종류별 어댑터(단계 25 §4.1·§4.2): 방법 DTO ↔ 라이브러리 내용(뜻 없는 JSON) 변환과 종류마다
다른 규칙(대상 거르기·치수 검사·시험기·외부 설정)을 모은다.

`RecipeLibraryService`는 시험 종류를 모르고 이 어댑터만 부른다. 새 종류(테이프 등)는 `RecipeLibraryKind`를 이어 받아
`RECIPE_LIBRARY_KINDS.register`한다(종류 이름 = `TestKind.recipe_link`). 저장소(`recipe_library_store`)와 화면은 모른다.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any

from ap_pkg_matfit.domain.chit_spec import RigMethod
from ap_pkg_matfit.domain.dupont_spec import TapeImpactMethod
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, package_test_issue
from ap_pkg_matfit.domain.labels import DIRECT_NAME, internal_error
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.recipe_library import flatten
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.test_kinds import TAPE_STATIC, TEST_KINDS

from ._codec import decode
from .bend_recipes import BEND_LINK, BendMethod, BendRecipeService
from .compression_recipes import COMPRESSION_LINK, CompressionMethod
from .dupont_layout import NORMAL, SHEAR
from .recipe_links import side_name
from .rig_methods import RigMethodStore
from .rig_recipes import RIG_LINK, RigRecipeService
from .tape_impact_recipes import TAPE_IMPACT_LINK, TapeImpactRecipeService
from .tape_recipes import TAPE_LINK, TapeMethod
from .tape_shear_recipes import TAPE_SHEAR_LINK

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.rig import RigConfig

MESH_HASH_KEY = "mesh_spec_hash"
LOAD_TEXTS: Mapping[str, str] = {"compression": "압축", "bending": "굽힘", "direct": DIRECT_NAME}      # 목록의 "시험" 글


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "recipe_id", msg),))


def missing_rig_error(rig_id: str) -> MatfitError:
    """레시피가 쓰는 시험기(같은 원본, 같은 ID)가 이 PC에 없다."""
    msg = f"시험기 {rig_id}가 이 PC에 없습니다. 시험기 탭에서 먼저 등록하세요"
    return MatfitError(ErrorCode.NOT_FOUND, msg, issues=(Issue(ErrorCode.NOT_FOUND, "rig_id", msg),))


def unfit_rig_error(rig_id: str) -> MatfitError:
    """같은 ID 시험기의 원본이 바뀌어 레시피의 시험기 설정이 지금 원본에 맞지 않는다."""
    msg = f"시험기 {rig_id}의 원본이 등록 때와 달라 이 레시피의 파트 역할을 쓸 수 없습니다"
    return MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "rig_sha256", msg),))


class RecipeLibraryKind:
    """종류별 어댑터 기본형. `service` = 그 종류 확정 서비스(`RecipeLinkService.service(kind)`, `ComboSource` 구현)."""

    kind: str = ""                                  # TestKind.recipe_link 값
    method_type: type
    subject: str = "PKG"                            # 화면 글의 대상 이름(테이프는 "시편")
    confirm_all: bool = False                       # 대상마다 방법의 일부 값만 쓴다: 모든 대상을 확정해야 등록할 수 있다
    skip: tuple[str, ...] = ("method_id", "applies_to", "library_ref", "note")      # 라이브러리에 넣지 않는 칸
    hidden: tuple[str, ...] = ()                    # body에는 넣지만 값 비교·표시에서 빼는 경로

    # -------------------------------------------------------------- 방법 ↔ 라이브러리 내용

    def body(self, method: Any) -> dict[str, object]:
        """방법 → 라이브러리에 적을 값(JSON, `skip` 칸 제외)."""
        data = to_jsonable(method)
        assert isinstance(data, dict)
        return {k: v for k, v in data.items() if k not in self.skip}

    def method(self, body: Mapping, method_id: str) -> Any:
        """라이브러리의 값 → 방법(`skip` 칸은 비움). 형식이 틀리거나 이 프로그램이 모르는 칸이 있으면 INVALID_INPUT —
        모르는 칸을 조용히 버리면 다른 조건으로 시험하게 된다(새 프로그램에서 등록한 레시피)."""
        data = {k: v for k, v in body.items() if k not in self.skip}
        try:
            out = decode(self.method_type, {**data, "method_id": method_id})
        except MatfitError as e:
            raise _invalid(f"시험 레시피 값을 읽을 수 없습니다: {e.message}") from e
        unknown = tuple(_unknown_fields(data, out))
        if unknown:
            raise _invalid(f"이 프로그램이 모르는 값이 있는 시험 레시피입니다({', '.join(unknown[:3])}). "
                           "프로그램을 새 버전으로 바꾼 뒤 쓰세요")
        return out

    def draft(self, service: Any, template: Mapping, rig_id: str | None) -> Any:
        """만드는 법만 적힌 기본 레시피(`template`) → 방법. 그런 기본 레시피가 없는 종류는 INVALID_INPUT."""
        raise _invalid(internal_error(f"만드는 법만 적힌 시험 레시피를 쓸 수 없는 종류: {self.kind}"))

    # -------------------------------------------------------------- 값·글

    def values(self, method: Any) -> Mapping[str, object]:
        """비교·표시용 값(`경로 → 값`). 시험기 이름처럼 PC마다 다를 수 있는 칸(`hidden`)은 뺀다."""
        return flatten(method, (*self.skip, *self.hidden))

    def summary(self, method: Any) -> tuple[str, str]:
        """목록의 "시험"·"방향" 글."""
        return "", ""

    def template_summary(self, template: Mapping) -> tuple[str, str]:
        """`summary`와 같은 글을 방법을 만들지 않고 `template`에서 얻는다(목록은 시험기가 없어도 나와야 한다)."""
        return "", ""

    # -------------------------------------------------------------- 시험기(쓰는 종류만)

    def rig(self, method: Any) -> "RigConfig | None":
        """방법이 쓰는 시험기 설정. 시험기를 쓰지 않는 종류는 None."""
        return None

    def with_rig(self, method: Any, config: "RigConfig") -> Any:
        """시험기 설정만 바꾼 방법."""
        raise _invalid(internal_error(f"시험기를 쓰지 않는 종류: {self.kind}"))

    def with_rigs(self, service: Any, rigs: Any) -> Any:
        """시험기 목록 `rigs`(쓰지 않고 해 보는 사본)를 보는 확정 서비스. 시험기를 쓰지 않는 종류는 그대로."""
        return service

    # -------------------------------------------------------------- 대상(PKG·시편)·외부 설정

    def supports(self, package: PackageSpec) -> bool:
        """이 종류의 시험을 적용할 수 있는 대상인가."""
        return any(package_test_issue(package, k.test_id) is None for k in TEST_KINDS.all()
                   if k.recipe_link == self.kind)

    def package_issues(self, service: Any, method: Any, package: PackageSpec) -> tuple[Issue, ...]:
        """저장하지 않은 방법 × 대상 치수 검사(메쉬 없이, 쓰기 없음)."""
        return tuple(service.package_issues(method, package))

    def context(self, service: Any, method: Any) -> dict[str, str]:
        """등록할 때 함께 남길 외부 설정 해시(방법에는 이름만 있고 내용은 프로그램·프로젝트 설정에 있는 것)."""
        return {}

    def context_warnings(self, service: Any, method: Any, context: Mapping) -> tuple[str, ...]:
        """등록 때 남긴 `context`가 이 프로젝트와 다르면 알릴 글."""
        return ()


class BendLibraryKind(RecipeLibraryKind):
    """굽힘(3점·4점) 시험 레시피 `BendMethod`. 대상은 적층 PKG, 시험기 없음, 메쉬 설정은 이름만 있어 내용 해시를 남긴다."""

    kind = BEND_LINK.kind
    method_type = BendMethod

    def summary(self, method: BendMethod) -> tuple[str, str]:
        kind = TEST_KINDS.get(method.test_id)
        sides = dict.fromkeys(side_name(c.orientation) for c in method.conditions)
        return kind.label if kind is not None else method.test_id, "·".join(sides)

    def context(self, service: BendRecipeService, method: BendMethod) -> dict[str, str]:
        return {MESH_HASH_KEY: service.mesh_hash(method.mesh_id)}

    def context_warnings(self, service: BendRecipeService, method: BendMethod, context: Mapping) -> tuple[str, ...]:
        want = context.get(MESH_HASH_KEY)
        if not want or want == service.mesh_hash(method.mesh_id):
            return ()
        return (f"메쉬 설정 {method.mesh_id}의 내용이 등록 때와 다릅니다",)


class _RigUsingKind(RecipeLibraryKind):
    """시험기를 쓰는 종류의 공통 부분. 시험기 이름은 PC마다 다를 수 있고, 밑면 구속은 시험기 원본에서 정해지므로 비교하지 않는다."""

    hidden = ("rig.rig_id", "rig.interface.base_fix", "rig.interface.base_sets")

    @staticmethod
    def _draft_rig(service: RigMethodStore, rig_id: str | None) -> "RigConfig":
        """만드는 법만 적힌 레시피를 채울 시험기의 지금 설정. 고른 시험기가 없으면 대역 시험기."""
        rig_id = rig_id or STANDIN_RIG_ID
        config = service.current_rig_config(rig_id)
        if config is None:
            raise missing_rig_error(rig_id)
        return config

    def rig(self, method: Any) -> "RigConfig":
        return method.rig

    def with_rig(self, method: Any, config: "RigConfig") -> Any:
        return dataclasses.replace(method, rig=config)

    def with_rigs(self, service: RigMethodStore, rigs: Any) -> RigMethodStore:
        return service.with_rigs(rigs)


class RigLibraryKind(_RigUsingKind):
    """시험기(CHIT) 시험 레시피 `RigMethod`. 대상은 적층·가져온 PKG."""

    kind = RIG_LINK.kind
    method_type = RigMethod

    def draft(self, service: RigRecipeService, template: Mapping, rig_id: str | None) -> RigMethod:
        load, side = self._template(template)
        return service.draft_method("draft", self._draft_rig(service, rig_id).rig_id, load, side)

    @staticmethod
    def _template(template: Mapping) -> tuple[Any, Any]:
        load, side = template.get("load_type"), template.get("side")
        if set(template) != {"load_type", "side"} or load not in LOAD_TEXTS or side not in ("front", "rear"):
            raise _invalid(f"기본 시험 레시피의 만드는 법을 읽을 수 없습니다: {dict(template)}")
        return load, side

    def summary(self, method: RigMethod) -> tuple[str, str]:
        return LOAD_TEXTS.get(method.chit.load_type, method.chit.load_type), side_name(method.chit.side)

    def template_summary(self, template: Mapping) -> tuple[str, str]:
        load, side = self._template(template)
        return LOAD_TEXTS[load], side_name(side)


class TapeLibraryKind(RecipeLibraryKind):
    """테이프 정적 시험 레시피 `TapeMethod`: DCB·ENF 지그, 마찰, 메쉬. 시험기와 방향이 없다. 시편 치수는 프로젝트의 시편이 갖는다."""

    kind = TAPE_LINK.kind
    method_type = TapeMethod
    subject = TAPE_LINK.noun
    confirm_all = True                              # DCB 확정은 ENF 지그 값을 보지 않는다

    def summary(self, method: TapeMethod) -> tuple[str, str]:
        return TAPE_STATIC.label, ""


class TapeImpactLibraryKind(_RigUsingKind):
    """테이프 고속 시험 레시피 `TapeImpactMethod`: 시험기 설정과 듀폰 지그(받침·지그 판·구멍·팁)·마찰·메쉬가 한 조합으로 저장된다.
    만드는 법(`template`)에는 정할 것이 없다: 고른 시험기에 지그의 처음 치수(`layout.default_spec`)를 쓴다."""

    layout = NORMAL
    kind = TAPE_IMPACT_LINK.kind
    method_type = NORMAL.method_type
    subject = TAPE_IMPACT_LINK.noun

    def draft(self, service: TapeImpactRecipeService, template: Mapping, rig_id: str | None) -> TapeImpactMethod:
        if template:
            raise _invalid(f"기본 시험 레시피의 만드는 법을 읽을 수 없습니다: {dict(template)}")
        return self.method_type("draft", self._draft_rig(service, rig_id), self.layout.default_spec())

    def summary(self, method: TapeImpactMethod) -> tuple[str, str]:
        return self.layout.test.label, ""

    def template_summary(self, template: Mapping) -> tuple[str, str]:
        return self.layout.test.label, ""


class TapeShearLibraryKind(TapeImpactLibraryKind):
    """테이프 고속 전단 시험 레시피 `TapeShearMethod`(단계 30): 노멀과 같고 지그의 방향만 다르다."""

    layout = SHEAR
    kind = TAPE_SHEAR_LINK.kind
    method_type = SHEAR.method_type
    subject = TAPE_SHEAR_LINK.noun


LIST_TEST = "압축(준정적·충격)"          # 라이브러리 목록의 "시험" 글: 한 레시피를 두 방식이 같이 쓴다


class CompressionLibraryKind(RecipeLibraryKind):
    """압축 시험 레시피 `CompressionMethod`(단계 29): 두 평판 ↔ 시편 마찰과 요소 크기. 시험기·방향이 없고 평판 크기는 시편에서
    자동이다. 시편 치수는 프로젝트의 시편이 갖는다. 준정적·충격 압축이 같은 레시피를 쓴다(방식은 케이스가 고른다)."""

    kind = COMPRESSION_LINK.kind
    method_type = CompressionMethod
    subject = COMPRESSION_LINK.noun

    def summary(self, method: CompressionMethod) -> tuple[str, str]:
        return LIST_TEST, ""

    def template_summary(self, template: Mapping) -> tuple[str, str]:
        return LIST_TEST, ""


def _unknown_fields(data: object, value: object, path: str = "") -> Iterator[str]:
    """JSON에는 있는데 DTO에는 없는 칸의 경로."""
    if isinstance(data, Mapping) and dataclasses.is_dataclass(value):
        names = {f.name for f in dataclasses.fields(value)}
        for k, v in data.items():
            if k not in names:
                yield f"{path}{k}"
            else:
                yield from _unknown_fields(v, getattr(value, k), f"{path}{k}.")
    elif isinstance(data, (list, tuple)) and isinstance(value, tuple):
        for a, b in zip(data, value):
            yield from _unknown_fields(a, b, path)


class RecipeLibraryKinds:
    """종류 이름 → 어댑터(등록 순서). 같은 어댑터 재등록은 무시, 같은 종류에 다른 어댑터는 REGISTRY_CONFLICT."""

    def __init__(self, kinds: tuple[RecipeLibraryKind, ...] = ()) -> None:
        self._kinds: dict[str, RecipeLibraryKind] = {}
        for k in kinds:
            self.register(k)

    def register(self, kind: RecipeLibraryKind) -> None:
        if not isinstance(kind, RecipeLibraryKind) or not kind.kind:
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"RecipeLibraryKind가 아니거나 종류 이름이 없음: {kind!r}"))
        old = self._kinds.get(kind.kind)
        if old is not None and old is not kind:
            raise MatfitError(ErrorCode.REGISTRY_CONFLICT, internal_error(f"이미 다른 어댑터로 등록된 라이브러리 종류: {kind.kind}"))
        self._kinds[kind.kind] = kind

    def unregister(self, kind: str) -> None:
        """등록을 지운다(시험·확장용). 없으면 아무것도 하지 않는다."""
        self._kinds.pop(kind, None)

    def require(self, kind: str) -> RecipeLibraryKind:
        found = self._kinds.get(kind)
        if found is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"시험 레시피 라이브러리를 쓰지 않는 시험 종류입니다: {kind!r}")
        return found

    def all(self) -> tuple[RecipeLibraryKind, ...]:
        return tuple(self._kinds.values())


RECIPE_LIBRARY_KINDS = RecipeLibraryKinds((BendLibraryKind(), RigLibraryKind(), TapeLibraryKind(), TapeImpactLibraryKind(),
                                           TapeShearLibraryKind(), CompressionLibraryKind()))


__all__ = ["RecipeLibraryKind", "BendLibraryKind", "RigLibraryKind", "TapeLibraryKind", "TapeImpactLibraryKind",
           "TapeShearLibraryKind", "CompressionLibraryKind", "RecipeLibraryKinds", "RECIPE_LIBRARY_KINDS", "missing_rig_error", "unfit_rig_error", "MESH_HASH_KEY", "LOAD_TEXTS"]
