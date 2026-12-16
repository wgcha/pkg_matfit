"""추가 전용 한 줄 기록(`LineAppender`): 에이전트 감사 로그(`agent/audit.jsonl`) 등. 결과 파일이 아니므로 원자적 교체를
하지 않고, 한 줄씩 `"a"` 모드로 붙인 뒤 디스크에 내린다(flush + fsync)."""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

MAX_LINE_BYTES = 16 * 1024      # 한 줄 상한(UTF-8, 줄바꿈 포함 전)


class LocalLineAppender:  # LineAppender
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _abs(self, rel: str) -> Path:
        p = PurePosixPath(rel)
        if (not rel or "\\" in rel or ":" in rel or p.is_absolute() or ".." in p.parts
                or any(part in ("", ".") for part in rel.split("/"))):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"프로젝트 상대 POSIX 경로가 아니다: {rel!r}")
        return self.root.joinpath(*p.parts)

    def append_line(self, rel: str, line: str) -> None:
        target = self._abs(rel)
        if "\n" in line or "\r" in line:
            raise MatfitError(ErrorCode.INVALID_INPUT, "한 줄 기록에 줄바꿈이 있다")
        data = line.encode("utf-8")
        if len(data) > MAX_LINE_BYTES:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"한 줄 기록이 상한({MAX_LINE_BYTES} B)을 넘는다: {len(data)} B")
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
