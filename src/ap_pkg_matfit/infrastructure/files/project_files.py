"""프로젝트 폴더 파일 IO: 원자적 쓰기(임시 → fsync → 해시 재확인 → os.replace)와 해시 검증 읽기."""
from __future__ import annotations

import json
import os
import shutil
import stat
import uuid
from pathlib import Path, PurePosixPath

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, sha256_bytes
from ap_pkg_matfit.domain.refs import ArtifactRef

from .replacing import attempts, is_file, read_bytes


# Windows 재분석 태그: 연결 지점(junction)·심볼릭 링크(stat 모듈의 IO_REPARSE_TAG_* 상수는 Windows에만 있다)
_LINK_REPARSE_TAGS = (getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
                      getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C))


def _is_link(p: Path) -> bool:
    """심볼릭 링크 또는 Windows 연결 지점(junction)인가. Python 3.11의 `is_symlink()`는 junction을 링크로 보지 않아
    `os.path.isjunction`(3.12+)과, Windows에서는 lstat의 재분석 지점 속성·태그로도 확인한다(클라우드 동기화 자리
    표시자처럼 링크가 아닌 재분석 지점은 링크로 보지 않는다 — 그런 경우도 `remove_dir`의 실제 경로 검사가 막는다)."""
    if p.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(p):
        return True
    try:
        st = os.lstat(p)
    except OSError:
        return False
    if not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:   # Windows에만 있는 값
        return False
    tag = getattr(st, "st_reparse_tag", None)
    return tag is None or tag in _LINK_REPARSE_TAGS


def _break_hardlink(p: Path) -> None:
    """`p`가 다른 이름과 같은 inode를 공유하면(st_nlink > 1) 같은 폴더 임시 파일에 복사한 뒤 os.replace로 바꾼다.
    없거나 공유하지 않으면 아무것도 하지 않는다."""
    try:
        st = os.stat(p)
    except FileNotFoundError:
        return
    if st.st_nlink <= 1:
        return
    tmp = p.parent / f".tmp-{uuid.uuid4().hex[:12]}"
    try:
        shutil.copy2(p, tmp)
        os.chmod(tmp, stat.S_IMODE(os.stat(tmp).st_mode) | stat.S_IWRITE)
        for attempt in attempts():
            with attempt:
                os.replace(tmp, p)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


class LocalProjectFiles:  # ProjectFiles
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._written: dict[str, str] = {}      # 이 프로그램이 마지막으로 쓴 파일의 해시(`last_written`)

    def last_written(self, rel: str) -> str | None:
        """이 객체가 `rel`에 마지막으로 쓴 내용의 SHA-256(폴더째 지웠으면 "", 쓴 적이 없으면 None). 파일이 달라졌을 때 이 창이
        바꾼 것인지 다른 프로그램이 바꾼 것인지 가린다. 양이 많은 실행 결과(`runs/`)는 적지 않는다."""
        key = str(PurePosixPath(rel))
        return next((self._written[k] for k in (key, *(f"{p}/" for p in PurePosixPath(key).parents)) if k in self._written),
                    None)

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
                raise MatfitError(ErrorCode.HASH_MISMATCH, f"임시 파일이 기록과 다릅니다: {rel}")
            if not rel.startswith("runs/"):             # 바꾸기 전에 적는다: 바뀐 파일을 본 쪽이 늘 이 기록을 찾게
                self._written[str(PurePosixPath(rel))] = sha
            for attempt in attempts():
                with attempt:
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
        if not is_file(p):
            raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {rel}")
        data = read_bytes(p)
        if expect_sha256 is not None and sha256_bytes(data) != expect_sha256:
            raise MatfitError(ErrorCode.HASH_MISMATCH, f"파일이 확정 당시와 다릅니다: {rel}",
                              detail=(("path", rel), ("expected", expect_sha256)))
        return data

    def read_json(self, rel: str) -> object:
        try:
            return json.loads(self.read_bytes(rel))
        except json.JSONDecodeError as e:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"JSON 형식 오류: {rel}: {e}") from e

    def exists(self, rel: str) -> bool:
        return is_file(self._abs(rel))

    def remove_dir(self, rel_dir: str, within: str) -> bool:
        """폴더 `rel_dir`과 그 안의 파일을 지운다. `rel_dir`이 프로젝트 폴더 `within` 바로 아래의 일반 폴더가 아니면
        (그 폴더 자신·밖·더 깊은 곳·링크/연결 지점) 아무것도 지우지 않고 INVALID_INPUT. 실제 경로(링크 해석)도
        `within`의 실제 경로 바로 아래의 같은 이름이어야 한다 — 링크 판별을 놓쳐도(예: Python 3.11의 Windows
        연결 지점) 다른 폴더(이웃 레시피 등)를 지우지 않게. 없으면 False."""
        base = self._abs(within).resolve()
        root = self.root.resolve()
        target = self._abs(rel_dir)
        if not (target.exists() or target.is_symlink()):
            return False
        real = target.resolve()
        if (root not in base.parents or _is_link(target) or not target.is_dir() or real == base
                or real.parent != base or real.name != target.name):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{within} 안의 폴더가 아니어서 지우지 않는다: {rel_dir}")
        gone = f"{PurePosixPath(rel_dir)}/"
        for key in [k for k in list(self._written) if k.startswith(gone)]:
            self._written.pop(key, None)
        self._written[gone] = ""
        shutil.rmtree(real)
        return True

    def list_names(self, rel_dir: str, prefix: str) -> list[str]:
        """`rel_dir` 바로 아래에서 이름이 `prefix`로 시작하는 파일의 상대 경로(이름순)."""
        d = self._abs(rel_dir)
        if not d.is_dir():
            return []
        return sorted(f"{rel_dir}/{p.name}" for p in d.iterdir() if p.is_file() and p.name.startswith(prefix))

    def append_line(self, rel: str, line: str) -> None:
        """추가 전용 로그(jsonl). 결과 파일이 아니므로 원자적 교체 대상이 아니다. 하드링크(v1 변환 복사본이 원본과
        공유하는 runs/ 파일, 단계 18 D3 §3.2)면 제자리에 덧붙이기 전에 같은 폴더의 사본으로 바꾼다 — 원본을 고치지 않게."""
        p = self._abs(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        _break_hardlink(p)
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(line.rstrip("\n") + "\n")
            f.flush()
            os.fsync(f.fileno())
