"""테이프 고속 시험(듀폰 지그) LS-DYNA 덱(계약 stage28-tape-impact §7, stage30-tape-shear §5): `rig_fixed.k`·`model.k`(확정본) +
`case.k`(케이스) + `material.k`(후보).

지그 판을 눕히는 노멀과 세우는 전단이 함께 쓴다. 다른 것은 제목, 확정본의 폴더와 자료형, 접촉하는 면의 이름이고 `_Side` 한 줄에 모은다.

- `model.k`는 시험 레시피와 재료 번호에만 의존해 잡끼리 나눠 쓴다. 절점·요소·단면·아워글래스·파트, 받침과 지그 판의 재료,
  세그먼트 세트, 센서 단면, 이력 절점, 접촉이 들어간다. 테이프와 창판의 카드는 `material.k`에만 있다.
- 번호: 파트 ids.part + 0 ~ 5(`dupont_mesh.PARTS`), 시험 조건 재료 ids.mid + 100 ~ 103, 접촉 ids.contact + 0 ~ 3(`K_*`).
- 세트의 첫째(ssid)는 요소가 더 잘거나 부딪쳐 가는 쪽이다. 팁이 첫째인 것은 소형충격과 같다.
- 이력 절점 = 팁 하나와 테이프 네 띠마다 (창판, 지그 판). 결과 읽기는 팁만 쓰고 나머지는 확인 도구(`tape_impact_decks`)가 쓴다.
- 전단의 팁 ↔ 지그 판, 떨어진 창판 ↔ 스테이지에는 접촉을 넣지 않는다(팁이 지그에 닿을 하중은 실행 전 경고가 알린다).

카드는 소형충격(`chit_deck`)과 테이프 정적(`tape_deck`)의 것이고 이 파일에만 있는 키워드는 없다. 실제 LS-DYNA로 확인할 점은 계약
§7의 ① ~ ⑤에 있다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.ports import DeckRef, MaterialEncoder, OutputMapping, SimulationCase
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_mesh import MID_FIXTURE_OFFSET, PARTS, SET_RIG_MOUNT, SET_SENSOR_PARTS
from ap_pkg_matfit.domain.dupont_shear_spec import TapeShearRecipe
from ap_pkg_matfit.domain.dupont_spec import TapeImpactRecipe
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes
from ap_pkg_matfit.domain.mesh import MeshResult
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.tests import OutputRequest

from ...files.project_files import LocalProjectFiles
from . import rig_deck
from .chit_deck import (
    _RUN_JOB_RE, CASE_FILE, MAIN_FILE, MATERIAL_FILE, META_FILE, MODEL_FILE, RIG_FILE, _check_ids, _main_text,
)
from .raw_cards import check_curve_ids
from .rig_deck import _check_lines, _contact, _hdr, _part_list, _row, _shared
from .tape_deck import ELFORM_COHESIVE, ELFORM_SOLID, _mesh_lines

K_MOUNT, K_SEAT, K_TIP, K_PANEL = range(4)     # 접촉 ID = ids.contact + k
HOURGLASS = (6, 1.0)                           # ihq, qm: 지그 판과 창판의 휨(테이프 정적의 팔과 같은 값)


@dataclass(frozen=True, slots=True)
class _Side:
    """시험 방향마다 다른 것. 면은 접촉 카드의 (첫째, 둘째) 세트 이름이다."""
    title: str
    recipes_dir: str
    recipe_type: type[TapeImpactRecipe]
    seat: tuple[str, str]                      # k1 지그 판 ↔ 받침
    tip: tuple[str, str]                       # k2 팁 ↔ 창판
    panel: tuple[str, str]                     # k3 창판 ↔ 지그 판


NORMAL = _Side("tape impact", "tape_impact_recipes", TapeImpactRecipe,
               ("plate_seat", "support_top"), ("tip_front", "panel_top"), ("panel_top", "plate_bottom"))
SHEAR = _Side("tape shear", "tape_shear_recipes", TapeShearRecipe,
              ("plate_seat", "support_front"), ("tip_front", "panel_edge"), ("panel_back", "plate_front"))


def _side(recipe: TapeImpactRecipe) -> _Side:
    return SHEAR if isinstance(recipe, TapeShearRecipe) else NORMAL


def _part_ids(mesh: MeshResult) -> dict[str, int]:
    if [p.name for p in mesh.parts] != [name for name, _role in PARTS]:
        raise MatfitError(ErrorCode.INVALID_INPUT, "테이프 고속 시험의 메쉬가 아닙니다 — 시험 레시피를 다시 확정하세요")
    return {p.name: p.part_id for p in mesh.parts}


def _own_mids(recipe: TapeImpactRecipe) -> dict[str, int]:
    """시험 조건 재료(받침 둘·지그 판·팁)의 번호."""
    names = [name for name, role in PARTS if role != "layer"]
    return {name: recipe.ids.mid + MID_FIXTURE_OFFSET + k for k, name in enumerate(names)}


# ---------------------------------------------------------------- model.k

def _part_lines(recipe: TapeImpactRecipe, mesh: MeshResult, mid_map: tuple[tuple[str, int], ...]) -> list[str]:
    """단면·아워글래스·파트와 받침·지그 판의 재료(팁은 질량을 알아야 해서 case.k)."""
    pids, own, layers = _part_ids(mesh), _own_mids(recipe), dict(mid_map)
    missing = sorted({str(p.material) for p in mesh.parts if p.role == "layer"} - set(layers))
    if missing:
        raise MatfitError(ErrorCode.CARD_INVALID, f"재료 번호(MID)가 없는 재료가 있습니다: {', '.join(missing)}")
    solid = recipe.ids.secid
    hgid = recipe.ids.mid + MID_FIXTURE_OFFSET         # 팁의 아워글래스 카드(번호 = 팁 재료 번호)와 겹치지 않는다
    soft = rig_deck.tip_elastic(recipe.spec.tip.material)
    hourglass = {"jig_plate": hgid, "panel": hgid, "tip": own["tip"] if soft is not None and soft[2] else 0}
    out = ["*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((solid, ELFORM_SOLID, 0)),
           _row((solid + 1, ELFORM_COHESIVE, 0)),
           "*HOURGLASS", _hdr(("hgid", "ihq", "qm", "ibq", "q1", "q2", "qb/vdc", "qw")),
           _row((hgid, *HOURGLASS, 0, 1.5, 0.06, 0.1, 0.1)), "*PART"]
    for p in mesh.parts:
        out += ["$# title", p.name, _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid")),
                _row((pids[p.name], solid + 1 if p.name == "tape" else solid,
                      layers[str(p.material)] if p.role == "layer" else own[p.name], 0, hourglass.get(p.name, 0), 0, 0, 0))]
    support = recipe.spec.supports.material
    for name, m in (("support_left", support), ("support_right", support), ("jig_plate", recipe.spec.jig_plate.material)):
        out += ["*MAT_ELASTIC_TITLE", f"matfit_{name}", _hdr(("mid", "ro", "e", "pr", "da", "db", "k")),
                _row((own[name], m.rho, m.e_mpa, m.nu, 0.0, 0.0, 0.0))]
    return out


def _contact_lines(recipe: TapeImpactRecipe, mesh: MeshResult) -> list[str]:
    ids, c, side = recipe.ids, recipe.spec.contacts, _side(recipe)
    tied, auto = "*CONTACT_TIED_SURFACE_TO_SURFACE_ID", "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID"
    friction = (c.friction, c.friction_dynamic, c.friction_decay)
    sid = {s.name: s.set_id for s in mesh.segment_sets}

    def faces(kw: str, k: int, title: str, pair: tuple[str, str]) -> list[str]:
        return _contact(kw, ids.contact + k, title, sid[pair[0]], sid[pair[1]], 0, 0, *(friction if kw == auto else ()))

    return [*_contact(tied, ids.contact + K_MOUNT, "matfit_support_mount", sid["support_bottom"], ids.set + SET_RIG_MOUNT, 0, 2),
            *faces(tied if c.board == "tied" else auto, K_SEAT, "matfit_plate_support", side.seat),
            *faces(auto, K_TIP, "matfit_tip_target", side.tip),
            *faces(auto, K_PANEL, "matfit_panel_plate", side.panel)]


def _history_nodes(mesh: MeshResult) -> list[int]:
    """팁 하나, 이어서 테이프 네 띠마다 (창판, 지그 판)."""
    sets = {s.name: s.node_ids.tolist() for s in mesh.node_sets}
    return [*sets["tip_history"], *sets["tape_pairs"]]


def model_text(recipe: TapeImpactRecipe, mesh: MeshResult, mid_map: tuple[tuple[str, int], ...]) -> str:
    """받침·지그 판·창판·테이프·팁의 `model.k`. `mid_map` = 창판·테이프 재료의 번호."""
    _check_ids(mesh)
    out = ["*KEYWORD", f"$ matfit {_side(recipe).title} model: generated parts (recipe only)", *_mesh_lines(mesh),
           *_part_lines(recipe, mesh, mid_map),
           *_part_list(recipe.ids.set + SET_RIG_MOUNT, "rig_mount", [recipe.rig.interface.mount_pid])]
    for s in mesh.segment_sets:
        out += ["*SET_SEGMENT", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
                _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(("n1", "n2", "n3", "n4"))]
        out += [_row(quad) for quad in np.asarray(s.segments).tolist()]
    out += rig_deck._sensor_section(recipe.rig, recipe.rig_parts, recipe.ids.set + SET_SENSOR_PARTS)
    nodes = _history_nodes(mesh)
    out += ["*DATABASE_HISTORY_NODE", _hdr(tuple(f"id{i}" for i in range(1, 9))),
            *(_row(nodes[i:i + 8]) for i in range(0, len(nodes), 8)), *_contact_lines(recipe, mesh), "*END"]
    _check_lines(out, "model.k")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- case.k와 결과 채널

def case_text(case: SimulationCase, recipe: TapeImpactRecipe, request: OutputRequest, dt2ms: float | None = None) -> str:
    """종료 시간·출력 간격·팁 재료(밀도 = 질량/부피)·초기 속도. `dt2ms`는 시험기 파일에 `*CONTROL_TIMESTEP`이 없을 때만 준다."""
    return rig_deck.case_text(case, recipe.rig, recipe.spec.tip.material, request, dt2ms,
                              title=f"matfit {_side(recipe).title} case", tip_pid=_part_ids(case.mesh)["tip"], tip_mid=_own_mids(recipe)["tip"])


def output_mapping(case: SimulationCase, recipe: TapeImpactRecipe) -> OutputMapping:
    """센서 힘과 팁 이동. 채널 이름은 소형충격과 같다."""
    return rig_deck.output_mapping(recipe.rig, recipe.rig_parts, recipe.spec.tip.material,
                                   tip_pid=_part_ids(case.mesh)["tip"], tip_node=_history_nodes(case.mesh)[0],
                                   tip_cid=recipe.ids.contact + K_TIP)


# ---------------------------------------------------------------- 덱 작성

def recipe_dir(recipe_id: str, recipe_hash: str, side: _Side = NORMAL) -> str:
    return f"{side.recipes_dir}/{recipe_id}/{recipe_hash[:12]}"


def load_recipe(files: LocalProjectFiles, case: SimulationCase) -> TapeImpactRecipe:
    """케이스에 고정된 확정본."""
    rid, rh = case.case.test_recipe_id, case.case.test_recipe_hash
    if not rid or not rh:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case.case_id}에 확정한 시험 레시피가 없습니다 — 시험 레시피를 확정하세요")
    side = NORMAL if case.geometry.dupont_shear is None else SHEAR
    rel = f"{recipe_dir(rid, rh, side)}/recipe.json"
    if not files.exists(rel):
        raise MatfitError(ErrorCode.NOT_FOUND, f"확정 시험 레시피 없음: {rid}@{rh[:12]}", detail=(("path", rel),))
    recipe = decode(side.recipe_type, files.read_json(rel))
    if (recipe.recipe_id, recipe.recipe_hash) != (rid, rh):
        raise _changed("recipe.json", rid)
    return recipe


def _changed(what: str, recipe_id: str) -> MatfitError:
    return MatfitError(ErrorCode.HASH_MISMATCH, f"{what}의 내용이 시험 레시피 {recipe_id}를 확정할 때와 다릅니다. 바깥에서 고쳤다면 "
                                                "[시험 레시피 확정]을 다시 하세요")


def build(files: LocalProjectFiles, encoder: MaterialEncoder, case: SimulationCase, request: OutputRequest,
          target: WorkspaceRef) -> DeckRef:
    """main.k → rig_fixed.k, model.k, case.k, material.k. 단위계·메쉬·확정값·GPU 검사는 부르는 쪽(`LsDynaDeckBuilder`)이 한다."""
    asm = case.geometry.dupont or case.geometry.dupont_shear
    assert asm is not None
    laws_of(asm.frame, {m.material: dict(m.fields) for m in case.material.materials})      # 성립하지 않는 값이면 여기서 끝난다
    recipe = load_recipe(files, case)
    rid = recipe.recipe_id
    if not recipe.rig_has_mesh:
        raise MatfitError(ErrorCode.INVALID_INPUT, "시험기 메쉬 없음 — LS-DYNA 실행 불가",
                          detail=(("recipe_id", rid), ("rig_id", recipe.rig.rig_id)))
    model = model_text(recipe, case.mesh, case.card_context.mid_map).encode("utf-8")
    if sha256_bytes(model) != recipe.model_sha256:
        raise _changed(MODEL_FILE, rid)
    source = f"{recipe_dir(rid, recipe.recipe_hash, _side(recipe))}/{RIG_FILE}"
    if not files.exists(source):
        raise MatfitError(ErrorCode.NOT_FOUND, f"{RIG_FILE} 없음: {source}")
    rig = files.read_bytes(source)
    if sha256_bytes(rig) != recipe.rig_fixed_sha256:
        raise _changed(RIG_FILE, rid)
    dt2ms = case.setup.load.dt2ms_s          # 케이스의 Time step: 잡 덱 사본의 시험기 카드만 바꾼다
    changed = 0
    if dt2ms is not None:
        rig, changed = rig_deck.rig_with_dt2ms(rig, dt2ms)
    bundle = encoder.encode(case.material, case.card_context)
    material = bundle.text.encode("utf-8")
    case_bytes = case_text(case, recipe, request, None if changed else dt2ms).encode("utf-8")
    if case.material.raw_cards:
        check_curve_ids(material, ((RIG_FILE, rig), (MODEL_FILE, model), (CASE_FILE, case_bytes)))

    job = _RUN_JOB_RE.match(target.path)
    model_key = content_hash({"recipe_hash": recipe.recipe_hash, "model_sha256": recipe.model_sha256})
    models = f"{job.group(1)}/models" if job else None
    rig_ref, rig_rel = _shared(files, target, models and f"{models}/rig-{sha256_bytes(rig)[:12]}/{RIG_FILE}", RIG_FILE, rig,
                               "lsdyna_rig", True)
    model_ref, model_rel = _shared(files, target, models and f"{models}/m-{model_key[:12]}/{MODEL_FILE}", MODEL_FILE, model,
                                   "lsdyna_model", False)
    case_ref, material_ref, main_ref = (
        files.write_bytes_atomic(f"{target.path}/{name}", data, kind=kind) for name, data, kind in (
            (CASE_FILE, case_bytes, "lsdyna_case"), (MATERIAL_FILE, material, "lsdyna_material"),
            (MAIN_FILE, _main_text(rig_rel, model_rel).encode("utf-8"), "lsdyna_main")))
    meta = {"end_time_s": case.setup.load.end_time_s, "model": model_rel, "model_sha256": model_ref.sha256,
            "rig_fixed": rig_rel, "rig_fixed_sha256": recipe.rig_fixed_sha256, "case_sha256": case_ref.sha256,
            "material_sha256": material_ref.sha256, "encoder_version": bundle.encoder_version,
            "test_id": case.setup.test_id, "impactor": None, "recipe_id": rid, "recipe_hash": recipe.recipe_hash}
    if dt2ms is not None:
        meta["dt2ms"] = dt2ms
    files.write_json_atomic(f"{target.path}/{META_FILE}", meta, kind="lsdyna_deck_meta")
    parts = (rig_ref, model_ref, case_ref, material_ref)
    fingerprint = content_hash({"main": main_ref.sha256, **{r.kind: r.sha256 for r in parts}})
    return DeckRef(main_ref, parts, output_mapping(case, recipe), fingerprint)


__all__ = ["K_MOUNT", "K_PANEL", "K_SEAT", "K_TIP", "NORMAL", "SHEAR", "build", "case_text", "load_recipe", "model_text", "output_mapping",
           "recipe_dir"]
