from __future__ import annotations

import hashlib
import json

import pytest

from ap_pkg_matfit.application.ports import CardMeta, MaterialQuery
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import ArtifactRef, RunId
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.material_sources.local_library import LocalMaterialLibrary
from tests.fixtures.cards import EMC, card_text, registry, write_card_folder


@pytest.fixture
def lib(tmp_path):
    return LocalMaterialLibrary(LocalProjectFiles(tmp_path / "proj"), registry())


def _meta(**kw) -> CardMeta:
    args = dict(name="EMC A", model_ref="plastic_erosion@1", materials=(("emc", 1),),
                unit_system="ton-mm-s-N-MPa")
    args.update(kw)
    return CardMeta(**args)


def _src(tmp_path, text: str, name: str = "emc_a.k") -> ArtifactRef:
    p = tmp_path / "downloads" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")
    return ArtifactRef("src", str(p), "material_card_source", 1, "")


def test_import_card_layout_id_and_parameters(lib, tmp_path):
    text = card_text(EMC)
    rec = lib.import_card(_src(tmp_path, text), _meta())
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert rec.card_id == "mc-" + sha[:12]
    d = tmp_path / "proj" / "library" / "materials" / rec.card_id
    assert (d / "card.k").read_bytes() == text.encode("utf-8")           # 원본 바이트 보존
    assert rec.card.path == f"library/materials/{rec.card_id}/card.k" and rec.card.sha256 == sha
    meta = json.loads((d / "meta.json").read_bytes())
    assert meta["card_id"] == rec.card_id and meta["source"] == "local" and meta["source_ref"] == "emc_a.k"
    assert rec.parameters is not None
    got = rec.parameters.as_dict()
    for k, v in EMC.items():
        assert got[k] == pytest.approx(v, rel=1e-4)
    assert f"source_sha256:{sha}" in rec.validation_history
    assert lib.get(rec.card_id) == rec


def test_reimport_is_idempotent(lib, tmp_path):
    text = card_text(EMC)
    a = lib.import_card(_src(tmp_path, text), _meta())
    b = lib.import_card(_src(tmp_path, text, "copy.k"), _meta(name="다른 이름"))
    assert a == b and len(lib.list(MaterialQuery())) == 1


def test_import_folder_card_and_meta(lib, tmp_path):
    folder = write_card_folder(tmp_path / "dl" / "emc_b", card_text({**EMC, "emc.static_e": 2.5e4}),
                               name="EMC B", materials={"emc": 1})
    rec = lib.import_folder(str(folder))
    assert rec.name == "EMC B" and rec.parameters.get("emc.static_e") == pytest.approx(2.5e4)
    assert rec.materials == (("emc", 1),)


def test_unit_system_mismatch_rejected(lib, tmp_path):
    with pytest.raises(MatfitError) as e:
        lib.import_card(_src(tmp_path, card_text(EMC)), _meta(unit_system="kg-m-s-N-Pa"))
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_unknown_model_not_found(lib, tmp_path):
    with pytest.raises(MatfitError) as e:
        lib.import_card(_src(tmp_path, card_text(EMC)), _meta(model_ref="johnson_cook@1"))
    assert e.value.code == ErrorCode.NOT_FOUND


@pytest.mark.parametrize("text, why", [
    ("*KEYWORD\n*MAT_JOHNSON_COOK\n         1   2.0e-9\n*END\n", "지원하지 않는 키워드"),
    ("*KEYWORD\n*END\n", "재료 키워드가 없다"),
])
def test_undecodable_card_registered_without_parameters(lib, tmp_path, text, why):
    rec = lib.import_card(_src(tmp_path, text), _meta())
    assert rec.parameters is None
    assert any(h.startswith("decode_failed") and why in h for h in rec.validation_history)


def test_mid_mismatch_is_decode_failure(lib, tmp_path):
    rec = lib.import_card(_src(tmp_path, card_text(EMC)), _meta(materials=(("emc", 7),)))
    assert rec.parameters is None and any("MID" in h for h in rec.validation_history)


def test_plain_mat001_keyword_alias_decodes(lib, tmp_path):
    """사용자 카드 `*MAT_001`(제목 없음)도 키워드 파싱으로 판독."""
    text = ("*KEYWORD\n*MAT_001\n$#     mid        ro         e        pr\n"
            "         3    2.0e-9   21000.0       0.3       0.0       0.0       0.0\n*END\n")
    rec = lib.import_card(_src(tmp_path, text), _meta(materials=(("emc", 3),)))
    assert rec.parameters is not None and rec.parameters.get("emc.static_e") == pytest.approx(21000.0)


def test_list_filters(lib, tmp_path):
    a = lib.import_card(_src(tmp_path, card_text(EMC)), _meta(name="EMC alpha"))
    b = lib.import_folder(str(write_card_folder(tmp_path / "mx", card_text({**EMC, "emc.static_e": 3e4}),
                                                name="Beta", materials={"emc": 1}, source="matnexus")))
    assert [r.card_id for r in lib.list(MaterialQuery())] == sorted([a.card_id, b.card_id])
    assert [r.card_id for r in lib.list(MaterialQuery(source="matnexus"))] == [b.card_id]
    assert [r.card_id for r in lib.list(MaterialQuery(text="ALPHA"))] == [a.card_id]
    assert [r.card_id for r in lib.list(MaterialQuery(text=b.card_id))] == [b.card_id]
    assert lib.list(MaterialQuery(model_ref="other@1")) == []


def test_register_approved_without_approval_denied(lib):
    with pytest.raises(MatfitError) as e:
        lib.register_approved(RunId("run-20261208T090000Z-abcdef"))
    assert e.value.code == ErrorCode.APPROVAL_DENIED


def test_get_unknown_not_found(lib):
    with pytest.raises(MatfitError) as e:
        lib.get("mc-000000000000")
    assert e.value.code == ErrorCode.NOT_FOUND


@pytest.mark.parametrize("rel", ["../outside.k", "downloads/../../outside.k", "C:outside.k", ""])
def test_relative_source_cannot_escape_project(lib, tmp_path, rel):
    """상대 경로 임포트는 프로젝트 안만('..'·드라이브 상대 차단). 절대 경로(내려받은 위치)는 허용."""
    (tmp_path / "outside.k").write_text(card_text(EMC), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        lib.import_card(ArtifactRef("src", rel, "material_card_source", 1, ""), _meta())
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        lib.import_folder("../dl")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert not (tmp_path / "proj" / "library").exists()


def test_absolute_source_outside_project_is_copied_and_hash_checked(lib, tmp_path):
    src = _src(tmp_path, card_text(EMC))           # 프로젝트(tmp_path/proj) 밖 절대 경로
    data = (tmp_path / "downloads" / "emc_a.k").read_bytes()
    with pytest.raises(MatfitError) as e:
        lib.import_card(ArtifactRef("src", src.path, "material_card_source", 1, "0" * 64), _meta())
    assert e.value.code == ErrorCode.HASH_MISMATCH
    rec = lib.import_card(ArtifactRef("src", src.path, "material_card_source", 1, hashlib.sha256(data).hexdigest()),
                          _meta())
    (tmp_path / "downloads" / "emc_a.k").unlink()   # 원본이 사라져도 라이브러리 사본은 그대로
    assert (tmp_path / "proj" / rec.card.path).read_bytes() == data
    assert lib.get(rec.card_id).card.sha256 == hashlib.sha256(data).hexdigest()


def test_same_mid_in_different_cards_maps_to_own_material(lib, tmp_path):
    """카드 MID는 카드 안에서만 의미(meta.materials로 재료 키 대조). 두 카드가 모두 MID 1이어도 충돌 없음."""
    die = {"die.rho": 2.3e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "die.tens_strain": 0.01}
    a = lib.import_card(_src(tmp_path, card_text(EMC), "emc.k"), _meta())
    b = lib.import_card(_src(tmp_path, card_text(die, {"die": 1}), "die.k"), _meta(name="DIE",
                                                                                   materials=(("die", 1),)))
    assert a.materials == (("emc", 1),) and b.materials == (("die", 1),)
    assert set(a.parameters.as_dict()) == set(EMC) and set(b.parameters.as_dict()) == set(die)
