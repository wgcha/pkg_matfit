"""사람에게 보이는 시각 = 서울 시간(KST, UTC+9) (순수 모듈).

저장하는 시각(`*_utc` 칸, SQLite, 실행·결정 ID 속 숫자)은 그대로 UTC다 — 순서 비교·하트비트·예전 프로젝트가 그 값에 기대고,
`Z`가 붙어 있어 뜻이 분명하다. 화면·리포트·CLI·파일 이름처럼 사람이 읽는 곳만 여기서 서울 시간으로 바꾼다. PC의 시간대
설정과 상관없이 늘 서울 시간이다(사용자 결정 2026-12-31). 서울은 일광 절약 시간이 없어 고정 +9시간으로 충분하고, Windows에
시간대 데이터(tzdata)가 없어도 된다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

SEOUL = timezone(timedelta(hours=9), "KST")


def now_seoul() -> datetime:
    """지금 서울 시각(시간대가 붙은 datetime)."""
    return datetime.now(SEOUL)


def parse_utc(text: object) -> datetime | None:
    """저장된 시각 글 → 시간대가 붙은 datetime. 못 읽으면 None.

    '2026-12-11T09:00:00.123456Z', '2026-12-11T09:00:00Z', '2026-12-11T09:00', '2026-12-11T09:00:00+00:00',
    ID 속 '20261211T090000Z'를 읽는다. 시간대가 없으면 UTC로 본다(저장 규칙)."""
    s = str(text or "").strip()
    if len(s) < 13:                                   # 날짜만('2026-12-11')이면 시각을 모른다
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def to_seoul(text: object) -> datetime | None:
    """저장된(UTC) 시각 글 → 서울 시각. 못 읽으면 None."""
    dt = parse_utc(text)
    return None if dt is None else dt.astimezone(SEOUL)


def seoul_text(text: object, fmt: str = "%Y-%m-%d %H:%M:%S", default: str | None = None) -> str:
    """저장된(UTC) 시각 글 → 서울 시각 글(`fmt`). 못 읽으면 `default`, 그것도 없으면 받은 글 그대로."""
    dt = to_seoul(text)
    if dt is not None:
        return dt.strftime(fmt)
    return str(text or "") if default is None else default


def id_stamp(ident: object) -> str:
    """'run-20261211T090000Z-ab12cd' 같은 ID의 시각 부분('20261211T090000Z'). 없으면 ''."""
    parts = str(ident or "").split("-")
    return parts[1] if len(parts) >= 3 and len(parts[1]) >= 13 and parts[1][8:9] == "T" else ""


__all__ = ["SEOUL", "id_stamp", "now_seoul", "parse_utc", "seoul_text", "to_seoul"]
