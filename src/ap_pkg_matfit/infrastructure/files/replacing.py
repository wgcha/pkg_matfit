"""파일 바꾸기(`os.replace`)의 다시 해 보기. Windows에서는 다른 프로그램(백신·색인기, 그 파일을 읽는 다른 창)이 잠깐 잡고 있으면
바꾸기가 거절되는데(winerror 5·32), 조금 뒤에는 된다.

잠금을 쥐고 쓰는 프로젝트 파일에만 쓴다. 잠금이 없는 파일(사용자 설정·프로필·지식 파일)은 기다리는 사이 다른 프로세스가 쓴 값을
덮을 수 있어 바로 실패하게 둔다."""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Callable, ContextManager, Iterator

RETRY_WINERROR = frozenset({5, 32})
_REPLACE_BUDGET_S = 2.0


class Backoff:
    """다시 해 보는 간격: 0.1 s부터 2배씩, 합계 `budget_s`까지. `next()`는 기다렸으면 참."""

    def __init__(self, sleep: Callable[[float], None], budget_s: float) -> None:
        self._sleep = sleep
        self._budget = budget_s
        self._wait = 0.1
        self._spent = 0.0

    def next(self) -> bool:
        if self._spent + self._wait > self._budget:
            return False
        self._sleep(self._wait)
        self._spent += self._wait
        self._wait *= 2
        return True


def attempts() -> Iterator[ContextManager[None]]:
    """`os.replace`를 감싸는 다시 해 보기: `for attempt in attempts(): with attempt: os.replace(tmp, p)`. 다른 프로그램이 잡고
    있으면 합계 2초 안에서 다시 해 보고, 그래도 안 되면 그 오류를 그대로 올린다. winerror가 없는 운영체제에서는 다시 하지 않는다
    (권한 오류가 기다린다고 풀리지 않는다). 바꾸기 자체는 임시 파일을 쓴 함수에 남긴다 — 제자리 쓰기 검사가 거기서 찾는다."""
    backoff, again = Backoff(time.sleep, _REPLACE_BUDGET_S), True

    @contextmanager
    def attempt() -> Iterator[None]:
        nonlocal again
        try:
            yield
            again = False
        except OSError as e:
            if getattr(e, "winerror", None) not in RETRY_WINERROR or not backoff.next():
                raise

    while again:
        yield attempt()


__all__ = ["RETRY_WINERROR", "Backoff", "attempts"]
