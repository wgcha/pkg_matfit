"""모든 시험의 덱을 받는 가짜 LS-DYNA(`i=main.k`): 변위와 하중이 시간에 비례해 커지다가 하중이 떨어지는(파단)
rcforc·rbdout·nodout·binout(단면력)을 쓴다. 시험용.

`fake_lsdyna.py`는 강체 압자를 쓰는 굽힘·간이 충격 덱만 풀 수 있다. 여기서는 접촉·움직이는 강체·기록 절점·단면의 번호를 덱에서 읽어 모두 쓰므로,
시험 종류와 관계없이 '실행 → 결과 읽기 → 판정 → 승인'이 이어지는지 볼 수 있다. 힘과 변위의 값은 물리와 관계없다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lsda_writer import lsda_bytes  # noqa: E402

STEPS = 40
REACH_MM, PEAK_N, BREAK = 2.0, 100.0, 0.6          # BREAK = 하중이 떨어지는 때(종료 시간의 비)


def register_fake(folder: Path) -> Path:
    """이 가짜 솔버를 `local_dyna`의 실행 명령으로 등록한 머신 프로필 파일(시험이 환경 변수로 가리킨다)."""
    path = folder / "machine.json"
    path.write_text(json.dumps({"execution": {"local_dyna": {
        "solver_command": [sys.executable, str(Path(__file__).resolve()), "i={input}"], "poll_interval_s": 0.05}}}), encoding="utf-8")
    return path


def _cards(path: Path) -> list[tuple[str, list[str]]]:
    """(키워드, 데이터 줄) 목록. *INCLUDE는 이어서 읽는다(경로는 작업 폴더 기준)."""
    out: list[tuple[str, list[str]]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("*"):
            out.append((line.strip().upper(), []))
        elif out and line.strip() and not line.startswith("$"):
            out[-1][1].append(line)
    return [c for kw, data in out for c in (_cards(Path(data[0].strip())) if kw == "*INCLUDE" else [(kw, data)])]


def main(argv: list[str]) -> int:
    cards = _cards(Path(next((a[2:] for a in argv if a.startswith("i=")), "main.k")))
    meta = json.loads(Path("deck_meta.json").read_text(encoding="utf-8"))
    first = [(kw, int(data[0][:10])) for kw, data in cards if kw.startswith("*DATABASE_") and "_ID" in kw or kw == "*DATABASE_HISTORY_NODE"]
    nodes = [i for kw, i in first if kw == "*DATABASE_HISTORY_NODE"]
    bodies = [int(data[0][:10]) for kw, data in cards if kw in ("*BOUNDARY_PRESCRIBED_MOTION_RIGID", "*INITIAL_VELOCITY_RIGID_BODY")]
    sections = [i for kw, i in first if kw == "*DATABASE_CROSS_SECTION_PLANE_ID"]
    contacts = [int(data[0][:10]) if "_ID" in kw else n for n, (kw, data) in enumerate(
        ((kw, data) for kw, data in cards if kw.startswith("*CONTACT_")), start=1)]
    up = 1.0 if "tape_load" in meta and sections else -1.0              # DCB만 위로 당긴다(단면력도 인장이 +)
    on_specimen = 1.0 if "compression" in meta else -1.0                # 압축은 아래 평판, 나머지는 누르는 쪽의 힘을 읽는다
    end = float(meta["end_time_s"])
    rcforc, nodout, rbdout, binout = [" r c f o r c"], [" n o d o u t"], [" r b d o u t"], {"/secforc/metadata/ids": sections}
    for k in range(STEPS + 1):
        t, part = end * k / STEPS, k / STEPS
        load = PEAK_N * part if part <= BREAK else 0.0
        f = on_specimen * load
        for c in contacts:
            rcforc.append(f"  master{c:5d} time {t:12.5E} x {f:12.5E} y {f:12.5E} z {f:12.5E}")
            rcforc.append(f"   slave{c:5d} time {t:12.5E} x {-f:12.5E} y {-f:12.5E} z {-f:12.5E}")
        d = up * REACH_MM * part
        nodout.append(f" n o d a l   p r i n t   o u t   for time step ( at time {t:.7E} )")
        nodout += [f"{n:10d} {d:11.4E} {d:11.4E} {d:11.4E}" for n in nodes]
        rbdout.append(f" r i g i d   b o d y   m o t i o n   a t  cycle= {k:8d}   time= {t:12.5E}")
        rbdout += [f" rigid body{b:8d}\n   displacements:  {d:12.5E} {d:12.5E} {d:12.5E}" for b in bodies]
        at = f"/secforc/d{k + 1:06d}/"
        binout |= {at + "time": [t], **{at + f"{c}_force": [up * load] * len(sections) for c in "xyz"}}
    Path("rcforc").write_text("\n".join(rcforc) + "\n", encoding="utf-8")
    Path("nodout").write_text("\n".join(nodout) + "\n", encoding="utf-8")
    Path("rbdout").write_text("\n".join(rbdout) + "\n", encoding="utf-8")
    if sections:
        Path("binout0000").write_bytes(lsda_bytes(binout))
    for log in ("d3hsp", "messag"):
        Path(log).write_text(" N o r m a l    t e r m i n a t i o n\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
