"""가상검증 화면(단계 19 B)의 Qt 없는 부분: 설정 편집 함수(새 `VerifyStudy`를 만든다, 원본 불변)와 표시용 글.

편집 함수는 화면(4 › 가상검증)이 부르고, 표시 함수는 4·5·6 › 가상검증이 같이 쓴다. 단위 시험 가능(`tests/unit/
test_verify_view.py`). `dataclasses.replace`는 `with_fields`로 쓴다(UI 소스의 `.replace` 속성 호출 금지 시험).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from dataclasses import replace as with_fields
from typing import Any

from ap_pkg_matfit.domain.local_time import id_stamp, seoul_text
from ap_pkg_matfit.domain.verify import METRIC_UNITS, CardOverride, VerifyStudy, VerifyVariant

G_PER_TON = 1.0e6

# 격자 칸 상태 → (첫 줄, 색)
_CELL_HEAD: Mapping[str, tuple[str, str]] = {
    "ok": ("✓ 완료", "success"),
    "failed": ("✕ 실패", "danger"),
    "running": ("● 실행 중", "info"),
    "waiting_license": ("⏸ 라이선스 대기", "warning"),
    "pending": ("○ 대기", "neutral"),
    "cancelled": ("취소", "neutral"),
    "not_run": ("미실행", "neutral"),
    "excluded": ("— 제외", "neutral"),
}
# 제외 code → 짧은 사유(격자 둘째 줄·결과 표 상태 칸)
_SHORT_REASON: Mapping[str, str] = {
    "card": "카드", "material": "재료", "no_link": "확정 모델이 없는 시험", "no_condition": "조건 없음",
    "compile": "모델 생성 오류",
}
METRIC_KO: Mapping[str, str] = {
    "max_load": "최대 하중", "stiffness": "초기 강성", "failure_displacement": "파손 변위",
    "peak_force": "최대 힘", "impulse": "충격량",
}


# ---------------------------------------------------------------- 편집(새 VerifyStudy를 돌려준다)

def _variant(study: VerifyStudy, vid: str) -> VerifyVariant:
    v = next((x for x in study.variants if x.variant_id == vid), None)
    if v is None:
        raise KeyError(vid)
    return v


def _put(study: VerifyStudy, new: VerifyVariant) -> VerifyStudy:
    return with_fields(study, variants=tuple(new if v.variant_id == new.variant_id else v for v in study.variants))


def add_variant(study: VerifyStudy, package_id: str) -> tuple[VerifyStudy, str]:
    """새 설계안: 쓰지 않은 가장 작은 `v<n>`(n ≥ 2), label `설계안 <n>`(label도 겹치지 않는 n), 덮어쓰기 없음."""
    ids = {v.variant_id for v in study.variants}
    labels = {v.label.strip() for v in study.variants}
    n = 2
    while f"v{n}" in ids or f"설계안 {n}" in labels:
        n += 1
    vid = f"v{n}"
    return with_fields(study, variants=study.variants + (VerifyVariant(vid, f"설계안 {n}", package_id),)), vid


def remove_variant(study: VerifyStudy, vid: str) -> VerifyStudy:
    return with_fields(study, variants=tuple(v for v in study.variants if v.variant_id != vid))


def set_label(study: VerifyStudy, vid: str, label: str) -> VerifyStudy:
    return _put(study, with_fields(_variant(study, vid), label=label))


def set_package(study: VerifyStudy, vid: str, package_id: str,
                materials: Sequence[str]) -> tuple[VerifyStudy, tuple[str, ...]]:
    """PKG를 바꾸고 새 PKG(`materials` = 그 PKG 재료 키)에 없는 재료 키의 덮어쓰기를 뺀다 → (새 설정, 뺀 재료 키)."""
    v = _variant(study, vid)
    keep = set(materials)
    kept = tuple(o for o in v.overrides if o.material in keep)
    dropped = tuple(o.material for o in v.overrides if o.material not in keep)
    return _put(study, with_fields(v, package_id=package_id, overrides=kept)), dropped


def set_override(study: VerifyStudy, vid: str, material: str, card_id: str | None) -> VerifyStudy:
    """재료 키 덮어쓰기를 정한다(None = 빼서 PKG 기본). 재료 키 순으로 둔다."""
    v = _variant(study, vid)
    rest = [o for o in v.overrides if o.material != material]
    if card_id:
        rest.append(CardOverride(material, card_id))
    return _put(study, with_fields(v, overrides=tuple(sorted(rest, key=lambda o: o.material))))


def set_cases(study: VerifyStudy, case_ids: Sequence[str], order: Sequence[str]) -> VerifyStudy:
    """케이스를 매니페스트 순(`order`)으로 다시 쓴다. order에 없는 ID는 뒤에 원래 순서로."""
    want = list(dict.fromkeys(case_ids))
    ranked = [c for c in order if c in want] + [c for c in want if c not in order]
    return with_fields(study, case_ids=tuple(ranked))


def set_profile(study: VerifyStudy, profile_id: str | None) -> VerifyStudy:
    return with_fields(study, profile_id=profile_id or None)


def drop_cases(study: VerifyStudy, known: Sequence[str]) -> tuple[VerifyStudy, tuple[str, ...]]:
    """지금 없는 케이스를 뺀다 → (새 설정, 뺀 케이스)."""
    have = set(known)
    gone = tuple(c for c in study.case_ids if c not in have)
    if not gone:
        return study, ()
    return with_fields(study, case_ids=tuple(c for c in study.case_ids if c in have)), gone


# ---------------------------------------------------------------- 표시 글

def force_text(value: float | None) -> str:
    """힘 표시: 1000 N 이상이면 kN(유효 3자리), 아니면 N."""
    if value is None:
        return "—"
    v = float(value)
    if abs(v) >= 999.5:
        return f"{v / 1000.0:.3g} kN"
    if abs(v) >= 100:
        return f"{v:.0f} N"
    return f"{v:.3g} N"


def value_text(metric: str, value: float | None) -> str:
    """지표 값 + 단위(힘은 force_text)."""
    if value is None:
        return "—"
    unit = METRIC_UNITS.get(metric, "")
    if unit == "N":
        return force_text(value)
    return f"{float(value):.4g}" + (f" {unit}" if unit else "")


def pct_text(value: float | None) -> str:
    return "—" if value is None else f"{float(value):+.1f}%"


def _num(v: float) -> str:
    return f"{v:.3g}"


def load_text(load: Sequence[tuple[str, float]]) -> tuple[str, str]:
    """케이스 하중 → (짧은 글, 툴팁 전체). 속도는 1000 mm/s 이상이면 m/s, 질량은 g."""
    d = dict(load)
    parts = []
    if "velocity" in d:
        v = float(d["velocity"])
        parts.append(f"속도 {_num(v / 1000.0)} m/s" if abs(v) >= 1000 else f"속도 {_num(v)} mm/s")
    if "mass" in d:
        parts.append(f"질량 {_num(float(d['mass']) * G_PER_TON)} g")
    if not parts and "end_time" in d:
        parts.append(f"종료 {_num(float(d['end_time']) * 1000.0)} ms")
    units = {"velocity": "mm/s", "mass": "ton", "end_time": "s"}
    full = " · ".join(f"{k} = {float(v):g}" + (f" {units[k]}" if k in units else "") for k, v in load)
    return (" · ".join(parts) or "—"), full


def material_summary(overrides: Sequence[CardOverride], names: Mapping[str, str]) -> str:
    """설계안 표 '재료' 칸: 덮어쓰기 없으면 "PKG 재료 그대로", 있으면 "emc ← EMC_A, die ← DIE_2"."""
    if not overrides:
        return "PKG 재료 그대로"
    return ", ".join(f"{o.material} ← {names.get(o.card_id, o.card_id)}" for o in overrides)


def runs_text(cells: Sequence[Any], vid: str) -> tuple[str, int]:
    """설계안 '해석' 칸: (글, 제외 수). 실행 칸 n, 제외 e면 "n (e 제외)". 미리보기 칸이 없으면 ("—", 0)."""
    mine = [c for c in cells if c.variant_id == vid]
    if not mine:
        return "—", 0
    n = sum(1 for c in mine if c.runnable)
    e = len(mine) - n
    return (f"{n} ({e} 제외)" if e else str(n)), e


def count_text(preview: Any | None, computing: bool = False) -> str:
    """'해석 n회 = 설계안 v × 케이스 c − 제외 e'(제외 0이면 뒤 생략). 계산 중·구조 오류·미리보기 전 글."""
    if computing:
        return "해석 … 계산 중"
    if preview is None:
        return "해석 —"
    errors = [i for i in preview.issues if i.severity == "error"]
    if errors:
        return f"해석 — (설정 오류 {len(errors)}건)"
    head = f"해석 {preview.runnable}회 = 설계안 {len(preview.variants)} × 케이스 {len(preview.cases)}"
    return head + (f" − 제외 {preview.excluded}" if preview.excluded else "")


def combo_mark(cell: Any) -> tuple[str, str]:
    """조합 확정 칸 표시 하나: (글, 색). 실행 ✓(녹), 조합 미확정·재확정 ⚠(주황), 카드·재료 ✕ 카드(빨강), 그 밖 ✕."""
    if cell.runnable:
        return "✓", "success"
    if cell.code == "combo":
        state = "다시 확정 필요" if "재확정" in (cell.combo_state or cell.reason) else "미확정"
        return f"⚠ {state}", "warning"
    if cell.code in ("card", "material"):
        return "✕ 카드", "danger"
    return "✕", "danger"


def short_reason(code: str, reason: str = "", *, compact: bool = False) -> str:
    """제외 code → 짧은 사유(격자 둘째 줄). `compact`면 결과 표 상태 칸용으로 더 짧게("미확정", 목업 45h)."""
    if code == "combo":
        if "재확정" in reason:
            return "다시 확정 필요"
        return "미확정" if compact else "PKG 미확정"
    return _SHORT_REASON.get(code, code or "제외")


def split_combo(combo: str) -> tuple[str, str]:
    """`"<method>--<pkg>"` → (method, pkg). 방법 ID에는 `--`가 없으므로 첫 `--`에서 나눈다."""
    method, _sep, pkg = combo.partition("--")
    return method, pkg.partition("@")[0]


# ---------------------------------------------------------------- 5 › 가상검증

def run_labels(rows: Sequence[Any]) -> dict[str, str]:
    """run_id → `v-MMDD-nn`(날짜별 제출 순번). rows = 제출 순(VerifyRunRow 또는 run_id·created_utc를 가진 것)."""
    out: dict[str, str] = {}
    seen: dict[str, int] = {}
    for r in rows:
        day = _day(str(getattr(r, "created_utc", "") or ""), str(r.run_id))
        seen[day] = seen.get(day, 0) + 1
        out[str(r.run_id)] = f"v-{day}-{seen[day]:02d}"
    return out


def _day(utc: str, run_id: str) -> str:
    """제출한 날(서울 날짜 MMDD). 시각을 못 읽으면 글의 날짜 부분, 없으면 run_id의 날짜."""
    if len(utc) >= 10:
        return seoul_text(utc, "%m%d", utc[5:7] + utc[8:10])
    part = run_id.split("-")[1] if run_id.count("-") >= 2 else ""
    return seoul_text(id_stamp(run_id), "%m%d", part[4:8] if len(part) >= 8 else "0000")


def cell_lines(cell: Any) -> tuple[str, str]:
    """격자 칸 두 줄(첫 줄 = 상태, 둘째 줄 = 머리 지표·오류 코드·시도·짧은 사유)."""
    head, _tone = _CELL_HEAD.get(cell.state, (cell.state, "neutral"))
    second = ""
    if cell.state == "ok" and cell.headline is not None:
        second = f"최대 {force_text(cell.headline[1])}"
    elif cell.state == "failed":
        second = str(cell.error_code or "")
    elif cell.state == "running" and int(cell.attempt or 0) >= 2:
        second = f"시도 {cell.attempt}"
    elif cell.state == "excluded":
        second = short_reason(str(cell.error_code or ""), cell.reason)
    return head, second


def cell_tone(state: str) -> str:
    return _CELL_HEAD.get(state, ("", "neutral"))[1]


def cell_log_line(ev: Any, label: str) -> str:
    """해석 기록 한 줄: "[hh:mm:ss] <메시지 이름> <detail>"(`label` = message_label). 시각은 서울 시간."""
    t = str(ev.time_utc)
    hms = seoul_text(t, "%H:%M:%S", t[11:19] if len(t) >= 19 else t)
    return f"[{hms}] {label}" + (f" {ev.detail}" if ev.detail else "")


def grid_shape_text(n_variants: int, n_cases: int, excluded: int) -> str:
    return f"{n_variants} × {n_cases}" + (f" (제외 {excluded})" if excluded else "")


# ---------------------------------------------------------------- 6 › 가상검증

@dataclass(frozen=True, slots=True)
class ResultRow:
    case_id: str
    show_case: bool              # 케이스 묶음 첫 행만 케이스 이름을 쓴다
    variant_id: str
    label: str
    max_text: str
    obs_text: str
    diff_text: str
    stiff_text: str
    status_text: str
    tone: str
    tooltip: str


def _metric(pairs: Sequence[tuple[str, float | None]], name: str) -> float | None:
    return next((v for k, v in pairs if k == name), None)


def result_rows(result: Any) -> list[ResultRow]:
    """결과 표 행: result.cases × result.variants(제외 칸·설계안 오류 행 포함). 최대 하중 = 시험 종류 첫 지표."""
    cells = {(c.variant_id, c.case_id): c for c in result.cells}
    excl = {(x.variant_id, x.case_id): x for x in result.excluded}
    rows: list[ResultRow] = []
    for case in result.cases:
        head = case.metrics[0] if case.metrics else ""
        units = dict(zip(case.metrics, case.units))
        first = True
        for v in result.variants:
            key = (v.variant_id, case.case_id)
            c = cells.get(key)
            x = excl.get(key)
            if c is None and x is None:
                continue
            if c is not None:
                sim = _metric(c.metrics, head)
                obs = _metric(c.observed, head) if c.observed else None
                diff = _metric(c.diff_pct, head) if c.diff_pct else None
                stiff = _metric(c.metrics, "stiffness") if "stiffness" in case.metrics else None
                if c.status == "ok":
                    status, tone = "완료", "success"
                elif c.status == "failed":
                    status, tone = f"실패 {c.error_code or ''}".strip(), "danger"
                elif c.status == "cancelled":
                    status, tone = "취소", "neutral"
                else:
                    status, tone = "미실행", "neutral"
                lines = []
                for m in case.metrics:
                    val = _metric(c.metrics, m)
                    line = f"{METRIC_KO.get(m, m)}: {value_text(m, val)}"
                    if c.observed:
                        line += f" · 시험 {value_text(m, _metric(c.observed, m))}"
                        line += f" · 차이 {pct_text(_metric(c.diff_pct, m))}"
                    lines.append(line + (f" [{units.get(m, '')}]" if units.get(m) else ""))
                if c.detail:
                    lines.append(c.detail)
                if c.note:
                    lines.append(f"메모: {c.note}")
                if c.combo:
                    lines.append(f"확정 모델: {c.combo}")
                rows.append(ResultRow(case.case_id, first, v.variant_id, v.label, force_text(sim) if sim is not None
                                      else "—", force_text(obs) if obs is not None else "—", pct_text(diff),
                                      "—" if stiff is None else f"{stiff:.4g}", status, tone, "\n".join(lines)))
            else:
                tip = x.reason + (f"\n확정 모델: {x.combo}" if x.combo else "")
                rows.append(ResultRow(case.case_id, first, v.variant_id, v.label, "—", "—", "—", "—",
                                      f"제외({short_reason(x.code, x.reason, compact=True)})", "neutral", tip))
            first = False
    return rows


__all__ = [
    "METRIC_KO",
    "ResultRow",
    "add_variant",
    "cell_lines",
    "cell_log_line",
    "cell_tone",
    "combo_mark",
    "count_text",
    "drop_cases",
    "force_text",
    "grid_shape_text",
    "load_text",
    "material_summary",
    "pct_text",
    "remove_variant",
    "result_rows",
    "run_labels",
    "runs_text",
    "set_cases",
    "set_label",
    "set_override",
    "set_package",
    "set_profile",
    "short_reason",
    "split_combo",
    "value_text",
]
