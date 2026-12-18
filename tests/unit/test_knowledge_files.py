"""단계 22 K1 카탈로그 파일 층(§3.1): 기본·팀·사용자 층 읽기, 팀 폴더 규칙, 크기 상한, 별칭 쓰기, 설정 읽기.

값은 모두 합성(사용자·팀 층의 한계는 기본 카탈로그 한계를 넓히기만 한다)."""
from __future__ import annotations

import json
import os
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
    assert svc.status_line()[0] == "카탈로그 값은 상온 기준입니다 · 카탈로그: 기본"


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
    assert svc.status_line()[0] == "카탈로그 값은 상온 기준입니다 · 카탈로그: 기본 + 팀 1 + 사용자"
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
    assert "팀 카탈로그 오류" in text and "relative/team" in tip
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
    assert text.endswith("(사용자 카탈로그 오류 — 무시됨)") and tip.startswith("사용자:")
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


def test_bad_alias_file_drops_aliases_only(tmp_path):
    user = tmp_path / "user"
    _write(user, _local("user_syn", 2000.0, 120000.0, "합성"))
    (user / KF.ALIASES_FILE).write_text("schema: 7\naliases: []\n", encoding="utf-8")
    svc = _service(KF.FileKnowledgeSource(KF.builtin_knowledge_dir(), user))
    assert svc.aliases() == {}
    assert svc.family("polymer.emc").param("static_e").limit_layer == "user"
    assert any("별칭 파일" in m for m in svc.layers_status()[-1].issues)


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
