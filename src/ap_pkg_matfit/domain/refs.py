"""아티팩트·작업공간 참조."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, NewType, Self

RunId = NewType("RunId", str)


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    artifact_id: str
    path: str  # 프로젝트 상대 POSIX
    kind: str
    format_version: int
    sha256: str

    @classmethod
    def from_json(cls, data: Mapping[str, object]) -> Self:
        return cls(
            artifact_id=str(data["artifact_id"]),
            path=str(data["path"]),
            kind=str(data["kind"]),
            format_version=int(data["format_version"]),  # type: ignore[call-overload]
            sha256=str(data["sha256"]),
        )


@dataclass(frozen=True, slots=True)
class WorkspaceRef:
    path: str  # 프로젝트 상대 POSIX 폴더

    @classmethod
    def from_json(cls, data: Mapping[str, object]) -> Self:
        return cls(path=str(data["path"]))
