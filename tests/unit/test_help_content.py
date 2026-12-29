"""도움말 자료(`resources/help/*.yaml`)와 HTML. 화면 없이 확인할 수 있는 것: 자료 형식, 자리 이름·표 머리글이 실제 화면
코드에 있는지(버튼 이름을 바꾸거나 지우면 여기서 걸린다), 찾기."""
from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

import pytest

from ap_pkg_matfit import __version__
from ap_pkg_matfit.ui import help_content as hc

SRC = Path(hc.__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def _ui() -> tuple[dict[str, tuple[set[str], tuple[str, ...]]], set[str]]:
    """({클래스: (self 속성, 부모 클래스 이름)}, 화면·domain 코드의 문자열 상수(단위·줄바꿈 뺀 것))."""
    classes: dict[str, tuple[set[str], tuple[str, ...]]] = {}
    texts: set[str] = set()
    for path in (*(SRC / "ui").rglob("*.py"), *(SRC / "domain").rglob("*.py")):
        if path.name.startswith("help_"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                texts.add(hc.caption(node.value))
            if isinstance(node, ast.ClassDef):
                attrs = {t.attr for t in ast.walk(node) if isinstance(t, ast.Attribute) and isinstance(t.ctx, ast.Store)
                         and isinstance(t.value, ast.Name) and t.value.id == "self"}
                bases = tuple(getattr(b, "id", getattr(b, "attr", "")) for b in node.bases)
                classes[node.name] = (attrs, bases)
    return classes, texts


def _has_attr(cls: str, attr: str) -> bool:
    attrs, bases = _ui()[0].get(cls, (set(), ()))
    return attr in attrs or any(_has_attr(b, attr) for b in bases)


def test_every_item_has_title_and_text():
    for it in hc.all_items():
        assert it.title and it.text, it
        for sub in (*it.cols.values(), *it.tabs.values()):
            assert sub.title and sub.text, (it.title, sub)
    assert len(hc.items_by_id()) > 300          # 중복 자리 이름은 여기서 ValueError


def test_item_ids_point_at_real_widgets():
    """자리 이름 `클래스.속성(.키)`가 화면 코드에 있다."""
    missing = []
    for i in hc.items_by_id():
        cls, attr, *key = i.split(".", 2)
        if not _has_attr(cls, attr):
            missing.append(i)
        elif key and not (key[0].isdigit() or key[0] == "*") and hc.caption(key[0]) not in _ui()[1]:
            missing.append(i)
    assert not missing


def test_column_and_tab_captions_exist_in_ui():
    """표 머리글·하위 탭 설명이 화면에 있는 글자다. `옛 이름|새 이름` 별칭이면 하나만 있어도 된다."""
    texts = _ui()[1]
    missing = []
    for it in hc.all_items():
        for m in (it.cols, it.tabs):
            for sub in {id(s): s for s in m.values()}.values():
                if not any(name in texts for name, s in m.items() if s is sub):
                    missing.append((it.title, sub.title))
    assert not missing


def test_alias_points_at_same_item_with_new_title():
    got = hc._children({"옛 이름|새 이름 [mm]": {"text": "설명", "ex": "예"}})
    assert set(got) == {"옛 이름", "새 이름"} and got["옛 이름"] is got["새 이름"]


@pytest.mark.parametrize(("text", "want"), [("두께\n[mm]", "두께"), ("단독 실행 (3)", "단독 실행"), (" E [GPa] ", "E")])
def test_caption(text, want):
    assert hc.caption(text) == want


def test_search_needs_every_word_and_reports_nothing_found():
    html = hc.search_html("마찰 계수")
    assert "마찰" in html and "맞는 기능 설명이 없습니다" not in html
    assert "맞는 기능 설명이 없습니다" in hc.search_html("마찰 <없는말>") and "<없는말>" not in hc.search_html("<없는말>")


def test_releases_newest_first_and_html():
    versions = [r.version for r in hc.releases()]
    assert versions == sorted(versions, reverse=True) and len(set(versions)) == len(versions)
    assert all(k in hc._KIND and t for r in hc.releases() for k, t in r.changes)
    assert hc.last_update() == versions[0] and versions[0] in hc.changelog_html()
    assert f"지금 버전 <b>{__version__}</b>" in hc.changelog_html()       # 창 제목과 같은 번호


def test_guide_links_use_page_keys():
    keys = {t.key for t in hc.feature_tabs()}
    guide = hc._read("guide.yaml")
    steps = guide["steps"] + guide["more"]
    assert {s["tab"] for s in steps} <= keys
    topics = {t.key: t for t in hc.guide_topics()}
    assert len(topics) == len(hc.guide_topics()) == len(steps) + 2            # 한눈에 보기·막혔을 때
    for s in steps:
        html = topics[s.get("key", s["tab"])].html
        assert f'href="tab:{s["tab"]}"' in html and s["title"] in html and all(hc._p(t) in html for t in s["do"])
        assert all(hc._p(q) in html and hc._p(a) in html for row in s.get("notes", ()) for q, a in row.items())
    assert all(hc._p(q) in topics["faq"].html for row in guide["faq"] for q in row)
    assert all(f'href="topic:{s["tab"]}"' in topics["start"].html for s in guide["steps"])


def test_guide_topics_are_grouped_and_do_not_point_above_or_below():
    """같은 묶음은 목록에서 이어져 있고, 주제가 따로 보이므로 다른 주제를 '위'·'아래'로 가리키지 않는다."""
    groups = [t.group for t in hc.guide_topics()]
    assert [g for i, g in enumerate(groups) if i == 0 or groups[i - 1] != g] == [hc.BASIC, "시험별 안내", hc.OTHER]
    assert not [t.key for t in hc.guide_topics() for w in ("위와 같", "(위의", "(아래의") if w in t.html]


def test_bubble_escapes_and_marks_example():
    html = hc.bubble_html("제목", "a < b, [저장]을 누름", "1 & 2", "지금 상태")
    assert "a &lt; b" in html and "<b>[저장]</b>" in html and "예시" in html and "1 &amp; 2" in html and "지금 상태" in html
    assert "예시" not in hc.bubble_html("제목", "글") and "<b>" not in hc._p("stages[1]")
