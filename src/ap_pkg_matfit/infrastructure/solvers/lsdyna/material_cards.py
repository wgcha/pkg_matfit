"""LS-DYNA 재료 카드 인코더 `plastic_erosion@1` → `*MAT_024`/`*MAT_001` + `*MAT_ADD_EROSION`.

경화식 계수(`hr_*` 필드)가 있으면 `*MAT_024` LCSS가 `*DEFINE_CURVE`(유효소성변형률-응력, LCID = LCSS_BASE + MID)를
가리키고, 계수는 `$# matfit-hr <mid> <이름>=<값>` 주석 줄로 남겨 판독 때 되돌린다.
볼층 등가 재료(`ec` 필드)는 방향별 탄성 `*MAT_ORTHOTROPIC_ELASTIC`(MAT_002)으로 쓴다. 재료 축은 요소 절점에서 정해진다(AOPT 0: a = 절점
1→2, c = 절점 1·2·4 면의 법선 = 층 두께 방향, 층 메쉬는 모두 이 순서다). 등가로 바꾸기 전 값은 `$# matfit-ball` 주석 줄에 남긴다.
점착 요소 재료(`emod` 필드)는 `*MAT_240` 카드 하나로 쓰고, 카드에 없는 ν·E는 `$# matfit-coh` 주석 줄에 남긴다.

해석 덱의 `material.k`와 발행 `publish/material.k`는 `Mat024ErosionEncoder.encode` 하나로 만든다(README §6.1).
원본 재료카드(`MaterialState.raw_cards`, 단계 18)는 파라미터 재료 뒤에 MID·곡선 ID만 바꿔 그대로 쓴다(`raw_cards`).
`*MAT_024` 둘째 카드 C·P는 재료 필드 c·p(Cowper–Symonds 속도 항, 계약 stage29 §17)가 있을 때만 값이고 없으면 지금처럼
0.0이다. LCSS가 곡선이라 C·P가 곡선 전체에 배율로 걸린다(표는 쓰지 않는다). VP·LCSR은 0 그대로.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

from ap_pkg_matfit.application.ports import CardBundle, CardContext
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.ball_layer import effective
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hardening import (
    DEFAULT_EPS_MAX, FIELD_OF, KIND_CODE, PARAM_OF, RATE_FIELDS, law_from_fields,
)
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.materials import MaterialState, ParameterSet

from .raw_cards import check_curve_ids, raw_card_lines

MODEL_REF = "plastic_erosion@1"
ENCODER_VERSION = "lsdyna-mat024-erosion/1"
FIELD = 10

KW_024 = "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE"
KW_001 = "*MAT_ELASTIC_TITLE"
KW_002 = "*MAT_ORTHOTROPIC_ELASTIC_TITLE"
KW_EROSION = "*MAT_ADD_EROSION"
KW_240 = "*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE_TITLE"

# 키워드별 카드 필드 이름(카드 순서대로). 제목 카드는 따로 다룬다.
_LAYOUT: dict[str, tuple[tuple[str, ...], ...]] = {
    KW_024: (("mid", "ro", "e", "pr", "sigy", "etan", "fail", "tdel"),
             ("c", "p", "lcss", "lcsr", "vp"),
             tuple(f"eps{i}" for i in range(1, 9)),
             tuple(f"es{i}" for i in range(1, 9))),
    KW_001: (("mid", "ro", "e", "pr", "da", "db", "k"),),
    KW_002: (("mid", "ro", "ea", "eb", "ec", "prba", "prca", "prcb"),
             ("gab", "gbc", "gca", "aopt", "g", "sigf"),
             ("xp", "yp", "zp", "a1", "a2", "a3", "macf", "ihis"),
             ("v1", "v2", "v3", "d1", "d2", "d3", "beta", "ref")),
    KW_EROSION: (("mid", "excl", "mxpres", "mneps", "effeps", "voleps", "numfip", "ncs"),
                 ("mnpres", "sigp1", "sigvm", "mxeps", "epssh", "sigth", "impulse", "failtm")),
    KW_240: (("mid", "ro", "roflg", "intfail", "emod", "gmod", "thick", "inicrt"),
             ("g1c_0", "g1c_inf", "edot_g1", "t0", "t1", "edot_t", "fg1", "lcg1c"),
             ("g2c_0", "g2c_inf", "edot_g2", "s0", "s1", "edot_s", "fg2", "lcg2c")),
}
_TITLED = {KW_024, KW_001, KW_002, KW_240}
# `*MAT_240` 고정 칸: 부피 밀도, 적분점 1개 파단이면 요소 삭제, 메쉬 두께 사용, 제곱 응력 기준, 에너지 곡선 없음
_COH_FIXED: dict[str, float | int] = {"roflg": 0, "intfail": 1.0, "thick": 0.0, "inicrt": 0.0, "lcg1c": 0, "lcg2c": 0}
KW_CURVE = "*DEFINE_CURVE"
KW_HARDENING = "$MATFIT_HARDENING"     # 판독 결과의 가상 키워드(주석 줄에서 읽은 경화식 계수)
LCSS_BASE = 8_000_000
HR_TAG = "$# matfit-hr "
KW_COHESIVE = "$MATFIT_COHESIVE"       # 판독 결과의 가상 키워드(주석 줄에서 읽은 카드에 없는 ν·E)
COH_TAG = "$# matfit-coh "
_COH_NOTE = (("nu", "pr"), ("static_e", "e"))       # (주석 이름 = 파라미터, 재료 필드)
KW_BALL = "$MATFIT_BALL"               # 판독 결과의 가상 키워드(주석 줄에서 읽은 등가로 바꾸기 전 값)
BALL_TAG = "$# matfit-ball "
_BALL_NOTE = (("rho", "ball_rho"), ("nu", "ball_nu"), ("static_e", "ball_e"), ("ball_fill", "ball_fill"),
              ("ball_eta", "ball_eta"))             # (주석 이름 = 파라미터, 재료 필드)
CURVE_FIELD = 20
# 참조용 식 주석(ASCII, 80자 이내). 카드는 표(LCSS)로만 해석되고 계수는 `$# matfit-hr` 줄에 참조로 남는다.
_FORMULA = {"swift": "Swift sig = K*(e0+ep)^n",
            "hs": "Hockett-Sherby sig = ss-(ss-sy)*exp(-m*ep^p)",
            "swift_hs": "sig = w*Swift + (1-w)*Hockett-Sherby"}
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
    """고정 폭 필드(오른쪽 정렬). 실수는 유효숫자 7자리부터 줄여 폭에 맞추고 상대오차 ≤ 1e-4. 이 표기로 안 되는
    크기 1e-12~1e12의 값은 지수 표기(`-1.7516e-4`, 더 짧은 정수 가수 `-12346e-14`)로 다시 해 본다."""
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
    parts = [(p, *f"{v:.{p - 1}e}".split("e")) for p in range(7, 0, -1)] if 1e-12 <= abs(v) <= 1e12 else []
    for s in (*(f"{m}e{int(x)}" for _p, m, x in parts),
              *(f"{m.replace('.', '')}e{int(x) - p + 1}" for p, m, x in parts)):
        if len(s) <= width and abs(float(s) - v) <= 1e-4 * abs(v):
            return s.rjust(width)
    raise _card_invalid(f"실수 {v!r}를 {width}자에 상대오차 1e-4 이내로 쓸 수 없다")


def _line(values: Sequence[float | int | str]) -> str:
    return "".join(format_field(v) for v in values)


def _header(names: Sequence[str]) -> str:
    out = "$#" + names[0].rjust(FIELD - 2)
    return out + "".join(n.rjust(FIELD) for n in names[1:])


def _note_line(tag: str, mid: int, note: Sequence[tuple[str, str]], fields: Mapping[str, float]) -> str:
    return f"{tag}{mid} " + " ".join(f"{name}={fields[field]!r}" for name, field in note)


def _ball_card(fields: Mapping[str, float]) -> dict[str, float]:
    """볼층 등가 필드 → `*MAT_002` 칸(없는 칸은 0)."""
    return {"ro": fields["ro"], "ea": fields["e"], "eb": fields["e"], "ec": fields["ec"], "gab": fields["gab"],
            "gbc": fields["gc"], "gca": fields["gc"]}


def _ball_lines(mid: int, title: str, fields: Mapping[str, float]) -> list[str]:
    values: dict[str, float | int] = {**_ball_card(fields), "mid": mid, "macf": 1, "ihis": 0}
    # 한 줄이 80자를 넘지 않게 두 줄로 나눈다
    out = [_note_line(BALL_TAG, mid, _BALL_NOTE[:3], fields), _note_line(BALL_TAG, mid, _BALL_NOTE[3:], fields), KW_002, title]
    for names in _LAYOUT[KW_002]:
        out += [_header(names), _line([values.get(n, 0.0) for n in names])]
    return out


def _cohesive_lines(mid: int, title: str, fields: Mapping[str, float]) -> list[str]:
    values = {**fields, **_COH_FIXED, "mid": mid}
    out = [_note_line(COH_TAG, mid, _COH_NOTE, fields), KW_240, title]
    for names in _LAYOUT[KW_240]:
        out += [_header(names), _line([values[n] for n in names])]
    return out


class Mat024ErosionEncoder:  # MaterialEncoder
    model_ref = MODEL_REF
    encoder_version = ENCODER_VERSION

    def encode(self, state: MaterialState, ctx: CardContext) -> CardBundle:
        U.require_unit_system(ctx.unit_system)
        U.require_unit_system(state.unit_system)
        if state.model_id != MODEL_REF:
            raise _card_invalid(f"재료 모델 {state.model_id}는 이 솔버의 재료 카드 변환({MODEL_REF})으로 만들 수 없다")
        mids = dict(ctx.mid_map)
        lo, hi = ctx.mid_range
        if len(set(mids.values())) != len(mids):
            raise _card_invalid(f"MID 중복: {sorted(mids.items())}")
        out_of_range = sorted(k for k, v in mids.items() if not (lo <= v <= hi))
        if out_of_range:
            raise _card_invalid(f"MID 범위 [{lo}, {hi}] 밖: {out_of_range}")
        # 패키지에 없는 재료(예: 층을 줄인 뒤 기준값에만 남은 키)는 카드에 쓰지 않는다.
        mats = [m for m in state.materials if m.material in mids]
        raws = [c for c in state.raw_cards if c.material in mids]    # 원본 재료카드도 '물성 있음'으로 센다
        missing = sorted(set(mids) - {m.material for m in mats} - {c.material for c in raws})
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
            if "emod" in f:
                lines += _cohesive_lines(mid, title, f)
                continue
            if "ec" in f:
                lines += _ball_lines(mid, title, f)
                continue
            try:
                law = law_from_fields(f)
            except ValueError as e:
                raise _card_invalid(f"{m.material}: {e}") from e
            if law is not None:
                lcid = LCSS_BASE + mid
                eps, sig = law.table()
                lay = _LAYOUT[KW_024]
                lines += [KW_024, title,
                          _header(lay[0]), _line((mid, f["ro"], f["e"], f["pr"], float(sig[0]), 0.0, 0.0, 0.0)),
                          _header(lay[1]), _line((f.get("c", 0.0), f.get("p", 0.0), lcid, 0, 0.0)),
                          _header(lay[2]), _line([0.0] * 8),
                          _header(lay[3]), _line([0.0] * 8)]
                lines += [f"$# hardening (reference) mid {mid}: {_FORMULA[law.kind]}",
                          f"{HR_TAG}{mid} kind={law.kind}"]
                lines += [f"{HR_TAG}{mid} {FIELD_OF[k]}={v!r}" for k, v in
                          sorted({**law.coefficients(), "curve_eps_max": law.eps_max}.items())]
                lines += [KW_CURVE, _header(("lcid", "sidr", "sfa", "sfo", "offa", "offo", "dattyp")),
                          _line((lcid, 0, 1.0, 1.0, 0.0, 0.0, 0)),
                          "$#" + "eps_p".rjust(CURVE_FIELD - 2) + "sigma".rjust(CURVE_FIELD)]
                lines += [format_field(float(a), CURVE_FIELD) + format_field(float(b), CURVE_FIELD)
                          for a, b in zip(eps, sig)]
            elif "sigy" in f:
                lay = _LAYOUT[KW_024]
                lines += [KW_024, title,
                          _header(lay[0]), _line((mid, f["ro"], f["e"], f["pr"], f["sigy"], f.get("etan", 0.0),
                                                  0.0, 0.0)),
                          _header(lay[1]), _line((f.get("c", 0.0), f.get("p", 0.0), 0, 0, 0.0)),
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
        for c in raws:
            title = ctx.title_prefix + c.material
            lines += raw_card_lines(c, mids[c.material], title)
        text = "\n".join(lines) + "\n"
        if raws:
            check_curve_ids(text.encode("utf-8"), ())
        used = tuple(sorted([(m.material, mids[m.material]) for m in mats]
                            + [(c.material, mids[c.material]) for c in raws]))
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
    """이 인코더가 쓰는 키워드를 고정 폭 필드로 판독한다(다른 키워드와 matfit 주석 줄이 없는 `*MAT_002`는 건너뜀)."""
    blocks: list[tuple[str, list[str]]] = []
    hr: dict[int, dict[str, float]] = {}
    coh: dict[int, dict[str, float]] = {}
    ball: dict[int, dict[str, float]] = {}
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if line.startswith(HR_TAG):
            _read_hr(line, hr)
            continue
        if line.startswith(COH_TAG):
            _read_coh(line, coh)
            continue
        if line.startswith(BALL_TAG):
            _read_ball(line, ball)
            continue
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
        if kw == KW_240 and len(data) > len(lay):
            raise _card_invalid(f"{kw}: 네 번째 카드(RFILTF)는 지원하지 않는다")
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
        if kw == KW_002 and mid not in ball:
            continue
        out.append(DecodedCard(mid, title, kw, tuple(values)))
    for mid in sorted(hr):
        out.append(DecodedCard(mid, "", KW_HARDENING, tuple(sorted(hr[mid].items()))))
    for mid in sorted(coh):
        out.append(DecodedCard(mid, "", KW_COHESIVE, tuple(sorted(coh[mid].items()))))
    for mid in sorted(ball):
        out.append(DecodedCard(mid, "", KW_BALL, tuple(sorted(ball[mid].items()))))
    return tuple(out)


def _read_coh(line: str, coh: dict[int, dict[str, float]]) -> None:
    """`$# matfit-coh <mid> nu=<값> static_e=<값>`."""
    names = tuple(name for name, _field in _COH_NOTE)
    try:
        mid, *items = line[len(COH_TAG):].split()
        d = {name: float(val) for name, val in (it.split("=", 1) for it in items)}
        coh[int(mid)] = {name: d[name] for name in names}
    except (ValueError, KeyError) as e:
        raise _card_invalid(f"점착 요소 주석 줄 형식 오류: {line!r}") from e


def _read_ball(line: str, ball: dict[int, dict[str, float]]) -> None:
    """`$# matfit-ball <mid> <파라미터>=<값> …`(두 줄)."""
    names = {name for name, _field in _BALL_NOTE}
    try:
        mid, *items = line[len(BALL_TAG):].split()
        d = {name: float(val) for name, val in (it.split("=", 1) for it in items)}
        if not d or not set(d) <= names:
            raise ValueError
        ball.setdefault(int(mid), {}).update(d)
    except ValueError as e:
        raise _card_invalid(f"볼층 등가 주석 줄 형식 오류: {line!r}") from e


def _ball_params(mid: int, note: Mapping[str, float], card: Mapping[str, float] | None) -> dict[str, float]:
    """주석 줄의 값. 카드 숫자가 그 값으로 계산한 것과 다르면(손으로 고친 카드) CARD_INVALID."""
    if card is None or set(note) != {name for name, _field in _BALL_NOTE}:
        raise _card_invalid(f"MID {mid}: 볼층 등가 주석 줄(`{BALL_TAG.strip()}`)과 {KW_002} 카드가 짝이 맞지 않는다")
    b = effective(note["rho"], note["static_e"], note["ball_fill"], note["ball_eta"])
    want = {"ro": b.rho, "ea": b.e_plane, "eb": b.e_plane, "ec": b.e_thick, "gab": b.g_plane, "gbc": b.g_thick, "gca": b.g_thick}
    wrong = sorted(k.upper() for k, v in want.items() if abs(card[k] - v) > 1e-3 * abs(v))
    if wrong or card["aopt"] != 0.0 or any(card[k] != 0.0 for k in ("prba", "prca", "prcb")):
        raise _card_invalid(f"MID {mid} {KW_002}: 카드 값이 matfit 주석 줄과 다르다({', '.join(wrong) or 'AOPT·PR'}) — 값으로 바꿀 수 없는 카드")
    return dict(note)


def _read_hr(line: str, hr: dict[int, dict[str, float]]) -> None:
    """`$# matfit-hr <mid> kind=<식>` / `$# matfit-hr <mid> <hr_필드>=<값>`."""
    parts = line[len(HR_TAG):].split()
    if len(parts) != 2 or "=" not in parts[1]:
        raise _card_invalid(f"경화식 주석 줄 형식 오류: {line!r}")
    try:
        mid = int(parts[0])
    except ValueError as e:
        raise _card_invalid(f"경화식 주석 줄 MID 오류: {line!r}") from e
    name, val = parts[1].split("=", 1)
    d = hr.setdefault(mid, {})
    if name == "kind":
        if val not in KIND_CODE:
            raise _card_invalid(f"알 수 없는 경화식: {val!r}")
        d["hr_kind"] = KIND_CODE[val]
        return
    if name not in PARAM_OF:
        raise _card_invalid(f"알 수 없는 경화식 계수: {name!r}")
    try:
        d[name] = float(val)
    except ValueError as e:
        raise _card_invalid(f"경화식 계수가 숫자가 아니다: {line!r}") from e


# 해석 필드 → plastic_erosion@1 파라미터 (부호)
_TO_PARAM = (("ro", "rho", 1.0), ("pr", "nu", 1.0), ("e", "static_e", 1.0))
_EROSION_TO_PARAM = (("sigp1", "tens_stress", 1.0), ("mxeps", "tens_strain", 1.0),
                     ("mxpres", "comp_pressure", 1.0), ("mneps", "comp_strain", -1.0))


def _cohesive_params(mid: int, d: Mapping[str, float]) -> dict[str, float]:
    """`*MAT_240` 칸 → `coh_*`(크기). `coh_*`로 나타낼 수 없는 칸 값이면 CARD_INVALID."""
    def bad(why: str) -> MatfitError:
        return _card_invalid(f"MID {mid} {KW_240}: {why} — 값으로 바꿀 수 없는 카드")

    for name, want in _COH_FIXED.items():
        if d[name] != want:
            raise bad(f"{name.upper()} = {d[name]:g}(지원 값 {want:g})")
    out = {"rho": d["ro"], "coh_e": d["emod"], "coh_g": d["gmod"]}
    for fg in ("fg1", "fg2"):
        if d[fg] < 0:
            raise bad(f"{fg.upper()} = {d[fg]:g}(음수 = 다른 정의)")
        if d[fg] > 0:
            out[f"coh_{fg}"] = d[fg]
    # 속도 항: 첫 칸이 음수면 셋 다 있어야 하고(T1·S1은 음수 = 로그 1차식), 양수면 나머지가 0이어야 한다
    for base, extra, edot, sign in (("t0", "t1", "edot_t", -1.0), ("s0", "s1", "edot_s", -1.0),
                                    ("g1c_0", "g1c_inf", "edot_g1", 1.0), ("g2c_0", "g2c_inf", "edot_g2", 1.0)):
        x, rate = sign * d[extra], d[edot]
        if not (x > 0 and rate > 0 if d[base] < 0 else x == 0 and rate == 0):
            raise bad(f"{base.upper()}·{extra.upper()}·{edot.upper()} = {d[base]:g}·{d[extra]:g}·{rate:g}")
        out[f"coh_{base.removesuffix('_0')}"] = abs(d[base])
        if d[base] < 0:
            out[f"coh_{extra}"], out[f"coh_{edot}"] = x, rate
    return out


def decoded_to_parameters(cards: Sequence[DecodedCard], mid_to_material: Mapping[int, str]) -> ParameterSet:
    """판독 카드 → `<material>.<param>` 값. `e`는 `static_e`로 돌린다(`dynamic_e` 구분은 카드에 없음)."""
    values: dict[str, float] = {}
    for c in cards:
        mat = mid_to_material.get(c.mid)
        if mat is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"MID {c.mid}의 재료 이름 매핑 없음")
        d = dict(c.values)
        if c.keyword == KW_HARDENING:
            try:
                law = law_from_fields(d)
            except ValueError as e:
                raise _card_invalid(f"MID {c.mid}: {e}") from e
            if law is None:
                raise _card_invalid(f"MID {c.mid}: 경화식 종류(kind) 줄이 없다")
            continue
        if c.keyword == KW_COHESIVE:
            values.update({f"{mat}.{k}": v for k, v in d.items()})
        elif c.keyword == KW_BALL:
            card = next((dict(o.values) for o in cards if o.keyword == KW_002 and o.mid == c.mid), None)
            values.update({f"{mat}.{k}": v for k, v in _ball_params(c.mid, d, card).items()})
        elif c.keyword == KW_002:
            continue
        elif c.keyword == KW_240:
            if not any(o.keyword == KW_COHESIVE and o.mid == c.mid for o in cards):
                raise _card_invalid(f"MID {c.mid}: {KW_240} 카드는 matfit 주석 줄(`{COH_TAG.strip()}`) 없이 읽을 수 없다")
            values.update({f"{mat}.{k}": v for k, v in _cohesive_params(c.mid, d).items()})
        elif c.keyword in (KW_024, KW_001):
            for field, param, sign in _TO_PARAM:
                values[f"{mat}.{param}"] = sign * d[field]
            if c.keyword == KW_024:
                values[f"{mat}.sigma_y"] = d["sigy"]
                values[f"{mat}.etan"] = d["etan"]
                rate = [d.get(field, 0.0) for _param, field in RATE_FIELDS]
                if all(v != 0.0 for v in rate):        # 속도 항(C·P): 둘 다 0이면 넣지 않아 예전 카드의 판독 결과 그대로
                    values.update({f"{mat}.{param}": v for (param, _field), v in zip(RATE_FIELDS, rate)})
                elif any(v != 0.0 for v in rate):
                    raise _card_invalid(f"MID {c.mid} {KW_024}: C·P 중 하나만 0이 아니다(C = {rate[0]:g}, P = {rate[1]:g}) — "
                                        "값으로 바꿀 수 없는 카드")
        else:
            for field, param, sign in _EROSION_TO_PARAM:
                if d.get(field, 0.0) != 0.0:
                    values[f"{mat}.{param}"] = sign * d[field]
    hr_mids = {c.mid for c in cards if c.keyword == KW_HARDENING}
    for c in cards:
        if c.keyword == KW_024 and dict(c.values).get("lcss", 0.0) != 0.0 and c.mid not in hr_mids:
            raise _card_invalid(f"MID {c.mid}: LCSS 곡선 카드는 matfit 경화식 계수 줄(`{HR_TAG.strip()}`) 없이 "
                                "읽을 수 없다")
    # 경화식 계수가 있는 재료: 카드의 sigy·etan(곡선 첫 점·0) 대신 계수로 되돌린다.
    for c in cards:
        if c.keyword != KW_HARDENING:
            continue
        mat = mid_to_material[c.mid]
        law = law_from_fields(dict(c.values))
        assert law is not None
        values.pop(f"{mat}.etan", None)
        values.pop(f"{mat}.sigma_y", None)
        for k, v in law.coefficients().items():
            values[f"{mat}.{k}"] = v
        if law.eps_max != DEFAULT_EPS_MAX:
            values[f"{mat}.curve_eps_max"] = law.eps_max
    return ParameterSet.of(values)
