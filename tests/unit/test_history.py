"""단계 22 K4 피팅 이력(§8.1·§8.3·§8.5): 줄 만들기·거르기·집계·제안 범위, 파일 읽기·쓰기(합성 값만)."""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.knowledge import history as H
from ap_pkg_matfit.domain.knowledge.history import HistoryStat, aggregate, proposal_range
from ap_pkg_matfit.domain.knowledge.plausibility import Finding, Grade, Verdict
from ap_pkg_matfit.infrastructure.files import knowledge_files as KF

FAM = "polymer.local_syn"


def _line(material: str = "m1", params: dict | None = None, grades: dict | None = None, *, pk: str = "p1",
          ph: str = "h1", fam: str = FAM, by: str = "user", t: str = "2026-01-01T00:00:00Z", eid: str | None = None,
          kind: str = "lock", v: int = 1) -> dict:
    params = {"static_e": 1000.0} if params is None else params
    grades = {p: "ok" for p in params} if grades is None else grades
    return {"v": v, "kind": kind, "time_utc": t, "event_id": eid or f"{pk}{ph}{material}{t}{sorted(params)}",
            "run_id": "run-x", "stage_id": "s1", "project_key": pk, "package_hash": ph, "test_ids": ["bending.3point@1"],
            "material": material, "family_id": fam, "family_by": by, "mode": "auto", "hardening": "none",
            "params": params, "grades": grades, "worst": "ok", "app_build": "0"}


def _three(values=(1000.0, 2000.0, 4000.0), param: str = "static_e") -> list[dict]:
    return [_line(params={param: x}, pk=f"p{i}") for i, x in enumerate(values)]


# ---------------------------------------------------------------- 집계

def test_log_median_p10_p90_on_synthetic_set():
    (s,) = aggregate(_three())
    assert (s.family_id, s.param, s.n, s.log) == (FAM, "static_e", 3, True)
    # 로그 공간 선형 보간: p10 = 1000·2^0.2, p90 = 2000·2^0.8, 중앙값 2000
    assert s.median == pytest.approx(2000.0, rel=1e-12)
    assert s.p10 == pytest.approx(1000.0 * 2 ** 0.2, rel=1e-12)
    assert s.p90 == pytest.approx(2000.0 * 2 ** 0.8, rel=1e-12)
    t = np.log([1000.0, 2000.0, 4000.0])
    assert math.log(s.p90) == pytest.approx(float(np.percentile(t, 90)), rel=1e-12)


def test_fraction_parameter_is_linear():
    (s,) = aggregate(_three((0.2, 0.4, 0.5), "hs_weight"), fractions={"hs_weight"})
    assert not s.log
    assert (s.median, s.p10, s.p90) == pytest.approx((0.4, 0.24, 0.48), rel=1e-12)
    # 0이나 음수가 섞이면 로그 공간을 쓸 수 없다 → 선형
    (z,) = aggregate(_three((0.0, 10.0, 20.0), "etan"))
    assert not z.log and z.median == pytest.approx(10.0)


def test_fewer_than_three_gives_nothing():
    assert aggregate(_three()[:2]) == ()
    assert H.HISTORY_MIN_N == 3


def test_filters_agent_family_at_limit_unphysical_and_duplicate_events():
    base = _three()
    extra = [
        _line(params={"static_e": 9.0e4}, pk="pa", by="agent"),                      # 에이전트 분류
        _line(params={"static_e": 9.0e4}, pk="pb", grades={"static_e": "at_limit"}),  # 한계에 붙음
        _line(params={"static_e": 9.0e4}, pk="pc", grades={"static_e": "unphysical"}),
        _line(params={"static_e": 9.0e4}, pk="pd", grades={}),                        # 등급 없음
        _line(params={"static_e": 9.0e4}, pk="pe", grades={"static_e": "unchecked"}),
        dict(base[0]),                                                                # 같은 event_id 다시
    ]
    (s,) = aggregate(base + extra)
    assert s.n == 3 and s.median == pytest.approx(2000.0)
    # 주의(caution)는 쓴다(§13.2 질문 3 기본)
    (c,) = aggregate(base + [_line(params={"static_e": 8000.0}, pk="pf", grades={"static_e": "caution"})])
    assert c.n == 4


def test_latest_value_per_project_package_material_param():
    old = _line(params={"static_e": 1.0e5, "nu": 0.3}, pk="same", t="2026-01-01T00:00:00Z")
    new = _line(params={"static_e": 1000.0}, pk="same", t="2026-02-01T00:00:00Z")
    others = [_line(params={"static_e": 2000.0, "nu": 0.31}, pk="q1"), _line(params={"static_e": 4000.0, "nu": 0.32},
                                                                              pk="q2")]
    stats = {s.param: s for s in aggregate([new, old, *others])}           # 파일 순서와 상관없이 시각이 최신인 값
    assert stats["static_e"].n == 3 and stats["static_e"].median == pytest.approx(2000.0)
    # 최신 줄에 없는 파라미터는 그 파라미터의 최신 값(예전 줄)을 쓴다(Stage별 Lock 줄)
    assert stats["nu"].n == 3 and stats["nu"].median == pytest.approx(0.31)
    # 같은 project·material이라도 PKG가 다르면 따로 센다
    more = aggregate([_line(params={"static_e": 1000.0}, pk="z", ph=f"h{i}") for i in range(3)])
    assert more[0].n == 3
    # 최신 값이 한계에 붙음이면 예전 정상 값으로 돌아가지 않는다
    bad = _line(params={"static_e": 5000.0}, pk="p0", t="2027-01-01T00:00:00Z", grades={"static_e": "at_limit"})
    assert aggregate(_three() + [bad]) == ()


def test_corrupt_and_unknown_lines_are_skipped():
    junk = ["not a dict", None, 42, {"v": 2, **{k: v for k, v in _line(pk="v2").items() if k != "v"}},
            _line(pk="k", kind="publish"), {**_line(pk="nf"), "params": {"static_e": float("nan")}},
            {**_line(pk="bool"), "params": {"static_e": True}}, {**_line(pk="s"), "params": {"static_e": "1e3"}},
            {**_line(pk="nofam"), "family_id": ""}, {**_line(pk="np"), "params": []}]
    (s,) = aggregate(junk + _three())
    assert s.n == 3


def test_current_limit_excludes_values_now_unphysical():
    stats = aggregate(_three((1000.0, 2000.0, 4000.0, 8000.0)[:3]) + [_line(params={"static_e": 8000.0}, pk="p9")],
                      limits={(FAM, "static_e"): (500.0, 5000.0)})
    assert stats[0].n == 3 and stats[0].median == pytest.approx(2000.0)


# ---------------------------------------------------------------- 제안 범위

def test_proposal_range_formula_minimum_and_clipping():
    (s,) = aggregate(_three())
    half = 1.17 * (math.log(s.p90) - math.log(s.p10))
    assert half == pytest.approx(1.17 * 1.6 * math.log(2.0))
    lo, hi = proposal_range(s)
    assert (lo, hi) == pytest.approx((2000.0 * math.exp(-half), 2000.0 * math.exp(half)), rel=1e-12)
    # 퍼짐이 작으면 최소 ×1.4(≈ ×0.71~1.4)
    (tight,) = aggregate(_three((1000.0, 1001.0, 1002.0)))
    lo, hi = proposal_range(tight)
    assert (lo, hi) == pytest.approx((1001.0 / 1.4, 1001.0 * 1.4), rel=1e-12)
    # 카탈로그 limit과 모델 하드 범위로 자른다
    assert proposal_range(s, limit=(1500.0, 5000.0)) == pytest.approx((1500.0, 5000.0))
    assert proposal_range(s, limit=(1500.0, 5000.0), hard=(100.0, 3000.0)) == pytest.approx((1500.0, 3000.0))
    assert proposal_range(s, limit=(1.0e4, 2.0e4)) is None                 # 자르면 비어 버림
    w = H.with_range(s, limit=(1500.0, 5000.0))
    assert (w.lower, w.upper) == pytest.approx((1500.0, 5000.0)) and w.median == s.median


def test_fraction_proposal_range():
    (s,) = aggregate(_three((0.2, 0.4, 0.5), "hs_weight"), fractions={"hs_weight"})
    assert proposal_range(s, hard=(0.0, 1.0)) == pytest.approx((0.4 - 1.17 * 0.24, 0.4 + 1.17 * 0.24))
    tight = HistoryStat(FAM, "hs_weight", 3, 0.5, 0.5, 0.5, log=False)
    assert proposal_range(tight, hard=(0.0, 1.0)) == pytest.approx((0.45, 0.55))       # 최소 ±0.05


# ---------------------------------------------------------------- 줄 만들기

def _verdict(*findings: Finding, unclassified: tuple[str, ...] = ()) -> Verdict:
    from ap_pkg_matfit.domain.knowledge.plausibility import worst
    return Verdict(worst([f.grade for f in findings]), findings, unclassified, (), (), "current")


def _f(key: str, grade: Grade, x: float = 1.0) -> Finding:
    return Finding(key, x, "MPa", grade, "range")


def test_material_decisions_skip_unclassified_and_unphysical():
    v = _verdict(_f("a.static_e", Grade.OK), _f("a.sigma_y", Grade.CAUTION), _f("b.static_e", Grade.OK),
                 _f("b.nu", Grade.UNPHYSICAL), unclassified=("c",))
    fitted = {"a.static_e": 1.0e4, "a.sigma_y": 50.0, "a.dynamic_e": 2.0e4, "b.static_e": 1.0e5, "c.static_e": 3.0,
              "d.static_e": 4.0}
    fams = {"a": (FAM, "user"), "b": ("metal.local_b", "user"), "c": ("x.local_c", "user")}
    out, skipped = H.material_decisions(v, fitted, fams, modes={"a": "plastic"}, present={"a": {"etan"}},
                                        test_ids={"a": ("bending.3point@1",)})
    assert [d.material for d in out] == ["a"]
    a = out[0]
    assert dict(a.params) == {"dynamic_e": 2.0e4, "sigma_y": 50.0, "static_e": 1.0e4}
    assert dict(a.grades) == {"dynamic_e": H.UNCHECKED, "sigma_y": "caution", "static_e": "ok"}
    assert (a.worst, a.mode, a.hardening, a.test_ids) == ("caution", "plastic", "bilinear", ("bending.3point@1",))
    assert sorted(skipped) == ["b: 물리적으로 불가능", "c: 재료 종류 미지정", "d: 재료 종류 미지정"]
    # 판정이 없으면(분류가 하나도 없음) 아무것도 쓰지 않는다
    assert H.material_decisions(None, fitted, fams)[0] == ()


def test_hardening_of_matches_parameter_sets():
    from ap_pkg_matfit.domain.knowledge.catalog import HARDENING_PARAMS
    for law, names in HARDENING_PARAMS.items():
        assert H.hardening_of("plastic_erosion", names) == law
    assert H.hardening_of("elastic", ("sigma_y", "etan")) == "none"


def test_history_line_fields_and_ids():
    d = H.MaterialDecision("emc", FAM, "user", "auto", "none", ("bending.3point@1",), (("static_e", 2.0e4),),
                           (("static_e", "ok"),), "ok")
    pk = H.project_key("proj-123")
    assert pk == hashlib.sha256(b"matfit-project:proj-123").hexdigest()[:16]
    line = H.history_line("lock", d, time_utc="2026-01-01T00:00:00Z", run_id="run-1", stage_id="s1", project_key=pk,
                          package_hash="abc", app_build="0.1.0")
    assert list(line) == ["v", "kind", "time_utc", "event_id", "run_id", "stage_id", "project_key", "package_hash",
                          "test_ids", "material", "family_id", "family_by", "mode", "hardening", "params", "grades",
                          "worst", "app_build"]
    assert line["event_id"] == H.event_id("lock", "run-1", "s1", "emc", "2026-01-01T00:00:00Z")
    assert len(line["event_id"]) == 16 and line["event_id"] != H.event_id("lock", "run-1", "s2", "emc",
                                                                         "2026-01-01T00:00:00Z")
    appr = H.history_line("approval", d, time_utc="t", run_id="run-1", stage_id="s1", project_key=pk,
                          package_hash="abc", app_build="0")
    assert "stage_id" not in appr
    assert aggregate([line, {**line, "event_id": "e2", "project_key": "q"}, {**line, "event_id": "e3",
                                                                              "project_key": "r"}])[0].n == 3
    with pytest.raises(ValueError):
        H.history_line("publish", d, time_utc="t", run_id="r", stage_id=None, project_key=pk, package_hash="",
                       app_build="")


def test_is_human():
    assert H.is_human("eng.kim") and H.is_human("김")
    assert not any(H.is_human(r) for r in ("", "  ", "agent:bot", "AGENT:x", " agent:y", "policy:auto_release_v1"))


# ---------------------------------------------------------------- 파일(사용자 층)

def test_append_and_read_lines_user_folder_only(tmp_path):
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user", [str(tmp_path / "team")])
    assert src.history_lines() == () and src.history_stamp().endswith(":-")
    src.append_history(json.dumps(_line(pk="a")))
    src.append_history(json.dumps(_line(pk="b"), ensure_ascii=False))
    assert [json.loads(x)["project_key"] for x in src.history_lines()] == ["a", "b"]
    assert src.history_path() == tmp_path / "user" / "history.jsonl"
    assert not (tmp_path / "team").exists()
    with pytest.raises(MatfitError):
        src.append_history("a\nb")
    with pytest.raises(MatfitError):
        src.append_history("x" * (H.MAX_LINE_BYTES + 1))
    assert len(src.history_lines()) == 2


def test_corrupt_lines_are_skipped_never_rewritten(tmp_path):
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user")
    p = src.history_path()
    p.parent.mkdir(parents=True)
    good = [json.dumps(x) for x in _three()]
    # 깨진 줄: JSON 중간에 끊긴 줄, UTF-8이 아닌 바이트 줄
    p.write_bytes((good[0] + '\n{"v":1,"kind":"lo\n' + good[1] + "\n").encode() + b"\xff\xfe broken\n")
    before = p.read_bytes()
    # 앞 쓰기가 줄 중간에서 끊긴 파일(마지막 바이트가 줄바꿈이 아님) → 새 줄은 온전히 남는다
    with open(p, "ab") as f:
        f.write(b'{"v":1,"kind":"lock","trunc')
    src.append_history(good[2])
    raw = p.read_bytes()
    assert raw.startswith(before)                                                  # 앞 내용은 그대로(추가만)
    texts = src.history_lines()
    parsed = []
    for t in texts:
        try:
            parsed.append(json.loads(t))
        except ValueError:
            continue
    assert [d["project_key"] for d in parsed] == ["p0", "p1", "p2"]
    assert aggregate(parsed)[0].n == 3


def test_history_file_size_cap(tmp_path, monkeypatch):
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user")
    one = len(json.dumps(_line(pk="p0")).encode()) + 1
    monkeypatch.setattr(KF, "MAX_HISTORY_BYTES", int(2.5 * one))
    for i in range(3):
        src.append_history(json.dumps(_line(pk=f"p{i}")))
    with pytest.raises(MatfitError, match="상한"):
        src.append_history(json.dumps(_line(pk="late")))
    assert src.history_path().stat().st_size == 3 * one                          # 넘은 뒤로는 붙이지 않는다
    # 읽기는 끝 상한 바이트만(첫 조각 줄은 버림)
    lines = src.history_lines()
    assert [json.loads(x)["project_key"] for x in lines] == ["p1", "p2"]


def test_domain_history_has_no_io_or_json():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(H))
    names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not ({"json", "os", "pathlib", "io", "yaml"} & (names | mods))
