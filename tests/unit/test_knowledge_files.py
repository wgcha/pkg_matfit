"""단계 22 K1 카탈로그 파일 층(§3.1): 기본·팀·사용자 층 읽기, 팀 폴더 규칙, 크기 상한, 별칭 쓰기, 설정 읽기.

값은 모두 합성(사용자·팀 층의 한계는 기본 카탈로그 한계를 넓히기만 한다)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ap_pkg_matfit.application.knowledge_service import KnowledgeService
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.knowledge.catalog import AliasEntry
from ap_pkg_matfit.infrastructure.files import knowledge_files as KF
from ap_pkg_matfit.infrastructure.files.user_settings import ReadOnlyUserSettings
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion


class _Registry:
    def get(self, kind: str, ref: str):
        assert kind == "material"
        return PlasticErosion()


def _service(src: KF.FileKnowledgeSource) -> KnowledgeService:
    projects = SimpleNamespace(load=lambda: SimpleNamespace(material_families=(), packages=()),
                               material_specs=lambda: {s.name: s for s in PlasticErosion().parameters()})
    return KnowledgeService(src, projects, reader=None, registry=_Registry())  # type: ignore[arg-type]


def _local(src_id: str, lo: float, hi: float, reason: str) -> dict:
    return {"schema": 1, "units": "ton-mm-s",
            "sources": {src_id: {"kind": "internal_test", "note": "합성 시험 출처"}},
            "overrides": {"polymer.emc": {"params": {
                "static_e": {"limit": [lo, hi], "reason": reason, "src": [src_id]}}}}}


def _write(d: Path, data: dict, name: str = KF.CATALOG_FILE) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p


def test_builtin_only_when_no_local_files(tmp_path):
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user")
    layers = src.layers()
    assert [x.layer for x in layers] == ["builtin", "user"]
    b = layers[0]
    assert b.read_issues == () and isinstance(b.catalog, dict) and b.catalog["sources"]
    u = layers[1]
    assert u.catalog is None and u.aliases is None and u.read_issues == ()
    svc = _service(src)
    st = svc.layers_status()
    assert st[0].loaded and st[0].n_families >= 9 and not st[1].present
    assert svc.status_line()[0] == "참고값표 값은 상온 기준입니다 · 참고값표: 기본"


def test_three_layers_merge_in_order_with_reason_and_source(tmp_path):
    team = tmp_path / "team_a"
    user = tmp_path / "user"
    _write(team, _local("team_syn", 3000.0, 80000.0, "팀 합성 이유"))
    _write(user, _local("user_syn", 2000.0, 120000.0, "사용자 합성 이유"))
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user, [str(team)]))
    p = svc.family("polymer.emc").param("static_e")
    assert p.limit == (2000.0, 120000.0) and p.limit_layer == "user"
    assert p.limit_src == ("user_syn",) and p.limit_reason == "사용자 합성 이유"
    assert [s.layer for s in svc.layers_status()] == ["builtin", "team", "user"]
    assert svc.status_line()[0] == "참고값표 값은 상온 기준입니다 · 참고값표: 기본 + 팀 1 + 사용자"
    lim = svc.default_limits({"mold": "polymer.emc"})["mold.static_e"]
    assert lim.pair == (2000.0, 120000.0) and lim.layer == "user" and lim.family_id == "polymer.emc"
    # 사용자 층을 지우면 팀 값
    (user / KF.CATALOG_FILE).unlink()
    p2 = svc.family("polymer.emc").param("static_e")
    assert p2.limit == (3000.0, 80000.0) and p2.limit_layer == "team"


def test_team_dirs_relative_missing_and_over_ten_are_ignored_with_issue(tmp_path):
    good = tmp_path / "team_ok"
    good.mkdir()
    dirs = ["relative/team", str(tmp_path / "nope"), str(good)] + [str(good)] * 9
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user", dirs)
    teams = [x for x in src.layers() if x.layer == "team"]
    assert len(teams) == 12
    assert "절대 경로" in teams[0].read_issues[0]
    assert "폴더가 없다" in teams[1].read_issues[0]
    assert teams[2].read_issues == ()
    assert all("10개까지" in t.read_issues[0] for t in teams[10:])
    svc = _service(src)
    text, tip = svc.status_line()
    assert "팀 참고값표 오류" in text and "relative/team" in tip
    assert svc.family("polymer.emc") is not None


def test_team_dirs_not_a_list_is_ignored(tmp_path):
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user", "not-a-list")  # type: ignore[arg-type]
    assert [x.layer for x in src.layers()] == ["builtin", "user"]


def test_file_over_size_limit_rejects_layer(tmp_path, monkeypatch):
    user = tmp_path / "user"
    _write(user, _local("user_syn", 2000.0, 120000.0, "합성"))
    monkeypatch.setattr(KF, "MAX_BYTES", 64)
    lay = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user).layers()[-1]
    assert lay.catalog is None and "MiB" in lay.read_issues[0]


def test_bad_user_layer_ignored_and_reported(tmp_path):
    user = tmp_path / "user"
    _write(user, _local("user_syn", 15000.0, 25000.0, "range를 자르는 합성 한계"))
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert svc.family("polymer.emc").param("static_e").limit_layer == "builtin"
    text, tip = svc.status_line()
    assert text.endswith("(내 참고값표 오류 — 무시됨)") and tip.startswith("사용자:")
    st = svc.layers_status()[-1]
    assert not st.loaded and st.present and st.issues


def test_yaml_syntax_error_and_non_mapping(tmp_path):
    user = tmp_path / "user"
    user.mkdir()
    (user / KF.CATALOG_FILE).write_text("schema: [1\n", encoding="utf-8")
    lay = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user).layers()[-1]
    assert lay.catalog is None and "yaml 오류" in lay.read_issues[0]
    (user / KF.CATALOG_FILE).write_text("- a\n- b\n", encoding="utf-8")
    lay = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user).layers()[-1]
    assert "객체가 아니다" in lay.read_issues[0]


def test_builtin_error_is_internal(tmp_path):
    bdir = tmp_path / "builtin"
    bdir.mkdir()
    (bdir / KF.BUILTIN_CATALOG).write_text("schema: 1\nfamilies: 3\n", encoding="utf-8")
    svc = _service(KF.FileKnowledgeSource(bdir, tmp_path / "user"))
    with pytest.raises(MatfitError) as e:
        svc.catalog()
    assert e.value.code.value == "INTERNAL"


def test_aliases_written_atomically_and_reloaded(tmp_path):
    user = tmp_path / "user"
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user)
    svc = _service(src)
    svc.remember_aliases([("Mold-A", "polymer.emc"), ("x", "nope.family")])
    data = yaml.safe_load((user / KF.ALIASES_FILE).read_text(encoding="utf-8"))
    assert data["schema"] == 1 and [a["name"] for a in data["aliases"]] == ["mold_a"]
    assert data["aliases"][0]["family"] == "polymer.emc" and data["aliases"][0]["by"] == "user"
    assert [p.name for p in user.iterdir()] == [KF.ALIASES_FILE]      # 임시 파일이 남지 않는다
    assert svc.aliases() == {"mold_a": "polymer.emc"}
    # 같은 이름은 마지막이 이긴다, 바뀐 게 없으면 쓰지 않는다
    before = (user / KF.ALIASES_FILE).stat().st_mtime_ns
    svc.remember_aliases([("mold a", "polymer.emc")])
    assert (user / KF.ALIASES_FILE).stat().st_mtime_ns == before
    svc.remember_aliases([("MOLD_A", "laminate.substrate")])
    assert svc.aliases() == {"mold_a": "laminate.substrate"}


def test_write_aliases_uses_replace(tmp_path, monkeypatch):
    calls = []
    real = os.replace

    def spy(a, b):
        calls.append((Path(a).name, Path(b).name))
        real(a, b)

    monkeypatch.setattr(KF.os, "replace", spy)
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user")
    src.write_aliases((AliasEntry("syn_name", "polymer.emc", "2026-01-01T00:00:00Z", "user"),))
    assert calls and calls[0][1] == KF.ALIASES_FILE and calls[0][0].endswith(".tmp")


# ---------------------------------------------------------------- K2 재검증: 별칭 파일 쓰기 정리

def _names(path: Path) -> dict[str, str]:
    return {a["name"]: a["family"] for a in yaml.safe_load(path.read_text(encoding="utf-8"))["aliases"]}


def test_alias_path_that_is_a_directory_is_a_layer_issue_and_never_written(tmp_path):
    user = tmp_path / "user"
    (user / KF.ALIASES_FILE).mkdir(parents=True)
    (user / KF.ALIASES_FILE / "keep").write_text("x", encoding="utf-8")
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert any("파일이 아니다" in m for m in svc.layers_status()[-1].issues)
    with pytest.raises(MatfitError) as e:
        svc.remember_aliases([("emc_new", "polymer.emc")])
    assert e.value.code.value == "INVALID_STATE"
    assert sorted(p.name for p in user.rglob("*")) == [KF.ALIASES_FILE, "keep"]           # 임시 파일 없음


def test_alias_write_failure_removes_tmp_and_marks_layer_status(tmp_path, monkeypatch):
    user = tmp_path / "user"
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user)
    # 파일 자리가 폴더면 바꾸기(os.replace)가 실패한다 — 임시 파일은 지운다
    (user / KF.ALIASES_FILE).mkdir(parents=True)
    with pytest.raises(OSError):
        src.write_aliases((AliasEntry("syn_name", "polymer.emc", "", "user"),))
    assert sorted(p.name for p in user.iterdir()) == [KF.ALIASES_FILE]
    (user / KF.ALIASES_FILE).rmdir()
    # 서비스: 쓰기 OS 오류 → 임시 파일 지움, 사용자 층 상태 이슈, INVALID_STATE. 다음 성공 때 이슈를 지운다
    svc = _service(src)
    real = os.replace

    def boom(a, b):
        raise IsADirectoryError(21, "Is a directory")

    monkeypatch.setattr(KF.os, "replace", boom)
    with pytest.raises(MatfitError) as e:
        svc.remember_aliases([("emc_new", "polymer.emc")])
    assert e.value.code.value == "INVALID_STATE" and "쓰지 못해" in str(e.value)
    assert list(user.iterdir()) == []
    assert any("다른 이름 파일 쓰기 실패: IsADirectoryError" in m for m in svc.layers_status()[-1].issues)
    assert "다른 이름 파일 쓰기 실패" in svc.status_line()[1]
    monkeypatch.setattr(KF.os, "replace", real)
    svc.remember_aliases([("emc_new", "polymer.emc")])
    assert _names(user / KF.ALIASES_FILE) == {"emc_new": "polymer.emc"}
    assert not any("쓰기 실패" in m for m in svc.layers_status()[-1].issues)


@pytest.mark.parametrize("text", ["", "   \n\n", "# 주석만\n", "\ufeff"])
def test_empty_alias_file_counts_as_no_aliases_and_can_be_written(tmp_path, text):
    user = tmp_path / "user"
    user.mkdir()
    (user / KF.ALIASES_FILE).write_text(text, encoding="utf-8")
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert svc.aliases() == {} and not svc.layers_status()[-1].issues
    svc.remember_aliases([("emc_new", "polymer.emc")])
    assert _names(user / KF.ALIASES_FILE) == {"emc_new": "polymer.emc"}


def test_rewrite_keeps_unknown_top_level_keys_but_not_comments(tmp_path):
    user = tmp_path / "user"
    user.mkdir()
    (user / KF.ALIASES_FILE).write_text(
        "# 손으로 적은 주석\nschema: 1\nnote_by_team: {owner: syn, n: 2}\naliases:\n"
        "  - {name: old_x, family: polymer.local_gone}\nextra_key: [1, 2]\n", encoding="utf-8")
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    svc.remember_aliases([("emc_new", "polymer.emc")])
    text = (user / KF.ALIASES_FILE).read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert data["schema"] == 1 and data["note_by_team"] == {"owner": "syn", "n": 2} and data["extra_key"] == [1, 2]
    assert _names(user / KF.ALIASES_FILE) == {"old_x": "polymer.local_gone", "emc_new": "polymer.emc"}
    assert "주석" not in text                                                         # 주석은 남지 않는다(계약 메모)


def test_remember_rereads_file_before_writing_so_other_writer_is_kept(tmp_path):
    """다른 창·프로세스가 그 사이 기억한 이름을 잃지 않는다: 쓰기 직전에 다시 읽어 합친다."""
    user = tmp_path / "user"
    a = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    b = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert a.aliases() == {} and b.aliases() == {}                                    # 둘 다 빈 파일을 읽어 둠
    b.remember_aliases([("from_b", "polymer.emc")])
    a.remember_aliases([("from_a", "laminate.substrate")])
    assert _names(user / KF.ALIASES_FILE) == {"from_b": "polymer.emc", "from_a": "laminate.substrate"}


def test_remember_retries_when_file_changes_between_read_and_replace(tmp_path):
    """다시 읽은 뒤 바꾸기 직전에 다른 쓰기가 끼어들면(파일 표시가 다름) 다시 읽어 합친다(잠금 파일 없음)."""
    user = tmp_path / "user"
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user)
    other = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    svc = _service(src)
    real_read = src.read_aliases
    calls = []

    def racing_read():
        got = real_read()
        calls.append(got[2])
        if len(calls) == 1:                                      # 첫 읽기 뒤, 바꾸기 전에 다른 쓰기가 끼어든다
            other.remember_aliases([("from_other", "polymer.emc")])
        return got

    src.read_aliases = racing_read  # type: ignore[method-assign]
    svc.remember_aliases([("mine", "laminate.substrate")])
    assert len(calls) == 2 and calls[0] != calls[1]
    assert _names(user / KF.ALIASES_FILE) == {"from_other": "polymer.emc", "mine": "laminate.substrate"}
    assert [p.name for p in user.iterdir()] == [KF.ALIASES_FILE]                     # 임시 파일 없음


def test_bad_alias_file_drops_aliases_only(tmp_path):
    user = tmp_path / "user"
    _write(user, _local("user_syn", 2000.0, 120000.0, "합성"))
    (user / KF.ALIASES_FILE).write_text("schema: 7\naliases: []\n", encoding="utf-8")
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert svc.aliases() == {}
    assert svc.family("polymer.emc").param("static_e").limit_layer == "user"
    assert any("다른 이름 파일" in m for m in svc.layers_status()[-1].issues)


def test_validate_file_reports_errors_of_that_layer(tmp_path):
    good = _write(tmp_path / "a", _local("user_syn", 2000.0, 120000.0, "합성"))
    bad = _write(tmp_path / "b", _local("user_syn", 15000.0, 25000.0, "합성"))
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user"))
    assert svc.validate_file(str(good)) == []
    assert svc.validate_file(str(bad))
    assert svc.validate_file(str(tmp_path / "missing.yaml"))


def test_stamp_changes_reload_catalog(tmp_path):
    user = tmp_path / "user"
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user)
    svc = _service(src)
    fp0 = svc.catalog().fingerprint
    _write(user, _local("user_syn", 2000.0, 120000.0, "합성"))
    assert svc.catalog().fingerprint != fp0


def test_read_only_settings_get(tmp_path):
    p = tmp_path / "settings.json"
    s = ReadOnlyUserSettings(p)
    assert s.get("knowledge_dirs", []) == []
    p.write_text(json.dumps({"knowledge_dirs": ["/abs/team"]}), encoding="utf-8")
    assert ReadOnlyUserSettings(p).get("knowledge_dirs", []) == ["/abs/team"]
    p.write_text("{broken", encoding="utf-8")
    assert ReadOnlyUserSettings(p).get("knowledge_dirs", "dflt") == "dflt"
    assert p.exists()                       # 읽기 전용: 깨진 파일 이름을 바꾸지 않는다


def test_bootstrap_knowledge_source_reads_settings(tmp_path, monkeypatch):
    from ap_pkg_matfit import bootstrap
    team = tmp_path / "team"
    team.mkdir()
    settings = tmp_path / "cfg" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"knowledge_dirs": [str(team)]}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(settings))
    src = bootstrap.knowledge_source()
    assert [x.layer for x in src.layers()] == ["builtin", "team", "user"]
    assert src.user_catalog_path() == str(tmp_path / "cfg" / "knowledge" / KF.CATALOG_FILE)


# ---------------------------------------------------------------- K1 수정: 로컬 층의 어떤 읽기·검사 오류도 그 층만 거부

@pytest.mark.parametrize("text", [
    "schema: 1\nunits: ton-mm-s\nnote: 2026-02-30\n",          # 없는 날짜(ValueError)
    "schema: 1\nunits: ton-mm-s\nx: !!int abc\n",              # ValueError
    "schema: 1\nunits: ton-mm-s\nx: !!timestamp foo\n",        # AttributeError
    "schema: 1\nunits: ton-mm-s\nx: !!bool maybe\n",           # KeyError
])
@pytest.mark.parametrize("where", ["user", "team"])
def test_yaml_value_errors_reject_only_that_layer(tmp_path, text, where):
    user, team = tmp_path / "user", tmp_path / "team"
    user.mkdir()
    team.mkdir()
    bad = (user if where == "user" else team) / KF.CATALOG_FILE
    bad.write_text(text, encoding="utf-8")
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user, [str(team)])
    lay = next(x for x in src.layers() if x.layer == where)
    assert lay.catalog is None and lay.read_issues[0].startswith(f"{KF.CATALOG_FILE}: yaml 값 오류")
    svc = _service(src)
    assert svc.family("polymer.emc").param("static_e").limit_layer == "builtin"     # 기본 카탈로그로 동작
    st = next(s for s in svc.layers_status() if s.layer == where)
    assert not st.loaded and st.present and "yaml 값 오류" in st.issues[0]
    line, tip = svc.status_line()
    assert line.endswith("참고값표 오류 — 무시됨)") and "yaml 값 오류" in tip
    errs = svc.validate_file(str(bad), where)                    # 예외가 아니라 오류 목록
    assert errs and "yaml 값 오류" in errs[0]


@pytest.mark.parametrize("body", [
    {"overrides": {"polymer.emc": {"relations_add": 5}}},
    {"families": {"polymer.local_x": {"label_ko": "합성", "aliases": 5}}},
    {"families": {"polymer.local_x": {"label_ko": "합성", "identifiable_by": {"static_e": 5}}}},
])
def test_unexpected_parse_error_rejects_only_that_layer(tmp_path, body):
    user = tmp_path / "user"
    p = _write(user, {"schema": 1, "units": "ton-mm-s", **body})
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert svc.family("polymer.emc") is not None and svc.family("polymer.local_x") is None
    st = svc.layers_status()[-1]
    assert not st.loaded and st.issues[0].startswith("검사 중 오류 TypeError")
    assert svc.validate_file(str(p))[0].startswith("검사 중 오류 TypeError")


def test_unexpected_merge_error_rejects_only_that_layer(tmp_path, monkeypatch):
    from ap_pkg_matfit.domain.knowledge import catalog as C
    user = tmp_path / "user"
    _write(user, _local("user_syn", 2000.0, 120000.0, "합성"))

    def boom(*_a, **_k):
        raise AttributeError("합성 오류")

    monkeypatch.setattr(C, "_apply_override", boom)
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert svc.family("polymer.emc").param("static_e").limit_layer == "builtin"
    st = svc.layers_status()[-1]
    assert not st.loaded and st.issues == ("병합 중 오류 AttributeError: 합성 오류",)


def test_unreadable_team_folder_rejects_only_that_layer(tmp_path, monkeypatch):
    team = tmp_path / "team"
    team.mkdir()
    real = KF.FileKnowledgeSource._local

    def local(self, layer, label, d):
        if layer == "team":
            raise PermissionError(13, "합성 권한 오류")
        return real(self, layer, label, d)

    monkeypatch.setattr(KF.FileKnowledgeSource, "_local", local)
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user", [str(team)])
    t = next(x for x in src.layers() if x.layer == "team")
    assert t.catalog is None and t.read_issues[0].startswith("읽기 오류 PermissionError")
    assert _service(src).family("polymer.emc") is not None


def test_builtin_unexpected_parse_error_is_internal(tmp_path):
    bdir = tmp_path / "builtin"
    bdir.mkdir()
    d = yaml.safe_load((KF.builtin_knowledge_dir() / KF.BUILTIN_CATALOG).read_text(encoding="utf-8"))
    d["families"]["polymer.emc"]["aliases"] = 5
    (bdir / KF.BUILTIN_CATALOG).write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    (bdir / KF.BUILTIN_SOURCES).write_text(
        (KF.builtin_knowledge_dir() / KF.BUILTIN_SOURCES).read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        _service(KF.FileKnowledgeSource(bdir, tmp_path / "user")).catalog()
    assert e.value.code.value == "INTERNAL"


def test_local_ratio_to_without_reason_cannot_turn_unphysical_into_caution(tmp_path):
    """검증 재현: 사용자 층이 이유·출처 없이 `metal.copper.sigma_y`를 tens_strain 비로 바꾸면 10 MPa(한계 34.5 밖)가
    10 / 0.2 = 50(한계 안·범위 밖 = 주의)으로 판정되던 것 — 층 전체를 거부하고 비물리 그대로."""
    from ap_pkg_matfit.domain.knowledge.plausibility import Grade
    user = tmp_path / "user"
    vals = {"cu.sigma_y": 10.0, "cu.tens_strain": 0.2}
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert svc.check_values({"cu": "metal.copper"}, vals).worst == Grade.UNPHYSICAL
    _write(user, {"schema": 1, "units": "ton-mm-s",
                  "overrides": {"metal.copper": {"params": {"sigma_y": {"ratio_to": "tens_strain"}}}}})
    v = svc.check_values({"cu": "metal.copper"}, vals)
    assert v.worst == Grade.UNPHYSICAL
    f = next(x for x in v.findings if x.key == "cu.sigma_y" and x.rule == "limit")
    assert f.limit_layer == "builtin" and f.ratio_to == ""
    st = svc.layers_status()[-1]
    assert not st.loaded and any("ratio_to" in m and "reason" in m for m in st.issues)
    assert any("ratio_to" in m and "src" in m for m in st.issues)
    assert svc.status_line()[0].endswith("(내 참고값표 오류 — 무시됨)")


# ---------------------------------------------------------------- 재검증 D1 잔여: 거대 정수 year, NUL 팀 경로

_HUGE_YEAR = "0x" + "f" * 3700          # yaml 정수(10진 4300자리 넘음) — 예전엔 병합 끝 지문 계산이 ValueError


@pytest.mark.parametrize("where", ["user", "team"])
def test_huge_int_year_rejects_only_that_layer(tmp_path, where):
    user, team = tmp_path / "user", tmp_path / "team"
    user.mkdir()
    team.mkdir()
    pre = "local" if where == "user" else "team"
    p = (user if where == "user" else team) / KF.CATALOG_FILE
    p.write_text("schema: 1\nunits: ton-mm-s\nsources:\n"
                 f"  s_u: {{kind: internal_test, note: x, year: {_HUGE_YEAR}}}\n"
                 f"families:\n  polymer.{pre}_x: {{label_ko: 합성, aliases: [syn_{pre}_x]}}\n", encoding="utf-8")
    base = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "none")).catalog().fingerprint
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user, [str(team)]))
    cat = svc.catalog()                                              # 예외 없음
    assert cat.fingerprint == base and cat.family(f"polymer.{pre}_x") is None
    st = next(s for s in svc.layers_status() if s.layer == where)
    assert not st.loaded and st.present and any("year는 1900~2100 정수" in m for m in st.issues)
    assert svc.status_line()[0].endswith("참고값표 오류 — 무시됨)")
    errs = svc.validate_file(str(p), where)
    assert errs and "year는 1900~2100 정수" in errs[0]


def test_builtin_huge_int_year_is_internal(tmp_path):
    bdir = tmp_path / "builtin"
    bdir.mkdir()
    (bdir / KF.BUILTIN_CATALOG).write_text(
        (KF.builtin_knowledge_dir() / KF.BUILTIN_CATALOG).read_text(encoding="utf-8"), encoding="utf-8")
    src = yaml.safe_load((KF.builtin_knowledge_dir() / KF.BUILTIN_SOURCES).read_text(encoding="utf-8"))
    src["sources"][sorted(src["sources"])[0]]["year"] = "HUGE_YEAR_HERE"
    text = yaml.safe_dump(src, allow_unicode=True, sort_keys=False)
    assert text.count("HUGE_YEAR_HERE") == 1
    (bdir / KF.BUILTIN_SOURCES).write_text(text.replace("HUGE_YEAR_HERE", _HUGE_YEAR), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        _service(KF.FileKnowledgeSource(bdir, tmp_path / "user")).catalog()
    assert e.value.code.value == "INTERNAL" and "year는 1900~2100 정수" in e.value.message


@pytest.mark.parametrize("bad", [
    pytest.param("{team}\x00x", id="nul"),
    # Windows 파일 이름은 UTF-16이라 짝 없는 서로게이트도 경로로 쓸 수 있다(os.fsencode가 surrogatepass) → POSIX 전용
    pytest.param("/syn/\ud800", id="unencodable",
                 marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows에서는 인코딩할 수 있는 경로")),
])
def test_invalid_team_path_string_is_unreadable_layer_only(tmp_path, bad):
    team = tmp_path / "team"
    _write(team, _local("team_syn", 2000.0, 120000.0, "합성 팀"))
    raw = bad.format(team=team)
    src = KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), tmp_path / "user", [raw, str(team)])
    assert isinstance(src.stamp(), str)                              # 예전: ValueError(embedded null byte)
    lays = [x for x in src.layers() if x.layer == "team"]
    assert lays[0].catalog is None and lays[0].read_issues[0].startswith("읽을 수 없는 경로(")
    assert lays[1].catalog is not None and lays[1].read_issues == ()
    svc = _service(src)
    assert svc.family("polymer.emc").param("static_e").limit_layer == "team"      # 다른 팀 층은 그대로 쓴다
    st = svc.layers_status()
    assert [(s.label, s.loaded) for s in st if s.layer == "team"] == [("팀 1", False), ("팀 2", True)]
    line, tip = svc.status_line()
    assert line.endswith("+ 팀 1 (팀 참고값표 오류 — 무시됨)") and "팀 1: 읽을 수 없는 경로(" in tip
