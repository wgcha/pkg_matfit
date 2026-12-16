"""v1 변환 시험 보조(단계 18 D3 §7.3–§7.5): 원본 스냅샷(sha + mtime), 변환, 조합 전부 확정, v2 앱."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from tests.fixtures.v1_projects import FixedClock


def tree_snapshot(root: Path) -> dict[str, tuple]:
    """모든 파일 (크기, sha, mtime_ns) + 폴더 mtime_ns. 원본 불변 단언용(§7.4)."""
    out: dict[str, tuple] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        out[f"{rel_dir}/"] = ("dir", os.stat(dirpath).st_mtime_ns)
        for n in filenames:
            p = os.path.join(dirpath, n)
            st = os.stat(p)
            with open(p, "rb") as f:
                h = hashlib.sha256(f.read()).hexdigest()
            out[f"{rel_dir}/{n}"] = (st.st_size, h, st.st_mtime_ns)
    return out


def migration(library_root: Path | None = None) -> Any:
    from ap_pkg_matfit.bootstrap import build_v1_migration
    return build_v1_migration(library_root)


def v2_app(root: Path, profile: str = "mock_test") -> Any:
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from tests.fixtures.make_project import Sleeper
    return build_app(Path(root), profile, AppOverrides(clock=FixedClock(), sleep=Sleeper(), launch_worker=False))


def confirm_all(app: Any) -> list[tuple[str, str]]:
    """모든 방법 × 적용 PKG 조합 확정(→ 케이스 자동 연결). 실패 (조합, message) 목록."""
    links = app.recipe_links
    groups: dict[tuple[str, str], list[str]] = {}
    for st in links.combo_table():
        if st.package_id:
            groups.setdefault((st.kind, st.method_id), []).append(st.package_id)
    errs = []
    for (kind, mid), pkgs in groups.items():
        for r in links.confirm_combos(kind, mid, pkgs):
            if r.error is not None:
                errs.append((r.combo_id, r.error.message))
    return errs


def close(app: Any) -> None:
    store = getattr(app.run_service, "_store", None)
    if store is not None and hasattr(store, "close"):
        store.close()


__all__ = ["tree_snapshot", "migration", "v2_app", "confirm_all", "close"]
