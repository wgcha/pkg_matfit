"""도움말 자료(Qt 비의존): 기능 설명·사용 가이드·업데이트 이력을 `resources/help/*.yaml`에서 읽어 HTML로 만든다.

- `features.yaml`: 탭 → 묶음 → 항목. 항목 `id`는 위젯 자리 이름 `클래스.속성`(여러 개면 목록)이다. 화면 말풍선(`help_tips`)과
  도움말 창의 '기능 설명'(`help_window`)이 같은 항목을 쓴다 — 설명은 한 곳만 고친다.
- `guide.yaml`: 간단 사용 가이드, `changelog.yaml`: 버전(날짜)별 바뀐 점(최신이 위).

자리 이름 규칙(`help_tips.widget_ids`와 같다): 속성이 dict면 `클래스.속성.키`, 목록이면 `클래스.속성.번호`,
탭 줄은 `탭 글자`를 `tabs`에서, 표 머리글은 항목의 `cols`에서 찾는다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from html import escape
from importlib import resources
from typing import Any

import yaml

from ap_pkg_matfit import __version__

_UNIT = re.compile(r"\s*\[[^\]]*\]")


@dataclass(frozen=True, slots=True)
class HelpItem:
    title: str
    text: str
    example: str = ""
    ids: tuple[str, ...] = ()
    cols: Mapping[str, "HelpItem"] = field(default_factory=dict)      # 표 머리글(단위 뺀 글) → 설명
    tabs: Mapping[str, "HelpItem"] = field(default_factory=dict)      # 하위 탭 글자 → 설명
    hide_own: bool = False                # 위젯의 원래 툴팁이 이 설명과 같은 내용이라 말풍선에 다시 쓰지 않음


@dataclass(frozen=True, slots=True)
class HelpGroup:
    title: str
    items: tuple[HelpItem, ...]


@dataclass(frozen=True, slots=True)
class HelpTab:
    key: str                              # MainWindow.pages 키(env·model·…), 공통 = "common"
    title: str
    intro: str
    groups: tuple[HelpGroup, ...]


@dataclass(frozen=True, slots=True)
class Release:
    version: str
    title: str
    changes: tuple[tuple[str, str], ...]  # (종류: 추가·개선·수정, 글)


@dataclass(frozen=True, slots=True)
class GuideTopic:
    key: str                              # 단계 = MainWindow.pages 키, 그 밖 = guide.yaml `more`의 key·"start"·"faq"
    label: str                            # 왼쪽 목록 글
    group: str                            # 왼쪽 목록 묶음 제목
    html: str


BASIC, OTHER = "기본 순서", "그 밖에"        # `more`의 group은 guide.yaml에 적는다


def caption(text: str) -> str:
    """머리글·탭 글자 비교용: 줄바꿈·단위([mm])·개수((3))를 뺀다."""
    return re.sub(r"\s*\(\d+\)$", "", _UNIT.sub("", text.replace("\n", " "))).strip()


def _read(name: str) -> Any:
    return yaml.safe_load((resources.files("ap_pkg_matfit") / "resources" / "help" / name).read_text(encoding="utf-8"))


def _children(d: Mapping[str, Any] | None) -> dict[str, HelpItem]:
    """`머리글: {text, ex}` → 항목. `옛 이름|새 이름`은 둘 다 같은 항목을 가리키고 제목은 새 이름이다."""
    out: dict[str, HelpItem] = {}
    for name, v in (d or {}).items():
        names = str(name).split("|")
        it = HelpItem(names[-1], str(v["text"]).strip(), str(v.get("ex", "")).strip())
        out.update((caption(n), it) for n in names)
    return out


def _item(d: Mapping[str, Any]) -> HelpItem:
    ids = d.get("id", ())
    return HelpItem(str(d["title"]), str(d["text"]).strip(), str(d.get("ex", "")).strip(),
                    (ids,) if isinstance(ids, str) else tuple(ids), _children(d.get("cols")), _children(d.get("tabs")),
                    bool(d.get("hide_own", False)))


@lru_cache(maxsize=1)
def feature_tabs() -> tuple[HelpTab, ...]:
    return tuple(HelpTab(t["key"], t["title"], str(t.get("intro", "")).strip(),
                         tuple(HelpGroup(g["title"], tuple(_item(i) for i in g["items"])) for g in t["groups"]))
                 for t in _read("features.yaml")["tabs"])


def all_items() -> Iterator[HelpItem]:
    for t in feature_tabs():
        for g in t.groups:
            yield from g.items


@lru_cache(maxsize=1)
def items_by_id() -> dict[str, HelpItem]:
    out: dict[str, HelpItem] = {}
    for it in all_items():
        for i in it.ids:
            if i in out:
                raise ValueError(f"features.yaml: 자리 이름 중복 {i}")
            out[i] = it
    return out


@lru_cache(maxsize=1)
def releases() -> tuple[Release, ...]:
    return tuple(Release(str(r["version"]), str(r["title"]), tuple((str(k), str(v)) for c in r["changes"]
                                                                   for k, v in c.items()))
                 for r in _read("changelog.yaml")["releases"])


def last_update() -> str:
    """마지막 업데이트 날짜 = 업데이트 이력 맨 위. 프로그램 버전 번호는 `__version__`(창 제목과 같다)."""
    return releases()[0].version


# ---------------------------------------------------------------- HTML

INK, MUTED, ACCENT, LINE, SOFT = "#1F2937", "#6B7280", "#2563EB", "#E5E7EB", "#EFF6FF"
_KIND = {"추가": ("#DCFCE7", "#166534"), "개선": ("#DBEAFE", "#1E40AF"), "수정": ("#FEF3C7", "#92400E")}


def _p(text: str) -> str:
    """글 → HTML: 이스케이프 + 줄바꿈 + [버튼] 굵게(stages[1] 같은 번호는 그대로)."""
    return "<br>".join(re.sub(r"\[([^\[\]\d][^\[\]]*)\]", r"<b>[\1]</b>", escape(text)).splitlines())


def bubble_html(title: str, text: str, example: str = "", now: str = "", width: int = 340) -> str:
    """말풍선: 제목(굵게)·설명·예시 띠·지금 상태(위젯이 스스로 알려 주는 글)."""
    rows = [f'<tr><td style="padding:2px 4px 0 4px;"><b style="color:{ACCENT};">{escape(title)}</b></td></tr>',
            f'<tr><td style="padding:3px 4px;">{_p(text)}</td></tr>']
    if example:
        rows.append(f'<tr><td bgcolor="{SOFT}" style="padding:4px 6px;"><b>예시</b>&nbsp; {_p(example)}</td></tr>')
    if now:
        rows.append(f'<tr><td style="padding:3px 4px; color:{MUTED};"><b>지금</b>&nbsp; {_p(now)}</td></tr>')
    return f'<table width="{width}" cellspacing="0" cellpadding="0" style="color:{INK};">{"".join(rows)}</table>'


def _subs(it: HelpItem) -> list[HelpItem]:
    """하위 탭·표 머리글 설명(별칭으로 두 번 나오는 것은 한 번만)."""
    return list({id(c): c for m in (it.tabs, it.cols) for c in m.values()}.values())


def _match(it: HelpItem, words: Iterable[str]) -> bool:
    hay = " ".join((it.title, it.text, it.example,
                    *(f"{c.title} {c.text} {c.example}" for c in _subs(it)))).lower()
    return all(w in hay for w in words)


def features_html(tab: HelpTab, query: str = "") -> tuple[str, int]:
    """'기능 설명' 한 탭의 HTML과 항목 수. `query`가 있으면 모든 낱말이 들어 있는 항목만."""
    words = query.lower().split()
    out, n = [f'<h2 style="color:{INK};">{escape(tab.title)}</h2>'], 0
    if tab.intro and not words:
        out.append(f'<p style="color:{MUTED};">{_p(tab.intro)}</p>')
    for g in tab.groups:
        items = [i for i in g.items if not words or _match(i, words)]
        if not items:
            continue
        n += len(items)
        out.append(f'<h3 style="color:{ACCENT}; margin-top:18px;">{escape(g.title)}</h3>'
                   '<table width="100%" cellspacing="0" cellpadding="7">')
        for i in items:
            sub = "".join(f'<tr><td width="24%" style="color:{INK};"><b>{escape(c.title)}</b></td><td>{_p(c.text)}'
                          + (f'<br><span style="color:{MUTED};">예시: {_p(c.example)}</span>' if c.example else "")
                          + "</td></tr>" for c in _subs(i))
            out.append(f'<tr><td width="26%" valign="top" style="border-top:1px solid {LINE};"><b>{escape(i.title)}</b></td>'
                       f'<td valign="top" style="border-top:1px solid {LINE};">{_p(i.text)}'
                       + (f'<br><span style="color:{MUTED};">예시: {_p(i.example)}</span>' if i.example else "")
                       + (f'<table width="100%" cellspacing="0" cellpadding="3">{sub}</table>' if sub else "")
                       + "</td></tr>")
        out.append("</table>")
    return "".join(out), n


def search_html(query: str) -> str:
    """검색 결과: 모든 탭에서 맞는 항목."""
    parts = [html for html, n in (features_html(t, query) for t in feature_tabs()) if n]
    return "".join(parts) or f'<p style="color:{MUTED};">\'{escape(query)}\'에 맞는 기능 설명이 없습니다.</p>'


def _open_tab(tab: str) -> str:
    return (f' &nbsp;<a href="tab:{escape(tab)}" style="font-size:small; font-weight:normal; color:{ACCENT};">'
            "이 탭 열기</a>")


def _todo(rows: Iterable[str]) -> str:
    return "<ol>" + "".join(f'<li style="margin-bottom:5px;">{_p(t)}</li>' for t in rows) + "</ol>"


def _answers(rows: Iterable[Mapping[str, str]], width: int) -> str:
    return '<table width="100%" cellspacing="0" cellpadding="7">' + "".join(
        f'<tr><td width="{width}%" valign="top" style="border-top:1px solid {LINE};"><b>{_p(q)}</b></td>'
        f'<td valign="top" style="border-top:1px solid {LINE};">{_p(a)}</td></tr>'
        for x in rows for q, a in x.items()) + "</table>"


def _overview(g: Mapping[str, Any]) -> str:
    """'한눈에 보기': 소개 → 순서 띠 → 단계마다 하는 일과 끝난 모습. 띠와 표에서 그 단계 주제로 간다(`topic:<key>`)."""
    def go(s: Mapping[str, Any], text: str) -> str:
        return f'<a href="topic:{escape(s["tab"])}" style="color:{ACCENT}; text-decoration:none;">{text}</a>'
    steps = list(enumerate(g["steps"], start=1))
    arrow = f'<td width="3%" align="center" valign="middle" style="color:{MUTED};">→</td>'
    flow = arrow.join(f'<td width="14%" align="center" bgcolor="{SOFT}" style="padding:7px 4px;">'
                      + go(s, f'<b>{k}</b><br>{escape(s["short"])}') + "</td>" for k, s in steps)
    rows = "".join(f'<tr><td width="42%" valign="top" style="border-top:1px solid {LINE};"><b>'
                   + go(s, f'{k}. {escape(s["title"])}') + "</b></td>"
                   f'<td valign="top" style="border-top:1px solid {LINE};">{_p(s["done"])}</td></tr>' for k, s in steps)
    return (f'<h2 style="color:{INK};">{escape(g["title"])}</h2><p style="margin-bottom:14px;">{_p(g["intro"])}</p>'
            f'<table width="100%" cellspacing="0" cellpadding="2"><tr>{flow}</tr></table><p></p>'
            f'<table width="100%" cellspacing="0" cellpadding="7"><tr><td style="color:{MUTED};">할 일</td>'
            f'<td style="color:{MUTED};">여기까지 되면 다음으로</td></tr>{rows}</table>')


@lru_cache(maxsize=1)
def guide_topics() -> tuple[GuideTopic, ...]:
    """간단 사용 가이드의 주제(왼쪽 목록 순서): 한눈에 보기·단계 1~6 → 시험별 안내와 그 밖(`more`) → 막혔을 때."""
    g = _read("guide.yaml")
    head = f'<h2 style="color:{INK};">'
    out = [GuideTopic("start", "한눈에 보기", BASIC, _overview(g))]
    out += [GuideTopic(s["tab"], f'{k}. {s["short"]}', BASIC,
                       f'{head}<span style="color:{ACCENT};">{k}.</span> {escape(s["title"])}{_open_tab(s["tab"])}</h2>'
                       f'{_todo(s["do"])}<p style="color:{MUTED};"><b>여기까지 되면</b>&nbsp; {_p(s["done"])}</p>')
            for k, s in enumerate(g["steps"], start=1)]
    out += [GuideTopic(s["key"], s["short"], s["group"],
                       f'{head}{escape(s["title"])}{_open_tab(s["tab"])}</h2><p>{_p(s["text"])}</p>{_todo(s["do"])}'
                       f'{_answers(s["notes"], 24)}') for s in g["more"]]
    return (*out, GuideTopic("faq", "막혔을 때", OTHER, f'{head}막혔을 때</h2>{_answers(g["faq"], 36)}'))


def changelog_html() -> str:
    out = [f'<h2 style="color:{INK};">버전 업데이트 이력</h2>'
           f'<p style="color:{MUTED};">지금 버전 <b>{escape(__version__)}</b> · 마지막 업데이트 {escape(last_update())}</p>']
    for r in releases():
        rows = "".join(f'<tr><td width="52" align="center" valign="top" bgcolor="{_KIND[k][0]}" '
                       f'style="color:{_KIND[k][1]};"><b>{escape(k)}</b></td><td>{_p(t)}</td></tr>' for k, t in r.changes)
        out.append(f'<h3 style="margin-top:18px;"><span style="color:{ACCENT};">{escape(r.version)}</span> &nbsp;'
                   f'{escape(r.title)}</h3><table width="100%" cellspacing="3" cellpadding="4">{rows}</table>')
    return "".join(out)


__all__ = ["GuideTopic", "HelpGroup", "HelpItem", "HelpTab", "Release", "all_items", "bubble_html", "caption", "changelog_html",
           "feature_tabs", "features_html", "guide_topics", "items_by_id", "last_update", "releases", "search_html"]
