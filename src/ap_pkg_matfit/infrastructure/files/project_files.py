"""프로젝트 폴더 파일 IO: 원자적 쓰기(임시 → fsync → 해시 재확인 → os.replace)와 해시 검증 읽기."""
from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path, PurePosixPath

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, sha256_bytes
from ap_pkg_matfit.domain.refs import ArtifactRef


class LocalProjectFiles:  # ProjectFiles
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _abs(self, rel: str) -> Path:
        p = PurePosixPath(rel)
        if not rel or "\\" in rel or p.is_absolute() or ".." in p.parts or ":" in rel:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"프로젝트 상대 POSIX 경로가 아니다: {rel!r}")
        return self.root.joinpath(*p.parts)

    def write_bytes_atomic(self, rel: str, data: bytes, kind: str, format_version: int = 1) -> ArtifactRef:
        target = self._abs(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        # 임시 이름은 대상 이름과 무관하게 짧게: Windows MAX_PATH(260) 초과로 os.replace가 실패하지 않도록(이슈 #15)
        tmp = target.parent / f".tmp-{uuid.uuid4().hex[:12]}"
        sha = sha256_bytes(data)
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if sha256_bytes(tmp.read_bytes()) != sha:
                raise MatfitError(ErrorCode.HASH_MISMATCH, f"임시 파일 해시 불일치: {rel}")
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return ArtifactRef(artifact_id=f"{kind}-{sha[:12]}", path=str(PurePosixPath(rel)), kind=kind,
                           format_version=format_version, sha256=sha)

    def write_json_atomic(self, rel: str, obj: object, kind: str) -> ArtifactRef:
        return self.write_bytes_atomic(rel, canonical_json(obj) + b"\n", kind)

    def read_bytes(self, rel: str, expect_sha256: str | None = None) -> bytes:
        p = self._abs(rel)
        if not p.is_file():
            raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {rel}")
        data = p.read_bytes()
        if expect_sha256 is not None and sha256_bytes(data) != expect_sha256:
            raise MatfitError(ErrorCode.HASH_MISMATCH, f"해시 불일치: {rel}",
                              detail=(("path", rel), ("expected", expect_sha256)))
        return data

    def read_json(self, rel: str) -> object:
        try:
            return json.loads(self.read_bytes(rel))
        except json.JSONDecodeError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"JSON 형식 오류: {rel}: {e}") from e

    def exists(self, rel: str) -> bool:
        return self._abs(rel).is_file()

    def remove_dir(self, rel_dir: str, within: str) -> bool:
        """폴더 `rel_dir`과 그 안의 파일을 지운다. 실제 경로(링크 해석)가 프로젝트 폴더 `within`의 하위 폴더가
        아니면(그 폴더 자신·밖·링크) 아무것도 지우지 않고 INVALID_INPUT. 없으면 False."""
        base = self._abs(within).resolve()
        root = self.root.resolve()
        target = self._abs(rel_dir)
        if not (target.exists() or target.is_symlink()):
            return False
        real = target.resolve()
        if (root not in base.parents or target.is_symlink() or not target.is_dir() or real == base
                or base not in real.parents):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{within} 안의 폴더가 아니어서 지우지 않는다: {rel_dir}")
        shutil.rmtree(real)
        return True

    def list_names(self, rel_dir: str, prefix: str) -> list[str]:
        """`rel_dir` 바로 아래에서 이름이 `prefix`로 시작하는 파일의 상대 경로(이름순)."""
        d = self._abs(rel_dir)
        if not d.is_dir():
            return []
        return sorted(f"{rel_dir}/{p.name}" for p in d.iterdir() if p.is_file() and p.name.startswith(prefix))

    def append_line(self, rel: str, line: str) -> None:
        """추가 전용 로그(jsonl). 결과 파일이 아니므로 원자적 교체 대상이 아니다."""
        p = self._abs(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(line.rstrip("\n") + "\n")
            f.flush()
            os.fsync(f.fileno())
