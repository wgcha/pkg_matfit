"""설치 PC와 같은 Python(3.11)으로 모든 소스를 컴파일만 해 본다(실행·.pyc 쓰기 없음, 몇 초).

3.12 전용 문법(f-string 안 같은 따옴표 중첩 등)이 들어가면 3.11 PC에서는 앱이 켜지지 않는다(12-24 실제로 있었음).
사용: python3.11 tools/ci/check_syntax.py   → 문제 있는 파일만 출력, 있으면 종료 코드 1.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = ("src", "tests", "tools", "packaging")


def main() -> int:
    if sys.version_info[:2] != (3, 11):
        print(f"주의: Python {sys.version.split()[0]}로 검사함. 설치 PC 기준은 3.11 (python3.11로 실행)")
    bad = 0
    n = 0
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            n += 1
            try:
                compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
            except SyntaxError as e:
                bad += 1
                rel = path.relative_to(ROOT).as_posix()
                print(f"{rel}:{e.lineno}: {e.msg}")
                if os.environ.get("GITHUB_ACTIONS"):
                    print(f"::error file={rel},line={e.lineno or 1},title=Python 3.11 문법 오류::{e.msg}")
    print(f"{n}개 파일 검사, 문법 오류 {bad}개 (Python {sys.version.split()[0]})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
