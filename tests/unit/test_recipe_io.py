from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import YamlJsonRecipeReader, load_recipe_text

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "recipes" / "standard_2stage.yaml"


def _text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_architecture_example_validates_unchanged():
    spec = load_recipe_text(_text(), "yaml")
    assert spec.id == "standard_2stage" and spec.revision == 1 and spec.seed == 7
    assert [s.id for s in spec.stages] == ["static_fit", "impact_fit"]
    s1, s2 = spec.stages
    assert s1.outputs == (("lock", "static_properties"),) and s1.lock_from is None
    assert s2.lock_from == "static_fit.static_properties"
    assert s1.optimizer.max_evaluations == 30 and s1.optimizer.batch_size is None
    assert s1.gate.policy == "stop" and s1.gate.profile == "bending_qualification_v1"
    assert spec.validation is not None and spec.validation.required_for_release
    assert spec.publish.outputs == ("html", "csv", "lsdyna_mat")


def test_json_equivalent_gives_same_spec():
    data = yaml.safe_load(_text())
    assert load_recipe_text(json.dumps(data), "json") == load_recipe_text(_text(), "yaml")


def test_reader_returns_source_hash(tmp_path):
    (tmp_path / "r.yaml").write_bytes(FIXTURE.read_bytes())
    spec, sha = YamlJsonRecipeReader(LocalProjectFiles(tmp_path)).read("r.yaml")
    import hashlib
    assert sha == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert spec.id == "standard_2stage"


def _reject(data):
    with pytest.raises(MatfitError) as e:
        load_recipe_text(json.dumps(data), "json")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert e.value.issues
    return e.value


def test_unknown_keys_rejected():
    base = yaml.safe_load(_text())
    for path in ([], ["stages", 0], ["stages", 0, "optimizer"], ["project_inputs"], ["publish"]):
        d = copy.deepcopy(base)
        node = d
        for p in path:
            node = node[p]
        node["surprise"] = 1
        _reject(d)


def test_bad_policy_and_empty_stages_rejected():
    d = yaml.safe_load(_text())
    d["stages"][0]["gate"]["policy"] = "maybe"
    _reject(d)
    d = yaml.safe_load(_text())
    d["stages"] = []
    _reject(d)
    d = yaml.safe_load(_text())
    d["schema_version"] = 2
    _reject(d)
    d = yaml.safe_load(_text())
    d["stages"][1]["lock_from"] = "Not A Ref"
    _reject(d)
    d = yaml.safe_load(_text())
    d["publish"]["outputs"] = ["pdf"]
    _reject(d)


def test_project_lock_ref_pattern_accepted():
    d = yaml.safe_load(_text())
    d["stages"][1]["lock_from"] = "project:locks/a.json#sha256=" + "a" * 64
    assert load_recipe_text(json.dumps(d), "json").stages[1].lock_from.startswith("project:")


def test_default_approval_mode_manual():
    d = yaml.safe_load(_text())
    del d["publish"]
    spec = load_recipe_text(json.dumps(d), "json")
    assert spec.publish.approval_mode == "manual"
    d["publish"] = {"outputs": ["html"]}
    assert load_recipe_text(json.dumps(d), "json").publish.approval_mode == "manual"
