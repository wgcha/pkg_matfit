"""플러그인 Registry: 시험·재료·최적화기·솔버 제공자를 `<id>@<version>`으로 등록·조회한다."""
from __future__ import annotations

import re
from typing import Literal, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.labels import internal_error

from .ports import ExecutionProfile

Kind = Literal["test", "material", "optimizer", "solver"]
_KINDS = ("test", "material", "optimizer", "solver")
_REF_RE = re.compile(r"^[a-z0-9_.]+@[0-9]+$")


class Registry:
    def __init__(self) -> None:
        self._items: dict[str, dict[str, object]] = {k: {} for k in _KINDS}

    def _kind(self, kind: str) -> dict[str, object]:
        if kind not in self._items:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 플러그인 종류: {kind!r}")
        return self._items[kind]

    def register(self, kind: Kind, ref: str, provider: object) -> None:
        items = self._kind(kind)
        if not isinstance(ref, str) or not _REF_RE.match(ref):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"플러그인 참조 형식 오류: {ref!r}")
        if ref in items:
            raise MatfitError(ErrorCode.REGISTRY_CONFLICT, f"이미 등록됨: {kind} {ref}")
        items[ref] = provider

    def get(self, kind: Kind, ref: str) -> object:
        items = self._kind(kind)
        if ref not in items:
            raise MatfitError(ErrorCode.NOT_FOUND, f"등록되지 않은 {kind}: {ref!r}",
                              detail=(("kind", kind), ("ref", str(ref))))
        return items[ref]

    def refs(self, kind: Kind) -> tuple[str, ...]:
        return tuple(sorted(self._kind(kind)))

    def check_combination(self, solver_ref: str, test_ref: str, material_ref: str) -> Sequence[Issue]:
        issues: list[Issue] = []
        for kind, ref in (("solver", solver_ref), ("test", test_ref), ("material", material_ref)):
            if ref not in self._items[kind]:
                issues.append(Issue(ErrorCode.NOT_FOUND, kind, f"등록되지 않은 {kind}: {ref!r}"))
        if issues:
            return tuple(issues)
        provider = self._items["solver"][solver_ref]
        caps = provider.capabilities()  # type: ignore[attr-defined]
        if test_ref not in caps.tests:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "test",
                                f"솔버 {solver_ref}가 시험 {test_ref}를 지원하지 않는다"))
        if material_ref not in caps.material_models:
            issues.append(Issue(ErrorCode.INVALID_INPUT, "material",
                                f"솔버 {solver_ref}가 재료 모델 {material_ref}를 지원하지 않는다"))
        else:
            comps = provider.components(  # type: ignore[attr-defined]
                ExecutionProfile(profile_id="combination_check", solver_ref=solver_ref))
            if material_ref not in dict(comps.encoders):
                issues.append(Issue(ErrorCode.INVALID_INPUT, "material",
                                    internal_error(f"솔버 {solver_ref}에 {material_ref} 인코더가 없음")))
        return tuple(issues)
