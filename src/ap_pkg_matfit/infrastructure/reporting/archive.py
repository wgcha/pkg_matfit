"""요약 아카이브 `archives/<run_id>.zip` (원시 대용량 출력 제외, 최상위 hashes.json)."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path, PurePosixPath

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.refs import ArtifactRef

from ..files.project_files import LocalProjectFiles

_TREES = ("snapshot", "results", "publish", "logs")
_JOB_FILES = ("main.k", "material.k", "done.json")
_DATE = (1980, 1, 1, 0, 0, 0)


class ZipArchiver:  # Archiver
    def __init__(self, files: LocalProjectFiles) -> None:
        self._files = files

    def _members(self, run_root: Path) -> list[str]:
        out: list[str] = []
        if (run_root / "manifest.json").is_file():
            out.append("manifest.json")
        for tree in _TREES:
            base = run_root / tree
            if base.is_dir():
                out += [p.relative_to(run_root).as_posix() for p in base.rglob("*")
                        if p.is_file() and ".tmp-" not in p.name]
        jobs = run_root / "jobs"
        if jobs.is_dir():
            for attempt in jobs.glob("*/attempt-*"):
                for p in attempt.iterdir():
                    if p.is_file() and (p.name in _JOB_FILES or p.suffix == ".log"):
                        out.append(p.relative_to(run_root).as_posix())
        return sorted(set(out))

    def write(self, run_id: str, target_rel: str) -> ArtifactRef:
        run_root = self._files.root / "runs" / run_id
        if not run_root.is_dir():
            raise MatfitError(ErrorCode.NOT_FOUND, f"실행 폴더 없음: runs/{run_id}")
        hashes: dict[str, str] = {}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel in self._members(run_root):
                data = run_root.joinpath(*PurePosixPath(rel).parts).read_bytes()
                hashes[rel] = sha256_bytes(data)
                info = zipfile.ZipInfo(rel, date_time=_DATE)
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, data)
            body = json.dumps({"run_id": run_id, "scope": "summary", "files": hashes}, sort_keys=True,
                              indent=1, ensure_ascii=False).encode("utf-8") + b"\n"
            info = zipfile.ZipInfo("hashes.json", date_time=_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, body)
        # 임시 파일 → os.replace (LocalProjectFiles 원자적 쓰기). 완료 전 실패하면 대상 파일이 생기지 않는다.
        return self._files.write_bytes_atomic(target_rel, buf.getvalue(), kind="archive")
