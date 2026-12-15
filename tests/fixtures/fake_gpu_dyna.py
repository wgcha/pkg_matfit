"""가짜 GPU Dyna(이슈 #34 형식): `<input> --out <prefix> [--device D] [--fp64]`로 `<prefix>_hist.csv`·
`_fd.csv`·`_meta.json`을 만든다. 시험용.

힘은 가짜 LS-DYNA(fake_lsdyna.py)와 같은 강성에 `--scale F`를 곱한다(GPU·LS-DYNA 차이 흉내).
강체 펀치는 `rb<pid>_d*`, 처방 운동 절점 세트(탄성 압자)는 `pm<k>_set<sid>_dof<d>_disp` 열로 변위를 낸다.
`--unsupported KW`: "지원하지 않는 키워드" 메시지 후 종료 2. `--overflow`: meta의 candidate_overflow=3.
`--no-pm`: 처방 운동 절점 세트 열을 내지 않는다(예전 GPU 출력 흉내).
받은 인자는 `gpu_args.json`에 남긴다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_lsdyna import DISP_END, N_STEPS, STIFF, _deck  # noqa: E402


def main(argv: list[str]) -> int:
    inp = argv[0]
    out = None
    scale = 1.0
    flags: set[str] = set()
    unsupported = ""
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in ("--out", "--device", "--scale", "--unsupported"):
            v = argv[i + 1]
            if a == "--out":
                out = v
            elif a == "--scale":
                scale = float(v)
            elif a == "--unsupported":
                unsupported = v
            i += 2
            continue
        flags.add(a.lstrip("-"))
        i += 1
    cwd = Path.cwd()
    (cwd / "gpu_args.json").write_text(json.dumps(argv), encoding="utf-8")
    if unsupported:
        print("parsing ...", flush=True)
        print(f"ERROR: unsupported keyword {unsupported}", flush=True)
        return 2
    assert out is not None, "--out 필요"
    prefix = Path(out)
    d = _deck(cwd / inp)
    end = float(d["end"])
    cols = ["time_s", "cycle", "dt_s", "KE_mJ"]
    for pid in d["movers"]:
        cols += [f"rb{pid}_dx", f"rb{pid}_dy", f"rb{pid}_dz"]
    pm_sets = [] if "no-pm" in flags else d["pm_sets"]
    for k, (sid, dof) in enumerate(pm_sets, 1):
        cols += [f"pm{k}_set{sid}_dof{dof}_disp"]
    for cid in range(1, d["contacts"] + 1):
        cols += [f"c{cid}_fx", f"c{cid}_fy", f"c{cid}_fz", f"c{cid}_CE"]
    rows = [",".join(cols)]
    fd = ["time_s,punch_disp_mm,punch_force_N,support_force_N"]
    for k in range(N_STEPS):
        t = end * k / (N_STEPS - 1)
        disp = DISP_END * t / end
        f = STIFF * disp * scale
        vals = [t, k * 10, 1e-7, 0.0]
        for _ in d["movers"]:
            vals += [0.0, 0.0, -disp]
        vals += [-disp for _ in pm_sets]  # 처방 방향(−z) 변위
        for _ in range(d["contacts"]):
            vals += [0.0, 0.0, f, 0.0]          # 슬레이브 쪽 합력(+z), master = −슬레이브
        rows.append(",".join(f"{v:.8g}" for v in vals))
        fd.append(f"{t:.8g},{disp:.8g},{f:.8g},{f:.8g}")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    Path(f"{prefix}_hist.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    Path(f"{prefix}_fd.csv").write_text("\n".join(fd) + "\n", encoding="utf-8")
    meta = {"keyfile": inp, "precision": "fp64" if "fp64" in flags else "mixed",
            "candidate_overflow": 3 if "overflow" in flags else 0, "cycles": N_STEPS * 10}
    Path(f"{prefix}_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
