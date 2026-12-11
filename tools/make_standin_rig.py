"""대역 시험기 리소스 생성: `src/ap_pkg_matfit/resources/rigs/chit_standin/rig.k` (단계 8 Q1).

사용: .venv\\Scripts\\python.exe tools\\make_standin_rig.py [--check]
`--check`는 쓰지 않고 현재 파일이 `standin_rig_text()`와 바이트 동일한지만 본다(다르면 종료 코드 1).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ap_pkg_matfit.infrastructure.solvers.lsdyna.standin_rig import standin_rig_text  # noqa: E402

TARGET = ROOT / "src" / "ap_pkg_matfit" / "resources" / "rigs" / "chit_standin" / "rig.k"
MAX_BYTES = 1536 * 1024


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    data = standin_rig_text().encode("utf-8")
    if len(data) > MAX_BYTES:
        print(f"대역 rig가 {len(data)} B > {MAX_BYTES} B", file=sys.stderr)
        return 1
    if args.check:
        same = TARGET.is_file() and TARGET.read_bytes() == data
        print("동일" if same else "다름")
        return 0 if same else 1
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_bytes(data)
    print(f"{TARGET} ({len(data)} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
