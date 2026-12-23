"""재료카드 라이브러리(단계 18, 계약 stage18-material-cards.md): PKG 재료 ↔ 카드 연결과 유효 재료 모드.

- `MaterialCardLink`: 프로젝트 재료 키에 적용한 카드(`ProjectManifest.material_cards`, 재료 키 정렬).
- `effective_material_modes`: PKG 층 모드(`material_modes`)를 연결 카드의 mode로 덮는다(원본 카드는 "card").
  PKG 층의 `material_model` 값은 바꾸지 않는다. 해석·검사·피팅 키·컴파일이 이 함수를 쓴다.
- 카드 ID·이름 검사(경로로 쓰이는 값의 형식)도 여기 둔다(디스크 IO 없음).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, Sequence

from .errors import ErrorCode, Issue, MatfitError
from .geometry import PackageSpec, material_modes
from .hashing import OMIT_DEFAULT

CARD_MODE = "card"                       # 원본 카드 재료의 유효 모드(파라미터 없음, 덱에 카드 그대로)
# 탄성 + 침식 값 카드의 mode — 최적화기가 같은 덱(*MAT_ELASTIC_TITLE + *MAT_ADD_EROSION)을 쓰는 층 모드 auto(단계 27 §1.2)
ELASTIC_EROSION_MODE = "auto"
VALUE_MODES = ("elastic", "plastic", "plastic_erosion", ELASTIC_EROSION_MODE)
RAW_CURVE_BASE = 8_100_000               # 원본 카드 곡선·표 ID = RAW_CURVE_BASE + MID*100 + j (j = 1..99)
RAW_CURVE_MAX = 99
CURVE_ID_LIMIT = 2_147_483_647           # 곡선·표 ID 상한(int32). 굽힘 MID ≤ 999, CHIT MID는 기본 9_000_001부터
_DRIVE_RE = re.compile(r"^[A-Za-z]:")    # 드라이브 문자 접두(`C:`, `C:\x`)
CARD_ID_RE = re.compile(r"^mc-[0-9a-f]{12}$")
NAME_MAX = 80
_MATERIAL_RE = re.compile(r"^[a-z0-9_]+$")

CardKind = Literal["value", "raw"]


@dataclass(frozen=True, slots=True)
class MaterialCardLink:
    """PKG 재료 키 → 적용한 재료카드. `mode` = 카드 mode(값 카드 elastic|plastic|plastic_erosion|auto(탄성 + 침식,
    단계 27), 원본 카드 "card").
    `edited` = 값 카드 적용 뒤 기준값이 카드 값과 달라졌다(같게 되돌리면 False)."""
    material: str
    card_id: str
    sha256: str
    kind: CardKind
    mode: str
    edited: bool = field(default=False, metadata={OMIT_DEFAULT: True})


def raw_curve_id(mid: int, j: int) -> int:
    """원본 카드의 j번째(1..) 곡선·표 새 ID = RAW_CURVE_BASE + MID*100 + j.

    굽힘 MID(1..999)는 8_100_101..8_199_999, CHIT 층 MID(시험 레시피 `ids.mid` 기저 + j, 기본 9_000_001, rig MID와
    겹치면 위로 밀리고 사용자 기저는 i10까지)는 9억대 이상이 된다. 값 카드 LCSS 곡선(8_000_000 + MID)과는 같은 MID
    대역(기저..기저+99) 안에서 겹치지 않는다. int32 상한(CURVE_ID_LIMIT)을 넘으면 CARD_INVALID(MID ≤ 21_393_835면
    j = 99까지 들어간다). 덱의 다른 곡선·표 ID와 겹치는지는 덱을 쓸 때 `check_curve_ids`가 본다."""
    if not (1 <= j <= RAW_CURVE_MAX):
        raise MatfitError(ErrorCode.CARD_INVALID, f"원본 카드 곡선·표는 {RAW_CURVE_MAX}개까지: {j}")
    if int(mid) <= 0:
        raise MatfitError(ErrorCode.CARD_INVALID, f"원본 카드 MID는 양수: {mid}")
    cid = RAW_CURVE_BASE + int(mid) * 100 + j
    if cid > CURVE_ID_LIMIT:
        raise MatfitError(ErrorCode.CARD_INVALID,
                          f"원본 카드 곡선·표 ID {RAW_CURVE_BASE} + MID {mid}*100 + {j} = {cid}가 "
                          f"{CURVE_ID_LIMIT}(int32)를 넘는다: MID 기저를 낮춰야 한다(시험 레시피 ids.mid)")
    return cid


def check_card_id(card_id: str) -> str:
    """`mc-<sha 12자>` 형식만 받는다(경로 구분자·`..` 거부)."""
    if not isinstance(card_id, str) or not CARD_ID_RE.fullmatch(card_id):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"재료카드 ID 형식 오류: {card_id!r}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "card_id", "mc-<16진수 12자>"),))
    return card_id


def check_card_name(name: str) -> str:
    """카드 이름: 앞뒤 공백 제거, 1..80자, 경로 구분자(`/`·`\\`)·`..`·드라이브 문자 접두(`C:`)·제어 문자 금지."""
    s = name.strip() if isinstance(name, str) else ""
    bad = (not s or len(s) > NAME_MAX or "/" in s or "\\" in s or ".." in s or _DRIVE_RE.match(s) is not None
           or any(ord(ch) < 32 or ord(ch) == 127 for ch in s))
    if bad:
        raise MatfitError(ErrorCode.INVALID_INPUT,
                          f"재료카드 이름 오류(1~{NAME_MAX}자, 경로 구분자·'..'·드라이브 문자·제어 문자 금지): {name!r}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "name", "이름 형식 오류"),))
    return s


def safe_card_name(text: str, fallback: str) -> str:
    """가져오기 기본 이름: 경로 구분자·`..`·제어 문자를 `_`로, 드라이브 문자 접두 `C:`를 `C_`로 바꾸고 80자로 자른다.
    비면 fallback."""
    s = "".join("_" if (ord(ch) < 32 or ord(ch) == 127 or ch in "/\\") else ch for ch in (text or "")).strip()
    while ".." in s:
        s = s.replace("..", "_")
    s = s[:NAME_MAX].strip()
    if _DRIVE_RE.match(s):
        s = s[0] + "_" + s[2:]
    return s or fallback


def check_material_key(material: str) -> str:
    if not isinstance(material, str) or not _MATERIAL_RE.fullmatch(material):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"재료 이름 형식 오류: {material!r}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "material", "^[a-z0-9_]+$"),))
    return material


def link_of(links: Sequence[MaterialCardLink], material: str) -> MaterialCardLink | None:
    return next((lk for lk in links if lk.material == material), None)


def effective_material_modes(package: PackageSpec, material_cards: Sequence[MaterialCardLink] = ()
                             ) -> tuple[tuple[str, str], ...]:
    """재료 키 → 유효 모드(재료 키 정렬, "auto"는 생략). 층 모드(`material_modes`, 오류면 그대로 INVALID_INPUT)를
    PKG에 든 재료의 연결 카드 mode로 덮는다(원본 카드 "card"). 연결이 없으면 `material_modes(package)`와 같다."""
    base = tuple(material_modes(package))
    if not material_cards:
        return base
    modes: dict[str, str] = dict(base)
    mats = {la.material for la in package.layers}
    for lk in material_cards:
        if lk.material in mats:
            modes[lk.material] = CARD_MODE if lk.kind == "raw" else lk.mode
    return tuple(sorted((m, md) for m, md in modes.items() if md != "auto"))


__all__ = ["MaterialCardLink", "effective_material_modes", "raw_curve_id", "check_card_id", "check_card_name",
           "safe_card_name", "check_material_key", "link_of", "CARD_MODE", "VALUE_MODES", "ELASTIC_EROSION_MODE",
           "RAW_CURVE_BASE", "RAW_CURVE_MAX", "CURVE_ID_LIMIT", "CARD_ID_RE", "CardKind"]
