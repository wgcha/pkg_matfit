"""단계 16 '변경 전 골든'(계약 stage16-blocks §7.1): 블록 없는 PKG의 굽힘 덱·메쉬·Mock·해시·프로젝트 JSON 지문.

블록 기능을 넣기 전 코드(main e9ca58c)로 만든 값을 `legacy_bend_decks.json`에 두고, 그 뒤 코드가 같은 값을 내는지
`tests/unit/test_legacy_goldens.py`가 본다. 다시 만들려면(의도한 변경일 때만):

    python -m tests.fixtures.legacy_bend      # 저장소 루트에서

덱은 GPU Dyna용이다: 예전 카드를 그대로 쓴다. LS-DYNA 굽힘 덱은 카드가 달라졌고(계약 bend-deck-elements)
`tests/unit/test_bend_deck_elements.py`가 본다.
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
import tempfile
from pathlib import Path

import numpy as np

GOLDEN_PATH = Path(__file__).resolve().parent / "legacy_bend_decks.json"

RADII = (None, 0.1, 0.05)                    # None = 프로필 기본 R
MATERIALS = ("rigid", "steel", "aluminum")   # 받침·압자 같은 재질
ORIENTATIONS = ("front", "rear")
BEND_LINES = ("along_width", "along_length")


def _pkgs():
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    return {
        # along_length에서도 span 10이 들어가도록 폭 12
        "wide": PackageSpec("pkg1", 14.0, 12.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))),
        "small": PackageSpec("pkg1", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))),
        # 비접합 경계(인터페이스 세트)가 있는 3층
        "unbonded3": PackageSpec("pkg3", 14.0, 4.0, (Layer("die", 0.2, "die"), Layer("daf", 0.12, "emc", False),
                                                     Layer("emc", 0.3, "emc", True))),
    }


def configs() -> dict[str, dict]:
    """설정 이름 → 케이스 인자. 이름은 골든 JSON 키다."""
    out: dict[str, dict] = {}
    for r in RADII:
        for mat in MATERIALS:
            for ori in ORIENTATIONS:
                for line in BEND_LINES:
                    name = f"3pt_R{'def' if r is None else r}_{mat}_{ori}_{line}"
                    out[name] = dict(test="bending.3point@1", pkg="wide", r=r, mat=mat, ori=ori, line=line)
    out["4pt_default_front"] = dict(test="bending.4point@1", pkg="wide", r=None, mat="rigid", ori="front",
                                    line="along_width")
    out["4pt_default_rear_small"] = dict(test="bending.4point@1", pkg="small", r=None, mat="rigid", ori="rear",
                                         line="along_width")
    out["3pt_small_default_front"] = dict(test="bending.3point@1", pkg="small", r=None, mat="rigid", ori="front",
                                          line="along_width")
    out["3pt_offset_steel_rear"] = dict(test="bending.3point@1", pkg="wide", r=0.1, mat="steel", ori="rear",
                                        line="along_width", offset=1.5)
    out["3pt_unbonded3_front"] = dict(test="bending.3point@1", pkg="unbonded3", r=None, mat="rigid", ori="front",
                                      line="along_width")
    out["3pt_unbonded3_rear_alu"] = dict(test="bending.3point@1", pkg="unbonded3", r=0.05, mat="aluminum",
                                         ori="rear", line="along_width")
    return out


def sim_case(cfg: dict):
    from ap_pkg_matfit.application.ports import CardContext, SimulationCase
    from ap_pkg_matfit.domain import units as U
    from ap_pkg_matfit.domain.geometry import build_geometry
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.domain.mesh import MeshSpec, mesh_hexa
    from ap_pkg_matfit.domain.specimens import CaseSpec
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
    from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
    from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending

    four = cfg["test"] == "bending.4point@1"
    prof = "jig.4pt.std@1" if four else "jig.3pt.std@1"
    over = () if cfg["r"] is None else (("punch_radius_mm", cfg["r"]), ("support_radius_mm", cfg["r"]))
    kw = {} if four else dict(bend_line=cfg["line"], span_offset_mm=cfg.get("offset", 0.0),
                              support_material=cfg["mat"], punch_material=cfg["mat"])
    case = CaseSpec("c1", "s1", cfg["test"], prof, cfg["ori"], None, "fit",
                    (("end_time", 0.01), ("velocity", 100.0)), jig_overrides=over, **kw)
    setup = (FourPointBending() if four else ThreePointBending()).setup(case)
    pkg = _pkgs()[cfg["pkg"]]
    geo = build_geometry(pkg, setup)
    mesh = mesh_hexa(geo, MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0, max_size_z_mm=0.1))
    base = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "die.sigma_y": 500.0,
            "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4, "emc.tens_strain": 0.03}
    state = PlasticErosion().resolve(ParameterSet.of(base))
    ctx = CardContext(solver_ref="lsdyna@1", unit_system=U.REQUIRED_UNIT_SYSTEM, mid_map=(("die", 1), ("emc", 2)))
    return SimulationCase("job.c1", case, setup, geo, mesh, state, ctx)


def rounded_mesh_digest(mesh) -> str:
    """플랫폼마다 sin·cos 마지막 비트가 다를 수 있어 좌표를 1e-9 mm로 반올림한 지문(정수 배열·세트는 그대로)."""
    from ap_pkg_matfit.domain.hashing import canonical_json
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(np.round(np.asarray(mesh.nodes), 9) + 0.0, dtype="<f8").tobytes())
    for arr in (mesh.node_ids, mesh.elements, mesh.element_ids, mesh.element_part_ids):
        h.update(np.ascontiguousarray(arr, dtype="<i8").tobytes())
    h.update(canonical_json({"parts": mesh.parts, "segment_sets": mesh.segment_sets,
                             "node_sets": mesh.node_sets}))
    return h.hexdigest()


def checks_digest(mesh) -> list[str]:
    """검사 결과 목록 "이름|통과|값|한도|상세": 값은 1e-9 단위로 반올림(부동소수 잡음 제거)."""
    def val(v: float | None) -> str:
        return "None" if v is None else repr(round(float(v), 9) + 0.0)
    return [f"{c.name}|{c.passed}|{val(c.value)}|{c.limit}|{c.detail}" for c in mesh.checks]


def deck_digest(cfg: dict, workdir: Path) -> dict:
    from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes, to_jsonable
    from ap_pkg_matfit.domain.refs import WorkspaceRef
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
    from ap_pkg_matfit.infrastructure.solvers.mock import mock_response

    case = sim_case(cfg)
    deck = LsDynaDeckBuilder(LocalProjectFiles(workdir), Mat024ErosionEncoder(), gpu=True).build(
        case, case.setup.output_request, WorkspaceRef("d"))
    model = (workdir / deck.includes[0].path).read_bytes()
    curves = [(n, xk, [float(f"{v:.12g}") for v in x], [float(f"{v:.12g}") for v in y])
              for n, xk, x, y in mock_response(case).curves]
    return {
        "model_k_sha256": sha256_bytes(model),
        "mesh_fingerprint": case.mesh.fingerprint(),
        "mesh_rounded": rounded_mesh_digest(case.mesh),
        "checks": checks_digest(case.mesh),
        "output_mapping": content_hash(to_jsonable(deck.output_mapping)),
        "mock_curves": content_hash(curves),
    }


def package_hashes() -> dict[str, str]:
    from ap_pkg_matfit.application.project_templates import CHIT_PACKAGE, list_templates
    from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
    from ap_pkg_matfit.domain.hashing import content_hash
    out = {}
    for k, p in _pkgs().items():
        out[f"geometry_hash.{k}"] = package_geometry_hash(p)
        out[f"content_hash.{k}"] = content_hash(p)
    out["geometry_hash.chit_package"] = package_geometry_hash(CHIT_PACKAGE)
    for t in list_templates():
        if t.package.tape is not None or t.package.frame is not None or t.package.compression is not None:
            continue                               # 테이프 시편(단계 27c·28)·압축 시편(단계 29)은 옛 PKG 형상 골든에 없다
        out[f"geometry_hash.template.{t.template_id}"] = package_geometry_hash(t.package)
    return out


def template_project_json(root: Path, template_id: str = "bending_3point") -> bytes:
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from tests.fixtures.make_project import FakeClock, Sleeper
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test", links=app.recipe_links)
    # 읽고 다시 쓰기(역직렬화 → 직렬화)도 같은 바이트여야 한다
    app.project_service.save(app.project_service.load())
    return (root / "project.json").read_bytes()


def v1_view(raw: bytes) -> bytes:
    """schema 2 템플릿 project.json → v1 모양(schema_version 1, 케이스 condition_id 삭제)의 canonical 바이트(단계 18 D3
    §1.4): v2 템플릿이 v1 템플릿과 schema·condition_id만 다르다는 것을 레거시 골든으로 보인다."""
    import json

    from ap_pkg_matfit.domain.hashing import canonical_json
    data = json.loads(raw)
    data["schema_version"] = 1
    for c in data.get("cases", []):
        c.pop("condition_id", None)
    return canonical_json(data) + b"\n"


def environment() -> dict[str, str]:
    return {"system": platform.system(), "machine": platform.machine(), "numpy": np.__version__}


def generate() -> dict:
    out: dict = {"_comment": "stage16 §7.1 변경 전 골든(main e9ca58c). tests/fixtures/legacy_bend.py로 만든다.",
                 "_environment": environment(), "decks": {}}
    with tempfile.TemporaryDirectory() as d:
        for name, cfg in configs().items():
            wd = Path(d) / name
            wd.mkdir()
            out["decks"][name] = deck_digest(cfg, wd)
        out["packages"] = package_hashes()
        out["project_json_sha256"] = hashlib.sha256(template_project_json(Path(d) / "proj")).hexdigest()
    return out


if __name__ == "__main__":
    data = generate()
    GOLDEN_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(data['decks'])} decks → {GOLDEN_PATH}", file=sys.stderr)
