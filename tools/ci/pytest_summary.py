"""GitHub Actions에서 pytest 로그를 실패 항목만 짧게 요약한다.

- 실패·오류 시험 id와 한 줄 이유를 주석(annotation)으로 남긴다: `python tools/ci_report.py <PR>`가 이것만 읽어,
  로그 전체를 내려받지 않아도 무엇이 깨졌는지 안다.
- 같은 내용을 실행 요약(Job summary) 표로도 쓴다(사람이 PR 화면에서 볼 때).
- pytest가 시험 결과 없이 끝나면(수집 오류·중단) 로그 끝 몇 줄을 주석에 넣는다.

사용: python tools/ci/pytest_summary.py <로그 파일> <pytest 종료 코드> <이름>
종료 코드는 pytest 종료 코드를 그대로 돌려준다(작업 성공·실패 판정은 그대로).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

MAX_ITEMS = 40          # 요약 주석에 넣는 실패 줄 수
MAX_FILE_NOTES = 8      # 파일 위치를 단 주석 수(GitHub: 단계당 오류 주석 10개까지)
MAX_REASON = 180

_LINE = re.compile(r"^(FAILED|ERROR) (\S+)(?: - (.*))?$")
_RESULT = re.compile(r"^[=\s]*((?:\d+ \w+,? )+in [\d.]+s.*?|no tests ran.*?)[=\s]*$")


def _escape(text: str) -> str:
    """워크플로 명령의 메시지 값(%·줄바꿈 인코딩)."""
    return text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")


def _escape_prop(text: str) -> str:
    return _escape(text).replace(":", "%3A").replace(",", "%2C")


def parse(log: str) -> tuple[list[tuple[str, str, str]], str]:
    """(종류, 시험 id, 이유) 목록과 마지막 결과 줄."""
    items: list[tuple[str, str, str]] = []
    in_summary = False
    result = ""
    for raw in log.splitlines():
        line = raw.rstrip()
        if "short test summary info" in line:
            in_summary = True
            continue
        if in_summary:
            m = _LINE.match(line)
            if m:
                reason = (m.group(3) or "").strip()
                if len(reason) > MAX_REASON:
                    reason = reason[: MAX_REASON - 1] + "…"
                items.append((m.group(1), m.group(2), reason))
        m = _RESULT.match(line)
        if m:
            result = m.group(1).strip()
    return items, result


def main(argv: list[str]) -> int:
    log_path, code_s, label = argv[1], argv[2], argv[3]
    code = int(code_s)
    log = Path(log_path).read_text(encoding="utf-8", errors="replace") if Path(log_path).exists() else ""
    items, result = parse(log)
    title = f"pytest {label}"

    lines: list[str] = []
    if code == 0:
        lines.append(f"### ✅ {title}: {result or '통과'}")
    else:
        lines.append(f"### ❌ {title}: {result or f'종료 코드 {code}'}")
    if items:
        lines.append("")
        lines.append("| 결과 | 시험 | 이유 |")
        lines.append("| --- | --- | --- |")
        for kind, tid, reason in items[:MAX_ITEMS]:
            lines.append(f"| {kind} | `{tid}` | {reason.replace('|', '¦')} |")
        if len(items) > MAX_ITEMS:
            lines.append(f"| … | 외 {len(items) - MAX_ITEMS}개 | |")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    else:
        print("\n".join(lines))

    if code != 0:
        if items:
            body = [f"{len(items)}개 실패 ({result})"] + [
                f"{kind} {tid}" + (f" - {reason}" if reason else "") for kind, tid, reason in items[:MAX_ITEMS]]
            if len(items) > MAX_ITEMS:
                body.append(f"… 외 {len(items) - MAX_ITEMS}개")
            print(f"::error title={_escape_prop(title + ' 실패 목록')}::{_escape(chr(10).join(body))}")
            for kind, tid, reason in items[:MAX_FILE_NOTES]:
                path = tid.split("::", 1)[0]
                name = tid.split("::", 1)[1] if "::" in tid else tid
                print(f"::error file={_escape_prop(path)},title={_escape_prop(kind + ' ' + name)}::"
                      f"{_escape(reason or kind)}")
        else:
            tail = "\n".join(log.splitlines()[-25:]) or "(로그 없음)"
            print(f"::error title={_escape_prop(title + f' 종료 코드 {code}, 실패 목록 없음')}::{_escape(tail)}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
