"""단계 18 재료카드: 전역 라이브러리(가져오기·멱등·이름·숨김·경로 안전) → PKG 재료 적용·해제 → 컴파일·Mock 실행·
S9·CLI (계약 stage18 §3~§7). 합성 카드만 쓴다."""
from __future__ import annotations

import contextlib
import io
import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.material_card_library import (
    CARDS_DIR, CardOrigin, MaterialCardLibrary, card_id_of,
)
from ap_pkg_matfit.application.project_service import RAW_CARD_EDIT_MSG
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant
from ap_pkg_matfit.bootstrap import build_material_cards
from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, sha256_bytes
from ap_pkg_matfit.domain.material_cards import raw_curve_id
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.solvers.lsdyna.raw_cards import raw_card_lines
from tests.fixtures.cards import EMC, card_text, write_card_folder
from tests.fixtures.make_project import make_project, recipe_text, submissions, submit_and_run
from tests.fixtures.material_card_files import (
    ELASTIC_A, ERODING_C, JH1_H, ORTHO_G, RAW_MIDS, REJECTED_MIDS, VALUE_MIDS, library_file,
)


@pytest.fixture
def lib_root(tmp_path, monkeypatch):
    root = tmp_path / "global_library"
    monkeypatch.setenv(LIBRARY_ENV, str(root))
    return root


def _write(tmp_path, text: str, name: str = "cards.k", newline: str = "\n"):
    p = tmp_path / "downloads" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.replace("\n", newline).encode("utf-8"))
    return p


def _lib(lib_root) -> MaterialCardLibrary:
    return build_material_cards(lib_root)


def _by_mid(entries) -> dict[int, object]:
    return {e.source_mid: e for e in entries}


# ---------------------------------------------------------------- 1. 전역 라이브러리

def test_preview_then_commit_registers_value_and_raw(tmp_path, lib_root):
    lib = _lib(lib_root)
    src = _write(tmp_path, library_file())
    pre = {c.source_mid: c for c in lib.preview(src)}
    assert not (lib_root / CARDS_DIR).exists()                       # 미리보기는 쓰지 않는다
    assert {m for m, c in pre.items() if c.status == "rejected"} == set(REJECTED_MIDS)
    assert all(pre[m].card_id == "" for m in REJECTED_MIDS) and all(pre[m].reasons for m in REJECTED_MIDS)
    assert pre[7001234].default_name == "Synthetic_JH1" and pre[106].default_name == "MAT_PIECEWISE_LINEAR_PLASTICITY MID 106"
    got = _by_mid(lib.commit(src))
    assert set(got) == set(VALUE_MIDS + RAW_MIDS)
    for m in VALUE_MIDS:
        assert got[m].kind == "value" and got[m].mode
    for m in RAW_MIDS:
        assert got[m].kind == "raw" and got[m].mode is None and got[m].values == ()
    e = got[7001234]
    folder = lib_root / CARDS_DIR / e.card_id
    assert sorted(p.name for p in folder.iterdir()) == ["card.json", "card.k"]
    assert card_id_of((folder / "card.k").read_text(encoding="utf-8")) == e.card_id
    meta = json.loads((folder / "card.json").read_text(encoding="utf-8"))
    assert meta["keyword"] == "*MAT_JOHNSON_HOLMQUIST_JH1" and meta["source_mid"] == 7001234
    assert meta["name"] == "Synthetic_JH1" and meta["kind"] == "raw" and meta["hint"]["e"] > 0
    assert {x.card_id for x in lib.list()} == {x.card_id for x in got.values()}


def test_commit_picks_and_rejected_pick(tmp_path, lib_root):
    lib = _lib(lib_root)
    src = _write(tmp_path, library_file())
    (only,) = lib.commit(src, picks={101: "강판 A"})
    assert only.source_mid == 101 and only.name == "강판 A"
    with pytest.raises(MatfitError) as e:
        lib.commit(src, picks={109: ""})
    assert e.value.code is ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError):
        lib.commit(src, picks={999: ""})
    assert [x.source_mid for x in lib.list()] == [101]


def test_import_is_idempotent_and_newline_independent(tmp_path, lib_root):
    lib = _lib(lib_root)
    a = _by_mid(lib.commit(_write(tmp_path, library_file())))
    lib.rename(a[103].card_id, "침식 강판")
    b = _by_mid(lib.commit(_write(tmp_path, library_file(), "again.k", "\r\n")))   # CRLF 사본
    assert {m: e.card_id for m, e in a.items()} == {m: e.card_id for m, e in b.items()}
    assert lib.get(a[103].card_id).name == "침식 강판"                               # 이름 유지
    assert len(lib.list()) == len(a)
    # 같은 카드를 다른 파일에서(다른 MID 줄은 없이) 가져와도 같은 ID
    (c,) = lib.commit(_write(tmp_path, ERODING_C, "one.k"))
    assert c.card_id == a[103].card_id


def test_rename_notes_hide(tmp_path, lib_root):
    lib = _lib(lib_root)
    (e,) = lib.commit(_write(tmp_path, ORTHO_G))
    assert lib.rename(e.card_id, "  직교 GFRP  ").name == "직교 GFRP"
    assert lib.set_notes(e.card_id, "시험 메모").notes == "시험 메모"
    lib.hide(e.card_id)
    assert lib.list() == () and lib.list(include_hidden=True)[0].hidden
    (again,) = lib.commit(_write(tmp_path, ORTHO_G, "again.k"))                      # 다시 가져오면 다시 보인다
    assert again.card_id == e.card_id and not again.hidden and again.name == "직교 GFRP"



def test_set_name_same_as_rename(tmp_path, lib_root):
    """화면(L2)이 쓰는 `set_name` = `rename`(이름 검사·저장 같음)."""
    lib = _lib(lib_root)
    (e,) = lib.commit(_write(tmp_path, ORTHO_G))
    assert lib.set_name(e.card_id, "  ortho B  ").name == "ortho B" == lib.get(e.card_id).name
    with pytest.raises(MatfitError):
        lib.set_name(e.card_id, "../x")
    assert lib.get(e.card_id).name == "ortho B"

def test_overflowing_number_in_card_json_damages_only_that_entry(tmp_path, lib_root):
    """card.json의 실수 범위를 넘는 수(values·fit_values의 1 뒤에 0이 400개, source_mid Infinity)는 NaN·inf처럼 그 항목만
    "card.json 손상"이다 — 목록(`list`)은 나머지 항목으로 계속한다(OverflowError가 새지 않음)."""
    lib = _lib(lib_root)
    entries = _by_mid(lib.commit(_write(tmp_path, library_file())))
    big = "1" + "0" * 400
    bad = {101: "values", 102: "fit_values", 105: "source_mid"}
    for mid, field in bad.items():
        p = lib_root / CARDS_DIR / entries[mid].card_id / "card.json"
        meta = json.loads(p.read_bytes())
        meta[field] = float("inf") if field == "source_mid" else {"rho": "__BIG__"}
        p.write_bytes(json.dumps(meta).replace('"__BIG__"', big).encode("utf-8"))
    damaged = {entries[m].card_id for m in bad}
    assert {e.card_id for e in lib.list()} == {e.card_id for e in entries.values()} - damaged
    for cid in damaged:
        with pytest.raises(MatfitError) as err:
            lib.get(cid)
        assert err.value.code is ErrorCode.INVALID_STATE and "card.json 손상" in err.value.message
        assert len(err.value.message) < 300, err.value.message


def test_unit_system_and_path_safety(tmp_path, lib_root):
    lib = _lib(lib_root)
    src = _write(tmp_path, ELASTIC_A)
    assert all(c.status == "rejected" and "단위계" in c.reasons[0] for c in lib.preview(src, "m-kg-s"))
    (e,) = lib.commit(src)
    abs_paths = ("/etc/x", "C:\\x", "\\\\server\\share", str(tmp_path / "outside"))
    for bad in ("../mc-0123456789ab", "mc-0123456789ab/../x", "..", "mc-01234567/9ab", *abs_paths,
                "C:mc-0123456789ab", "c:", "mc-0123456789ab:x"):
        for call in (lib.get, lib.card_text, lib.card_files, lib.hide, lambda c: lib.rename(c, "x"),
                     lambda c: lib.set_notes(c, "x")):
            with pytest.raises(MatfitError) as err:
                call(bad)
            assert err.value.code is ErrorCode.INVALID_INPUT, bad
    for bad in ("../x", "a/b", "a\\b", "..", "", *abs_paths, "C:x", "c:", "Z:/x"):
        with pytest.raises(MatfitError):
            lib.rename(e.card_id, bad)
        if bad:                                                    # 빈 이름 = 기본 이름(허용)
            with pytest.raises(MatfitError):
                lib.commit(src, picks={101: bad})
    assert lib.get(e.card_id).name == e.name
    with pytest.raises(MatfitError) as nf:
        lib.get("mc-000000000000")
    assert nf.value.code is ErrorCode.NOT_FOUND
    written = {p.relative_to(tmp_path).parts[0] for p in tmp_path.rglob("*") if p.is_file()}
    assert written == {"downloads", "global_library"}


def test_existing_entry_content_is_never_overwritten(tmp_path, lib_root):
    """card_id(sha 앞 12자)가 같은데 전체 sha가 다른 항목(접두 충돌)은 덮어쓰지 않는다 — 내용 불변."""
    lib = _lib(lib_root)
    (e,) = lib.commit(_write(tmp_path, ORTHO_G))
    folder = lib_root / CARDS_DIR / e.card_id
    own_meta = (folder / "card.json").read_bytes()
    other = ELASTIC_A.encode("utf-8")                       # 같은 폴더에 있는 '다른 카드' 흉내
    (folder / "card.k").write_bytes(other)
    meta = json.loads(own_meta)
    (folder / "card.json").write_text(json.dumps({**meta, "sha256": sha256_bytes(other)}), encoding="utf-8")
    with pytest.raises(MatfitError) as err:
        lib.commit(_write(tmp_path, ORTHO_G, "again.k"))
    assert err.value.code is ErrorCode.INVALID_STATE and e.card_id in str(err.value)
    assert (folder / "card.k").read_bytes() == other
    # card.json 없이 다른 card.k만 남은 폴더도 덮어쓰지 않는다
    (folder / "card.json").unlink()
    with pytest.raises(MatfitError) as err:
        lib.commit(_write(tmp_path, ORTHO_G, "again.k"))
    assert err.value.code is ErrorCode.INVALID_STATE
    assert (folder / "card.k").read_bytes() == other and not (folder / "card.json").exists()
    # card.k가 빠지고 card.json이 손상(형식 오류)됐어도, 읽히는 sha256이 다른 내용이면 쓰지 않는다
    (folder / "card.k").unlink()
    damaged = json.dumps({**meta, "sha256": sha256_bytes(other), "kind": "bogus"}).encode("utf-8")
    (folder / "card.json").write_bytes(damaged)
    with pytest.raises(MatfitError) as err:
        lib.commit(_write(tmp_path, ORTHO_G, "again.k"))
    assert err.value.code is ErrorCode.INVALID_STATE and "덮어쓰기 거부" in str(err.value)
    assert (folder / "card.json").read_bytes() == damaged and not (folder / "card.k").exists()
    # 같은 내용(card.json sha 일치)의 card.k가 빠졌으면 다시 쓴다(복구, 이름 유지)
    (folder / "card.json").write_bytes(own_meta)
    lib.rename(e.card_id, "직교 합성")
    (again,) = lib.commit(_write(tmp_path, ORTHO_G, "again.k"))
    assert (again.card_id, again.name) == (e.card_id, "직교 합성")
    assert card_id_of((folder / "card.k").read_text(encoding="utf-8")) == e.card_id


# ---------------------------------------------------------------- 2. 프로젝트 적용·해제

@pytest.fixture
def project(tmp_path, lib_root):
    return make_project(tmp_path, n_cases=1, budgets=(4, 3), validation=False)


def _commit(app, tmp_path, text: str, name: str):
    return app.material_cards.commit(_write(tmp_path, text, name))


def _emc(m) -> dict[str, float]:
    return {k: v for k, v in m.baseline.values if k.startswith("emc.")}


def test_old_project_json_has_no_card_fields(project):
    app = project.app()
    m = app.project_service.load()
    assert m.material_cards == ()
    assert "material_cards" not in (project.root / "project.json").read_text(encoding="utf-8")
    plan = app.run_service._compile(RunRequest("recipe", project.recipe_path))[3]   # noqa: SLF001
    assert plan.raw_cards == () and b"raw_cards" not in canonical_json(plan)


def test_apply_value_card_replaces_material_keys(project, tmp_path):
    app = project.app()
    ps = app.project_service
    ps.update_baseline({"emc.dynamic_e": 3.3e4, "emc.mxeps": 0.2})
    (card,) = _commit(app, tmp_path, ERODING_C, "c.k")
    m = ps.apply_material_card("emc", card.card_id)
    lk = m.card_link("emc")
    assert (lk.kind, lk.mode, lk.edited, lk.card_id) == ("value", "plastic_erosion", False, card.card_id)
    assert _emc(m) == {f"emc.{k}": v for k, v in card.values}                     # dynamic_e·이전 침식 키 삭제
    assert {k: v for k, v in m.baseline.values if k.startswith("die.")} == \
        {k: v for k, v in project.app().project_service.load().baseline.values if k.startswith("die.")}
    copy = project.root / "inputs" / "material_cards" / card.card_id
    assert (copy / "card.k").read_bytes() == (app.material_cards.card_files(card.card_id)[1])
    assert ps.material_card("emc")[1].card_id == card.card_id
    # 값 편집 → edited, 되돌리면 다시 False
    m = ps.update_baseline({"emc.static_e": 1.0e4})
    assert m.card_link("emc").edited
    m = ps.update_baseline({"emc.static_e": dict(card.values)["static_e"]})
    assert not m.card_link("emc").edited
    # 해제: 연결만 빠지고 값은 남는다
    m = ps.clear_material_card("emc")
    assert m.card_link("emc") is None and _emc(m) == {f"emc.{k}": v for k, v in card.values}
    assert ps.clear_material_card("emc").material_cards == ()                       # 멱등
    assert "material_cards" not in (project.root / "project.json").read_text(encoding="utf-8")


def test_apply_errors(project, tmp_path):
    app = project.app()
    ps = app.project_service
    (card,) = _commit(app, tmp_path, ORTHO_G, "g.k")
    with pytest.raises(MatfitError):
        ps.apply_material_card("pcb", card.card_id)                                   # PKG에 없는 재료
    with pytest.raises(MatfitError) as e:
        ps.apply_material_card("emc", "mc-000000000000")
    assert e.value.code is ErrorCode.NOT_FOUND
    for bad in ("../evil", "/etc/x", "C:\\x", "\\\\server\\share", "C:mc-0123456789ab"):
        with pytest.raises(MatfitError) as e:
            ps.apply_material_card("emc", bad)
        assert e.value.code is ErrorCode.INVALID_INPUT
        with pytest.raises(MatfitError) as e:
            ps.apply_material_card(bad, card.card_id)
        assert e.value.code is ErrorCode.INVALID_INPUT
    for bad in ("C:x", "/etc/x"):
        with pytest.raises(MatfitError):
            ps.clear_material_card(bad)
    assert ps.load().material_cards == ()
    assert not (project.root / "inputs" / "material_cards").exists() or \
        [p.name for p in (project.root / "inputs" / "material_cards").iterdir()] == []


def test_check_material_card_writes_nothing(project, tmp_path):
    """`check_material_card` = apply의 쓰기 전 검사만(화면 [PKG 저장]이 모든 연결을 먼저 검사): 통과하면 라이브러리 항목,
    실패는 apply와 같은 오류. 프로젝트 manifest·사본 폴더는 그대로."""
    app = project.app()
    ps = app.project_service
    (card,) = _commit(app, tmp_path, ERODING_C, "c.k")
    before = (project.root / "project.json").read_bytes()
    assert ps.check_material_card("emc", card.card_id).card_id == card.card_id
    with pytest.raises(MatfitError):
        ps.check_material_card("pcb", card.card_id)                                   # PKG에 없는 재료
    with pytest.raises(MatfitError) as e:
        ps.check_material_card("emc", "mc-000000000000")
    assert e.value.code is ErrorCode.NOT_FOUND
    assert (project.root / "project.json").read_bytes() == before
    assert not (project.root / "inputs" / "material_cards").exists()


def _tamper(path, **changes) -> bytes:
    """card.json 필드를 바꿔 쓴다(NaN도 그대로 — json 모듈 기본). 원래 바이트를 돌려준다."""
    orig = path.read_bytes()
    meta = json.loads(orig)
    for k, v in changes.items():
        meta[k] = v
    path.write_text(json.dumps(meta), encoding="utf-8")
    return orig


def test_tampered_card_json_values_rejected(project, tmp_path, lib_root):
    """card.json(sha 밖) values는 card.k(sha 확인)에서 다시 판독한 값과 같아야 기준값에 들어간다. 이름 형식·유한 값도
    확인한다. 어긋나면 INVALID_STATE, 기준값·연결은 그대로."""
    app = project.app()
    ps = app.project_service
    (card,) = _commit(app, tmp_path, ERODING_C, "c.k")
    meta_p = lib_root / CARDS_DIR / card.card_id / "card.json"
    before = ps.load()
    vals = dict(card.values)
    for bad in ({**vals, "static_e": float("nan")}, {**vals, "bad.key": 1.0}, {**vals, "static_e": 999.0},
                {**vals, "zz_unknown": 1.0}, {k: v for k, v in vals.items() if k != "nu"}):
        orig = _tamper(meta_p, values=bad)
        with pytest.raises(MatfitError) as e:
            ps.apply_material_card("emc", card.card_id)
        assert e.value.code is ErrorCode.INVALID_STATE and "card.json 손상" in str(e.value), bad
        assert ps.load() == before
        meta_p.write_bytes(orig)
    for changes in ({"mode": "plastic"}, {"kind": "raw", "mode": None}, {"hint": {"e": float("inf")}}):
        orig = _tamper(meta_p, **changes)
        with pytest.raises(MatfitError) as e:
            ps.apply_material_card("emc", card.card_id)
        assert e.value.code is ErrorCode.INVALID_STATE, changes
        meta_p.write_bytes(orig)
    # 같은 파일을 다시 가져오면 판정 필드를 card.k 판독으로 고쳐 쓴다(이름·메모 유지) → 다시 적용 가능
    app.material_cards.rename(card.card_id, "침식 합성")
    _tamper(meta_p, values={**vals, "static_e": 999.0})
    (again,) = _commit(app, tmp_path, ERODING_C, "c2.k")
    assert (again.card_id, again.values, again.name) == (card.card_id, card.values, "침식 합성")
    m = ps.apply_material_card("emc", card.card_id)
    assert _emc(m) == {f"emc.{k}": v for k, v in card.values}
    # 프로젝트 사본 card.json 손상(NaN 값) → 읽을 때 INVALID_STATE("재료카드 사본 손상")
    copy_meta = project.root / "inputs" / "material_cards" / card.card_id / "card.json"
    _tamper(copy_meta, values={**vals, "static_e": float("nan")})
    with pytest.raises(MatfitError) as e:
        ps.material_card("emc")
    assert e.value.code is ErrorCode.INVALID_STATE and "재료카드 사본 손상" in str(e.value)
    ps.apply_material_card("emc", card.card_id)                                       # 다시 적용하면 복구
    assert ps.material_card("emc")[1].values == card.values


def test_apply_raw_card_locks_material(project, tmp_path):
    app = project.app()
    ps = app.project_service
    (card,) = _commit(app, tmp_path, JH1_H, "jh1.k")
    m = ps.apply_material_card("emc", card.card_id)
    assert (m.card_link("emc").kind, m.card_link("emc").mode) == ("raw", "card") and _emc(m) == {}
    for call in (lambda: ps.update_baseline({"emc.static_e": 2e4}), lambda: ps.set_baseline(
            {**dict(m.baseline.values), "emc.rho": 2e-9})):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code is ErrorCode.INVALID_INPUT and RAW_CARD_EDIT_MSG in str(e.value)
    opts = {o.key: o for o in ps.fit_key_options("static")}
    assert not opts["emc.static_e"].enabled and "원본 카드 고정(Synthetic_JH1)" in opts["emc.static_e"].reason
    assert opts["die.static_e"].enabled
    # 표준 레시피는 emc 키를 탐색 → 컴파일 거부
    with pytest.raises(MatfitError) as e:
        app.run_service._compile(RunRequest("recipe", project.recipe_path))         # noqa: SLF001
    assert "원본 카드 고정(Synthetic_JH1)" in str(e.value) or any(
        "원본 카드 고정" in i.message for i in e.value.issues)
    # 해제하면 빈 값: 사용자가 다시 입력할 수 있다
    m = ps.clear_material_card("emc")
    assert _emc(m) == {} and ps.update_baseline({"emc.static_e": 2e4}).baseline.get("emc.static_e") == 2e4


def _recipe(project, static_keys: str = "die.static_e", dynamic_keys: str | None = "die.dynamic_e") -> str:
    """탐색 키를 바꾼 레시피(굽힘 `static_keys`, 충격 `dynamic_keys`; None이면 충격 Stage 없음)."""
    text = recipe_text(1, (4, 3), False).replace("material_keys: [die.static_e, emc.static_e]",
                                                 f"material_keys: [{static_keys}]")
    if dynamic_keys is None:
        text = text[:text.index("  - id: impact_fit")] + text[text.index("publish:"):]
    else:
        text = text.replace("material_keys: [emc.dynamic_e]", f"material_keys: [{dynamic_keys}]")
    rel = "recipes/card_keys.yaml"
    (project.root / rel).write_text(text, encoding="utf-8", newline="\n")
    return rel


# 곡선 없는 모르는 키워드(raw, "곡선 참조 없음으로 가정") — hint 물성 = 합성 데이터의 die 참값
KINEMATIC_DIE = """*MAT_PLASTIC_KINEMATIC_TITLE
die_kinematic
       301   2.33e-9  125000.0      0.28     900.0    1000.0       0.0
       0.0       0.0       0.0
"""


def test_mock_run_raw_material_with_value_fit(project, tmp_path):
    """raw 재료(die) 1개 + 값 재료(emc) 피팅: 실행 성공, Mock은 raw 재료를 hint 물성으로 계산."""
    app = project.app()
    ps = app.project_service
    (card,) = _commit(app, tmp_path, KINEMATIC_DIE, "kin.k")
    assert card.kind == "raw" and card.reasons == ("곡선 참조 없음으로 가정",)
    ps.apply_material_card("die", card.card_id)
    rel = _recipe(project, "emc.static_e", None)
    plan = app.run_service._compile(RunRequest("recipe", rel))[3]                 # noqa: SLF001
    assert [(c.material, c.card_id) for c in plan.raw_cards] == [("die", card.card_id)]
    rid = submit_and_run(app, rel)
    st = app.run_service.status(rid)
    assert str(st.status) in ("succeeded", "completed_with_warnings"), st
    assert submissions(project.root, rid)
    cards = [json.loads(json.loads(p.read_text(encoding="utf-8"))["text"])
             for p in (project.root / "runs" / rid).rglob("material.json")]
    assert cards
    for c in cards:                                     # Mock 재료: emc = 피팅 값, die = 원본 카드 hint
        raw = {x["title"]: x for x in c["materials"] if x.get("raw_card")}
        assert list(raw) == ["die"] and raw["die"]["raw_card"] == card.card_id
        assert raw["die"]["fields"] == {"e": 125000.0, "pr": 0.28, "ro": 2.33e-9}


def test_jh1_raw_card_runs_and_damaged_copy_rejected(project, tmp_path):
    app = project.app()
    ps = app.project_service
    (card,) = _commit(app, tmp_path, JH1_H, "jh1.k")
    ps.apply_material_card("emc", card.card_id)
    rel = _recipe(project)
    rid = submit_and_run(app, rel)
    st = app.run_service.status(rid)
    # JH1 hint E는 합성 데이터의 emc와 달라 Gate는 막힐 수 있다(피팅 품질 판정). 실행 자체는 끝까지 돈다.
    assert st.done_count == st.planned_count > 0 and st.error_code in (None, "GATE_FAILED"), st
    # 사본 손상 → 컴파일 거부, 다시 적용하면 복구
    p = project.root / "inputs" / "material_cards" / card.card_id / "card.k"
    p.write_bytes(p.read_bytes() + b"$ tampered\n")
    with pytest.raises(MatfitError) as e:
        app.run_service._compile(RunRequest("recipe", rel))                         # noqa: SLF001
    assert "재료카드 사본 손상" in str(e.value) or any("재료카드 사본 손상" in i.message for i in e.value.issues)
    ps.apply_material_card("emc", card.card_id)
    app.run_service._compile(RunRequest("recipe", rel))                               # noqa: SLF001


def test_lock_key_on_raw_material_rejected(project, tmp_path):
    app = project.app()
    ps = app.project_service
    (card,) = _commit(app, tmp_path, ORTHO_G, "g.k")
    ps.apply_material_card("die", card.card_id)
    rel = _recipe(project)
    with pytest.raises(MatfitError) as e:
        app.run_service._compile(RunRequest("recipe", rel))                         # noqa: SLF001
    msgs = str(e.value) + " ".join(i.message for i in e.value.issues)
    assert "die.static_e" in msgs and "원본 카드 고정" in msgs


# ---------------------------------------------------------------- 3. S9 병합 회귀

def test_s9_card_replaces_baseline_dynamic_e(project, tmp_path):
    app = project.app()
    app.project_service.update_baseline({"emc.dynamic_e": 5.0e4})
    ids = {}
    for vid, e in (("soft", 1.6e4), ("hard", 2.4e4)):
        folder = write_card_folder(tmp_path / "dl" / vid, card_text({**EMC, "emc.static_e": e}), name=vid,
                                   materials={"emc": 1})
        ids[vid] = app.library.import_folder(str(folder)).card_id
    spec = DesignStudySpec(study_id="s9", test_id="impact.compact@1", case_ids=("impact_a_30",), package_id="pkg_a",
                           mesh_id="aligned_hexa_v1",
                           variants=tuple(DesignVariant(v, (c,)) for v, c in ids.items()),
                           metrics=("peak_force",), objective_id=None, profile_id="mock_test")
    res = app.virtual_test_service.run_comparison(spec, FileProfileCatalog(project.root).execution("mock_test"))
    vals = {v.variant_id: dict(v.cases[0].values)["peak_force"] for v in res.variants}
    # 예전에는 기준값 dynamic_e(5e4)가 남아 두 설계안이 같은 값이었다
    assert vals["hard"] > vals["soft"] > 0


# ---------------------------------------------------------------- 4. CLI

def _cli(*argv: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(list(argv))
    return code, buf.getvalue()


def test_cli_cards_and_material(project, tmp_path):
    lib = tmp_path / "cli_lib"
    src = _write(tmp_path, library_file())
    code, out = _cli("cards", "import", str(src), "--dry-run", "--library", str(lib))
    assert code == 0 and "MID 7001234\traw" in out and "MID 109\trejected" in out and not lib.exists()
    code, out = _cli("--json", "cards", "import", str(src), "--pick", "103=침식", "--pick", "7001234",
                     "--library", str(lib))
    assert code == 0
    got = {e["source_mid"]: e for e in json.loads(out)}
    assert got[103]["name"] == "침식" and got[7001234]["name"] == "Synthetic_JH1"
    jh = got[7001234]["card_id"]
    code, out = _cli("cards", "list", "--library", str(lib))
    assert code == 0 and jh in out and "침식" in out
    code, out = _cli("cards", "show", jh, "--library", str(lib))
    assert code == 0 and "*MAT_JOHNSON_HOLMQUIST_JH1" in out
    assert _cli("cards", "rename", jh, "JH1 합성", "--library", str(lib))[0] == 0
    assert _cli("cards", "hide", jh, "--library", str(lib))[0] == 0
    code, out = _cli("cards", "list", "--library", str(lib))
    assert jh not in out and jh in _cli("cards", "list", "--all", "--library", str(lib))[1]
    assert _cli("cards", "rename", jh, "../x", "--library", str(lib))[0] != 0
    root = str(project.root)
    code, _ = _cli("--project", root, "material", "apply", "emc", got[103]["card_id"], "--library", str(lib))
    assert code == 0
    m = project.app().project_service.load()
    assert m.card_link("emc").card_id == got[103]["card_id"]
    code, _ = _cli("--project", root, "material", "unlink", "emc", "--library", str(lib))
    assert code == 0 and project.app().project_service.load().material_cards == ()
    assert _cli("--project", root, "material", "apply", "emc", "mc-000000000000", "--library", str(lib))[0] != 0


def test_manifest_round_trip_with_links(project, tmp_path):
    app = project.app()
    ps = app.project_service
    (raw_card,) = _commit(app, tmp_path, JH1_H, "jh1.k")
    ps.apply_material_card("emc", raw_card.card_id)
    data = json.loads((project.root / "project.json").read_text(encoding="utf-8"))
    (lk,) = data["material_cards"]
    assert lk == {"material": "emc", "card_id": raw_card.card_id, "sha256": raw_card.sha256, "kind": "raw",
                  "mode": "card"}
    assert replace(ps.load(), material_cards=()).card_link("emc") is None


# ---------------------------------------------------------------- 단계 31: MatNexus가 내는 카드에서 드러난 판정과 출처 칸

THERMAL = """*MAT_THERMAL_ISOTROPIC
       501    2.0E-9
     1.0E9       0.5
"""
FOAM = """*MAT_LOW_DENSITY_FOAM
       502   1.0E-10       2.0        77       0.0       1.0
*DEFINE_CURVE
        77
                 0.0                 0.0
                 0.5                 0.2
"""


def test_thermal_material_is_rejected(tmp_path, lib_root):
    for keyword in ("*MAT_THERMAL_ISOTROPIC", "*MAT_THERMAL_ISOTROPIC_TD_LC", "*MAT_T01"):
        (c,) = _lib(lib_root).preview(_write(tmp_path, THERMAL.replace("*MAT_THERMAL_ISOTROPIC", keyword)))
        assert c.status == "rejected" and "열해석 재료" in c.reasons[0] and c.text == ""


def test_thermal_card_registered_before_the_rule_says_why(tmp_path, lib_root):
    lib = _lib(lib_root)
    (e,) = lib.commit(_write(tmp_path, THERMAL.replace("*MAT_THERMAL_ISOTROPIC", "*MAT_UNKNOWN_MODEL")))
    text = THERMAL.encode("utf-8")
    cid = card_id_of(THERMAL)
    old = replace(e, card_id=cid, sha256=sha256_bytes(text), keyword="*MAT_THERMAL_ISOTROPIC",
                  base_keyword="*MAT_THERMAL_ISOTROPIC")
    d = lib_root / CARDS_DIR / cid
    d.mkdir()
    (d / "card.k").write_bytes(text)
    (d / "card.json").write_bytes(canonical_json(old.as_json()) + b"\n")
    assert lib.get(cid).kind == "raw"                                    # 목록에는 그대로 보인다
    with pytest.raises(MatfitError) as err:
        lib.card_files(cid)
    assert "열해석 재료" in err.value.message and "손상" not in err.value.message


def test_low_density_foam_keeps_its_curve(tmp_path, lib_root):
    lib = _lib(lib_root)
    (e,) = lib.commit(_write(tmp_path, FOAM))
    assert (e.kind, e.curves) == ("raw", (77,))
    lines = raw_card_lines(e.raw_card("foam", lib.card_text(e.card_id)), 12, "foam")
    cid = raw_curve_id(12, 1)
    assert lines[2] == f"        12   1.0E-10       2.0{cid:>10}       0.0       1.0" and lines[4] == f"{cid:>10}"


def test_origin_is_written_only_when_given_and_checked(tmp_path, lib_root):
    lib = _lib(lib_root)
    (e,) = lib.commit(_write(tmp_path, FOAM))
    meta = lib_root / CARDS_DIR / e.card_id / "card.json"
    before = meta.read_bytes()
    assert e.origin is None and b"origin" not in before
    lib.commit(_write(tmp_path, FOAM))
    assert meta.read_bytes() == before
    origin = CardOrigin("matnexus", "C-000001", "uid", "draft", "dyna_foam", "LS-DYNA (폼)", "M-000001", "시험용 폼", ("근거",))
    (new,) = lib.commit_data(FOAM.encode(), "MatNexus C-000001", origins={502: origin})
    assert new.origin == origin and lib.get(e.card_id).origin == origin and new.source_file == e.source_file
    data = json.loads(meta.read_bytes())
    meta.write_text(json.dumps({**data, "origin": "C-000001"}), encoding="utf-8")
    with pytest.raises(MatfitError) as err:
        lib.get(e.card_id)
    assert err.value.code is ErrorCode.INVALID_STATE
