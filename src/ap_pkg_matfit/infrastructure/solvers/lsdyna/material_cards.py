"""LS-DYNA 재료 카드 인코더 `plastic_erosion@1` → `*MAT_024`/`*MAT_001` + `*MAT_ADD_EROSION`.

해석 덱의 `material.k`와 발행 `publish/material.k`는 `Mat024ErosionEncoder.encode` 하나로 만든다(README §6.1).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

from ap_pkg_matfit.application.ports import CardBundle, CardContext
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.materials import MaterialState, ParameterSet

MODEL_REF = "plastic_erosion@1"
ENCODER_VERSION = "lsdyna-mat024-erosion/1"
FIELD = 10

KW_024 = "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE"
KW_001 = "*MAT_ELASTIC_TITLE"
KW_EROSION = "*MAT_ADD_EROSION"

# 키워드별 카드 필드 이름(카드 순서대로). 제목 카드는 따로 다룬다.
_LAYOUT: dict[str, tuple[tuple[str, ...], ...]] = {
    KW_024: (("mid", "ro", "e", "pr", "sigy", "etan", "fail", "tdel"),
             ("c", "p", "lcss", "lcsr", "vp"),
             tuple(f"eps{i}" for i in range(1, 9)),
             tuple(f"es{i}" for i in range(1, 9))),
    KW_001: (("mid", "ro", "e", "pr", "da", "db", "k"),),
    KW_EROSION: (("mid", "excl", "mxpres", "mneps", "effeps", "voleps", "numfip", "ncs"),
                 ("mnpres", "sigp1", "sigvm", "mxeps", "epssh", "sigth", "impulse", "failtm")),
}
_TITLED = {KW_024, KW_001}
_EROSION_FIELDS = ("mxpres", "mneps", "sigp1", "mxeps")


def _card_invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.CARD_INVALID, msg)


def _compact(s: str) -> str:
    """`1.3e+05` → `1.3e5`, `2.3e-09` → `2.3e-9` (지수 표기 축약)."""
    if "e" not in s:
        return s
    mant, exp = s.split("e")
    sign = "-" if exp.startswith("-") else ""
    digits = exp.lstrip("+-").lstrip("0") or "0"
    return f"{mant}e{sign}{digits}"


def format_field(value: float | int | str, width: int = FIELD) -> str:
    """고정 폭 필드(오른쪽 정렬). 실수는 유효숫자 7자리부터 줄여 폭에 맞추고 상대오차 ≤ 1e-4."""
    if isinstance(value, str):
        if len(value) > width:
            raise _card_invalid(f"문자열 필드가 {width}자를 넘는다: {value!r}")
        return value.rjust(width)
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):
        s = str(value)
        if len(s) > width:
            raise _card_invalid(f"정수 필드가 {width}자를 넘는다: {value}")
        return s.rjust(width)
    v = float(value)
    if not math.isfinite(v):
        raise _card_invalid(f"NaN/inf 필드: {value!r}")
    if v == 0.0:
        return "0.0".rjust(width)
    for p in range(7, 0, -1):
        s = _compact(f"{v:.{p}g}")
        if "." not in s and "e" not in s and len(s) + 2 <= width:
            s += ".0"   # 실수 필드는 소수점 표기
        if len(s) <= width and abs(float(s) - v) <= 1e-4 * abs(v):
            return s.rjust(width)
    raise _card_invalid(f"실수 {v!r}를 {width}자에 상대오차 1e-4 이내로 쓸 수 없다")


def _line(values: Sequence[float | int | str]) -> str:
    return "".join(format_field(v) for v in values)


def _header(names: Sequence[str]) -> str:
    out = "$#" + names[0].rjust(FIELD - 2)
    return out + "".join(n.rjust(FIELD) for n in names[1:])


class Mat024ErosionEncoder:  # MaterialEncoder
    model_ref = MODEL_REF
    encoder_version = ENCODER_VERSION

    def encode(self, state: MaterialState, ctx: CardContext) -> CardBundle:
        U.require_unit_system(ctx.unit_system)
        U.require_unit_system(state.unit_system)
        if state.model_id != MODEL_REF:
            raise _card_invalid(f"재료 모델 {state.model_id}는 이 인코더({MODEL_REF})가 쓸 수 없다")
        mids = dict(ctx.mid_map)
        lo, hi = ctx.mid_range
        if len(set(mids.values())) != len(mids):
            raise _card_invalid(f"MID 중복: {sorted(mids.items())}")
        out_of_range = sorted(k for k, v in mids.items() if not (lo <= v <= hi))
        if out_of_range:
            raise _card_invalid(f"MID 범위 [{lo}, {hi}] 밖: {out_of_range}")
        # 패키지에 없는 재료(예: 층을 줄인 뒤 기준값에만 남은 키)는 카드에 쓰지 않는다.
        mats = [m for m in state.materials if m.material in mids]
        missing = sorted(set(mids) - {m.material for m in mats})
        if missing:
            raise _card_invalid(f"층 재료의 물성 없음: {missing}")
        lines = [f"$# matfit {ENCODER_VERSION} model={MODEL_REF} units={U.REQUIRED_UNIT_SYSTEM}"]
        for m in mats:
            f = dict(m.fields)
            for req in ("ro", "e", "pr"):
                if req not in f:
                    raise _card_invalid(f"{m.material}: 필드 {req} 없음")
            mid = mids[m.material]
            title = ctx.title_prefix + m.material
            if len(title) > 80:
                raise _card_invalid(f"제목이 80자를 넘는다: {title!r}")
            if "sigy" in f:
                lay = _LAYOUT[KW_024]
                lines += [KW_024, title,
                          _header(lay[0]), _line((mid, f["ro"], f["e"], f["pr"], f["sigy"], f.get("etan", 0.0),
                                                  0.0, 0.0)),
                          _header(lay[1]), _line((0.0, 0.0, 0, 0, 0.0)),
                          _header(lay[2]), _line([0.0] * 8),
                          _header(lay[3]), _line([0.0] * 8)]
            else:
                lay = _LAYOUT[KW_001]
                lines += [KW_001, title, _header(lay[0]),
                          _line((mid, f["ro"], f["e"], f["pr"], 0.0, 0.0, 0.0))]
            if any(k in f for k in _EROSION_FIELDS):
                lay = _LAYOUT[KW_EROSION]
                lines += [KW_EROSION,
                          _header(lay[0]), _line((mid, 0.0, f.get("mxpres", 0.0), f.get("mneps", 0.0), 0.0, 0.0,
                                                  1.0, 1.0)),
                          _header(lay[1]), _line((0.0, f.get("sigp1", 0.0), 0.0, f.get("mxeps", 0.0),
                                                  0.0, 0.0, 0.0, 0.0))]
        for ln in lines:
            if len(ln) > 80 or "\t" in ln:
                raise _card_invalid(f"카드 줄 형식 오류: {ln!r}")
        text = "\n".join(lines) + "\n"
        used = tuple(sorted((m.material, mids[m.material]) for m in mats))
        return CardBundle(self.model_ref, self.encoder_version, text, used, sha256_bytes(text.encode("utf-8")))


# ---------------------------------------------------------------- 판독 (단계 5 라이브러리)

@dataclass(frozen=True, slots=True)
class DecodedCard:
    mid: int
    title: str
    keyword: str
    values: tuple[tuple[str, float], ...]


def _fields(line: str, n: int) -> list[str]:
    return [line[i * FIELD:(i + 1) * FIELD].strip() for i in range(n)]


def decode_cards(text: str) -> tuple[DecodedCard, ...]:
    """이 인코더가 쓰는 세 키워드를 고정 폭 필드로 판독한다(다른 키워드는 건너뜀)."""
    blocks: list[tuple[str, list[str]]] = []
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line.strip() or line.startswith("$"):
            continue
        if line.startswith("*"):
            blocks.append((line.strip().upper(), []))
        elif blocks:
            blocks[-1][1].append(line)
    out: list[DecodedCard] = []
    for kw, data in blocks:
        lay = _LAYOUT.get(kw)
        if lay is None:
            continue
        title = ""
        if kw in _TITLED:
            if not data:
                raise _card_invalid(f"{kw}: 제목 줄 없음")
            title, data = data[0].strip(), data[1:]
        if len(data) < len(lay):
            raise _card_invalid(f"{kw}: 카드 {len(lay)}줄 중 {len(data)}줄만 있다")
        values: list[tuple[str, float]] = []
        mid: int | None = None
        for names, line in zip(lay, data):
            for name, s in zip(names, _fields(line, len(names))):
                try:
                    v = float(s) if s else 0.0
                except ValueError as e:
                    raise _card_invalid(f"{kw}.{name}: 숫자가 아니다 {s!r}") from e
                if name == "mid":
                    mid = int(v)
                else:
                    values.append((name, v))
        assert mid is not None
        out.append(DecodedCard(mid, title, kw, tuple(values)))
    return tuple(out)


# 해석 필드 → plastic_erosion@1 파라미터 (부호)
_TO_PARAM = (("ro", "rho", 1.0), ("pr", "nu", 1.0), ("e", "static_e", 1.0))
_EROSION_TO_PARAM = (("sigp1", "tens_stress", 1.0), ("mxeps", "tens_strain", 1.0),
                     ("mxpres", "comp_pressure", 1.0), ("mneps", "comp_strain", -1.0))


def decoded_to_parameters(cards: Sequence[DecodedCard], mid_to_material: Mapping[int, str]) -> ParameterSet:
    """판독 카드 → `<material>.<param>` 값. `e`는 `static_e`로 돌린다(`dynamic_e` 구분은 카드에 없음)."""
    values: dict[str, float] = {}
    for c in cards:
        mat = mid_to_material.get(c.mid)
        if mat is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"MID {c.mid}의 재료 이름 매핑 없음")
        d = dict(c.values)
        if c.keyword in (KW_024, KW_001):
            for field, param, sign in _TO_PARAM:
                values[f"{mat}.{param}"] = sign * d[field]
            if c.keyword == KW_024:
                values[f"{mat}.sigma_y"] = d["sigy"]
                values[f"{mat}.etan"] = d["etan"]
        else:
            for field, param, sign in _EROSION_TO_PARAM:
                if d.get(field, 0.0) != 0.0:
                    values[f"{mat}.{param}"] = sign * d[field]
    return ParameterSet.of(values)
