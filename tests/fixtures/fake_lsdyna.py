"""가짜 LS-DYNA: `i=main.k`를 읽어 rcforc/rbdout(ASCII 최소 형식)을 만든다. 시험용.

옵션: `--sleep S`(출력 전 대기), `--child`(긴 자식 프로세스 생성, child.pid 기록), `--exit N`(종료 코드),
`--license-error`(라이선스 불가 메시지 후 종료 1), `--license-exit0`(같은 메시지, 출력 없이 종료 0), `--early`(종료 시각 절반에서 멈춤), `--error-term`(오류 종료).
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

DISP_END = 1.0       # mm
STIFF = 50.0         # N/mm
N_STEPS = 21


def _deck(main: Path) -> dict:
    lines = main.read_text(encoding="utf-8").splitlines()
    # 원격 실행(단계 21)은 *INCLUDE를 main.k 하나로 합쳐 올린다 → include가 없으면 main.k 자체가 모델
    model = main.parent / lines[lines.index("*INCLUDE") + 1].strip() if "*INCLUDE" in lines else main
    text = model.read_text(encoding="utf-8").splitlines()
    data = [ln for ln in text]
    end = None
    contacts = 0
    movers: list[int] = []
    pm_sets: list[tuple[int, int]] = []     # (*BOUNDARY_PRESCRIBED_MOTION_SET nsid, dof)
    kw = None
    for ln in data:
        if ln.startswith("*"):
            kw = ln.strip()
            if kw in ("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE", "*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE"):
                contacts += 1
            continue
        if ln.startswith("$"):
            continue
        if kw == "*CONTROL_TERMINATION" and end is None:
            end = float(ln[:10])
        elif kw in ("*BOUNDARY_PRESCRIBED_MOTION_RIGID", "*INITIAL_VELOCITY_RIGID_BODY"):
            movers.append(int(ln[:10]))
        elif kw == "*BOUNDARY_PRESCRIBED_MOTION_SET":
            pm_sets.append((int(ln[:10]), int(ln[10:20])))
    return {"end": end, "contacts": contacts, "movers": movers, "pm_sets": pm_sets}


def main(argv: list[str]) -> int:
    opts = {"sleep": 0.0, "exit": 0}
    flags = set()
    inp = "main.k"
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("i="):
            inp = a[2:]
        elif a in ("--sleep", "--exit"):
            opts[a[2:]] = float(argv[i + 1]) if a == "--sleep" else int(argv[i + 1])
            i += 1
        elif a.startswith("--"):
            flags.add(a[2:])
        i += 1
    cwd = Path.cwd()
    print(f"fake ls-dyna: input={inp} cwd={cwd}", flush=True)
    if "child" in flags:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        part = cwd / "child.pid.part"                       # 다 쓴 뒤 이름을 바꾼다: 기다리는 시험이 빈 파일을 읽지 않게
        part.write_text(str(child.pid), encoding="utf-8")
        part.replace(cwd / "child.pid")
    if "license-error" in flags or "license-exit0" in flags:
        print("*** LICENSE ERROR: feature LS-DYNA unavailable (all licenses in use)", flush=True)
        return 0 if "license-exit0" in flags else 1
    if opts["sleep"]:
        time.sleep(opts["sleep"])
    d = _deck(cwd / inp)
    end = float(d["end"])
    stop = end * (0.5 if "early" in flags else 1.0)
    times = [stop * k / (N_STEPS - 1) for k in range(N_STEPS)]
    rc = []
    rb = []
    for t in times:
        disp = DISP_END * t / end
        for cid in range(1, d["contacts"] + 1):
            fz = -STIFF * disp
            rc.append(f"  master{cid:5d} time {t:12.5E} x {0.0:12.5E} y {0.0:12.5E} z {fz:12.5E}")
            rc.append(f"   slave{cid:5d} time {t:12.5E} x {0.0:12.5E} y {0.0:12.5E} z {-fz:12.5E}")
        rb.append(f" r i g i d   b o d y   m o t i o n   a t  cycle=      {int(t * 1e6):8d}   time= {t:12.5E}")
        for pid in d["movers"]:
            rb.append(f" rigid body{pid:8d}")
            rb.append(f"   coordinates :  {0.0:12.5E} {0.0:12.5E} {0.0:12.5E}")
            rb.append(f"   displacements:  {0.0:12.5E} {0.0:12.5E} {-disp:12.5E}")
    (cwd / "rcforc").write_text(" r c f o r c   file\n" + "\n".join(rc) + "\n", encoding="utf-8")
    (cwd / "rbdout").write_text(" r b d o u t   file\n" + "\n".join(rb) + "\n", encoding="utf-8")
    term = "E r r o r   t e r m i n a t i o n" if "error-term" in flags else "N o r m a l    t e r m i n a t i o n"
    (cwd / "d3hsp").write_text(f" fake d3hsp\n {term}\n", encoding="utf-8")
    (cwd / "messag").write_text(f" {term}\n", encoding="utf-8")
    return int(opts["exit"])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
