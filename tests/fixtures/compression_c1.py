"""단계 29 C1 준정적 기준값(`compression_c1_reference.json`)과 비교 도우미: C1b(충격 압축)가 준정적 곡선·Mock payload를
바꾸지 않았는지 본다(`unit/test_compression_impact_case.py`, `integration/test_compression_impact_solver.py`).

바이트 지문 대신 값을 두는 까닭: 곡선(log·pow·sqrt)과 메쉬 좌표(cos·sin)가 쓰는 수학 함수의 마지막 자리가 OS·numpy 판마다
다르다(Windows numpy에서 지문이 갈렸다). 그래서 구조·키·글·정수·참거짓·None은 그대로, 실수는 상대 1e-9로 비교한다. 끝자리
차이는 1e-16 수준(몇 ulp)이고 곡선 식은 곱·나눗셈 몇 번이라 이를 키우지 않으므로 1e-9면 여유가 크고, 식·상수·입력이 바뀐
차이(1e-9보다 훨씬 크다)는 잡힌다. 기준값은 C1 코드에서 시험과 같은 조합으로 만들었다(파일 머리 `_comment`).
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

REFERENCE_PATH = Path(__file__).resolve().parent / "compression_c1_reference.json"
REL_TOL = 1e-9          # 실수 상대 오차(0은 0이어야 한다 — 곡선 첫 점·입력값의 0은 어느 플랫폼에서도 정확히 0)


@lru_cache(maxsize=1)
def c1_reference() -> dict[str, Any]:
    """기준값 파일 전체(`curves`, `mock_payloads`)."""
    return json.loads(REFERENCE_PATH.read_text(encoding="utf-8"))


def assert_same(got: Any, want: Any, where: str = "") -> None:  # noqa: ANN401
    """JSON 모양 값 비교: dict 키·list 길이·글·정수·참거짓·None은 정확히(형도 같게), 실수는 상대 `REL_TOL` 안."""
    if isinstance(want, dict):
        assert isinstance(got, dict) and sorted(got) == sorted(want), f"{where}: 키 {got!r:.200} != {sorted(want)}"
        for key, value in want.items():
            assert_same(got[key], value, f"{where}.{key}")
    elif isinstance(want, list):
        assert isinstance(got, list) and len(got) == len(want), f"{where}: 길이 {got!r:.200} != {len(want)}"
        for i, (g, w) in enumerate(zip(got, want)):
            assert_same(g, w, f"{where}[{i}]")
    elif isinstance(want, float):
        assert type(got) is float and math.isclose(got, want, rel_tol=REL_TOL, abs_tol=0.0), \
            f"{where}: {got!r} != {want!r}"
    else:
        assert type(got) is type(want) and got == want, f"{where}: {got!r} != {want!r}"


__all__ = ["REFERENCE_PATH", "REL_TOL", "assert_same", "c1_reference"]
