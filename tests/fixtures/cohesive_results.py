"""점착 요소 1개 확인 덱의 합성 결과: `domain.cohesive` 법칙으로 외부 일 W(t)를 만들어 ASCII `glstat`·`binout`으로 쓴다."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.domain.cohesive import ModeLaw
from tests.fixtures.lsda_writer import lsda_bytes


def external_work(law: ModeLaw, thickness: float, rate: float | None, velocity: float, end: float,
                  n: int = 1000) -> np.ndarray:
    """면적 1 mm²의 [[t, W], …]: 응력을 변위로 적분(기록 간격마다 잘게 나눈 사다리꼴)."""
    sub = 20
    d = np.linspace(0.0, velocity * end, n * sub + 1)
    s = law.traction(d, thickness, rate)
    w = np.concatenate(([0.0], np.cumsum((s[1:] + s[:-1]) / 2 * np.diff(d))))
    return np.column_stack((np.linspace(0.0, end, n + 1), w[::sub]))


def glstat_ascii(work: np.ndarray) -> str:
    out = [" ls-dyna solver (synthetic)", ""]
    for t, w in work.tolist():
        out += [" dt of cycle        1 is controlled by solid           1 of part           1", "",
                f" time........................... {t:13.5E}", f" time step...................... {1e-6:13.5E}",
                f" kinetic energy................. {1e-9:13.5E}", f" internal energy................ {w:13.5E}",
                f" external work.................. {w:13.5E}", f" total energy................... {w:13.5E}", ""]
    return "\n".join(out) + "\n"


def glstat_binout(work: np.ndarray) -> bytes:
    items: dict[str, list] = {}
    for i, (t, w) in enumerate(work.tolist(), 1):
        items[f"/glstat/d{i:06d}/time"] = [t]
        items[f"/glstat/d{i:06d}/kinetic_energy"] = [1e-9]
        items[f"/glstat/d{i:06d}/external_work"] = [w]
    return lsda_bytes(items)
