"""단계 32(계약 stage32-matnexus-curves.md §1·§2·§4): MatNexus 흉내 서버의 시험 → 표 파일 → 3단계 시험 데이터. 지어낸 값만."""
from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application import matnexus_curves as MC
from ap_pkg_matfit.application.curve_table import early_cut, preview, sniff_table
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.test_kinds import CHIT_IMPACT, COMPRESSION_STATIC, TAPE_IMPACT, THREE_POINT
from tests.fixtures.make_project import make_project
from tests.fixtures.matnexus_server import FORCE, TIME, TOKEN, Run, bending, serve, test_type

BEND, CHIT = THREE_POINT.test_id, CHIT_IMPACT.test_id


@pytest.fixture(autouse=True)
def _direct(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")


@pytest.fixture
def site():
    with serve() as s:
        yield s


@pytest.fixture
def app(tmp_path):
    return make_project(tmp_path).app()


@pytest.fixture
def service(app, site) -> MC.MatNexusCurves:
    app.matnexus_curves.save(app.matnexus_curves.check(site.url, TOKEN))
    site.requests.clear()
    return app.matnexus_curves


def _fetch(service, code: str, test_id: str = BEND, x: str = "", y: str = "") -> MC.MatNexusCurve:
    run = next(r for r in service.search("", test_id, "").rows if r.code == code)
    return service.fetch(run, test_id, x or run.x_channels[0][0], y or run.y_channels[0][0])


# ---------------------------------------------------------------- 찾기

def test_account_is_shared_with_the_cards(app, service, site):
    assert app.matnexus_cards.account() == service.account() and service.account().server == site.url


def test_first_search_picks_the_type_of_the_case(service, site):
    found = service.search("", BEND)
    assert found.type_key == "flexural" and [r.code for r in found.rows] == ["T-000201", "T-000202", "T-000203", "T-000204"]
    assert found.without == 1 and not found.more                     # 곡선이 없는 T-000207
    assert found.types == (("flexural", "굽힘시험"),)                # 하중–변위가 있고 시험이 올라온 종류만
    row = found.rows[0]
    assert (row.material, row.specimen, row.type_label, row.tested) == ("시험용 EMC A", "시험용 EMC A__S1__P1", "굽힘시험", "2026-12-01")
    assert row.conditions == (("시험 온도", "25 °C"), ("시험 속도", "0.1 mm/s"))
    assert [r.ready for r in found.rows] == [True, True, True, False] and found.rows[3].hold == "지그 어긋남"
    method, path, query, _body = site.requests[-1]
    assert (method, path) == ("GET", "/api/test-runs")
    assert query == {"readable": "true", "limit": "200", "test_type_key": "flexural"}


def test_type_without_runs_or_unknown_kind_searches_all(service):
    for test_id in (COMPRESSION_STATIC.test_id, CHIT, TAPE_IMPACT.test_id):
        assert service.search("", test_id).type_key == ""


def test_impact_case_needs_force_and_time(service):
    found = service.search("", CHIT)
    assert [r.code for r in found.rows] == ["T-000201", "T-000202", "T-000203", "T-000204", "T-000206"]
    assert found.types == (("flexural", "굽힘시험"), ("drop_small", "소형 낙하"))      # 쓰지 않게 된 종류의 시험도 읽는다
    assert all(r.x_channels == (("time", "시간"),) for r in found.rows)


def test_search_words_and_more(service, site):
    assert [r.code for r in service.search(" EMC T-000202 ", BEND, "").rows] == ["T-000202"]
    site.total = 999
    assert service.search("", BEND).more


def test_deflection_channel_comes_first(service):
    row = next(r for r in service.search("", BEND).rows if r.code == "T-000203")
    assert row.x_channels == (("deflection", "처짐(처짐계)"), ("displacement", "크로스헤드 변위"))


def test_channel_with_another_unit_is_not_used(service, site):
    site.types[1] = test_type("flexural", "굽힘시험", {**FORCE, "si_unit": "kN"}, TIME)
    found = service.search("", CHIT, "flexural")
    assert not found.rows and found.without == 5


def _only(channels: dict, *keys: str) -> dict:
    return {k: channels[k] for k in keys}


def test_channels_of_every_measured_curve_are_seen(service, site):
    """MatNexus 1.361.0부터 목록이 모든 곡선의 채널을 알려 준다. 1.360.0까지는 첫 곡선만 알 수 있어 빠진다."""
    c = bending(deflection=True)
    site.runs[0].curves = [("raw", "measured", _only(c, "force", "time")), ("ext", "measured", _only(c, "force", "displacement"))]
    assert "T-000201" not in [r.code for r in service.search("", BEND).rows]
    site.run_curves = True
    found = service.search("", BEND)
    row = next(r for r in found.rows if r.code == "T-000201")
    assert row.x_channels == (("displacement", "크로스헤드 변위"),) and row.y_channels == (("force", "하중"),)
    got = service.fetch(row, BEND, "displacement", "force")
    assert list(got.x) == c["displacement"] and not got.warnings and site.requests[-1][2]["curve"] == "ext"
    assert found.without == 1                                        # 읽은 곡선이 없는 시험


@pytest.mark.parametrize("curves", [
    [("raw", "measured", ("force", "time")), ("ext", "measured", ("displacement", "time"))],     # 하중과 변위를 따로 쟀다
    [("raw", "measured", ("force", "time")), ("calc", "derived", ("force", "displacement"))],    # 잰 곡선이 아니다
])
def test_force_and_displacement_must_be_in_one_measured_curve(service, site, curves):
    site.run_curves = True
    site.runs[0].curves = [(key, kind, _only(bending(), *names)) for key, kind, names in curves]
    assert "T-000201" not in [r.code for r in service.search("", BEND).rows]


def test_every_offered_pair_can_be_received(service, site):
    """곡선마다 채널이 달라도 고를 수 있는 짝은 모두 한 곡선에 있다. 처짐계를 가진 곡선이 뒤에 있어도 그것이 기본이다."""
    site.run_curves = True
    site.types[1]["channels"].append({**FORCE, "key": "force_2", "label": "보조 하중"})
    c = {**bending(deflection=True), "force_2": bending(0.5)["force"]}
    run = site.runs[0]
    run.curves = [("raw", "measured", _only(c, "force", "displacement")), ("ext", "measured", _only(c, "force", "deflection"))]
    row = service.search("T-000201", BEND).rows[0]
    assert [k for k, _l in row.x_channels] == ["deflection", "displacement"] and [k for k, _l in row.y_channels] == ["force"]
    assert all(not service.fetch(row, BEND, x, y).problem for x, _l in row.x_channels for y, _m in row.y_channels)
    run.curves[1] = ("ext", "measured", _only(c, "force_2", "deflection"))
    row = service.search("T-000201", BEND).rows[0]
    assert [k for k, _l in row.x_channels] == ["deflection"] and [k for k, _l in row.y_channels] == ["force_2"]
    assert not service.fetch(row, BEND, "deflection", "force_2").problem


def test_new_list_gives_the_same_runs(service, site):
    old = service.search("", BEND, "")
    site.run_curves = True
    assert service.search("", BEND, "") == old


def test_other_answer_is_an_address_error(service, site):
    site.override["/api/test-types"] = (200, b'[{"key": "x"}]', {})
    with pytest.raises(MatfitError, match="답을 읽을 수 없습니다"):
        service.search("", BEND)


# ---------------------------------------------------------------- 받기

def test_curve_is_received_as_sent(service, site):
    c = _fetch(service, "T-000201")
    sent = site.runs[0].curves[0][2]
    assert list(c.x) == sent["displacement"] and list(c.y) == sent["force"] and not (c.problem or c.warnings or c.reduced)
    assert site.requests[-1][2] == {"curve": "raw", "x": "displacement", "y": "force", "max_points": "5000"}


def test_held_run_is_refused_even_after_search(service, site):
    run = service.search("", BEND).rows[0]
    site.runs[0].extra["hold_reason"] = "두께 잘못 잼"
    c = service.fetch(run, BEND, "displacement", "force")
    assert "사용을 보류한 시험입니다(두께 잘못 잼)" in c.problem and not c.x


def test_curve_of_the_instrument_is_not_used(service, site):
    """장비가 계산한 곡선(derived)만 채널을 가졌으면 받지 않는다."""
    site.runs[0].curves = [("raw", "measured", {"force": [0.0, 1.0, 2.0]}), ("fit", "derived", bending())]
    site.runs[0].extra["channels"] = ["force", "displacement"]
    assert "함께 잰 곡선이 없습니다" in _fetch(service, "T-000201").problem


def test_first_of_several_curves_with_a_note(service, site):
    site.runs[0].curves.append(("step2", "measured", bending(2.0)))
    c = _fetch(service, "T-000201")
    assert max(c.y) == max(site.runs[0].curves[0][2]["force"]) and "곡선이 2개 있습니다" in c.warnings[0]


def test_empty_rows_and_origin_are_told(service, site):
    site.runs[0].curves[0][2]["force"][5] = None
    site.runs[0].extra.update(curve_origin="digitized", curve_origin_label="그림에서 읽음(디지타이즈)")
    c = _fetch(service, "T-000201")
    assert len(c.x) == 40 and not c.reduced
    assert c.warnings == ("잰 곡선이 아닙니다: 그림에서 읽음(디지타이즈)", "값이 빈 점 1개는 빠졌습니다")


@pytest.mark.parametrize("points, why", [([], "점이 0개뿐"), ([[0, 0], [1, 1]], "점이 2개뿐"),
                                         ([[0, 0], [1, None], [2, 2]], "숫자가 아닌 값"), ([[0, 0], [1, float("nan")], [2, 2]], "숫자가 아닌 값")])
def test_unusable_points(service, site, points, why):
    run = service.search("", BEND).rows[0]
    answer = {"x": "displacement", "y": "force", "row_count": 41, "returned": len(points), "points": points}
    site.override["/api/test-runs/run-T-000201/curve"] = (200, json.dumps(answer).encode(), {})
    assert why in service.fetch(run, BEND, "displacement", "force").problem


def test_answer_for_other_axes_is_refused(service, site):
    run = service.search("", BEND).rows[0]
    site.override["/api/test-runs/run-T-000201/curve"] = (200, b'{"x": "time", "y": "force", "points": [[0,0],[1,1],[2,2]]}', {})
    with pytest.raises(MatfitError, match="답을 읽을 수 없습니다"):
        service.fetch(run, BEND, "displacement", "force")


def test_long_curve_on_an_old_server_is_marked_reduced(service, site):
    site.runs[0].curves = [("raw", "measured", bending(n=12_001))]
    c = _fetch(service, "T-000201")
    assert [q["max_points"] for _m, p, q, _b in site.requests if p.endswith("/curve")] == ["200000", "5000"]
    assert len(c.x) == 4001
    assert c.reduced == "점 12,001개 가운데 4,001개만 받았습니다(이 MatNexus는 한 번에 5,000개까지 줄여서 줍니다)"
    assert not c.problem and f"# 주의: {c.reduced}" in MC.table_bytes(c).decode("utf-8")


def test_long_curve_on_a_new_server_is_whole(service, site):
    site.points_cap = 200_000
    site.runs[0].curves = [("raw", "measured", bending(n=12_001))]
    c = _fetch(service, "T-000201")
    assert len(c.x) == 12_001 and not (c.reduced or c.warnings) and site.requests[-1][2]["max_points"] == "200000"
    site.runs[0].curves[0][2]["force"][7] = None                       # 빈 행이 빠진 것은 줄인 것이 아니다
    c = _fetch(service, "T-000201")
    assert len(c.x) == 12_000 and not c.reduced and c.warnings == ("값이 빈 점 1개는 빠졌습니다",)


def test_error_on_a_long_curve_is_told_once(service, site):
    site.runs[0].curves = [("raw", "measured", bending(n=12_001))]
    run = service.search("", BEND).rows[0]
    site.override["/api/test-runs/run-T-000201/curve"] = (500, b"", {})
    with pytest.raises(MatfitError, match="HTTP 500"):
        service.fetch(run, BEND, "displacement", "force")
    assert sum(p.endswith("/curve") for p in site.paths()) == 1


# ---------------------------------------------------------------- 표 파일

def test_table_keeps_values_and_is_understood(service):
    c = _fetch(service, "T-000203")
    data = MC.table_bytes(c)
    sniff = sniff_table(data)
    assert sniff.header == ("변위 [m]", "하중 [N]")
    assert sniff.data[:, 0].tolist() == list(c.x) and sniff.data[:, 1].tolist() == list(c.y)
    pv = preview(data)
    assert (pv.mapping.x_kind, pv.mapping.x_unit, pv.mapping.y_unit) == ("displacement", "m", "N")
    assert np.allclose(pv.x, 1e3 * np.asarray(c.x), rtol=1e-12, atol=0) and pv.trim is not None
    text = data.decode("utf-8")
    assert "# MatNexus 시험 T-000203 · 시험용 EMC B__S1__P3__flexural_1" in text and "# 시험 온도 25 °C · 시험 속도 0.1 mm/s · 시험일 2026-12-01" in text
    assert "# 가로축: 처짐(처짐계) · 세로축: 하중 · 점 41개" in text
    assert data == MC.table_bytes(_fetch(service, "T-000203"))           # 다시 받아도 같은 글


def test_names_from_the_server_stay_on_one_comment_line(service, site):
    """줄바꿈이 든 이름이 표의 자료 줄이나 끝 표시로 읽히지 않는다."""
    site.runs[0].material = "이상한\nendcurve\n1,2"
    c = _fetch(service, "T-000201")
    assert "\n" not in c.run.material and sniff_table(MC.table_bytes(c)).data.shape == (41, 2)


def test_write_tables(service, tmp_path):
    a, b = _fetch(service, "T-000201"), _fetch(service, "T-000202")
    odd = replace(a, run=replace(a.run, code="../T 9"))
    files = MC.write_tables([a, b, odd], tmp_path)
    assert [p.name for p in files] == ["MatNexus_T-000201.csv", "MatNexus_T-000202.csv", "MatNexus____T_9.csv"]
    assert all(p.parent == tmp_path for p in files)
    with pytest.raises(FileExistsError):
        MC.write_tables([a], tmp_path)
    with pytest.raises(MatfitError) as e:
        MC.write_tables([replace(a, problem="안 됨")], tmp_path)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_mixed():
    a = MC.MatNexusRun("1", "T-1", "", "A", "", "3점", "", (), (), (("시험 속도", "1 mm/s"), ("시험 온도", "25 °C")))
    assert MC.mixed([a, replace(a, code="T-2", specimen="P2", tested="2026-01-01")]) == ""
    assert MC.mixed([a, replace(a, material="B")]) == "재료가 다른 시험이 섞여 있습니다"
    assert MC.mixed([a, replace(a, standard="4점")]) == "시편 규격이 다른 시험이 섞여 있습니다"
    assert MC.mixed([a, replace(a, conditions=(("시험 속도", "2 mm/s"),))]) == "조건이 다른 시험이 섞여 있습니다(시험 속도, 시험 온도)"


# ---------------------------------------------------------------- 3단계 등록까지

def test_registers_as_repeat_curves(app, service, tmp_path):
    ps = app.project_service
    case = next(c for c in ps.load().cases if c.test_id == BEND)
    files = MC.write_tables([_fetch(service, "T-000201"), _fetch(service, "T-000202")], tmp_path)
    mapping = ps.preview_table(files[0], None, case.case_id).mapping
    ps.import_table(files, mapping, case.case_id)
    curves = ps.dataset_curves(case.case_id)
    assert [c.x_unit for c in curves] == ["mm", "mm"]
    assert [round(float(c.y.max()), 6) for c in curves] == [38.0, 41.8]          # 20 N/mm × 1.9 mm, 1.1배
    stored = list((app.project_root / "inputs" / "raw").rglob("MatNexus_T-00020*.csv"))
    assert sorted(p.name for p in stored) == ["MatNexus_T-000201.csv", "MatNexus_T-000202.csv"]


def test_run_with_missing_material_and_conditions(service, site):
    site.runs.append(Run("T-000208", "flexural", [("raw", "measured", bending())], conditions={"testing_group": "A조", "test_speed": None}))
    site.runs[-1].extra["material_name"] = None                         # 재료를 볼 수 없는 시험
    row = service.search("T-000208", BEND).rows[0]
    assert row.conditions == (("시험 그룹", "A조"),) and row.material == ""


# ---------------------------------------------------------------- 반복 시험을 함께 넣을 때(파일을 직접 골라도 같다)

def _flipped(channels: dict, *keys: str) -> dict:
    return {k: [-v for v in vs] if k in keys else vs for k, vs in channels.items()}


@pytest.mark.parametrize(("key", "what"), [("force", "하중"), ("displacement", "변위")])
def test_opposite_signs_are_named(service, site, key, what):
    site.runs[1].curves = [("raw", "measured", _flipped(bending(), key))]
    curves = [_fetch(service, "T-000201"), _fetch(service, "T-000202")]
    assert MC.opposite(curves) == f"{what} 부호가 T-000201와(과) 반대인 시험이 있습니다: T-000202"
    assert MC.opposite(curves[:1]) == MC.opposite([]) == MC.opposite([curves[1], curves[1]]) == ""


def test_opposite_signs_are_not_registered_together(app, service, site, tmp_path):
    """첫 파일의 부호 설정으로 모두 읽으므로, 부호가 다른 파일이 있으면 아무것도 쓰지 않고 그 파일을 말한다."""
    site.runs[1].curves = [("raw", "measured", _flipped(bending(), "force"))]
    ps = app.project_service
    case = next(c for c in ps.load().cases if c.test_id == BEND)
    files = MC.write_tables([_fetch(service, "T-000201"), _fetch(service, "T-000202")], tmp_path)
    mapping, before = ps.preview_table(files[0], None, case.case_id).mapping, ps.load()
    raw = set((tmp_path / "proj").rglob("*"))
    with pytest.raises(MatfitError, match=r"MatNexus_T-000202\.csv: 하중 부호가 첫 파일\(MatNexus_T-000201\.csv\)과 반대"):
        ps.import_table(files, mapping, case.case_id)
    assert ps.load() == before and set((tmp_path / "proj").rglob("*")) == raw


def test_file_cut_in_the_middle_is_told(app, service, site, tmp_path):
    """두 번째 파일부터는 끝점을 보지 못하고 등록하므로, 변위가 뒤로 간 점에서 끊긴 파일을 말한다."""
    noisy = bending()
    noisy["displacement"][9] = noisy["displacement"][7]
    site.runs[1].curves = [("raw", "measured", noisy)]
    ps = app.project_service
    case = next(c for c in ps.load().cases if c.test_id == BEND)
    files = MC.write_tables([_fetch(service, "T-000201"), _fetch(service, "T-000202")], tmp_path)
    ps.import_table(files, ps.preview_table(files[0], None, case.case_id).mapping, case.case_id)
    (note,) = ps.last_data_notes
    assert note.startswith("MatNexus_T-000202.csv: 점 41개 가운데 앞의 9개(변위 0.4 mm까지, 기록은 2 mm)만 썼습니다")


def test_unloading_is_not_a_cut():
    up = np.linspace(0.0, 1.0, 11)
    assert early_cut(np.concatenate([up, up[::-1]]), 10) == "" and early_cut(up, 10) == "" and early_cut(up, 4)


def test_time_curve_is_refused_in_a_bending_case_with_its_own_end_time(app, service, site, tmp_path):
    ps = app.project_service
    case = next(c for c in ps.load().cases if c.test_id == BEND)
    ps.set_end_time(case.case_id, 1.0e-3)
    assert ps.load().case(case.case_id).end_time_manual
    files = MC.write_tables([_fetch(service, "T-000206", CHIT)], tmp_path)
    mapping = preview(files[0].read_bytes(), None, "time").mapping
    with pytest.raises(MatfitError, match="가로축이 변위여야 합니다"):
        ps.import_table(files, mapping, case.case_id)


def test_small_offset_before_the_hit_does_not_flip_the_sign(service, site):
    pulse = [-0.01] * 40 + [20.0, 60.0, 80.0, 60.0, 20.0] + [-0.01] * 40
    site.runs[5].curves = [("raw", "measured", {"force": pulse, "time": [2e-5 * i for i in range(len(pulse))]})]
    assert preview(MC.table_bytes(_fetch(service, "T-000206", CHIT)), None, "time").mapping.sign_y == 1.0
