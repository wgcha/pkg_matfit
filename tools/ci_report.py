"""PR·브랜치·커밋의 GitHub 자동 검증 결과를 짧게 보여 준다(실패한 시험만).

Claude 스레드·사람 모두: 전체 시험은 PR에서 GitHub Actions가 돌리고, 결과는 이것으로 확인한다.
로그 전체를 내려받아 읽지 않는다(실패 id·한 줄 이유는 워크플로가 주석으로 남긴다: tools/ci/pytest_summary.py).

사용:
  python tools/ci_report.py 131          # PR 번호
  python tools/ci_report.py feat/xyz     # 브랜치(원격에 올린 것)
  python tools/ci_report.py              # 지금 브랜치
  python tools/ci_report.py 131 --log    # 실패 작업 로그 끝 60줄도(주석이 비었을 때만 필요)

종료 코드: 0 전부 통과, 1 실패 있음, 2 아직 도는 중이거나 검사 없음.
필요: gh CLI(`gh api`) 로그인.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys

DEFAULT_REPO = "wgcha/pkg_matfit"
GENERIC = re.compile(r"^Process completed with exit code \d+\.?$")
STAMP = re.compile(r"^\d{4}-\d\d-\d\dT\S+Z ")
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _gh(path: str) -> object:
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise SystemExit(f"gh api {path} 실패: {out.stderr.strip()[:300]}")
    return json.loads(out.stdout) if out.stdout.strip() else None


def _git(*args: str) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else ""


def _repo() -> str:
    url = _git("remote", "get-url", "origin")
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else DEFAULT_REPO


def _sha(repo: str, target: str | None) -> tuple[str, str]:
    if target is None:
        target = _git("rev-parse", "--abbrev-ref", "HEAD") or "main"
    if target.isdigit():
        pr = _gh(f"repos/{repo}/pulls/{target}")
        return pr["head"]["sha"], f"PR {target} ({pr['head']['ref']})"
    commit = _gh(f"repos/{repo}/commits/{target}")
    return commit["sha"], target


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    want_log = "--log" in argv
    repo = _repo()
    sha, label = _sha(repo, args[0] if args else None)
    runs = _gh(f"repos/{repo}/commits/{sha}/check-runs?per_page=100")["check_runs"]
    # 같은 이름이 다시 돌았으면 가장 최근 것만
    latest: dict[str, dict] = {}
    for r in runs:
        if r["name"] not in latest or r["id"] > latest[r["name"]]["id"]:
            latest[r["name"]] = r
    print(f"{label} @ {sha[:8]}")
    if not latest:
        print("검사 없음(아직 시작 전일 수 있음)")
        return 2
    failed = pending = 0
    mark = {"success": "✓", "skipped": "-", "neutral": "-", "failure": "✗", "cancelled": "✗",
            "timed_out": "✗", "action_required": "!", "startup_failure": "✗"}
    for name in sorted(latest):
        r = latest[name]
        if r["status"] != "completed":
            pending += 1
            print(f"… {name}: {r['status']}")
            continue
        concl = r["conclusion"] or "?"
        print(f"{mark.get(concl, '?')} {name}: {concl}")
        if concl in ("failure", "timed_out", "cancelled", "startup_failure"):
            failed += 1
            notes = _gh(f"repos/{repo}/check-runs/{r['id']}/annotations?per_page=50") or []
            useful = [a for a in notes if a.get("annotation_level") == "failure"
                      and not GENERIC.match((a.get("message") or "").strip())]
            # '실패 목록' 주석 하나에 전부 들어 있다. 없으면 파일 주석들을, 그것도 없으면 로그를 안내
            lists = [a for a in useful if "실패 목록" in (a.get("title") or "") or "종료 코드" in (a.get("title") or "")]
            for a in (lists or useful)[:12]:
                if not lists:
                    print(f"    {a.get('path', '')}: {a.get('title') or ''} {a.get('message', '')}".rstrip())
                    continue
                for line in (a.get("message") or "").splitlines()[:45]:
                    print(f"    {line}")
            if not useful or want_log:
                if want_log:
                    out = subprocess.run(["gh", "api", f"repos/{repo}/actions/jobs/{r['id']}/logs"],
                                         capture_output=True, text=True, encoding="utf-8", errors="replace")
                    lines = out.stdout.splitlines()
                    cut = next((i for i, x in enumerate(lines) if x.endswith("Post job cleanup.")), len(lines))
                    for line in lines[:cut][-60:]:                       # 정리 단계 로그는 빼고 끝 60줄
                        text = ANSI.sub("", STAMP.sub("", line, count=1))     # 줄 앞 시각·색 코드 떼기
                        print(f"    | {text}")
                else:
                    print(f"    (주석 없음: python tools/ci_report.py {args[0] if args else ''} --log 로 로그 끝만 보기)")
    if failed:
        return 1
    if pending:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
