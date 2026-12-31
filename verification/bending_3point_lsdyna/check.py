"""LS-DYNA 결과를 matfit 판독기로 읽어 답(reference/reference.csv)과 비교한다.

사용: python check.py 1_quick    (또는 2_main). numpy·pyyaml만 있으면 된다.
결과는 화면과 `<덱 폴더>/check_result.txt`, 곡선은 `<덱 폴더>/check_curve.csv`에 남는다.
종료 코드: 0 통과, 1 기준 밖, 2 결과를 읽지 못함.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))

import numpy as np  # noqa: E402

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping, RawResultRef, WorkspaceRef  # noqa: E402
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader  # noqa: E402

GAP = 0.01                      # 압자가 시편에 닿기 전 틈(mm)
K_TOL, F_TOL, BAL_TOL = 3.0, 5.0, 5.0      # 강성, 하중, 압자-받침 균형 허용 차이(%)
# matfit이 이 덱과 함께 만든 출력 매핑 그대로
PUNCH = OutputMapping((ChannelMap("punch_force", "rcforc", 3, "z", -1.0),
                       ChannelMap("punch_displacement", "rbdout", 103, "z", -1.0)),
                      (("force_displacement", "punch_displacement", "punch_force"),))
SUPPORT = OutputMapping((ChannelMap("punch_force", "rcforc", 1, "z", 1.0),
                         ChannelMap("punch_force", "rcforc", 2, "z", 1.0),
                         ChannelMap("punch_displacement", "rbdout", 103, "z", -1.0)),
                        (("force_displacement", "punch_displacement", "punch_force"),))


def read(folder: str, mapping: OutputMapping):
    r = LsDynaResultReader(LocalProjectFiles(HERE)).read(RawResultRef(f"check.{folder}", WorkspaceRef(folder), ()), mapping)
    c = dict(r.curves)["force_displacement"]
    return r, np.asarray(c.x) - GAP, np.asarray(c.y)


def around(x, y, at: float, half: float = 0.03) -> float:
    """진동을 줄이려고 `at` 앞뒤 ±half mm를 직선으로 맞춘 값."""
    m = np.abs(x - at) <= half
    return float(np.polyval(np.polyfit(x[m] - at, y[m], 1), 0.0))


def slope(x, y) -> float:
    m = (x >= 0.02) & (x <= 0.13)
    return float(np.polyfit(x[m], y[m], 1)[0])


def solver_info(folder: Path) -> list[str]:
    out = []
    for name in ("d3hsp", "messag", "mes0000"):
        p = folder / name
        if not p.is_file():
            continue
        with p.open("r", encoding="utf-8", errors="replace") as f:
            text = f.read(200_000)
            tail = text if p.stat().st_size < 200_000 else p.read_bytes()[-100_000:].decode("utf-8", "replace")
        for pat, label, src in ((r"Version\s*:\s*([^|\n]+)", "LS-DYNA 버전", text),
                                (r"Elapsed time\s+(\d+)", "걸린 시간(초)", tail)):
            if not any(o.startswith(label) for o in out) and (m := re.search(pat, src)):
                out.append(f"{label}: {m.group(1).strip()}")
    return out


def main(argv: list[str]) -> int:
    folder = (argv[0] if argv else "1_quick").strip("\\/")
    base = HERE / folder
    try:
        res, x, f = read(folder, PUNCH)
        _, xs, fs = read(folder, SUPPORT)
    except Exception as e:  # noqa: BLE001 - 판독 실패 자체가 확인하려는 결과다
        files = sorted(p.name for p in base.iterdir()) if base.is_dir() else []
        lines = [f"[{folder}] 결과를 읽지 못함: {type(e).__name__}: {e}", "폴더 안 파일: " + ", ".join(files)]
        print("\n".join(lines))
        if base.is_dir():
            (base / "check_result.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 2
    ref = np.loadtxt(HERE / "reference" / "reference.csv", delimiter=",", skiprows=1)
    rows = [("초기 강성(N/mm)", slope(ref[:, 0], ref[:, 1]) if len(ref) > 9 else 0.0, slope(x, f), K_TOL)]
    for d in (0.25, 0.5, 1.0, 1.5, 1.9):
        if x[-1] >= d + 0.03:
            rows.append((f"처짐 {d} mm 하중(N)", float(np.interp(d, ref[:, 0], ref[:, 1])), around(x, f, d), F_TOL))
    d = min(1.5, float(x[-1]) - 0.05)
    rows.append(("압자 하중 대 받침 하중 합(N)", around(xs, fs, d), around(x, f, d), BAL_TOL))
    lines, ok = [f"[{folder}] matfit 판독기로 읽음, 곡선 점 {len(x)}개, 마지막 처짐 {x[-1]:.3f} mm, 종료 {res.termination}"], \
        res.termination == "normal"
    lines += solver_info(base)
    for name, a, b, tol in rows:
        diff = (b / a - 1.0) * 100.0 if a else float("nan")
        good = abs(diff) <= tol
        ok &= good
        lines.append(f"{'통과' if good else '기준 밖'} | {name} | 답 {a:.1f} | LS-DYNA {b:.1f} | 차이 {diff:+.1f} % (기준 {tol:g} %)")
    lines.append("결과: " + ("통과" if ok else "기준 밖"))
    print("\n".join(lines))
    (base / "check_result.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    np.savetxt(base / "check_curve.csv", np.c_[x, f], delimiter=",", header="displacement_mm,force_N", comments="", fmt="%.6g")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
