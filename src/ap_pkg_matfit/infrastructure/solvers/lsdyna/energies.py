"""`glstat`의 에너지 이력 판독(계약 stage27-tape-static §4): ASCII `glstat` 글과 `binout*`의 `/glstat/dNNNNNN/…`.

binout 이름 `kinetic_energy`·`internal_energy`·`hourglass_energy`와, 내부 에너지에 지워진 요소의 몫이 들어 있는지는 실제
출력으로 확인하지 못했다(계약 §9). 아워글라스 에너지는 덱의 `*CONTROL_ENERGY` HGEN = 2일 때만 나오므로 없으면 0으로 본다.
"""
from __future__ import annotations

import math
import re

import numpy as np

from ap_pkg_matfit.domain.energy_check import EnergyHistory
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

_NAMES = ("kinetic", "internal", "hourglass")
_TIME_RE = re.compile(r"^\s*time\.{3,}\s*(\S+)")
_ENERGY_RE = re.compile(r"^\s*(kinetic|internal|hourglass) energy\s*\.{3,}\s*(\S+)")     # "eroded … energy" 줄은 다른 값
_DIR_RE = re.compile(r"/glstat/d\d+/")
_LONG_EXPONENT_RE = re.compile(r"(?<=\d)([+-]\d{3})$")


def _bad(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.OUTPUT_MISSING, msg)


def _number(text: str) -> float:
    """Fortran이 적은 수. 지수가 세 자리면 E가 빠지고(`1.23-101`), 칸을 넘치면 `****`가 된다. 숫자로 읽을 수 없으면 NaN으로
    두어 에너지 점검이 발산한 계산으로 알리게 한다."""
    try:
        return float(_LONG_EXPONENT_RE.sub(r"e\1", text.lower().replace("d", "e")))
    except ValueError:
        return math.nan


def _history(rows: list[tuple[float, dict[str, float]]], where: str) -> EnergyHistory:
    """시각 순으로 정리(같은 시각은 뒤의 것)한 이력. 운동·내부 에너지가 없는 기록은 쓰지 않는다."""
    table = {t: values for t, values in rows if "kinetic" in values and "internal" in values}
    if not table:
        raise _bad(f"{where}에 시각·운동 에너지·내부 에너지가 함께 있는 기록이 없습니다")
    times = sorted(table)
    return EnergyHistory(np.array(times), *(np.array([table[t].get(n, 0.0) for t in times]) for n in _NAMES))


def parse_glstat_energies(text: str) -> EnergyHistory:
    """ASCII `glstat` → 에너지 이력. `time....` 줄부터 다음 `time....` 줄까지가 한 기록이다."""
    rows: list[tuple[float, dict[str, float]]] = []
    for line in text.splitlines():
        if m := _TIME_RE.match(line):
            rows.append((_number(m.group(1)), {}))
        elif rows and (m := _ENERGY_RE.match(line)):
            rows[-1][1][m.group(1)] = _number(m.group(2))
    return _history(rows, "glstat")


def binout_energies(tree: dict[str, np.ndarray]) -> EnergyHistory | None:
    """`binout*` 트리(`lsda.read_lsda`) → 에너지 이력. glstat 묶음이 없으면 None."""
    dirs = sorted({m.group(0) for p in tree if (m := _DIR_RE.match(p))})
    if not dirs:
        return None
    rows = [(float(tree[f"{d}time"][0]), {n: float(tree[f"{d}{n}_energy"][0]) for n in _NAMES if f"{d}{n}_energy" in tree})
            for d in dirs if f"{d}time" in tree]
    names = sorted({p.rsplit("/", 1)[1] for p in tree if _DIR_RE.match(p)})
    return _history(rows, f"binout의 glstat(있는 이름: {', '.join(names[:20])})")


__all__ = ["binout_energies", "parse_glstat_energies"]
