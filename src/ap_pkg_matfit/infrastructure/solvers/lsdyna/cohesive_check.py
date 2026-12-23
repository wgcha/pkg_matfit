"""점착 요소 1개 확인 덱(계약 stage26-tape-cohesive §9): `main.k` 글과 `glstat` 외부 일 판독.

1 × 1 mm × 두께의 8절점 요소 하나(ELFORM 19)를 아래 면은 고정하고 위 면만 한 방향으로 등속 이동한다. 절점 1~4 = 아래 면,
5~8 = 위 면(두께 방향 = z). 결과는 `binout*`의 `/glstat/dNNNNNN/{time, external_work}` 또는 ASCII `glstat`에서 읽는다 —
`external_work` 이름은 실제 출력으로 확인하지 못했다.
"""
from __future__ import annotations

import re

import numpy as np

from ap_pkg_matfit.application.ports import CohesiveCheckRun
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from ...files.project_files import LocalProjectFiles
from .deck import MATERIAL_FILE, _f, _hdr, _row
from .lsda import read_lsda

ELFORM_COHESIVE = 19
GLSTAT_STEPS = 1000                # 끝 시각 / 이 값 = 이력 간격
D3PLOT_STATES = 20
_DOF = {"x": 1, "z": 3}
_NUM = r"\s*([-+]?[\d.]+(?:[eEdD][-+]?\d+)?)"
_TIME_RE = re.compile(r"^\s*time\.{3,}" + _NUM)
_WORK_RE = re.compile(r"^\s*external work\.{3,}" + _NUM)


def deck_text(run: CohesiveCheckRun) -> str:
    end, h = run.end_time_s, run.thickness_mm
    corners = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    nodes = [(x, y, z) for z in (0.0, h) for x, y in corners]
    free = _DOF[run.axis]
    L: list[str] = ["*KEYWORD", "*TITLE", f"matfit cohesive check {run.name}",
                    f"$# units: {U.REQUIRED_UNIT_SYSTEM}",
                    "*CONTROL_TERMINATION", _hdr(("endtim", "endcyc", "dtmin", "endeng", "endmas")),
                    _row((end, 0, 0.0, 0.0, 0.0)),
                    "*CONTROL_TIMESTEP",
                    _hdr(("dtinit", "tssfac", "isdo", "tslimt", "dt2ms", "lctm", "erode", "ms1st")),
                    _row((0.0, 0.9, 0, 0.0, 0.0, 0, 0, 0)),
                    "*CONTROL_ENERGY", _hdr(("hgen", "rwen", "slnten", "rylen")), _row((2, 2, 2, 2)),
                    "*DATABASE_GLSTAT", _hdr(("dt", "binary", "lcur", "ioopt")), _row((end / GLSTAT_STEPS, 3, 0, 1)),
                    "*DATABASE_BINARY_D3PLOT", _hdr(("dt", "lcdt", "beam", "npltc", "psetid")),
                    _row((end / D3PLOT_STATES, 0, 0, 0, 0)),
                    "*NODE", "$#" + "nid".rjust(6) + "".join(n.rjust(16) for n in ("x", "y", "z")) + "tc".rjust(8)
                    + "rc".rjust(8)]
    L += [_f(i, 8) + _f(x, 16) + _f(y, 16) + _f(z, 16) + _f(0, 8) + _f(0, 8) for i, (x, y, z) in enumerate(nodes, 1)]
    L += ["*ELEMENT_SOLID", _hdr(("eid", "pid", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "n8"), 8),
          _row((1, 1, *range(1, 9)), 8),
          "*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((1, ELFORM_COHESIVE, 0)),
          "*PART", "$# title", "tape", _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid")),
          _row((1, 1, 1, 0, 0, 0, 0, 0)),
          "*BOUNDARY_SPC_NODE", _hdr(("nid", "cid", "dofx", "dofy", "dofz", "dofrx", "dofry", "dofrz"))]
    L += [_row((n, 0, 1, 1, 1, 0, 0, 0)) for n in range(1, 5)]
    L += [_row((n, 0, *(int(d != free) for d in (1, 2, 3)), 0, 0, 0)) for n in range(5, 9)]
    L += ["*DEFINE_CURVE", _hdr(("lcid", "sidr", "sfa", "sfo", "offa", "offo", "dattyp")),
          _row((1, 0, 1.0, 1.0, 0.0, 0.0, 0)),
          "$#" + "a1".rjust(18) + "o1".rjust(20), _row((0.0, 1.0), 20), _row((end, 1.0), 20),
          "*BOUNDARY_PRESCRIBED_MOTION_NODE", _hdr(("nid", "dof", "vad", "lcid", "sf"))]
    L += [_row((n, free, 0, 1, run.velocity_mm_s)) for n in range(5, 9)]
    L += ["*INCLUDE", MATERIAL_FILE, "*END"]
    return "\n".join(L) + "\n"


def _bad(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.OUTPUT_MISSING, msg)


def _series(rows: list[tuple[float, float]]) -> np.ndarray:
    a = np.array(sorted(rows), dtype=float).reshape(-1, 2)
    return a[np.concatenate(([True], np.diff(a[:, 0]) > 0))]


def parse_glstat(text: str) -> np.ndarray:
    """ASCII `glstat` → [[시각, 외부 일], …]. `time....`·`external work....` 줄만 짝지어 읽는다."""
    rows: list[tuple[float, float]] = []
    t: float | None = None
    for line in text.splitlines():
        m = _TIME_RE.match(line)
        if m:
            t = float(m.group(1).lower().replace("d", "e"))
            continue
        m = _WORK_RE.match(line)
        if m and t is not None:
            rows.append((t, float(m.group(1).lower().replace("d", "e"))))
            t = None
    if not rows:
        raise _bad("glstat에 시각·외부 일(external work) 줄이 없습니다")
    return _series(rows)


def binout_glstat(tree: dict[str, np.ndarray]) -> np.ndarray | None:
    """`binout*` 트리 → [[시각, 외부 일], …]. glstat 묶음이 없으면 None."""
    dirs = {p.rsplit("/", 1)[0] for p in tree if re.match(r"/glstat/d\d+/", p)}
    if not dirs:
        return None
    rows = [(float(tree[f"{d}/time"][0]), float(tree[f"{d}/external_work"][0])) for d in dirs
            if f"{d}/time" in tree and f"{d}/external_work" in tree]
    if not rows:
        have = sorted({p.rsplit("/", 1)[1] for p in tree if p.startswith("/glstat/d")})
        raise _bad(f"binout의 glstat에 external_work가 없습니다(있는 이름: {', '.join(have[:20])})")
    return _series(rows)


class LsDynaCohesiveCheck:  # CohesiveCheckIO
    def __init__(self, files: LocalProjectFiles) -> None:
        self._files = files

    def deck_text(self, run: CohesiveCheckRun) -> str:
        return deck_text(run)

    def occupied(self) -> bool:
        root = self._files.root
        return root.exists() and (not root.is_dir() or any(root.iterdir()))

    def _binout(self, name: str) -> list[str]:
        return [n for n in self._files.list_names(name, "binout") if not n.endswith((".tmp", ".lock"))]

    def result_files(self, name: str) -> tuple[str, ...]:
        glstat = f"{name}/glstat"
        return (*self._binout(name), *((glstat,) if self._files.exists(glstat) else ()))

    def external_work(self, name: str) -> np.ndarray | None:
        names = self._binout(name)
        work = binout_glstat(read_lsda(self._files.read_bytes(n) for n in names)) if names else None
        if work is None and self._files.exists(f"{name}/glstat"):
            work = parse_glstat(self._files.read_bytes(f"{name}/glstat").decode("latin-1"))
        return work


__all__ = ["LsDynaCohesiveCheck", "binout_glstat", "deck_text", "parse_glstat"]
