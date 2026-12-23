"""단계 23 계약 §6 누락 점검: 사용자에게 보이는 문자열에 옛 개발 용어가 남지 않았는지 AST로 확인한다.

`src/` 아래 .py의 문자열 리터럴(docstring·주석·식별자 제외)만 검사한다. 한글도 공백도 없는 짧은 문자열은
코드 값·키·파일 이름으로 보고 건너뛴다. 저장 값·코드 값·제품 용어를 남겨야 하는 곳은 `ALLOWED`에
(파일, 문자열 속 부분 글, 이유)로 하나씩 적는다(쓰이지 않는 예외는 시험이 실패시켜 목록을 깨끗하게 유지한다).
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit"

# 금지 낱말(정규식). 계약 §5 대체표의 "현재 용어" 중 사람이 읽는 글에 남으면 안 되는 것.
FORBIDDEN: dict[str, str] = {
    "Lock": r"Lock",
    "Stage": r"Stage",
    "Wave": r"Wave",
    "게이트": r"게이트(?!웨이)",
    "최적화기": r"최적화기",
    "판독": r"판독",
    "확정본": r"확정본",
    "조합": r"조합",
    "대역 시험기": r"대역 시험기",
    "재확정": r"재확정",
    "피팅 키": r"피팅 키",
    "평가 횟수": r"평가 횟수",
    "예산": r"예산",
    "잡(작업)": r"(?<![가-힣])잡(?![가-힣])|잡(?=(시작|완료|재사용|실패)(?![가-힣]))",
    "최선점": r"최선점",
    "체크포인트": r"체크포인트",
    "스냅샷": r"스냅샷",
    "발행": r"발행",
    "worker": r"worker",
    "카탈로그": r"카탈로그",
    "별칭": r"별칭",
    "미판정": r"미판정",
    "비물리": r"비물리",
    "몫": r"몫",
    "NONDEFAULT": r"NONDEFAULT",
    "식별성": r"식별성",
    "식별이/식별 안": r"식별이|식별 안",
    "한계에 붙음": r"한계에 붙",
    "개발 문서 번호(단계 NN Xn)": r"단계 ?\d+ ?[A-Z]\d",
    "개발 문서 번호(§)": r"§ ?\d",
    "화면 번호(2단계·3단계)": r"[23]단계",
    "하드링크로 공유": r"하드링크로 공유",
    "제출": r"제출",
    "동결": r"동결",
    "이벤트 로그": r"이벤트 로그",
    "머신 프로필": r"머신 프로필",
}

# (상대 경로, 문자열 속에 들어 있어야 하는 글, 허용 이유). 이 글을 포함한 문자열만 모든 금지 낱말을 면제받는다.
ALLOWED: tuple[tuple[str, str, str], ...] = (
    ("ui/pages/verify_plan.py", "PKG + 재료 조합", "일반 뜻의 조합(PKG와 재료의 짝): 시험 레시피 × PKG 용어가 아님"),
    ("agent/mcp_server.py", "대응표:", "서버 안내문의 옛 용어 ↔ 쉬운 말 대응표: 에이전트가 옛 용어를 알아보도록 괄호에 일부러 남김"),
    ("agent/mcp_server.py", "'단계'(Stage)", "대응표 안내: 탭 번호와 최적화 단계를 구분하는 설명"),
    ("agent/mcp_server.py", "(Lock)", "영문 안내 한 줄의 결과 확정 풀이(에이전트용 용어 연결)"),
    ("agent/mcp_server.py", "NONDEFAULT_", "결과 JSON flags의 코드 값(저장·응답 값이라 바꾸지 않음)"),
    ("agent/tools/data.py", "NONDEFAULT_", "결과 JSON flags 코드 값 설명"),
    ("agent/tools/model.py", "NONDEFAULT_", "결과 JSON flags 코드 값 설명"),
    ("agent/tools/plan.py", "NONDEFAULT_", "결과 JSON flags 코드 값 설명"),
    ("agent/tools/run.py", "NONDEFAULT_", "결과 JSON flags 코드 값 설명"),
    ("application/project_templates.py", "표준 2단계", "프로젝트 템플릿 이름: 최적화 단계 2개(정적 굽힘 → CHIT 충격)"),
    ("agent/tools/project.py", "굽힘+CHIT 2단계", "템플릿 설명: 최적화 단계 2개"),
    ("ui/__main__.py", "matfit worker", "CLI 하위 명령 이름(바꾸지 않음)"),
    ("infrastructure/execution/local_worker.py", "EXISTS worker", "SQLite 표 이름을 쓰는 SQL(저장 값)"),
    ("infrastructure/execution/local_worker.py", "table_info(worker)", "SQLite 표 이름을 쓰는 SQL(저장 값)"),
    ("infrastructure/execution/local_worker.py", "TABLE worker", "SQLite 표 이름을 쓰는 SQL(저장 값)"),
    ("infrastructure/execution/local_worker.py", "FROM worker", "SQLite 표 이름을 쓰는 SQL(저장 값)"),
    ("infrastructure/execution/local_worker.py", "INTO worker", "SQLite 표 이름을 쓰는 SQL(저장 값)"),
    ("infrastructure/execution/local_worker.py", "UPDATE worker", "SQLite 표 이름을 쓰는 SQL(저장 값)"),
    ("infrastructure/files/tree_copier.py", "FROM worker", "SQLite 표 이름을 쓰는 SQL(저장 값)"),
    ("application/publish_service.py", "발행 카드에서 제외", "리포트 데이터 저장 값(리포트에서 '내보낸 카드'로 바꿔 보임)"),
    ("infrastructure/reporting/render.py", "발행 카드에서 제외", "위 저장 글의 표시 변환표"),
    ("domain/continuation.py", "최선점", "실행 계획에 저장되는 글(계획 해시)과 표시 변환표(plain_note)"),
    ("domain/knowledge/catalog.py", "로는 비물리 —", "참고값표 note 표시 변환표(plain_note)"),
    ("domain/knowledge/catalog.py", "사용자 카탈로그에서", "참고값표 note 표시 변환표(plain_note)"),
    ("domain/knowledge/catalog.py", "굽힘 강성 몫은", "참고값표 note 표시 변환표(plain_note)"),
)

# 서비스가 == 로 비교하는 상태 값(화면에서만 "다시 확정 …"으로 바꿔 보임, 계약 §7). 문자열 전체가 같을 때만 면제한다.
STATE_VALUES = frozenset({"재확정", "재확정 필요", "⚠ 재확정 필요", "⚠ 재확정 필요 ", "재확정 필요|미연결"})

_HANGUL = re.compile(r"[가-힣]")


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            b = n.body[0]
            if isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant) and isinstance(b.value.value, str):
                ids.add(id(b.value))
    return ids


def _literals():
    for p in sorted(SRC.rglob("*.py")):
        tree = ast.parse(p.read_text("utf-8"))
        doc = _docstring_ids(tree)
        rel = p.relative_to(SRC).as_posix()
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc:
                s = n.value
                if not _HANGUL.search(s) and not re.search(r"\s", s):
                    continue                       # 코드 값·키·파일 이름·식별자
                yield rel, n.lineno, s


def _scan():
    used: set[int] = set()
    hits: list[str] = []
    for rel, line, s in _literals():
        for name, rx in FORBIDDEN.items():
            if not re.search(rx, s) or (name == "재확정" and s in STATE_VALUES):
                continue
            ok = [i for i, (f, sub, _why) in enumerate(ALLOWED) if f == rel and sub in s]
            if ok:
                used.update(ok)
                continue
            m = re.search(rx, s)
            hits.append(f"{rel}:{line} [{name}] …{s[max(0, m.start() - 20):m.end() + 20]!r}")
    return hits, used


def test_no_old_terms_in_user_visible_strings():
    hits, _ = _scan()
    assert not hits, "사용자에게 보이는 문자열에 옛 용어가 남음(계약 §5 대체표로 바꾸거나 ALLOWED에 이유와 함께 추가):\n" + "\n".join(hits)


def test_allowed_list_has_no_stale_entries():
    _, used = _scan()
    stale = [ALLOWED[i][:2] for i in range(len(ALLOWED)) if i not in used]
    assert not stale, f"더는 쓰이지 않는 예외: {stale}"


def test_allowed_entries_have_reasons():
    assert all(why.strip() for _f, _s, why in ALLOWED)


def test_mesh_check_text_shows_plain_rig_name():
    from ap_pkg_matfit.ui.chit_model import plain_mesh_text
    assert plain_mesh_text("한도 안·rig ID와 겹침 0") == "한도 안·시험기 ID와 겹침 0"
    assert plain_mesh_text("node: [1, 9] rig와 겹침") == "node: [1, 9] 시험기와 겹침"
    assert plain_mesh_text("시험기 지그: rig_clearance로 검사") == "시험기 지그: 시험기 간섭 항목으로 확인"


def test_mesh_check_text_replaces_rig_only_as_a_word():
    from ap_pkg_matfit.ui.chit_model import plain_mesh_text
    for kept in ("origin 기준", "trigger 시각", "rigid 팁", "rig_fixed.k", "orig ID"):
        assert plain_mesh_text(kept) == kept
    assert plain_mesh_text("rig 간섭") == "시험기 간섭"
