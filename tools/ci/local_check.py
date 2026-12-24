"""GitHub 없이(사내 PC 등) 같은 검사를 로컬에서 돌리고 실패만 짧게 보여 준다. 인터넷·gh 필요 없음.

GitHub Actions `tests`와 같은 순서: Python 3.11 문법 → pytest(폴더별). 전체 로그는 .pytest_tmp/local_check/<묶음>.log에
남기고, 화면에는 묶음별 결과 줄과 실패한 시험 id·한 줄 이유만 찍는다.

사용(설치 PC: .venv\\Scripts\\python, 개발 컨테이너: python3.11):
  python tools/ci/local_check.py                 # 문법 + unit·integration·ui 전체
  python tools/ci/local_check.py --quick         # 문법 + unit만(몇 분)
  python tools/ci/local_check.py integration     # 고른 묶음만(unit·integration·ui 또는 시험 파일 경로)
  python tools/ci/local_check.py --syntax        # 문법만(몇 초)
옵션: -n N 병렬 수(pytest-xdist가 있을 때, 기본 auto), --no-parallel

종료 코드: 0 전부 통과, 1 실패 있음, 2 준비 안 됨(pytest 없음 등).
pytest가 없으면: python -m pip install -e ".[dev]"  (병렬은 pytest-xdist 추가, 사내는 사내 pip 미러로)
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from check_syntax import main as check_syntax  # noqa: E402
from pytest_summary import parse  # noqa: E402

PARTS = ("unit", "integration", "ui")
MAX_LINES = 40


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _run(target: str, label: str, workers: str | None, log_dir: Path) -> tuple[int, str, list[tuple[str, str, str]]]:
    cmd = [sys.executable, "-m", "pytest", target, "-p", "no:cacheprovider", "-rfE", "--tb=short", "--color=no"]
    if workers:
        cmd += ["-n", workers]
    if _has("pytest_timeout"):
        cmd += ["--timeout=900"]
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "COLUMNS": "220"}
    log = log_dir / f"{label}.log"
    t0 = time.monotonic()
    with log.open("w", encoding="utf-8", errors="replace") as f:
        code = subprocess.run(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, env=env).returncode
    text = log.read_text(encoding="utf-8", errors="replace")
    items, result = parse(text)
    if not result:
        result = f"종료 코드 {code}, {time.monotonic() - t0:.0f}초"
    return code, result, items


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="GitHub 없이 문법·시험을 돌리고 실패만 요약")
    ap.add_argument("targets", nargs="*", help="unit·integration·ui 또는 시험 파일 경로(기본: 전체)")
    ap.add_argument("--quick", action="store_true", help="문법 + unit만")
    ap.add_argument("--syntax", action="store_true", help="문법 검사만")
    ap.add_argument("-n", dest="workers", default="auto", help="병렬 수(pytest-xdist 필요, 기본 auto)")
    ap.add_argument("--no-parallel", action="store_true", help="병렬 끄기")
    args = ap.parse_args(argv[1:])

    print("[1] Python 문법 검사")
    if check_syntax():
        print("문법 오류가 있어 시험은 돌리지 않습니다.")
        return 1
    if args.syntax:
        return 0
    if not _has("pytest"):
        print('pytest가 없습니다: python -m pip install -e ".[dev]"')
        return 2

    targets = args.targets or (["unit"] if args.quick else list(PARTS))
    workers = None if args.no_parallel or not _has("xdist") else args.workers
    if workers is None and not args.no_parallel:
        print("(pytest-xdist가 없어 한 줄로 돌립니다. 빠르게: python -m pip install pytest-xdist)")
    log_dir = ROOT / ".pytest_tmp" / "local_check"
    log_dir.mkdir(parents=True, exist_ok=True)

    failed = 0
    for i, t in enumerate(targets, start=2):
        target = f"tests/{t}" if t in PARTS else t
        label = t if t in PARTS else Path(t).stem
        print(f"[{i}] pytest {target} …", flush=True)
        code, result, items = _run(target, label, workers, log_dir)
        mark = "통과" if code == 0 else "실패"
        print(f"    {mark}: {result}")
        for kind, tid, reason in items[:MAX_LINES]:
            print(f"    {kind} {tid}" + (f" - {reason}" if reason else ""))
        if len(items) > MAX_LINES:
            print(f"    … 외 {len(items) - MAX_LINES}개")
        if code != 0:
            failed += 1
            if not items:
                print(f"    (실패 목록 없음: 로그 끝을 보세요 {log_dir / (label + '.log')})")
    print(f"로그: {log_dir}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
