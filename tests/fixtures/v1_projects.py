"""v1(schema 1) 프로젝트 빌더: v1→v2 변환 시험의 원본(계약 stage18d3-v1-migration.md §7.1·§7.2).

커밋한 프로젝트 폴더 대신 빌더로 만든다(CHIT 확정본은 시험기 사본을 담아 시나리오마다 MB 단위, 메쉬·스냅샷 바이트는
플랫폼마다 다르고, 공개 저장소에는 예시 값만 둔다). 빌더는 D3b 뒤에도 남는 저수준 함수만 쓴다:
- CHIT: 초안(`RigRecipeDraft`)을 draft.json에 직접 쓰고 `RigRecipeService._confirm(draft, "")`로 확정.
- 굽힘: `BendRecipeService._conditions` + `_write`.
- 그 밖: `rigs.import_rig`, `ProjectService.add_case`(`join_case_refs`), 재료카드·가상검증 서비스.
조립하는 동안 프로젝트는 지금 코드의 스키마(`PROJECT_SCHEMA`)로 두고, 마지막에 project.json을 schema 1·v1 연결 칸으로
다시 쓴다(조건 ID 없음). 시각은 고정 Clock이다.

`build_v1_old_api(root, scenario)`는 같은 시나리오를 옛 공개 API(new_draft·save_draft·confirm·derive_for_package·
link_rig_recipe·link_bend_recipe·BendRecipeService.confirm)로 만든다 — 커밋 1 동등성 테스트용(D3b에서 옛 API와 함께
지운다). `mixed`·`runs`·`extras`는 옛 API로 만들 수 없거나(같은 ID 폴더) 옛 API와 무관해 빌더만 있다.

골든 `v1_migration_goldens.json`(삭제 전 코드로 생성):

    python -m tests.fixtures.v1_projects      # 저장소 루트에서
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

GOLDEN_PATH = Path(__file__).resolve().parent / "v1_migration_goldens.json"
PROFILE = "mock_test"
MESH_ID = "aligned_hexa_v1"
CHIT_RIG_ID = "chit_standin"
TEMPLATES = ("standard_2stage", "bending_3point", "chit_impact")
SCENARIOS = tuple(f"tpl_{t}" for t in TEMPLATES) + (
    "small_r", "chit_sides", "s9", "mixed", "runs", "extras", "unlinked")
OLD_API_SCENARIOS = tuple(f"tpl_{t}" for t in TEMPLATES) + ("small_r", "chit_sides", "s9", "unlinked")
LONG_RECIPE = "s9_long_recipe_id_for_conversion_check40"       # 40자
LONG_PKG = "pkg_long_name_21chars"                              # 21자
assert len(LONG_RECIPE) == 40 and len(LONG_PKG) == 21

_BEND_LOAD = (("end_time", 0.015), ("velocity", 100.0))
_CHIT_LOAD_25 = (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0))
_CHIT_LOAD_32 = (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 3200.0))
BASELINE = {
    "die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
    "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4, "emc.tens_strain": 0.03,
}


@dataclass(frozen=True)
class V1Info:
    root: Path
    scenario: str
    recipes: Mapping[str, Mapping[str, tuple[str, ...]]]     # 종류 → v1 레시피 ID → 확정 해시(확정 순서)
    cases: tuple[str, ...]
    deck_cases: tuple[str, ...]                               # v1 덱을 만들 수 있는 케이스(굽힘 전부, 연결된 CHIT)
    runs: tuple[str, ...] = ()
    unfinished_runs: tuple[str, ...] = ()
    library_root: Path | None = None


class FixedClock:
    def __init__(self) -> None:
        self.t = datetime(2026, 12, 8, 9, 0, 0, tzinfo=timezone.utc)

    def now_utc(self) -> str:
        return self.t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _pkgs():
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    two = (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))
    return {
        "pkg_a": PackageSpec("pkg_a", 14.0, 2.0, two),
        "pkg_pop": PackageSpec("pkg_pop", 14.0, 14.0, two),
        "pkg_w": PackageSpec("pkg_w", 18.0, 16.0, two),          # 스팬 이동 1.5가 두 방향 모두 들어가는 크기
        "pkg_b": PackageSpec("pkg_b", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.4, "emc"))),
        "pkg_c": PackageSpec("pkg_c", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.35, "emc"))),
        LONG_PKG: PackageSpec(LONG_PKG, 14.0, 14.0, (Layer("die", 0.25, "die"), Layer("emc", 0.3, "emc"))),
    }


def _recipe_yaml(rid: str, package: str, stages: str) -> str:
    return (f"schema_version: 1\nid: {rid}\nrevision: 1\nseed: 7\nexecution_profile: {PROFILE}\n"
            f"project_inputs:\n  package: {package}\n  material_model: plastic_erosion@1\n  mesh: {MESH_ID}\n"
            f"stages:\n{stages}publish:\n  approval_mode: manual\n  outputs: [html, csv, lsdyna_mat]\n"
            "  retention_profile: keep_best_and_failed\n")


def _bend_stage(test: str, cases: Sequence[str], sid: str = "static_fit", budget: int = 4) -> str:
    return (f"  - id: {sid}\n    test: {test}\n    cases: [{', '.join(cases)}]\n"
            "    material_keys: [die.static_e, emc.static_e]\n    optimizer:\n      id: lhs_search@1\n"
            f"      max_evaluations: {budget}\n    objective: bending_stiffness_v1\n"
            "    gate: {policy: stop, profile: bending_qualification_v1}\n")


def _chit_stage(cases: Sequence[str] = ()) -> str:
    return (f"  - id: chit_fit\n    test: impact.chit@1\n    cases: [{', '.join(cases)}]\n"
            "    material_keys: [emc.static_e]\n    optimizer:\n      id: lhs_search@1\n      max_evaluations: 4\n"
            "    objective: impact_curve_damage_v1\n    gate: {policy: stop, profile: impact_qualification_v1}\n")


def _bend(cid: str, spec: str, ori: str, test: str = "bending.3point@1", **kw):
    from ap_pkg_matfit.domain.specimens import CaseSpec
    jig = "jig.4pt.std@1" if test == "bending.4point@1" else "jig.3pt.std@1"
    return CaseSpec(cid, spec, test, jig, ori, None, "fit", _BEND_LOAD, **kw)  # type: ignore[arg-type]


def _chit(cid: str, spec: str, ori: str, load=_CHIT_LOAD_25):  # noqa: ANN001
    from ap_pkg_matfit.domain.specimens import CaseSpec
    return CaseSpec(cid, spec, "impact.chit@1", "jig.chit@1", ori, None, "fit", load)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 두 백엔드(빌더·옛 API)

class _Backend:
    """시나리오 단계: 빌더(저수준)와 옛 공개 API가 같은 이름으로 구현한다. 연결은 `links`에 모았다가 마지막 v1
    project.json에 쓴다(옛 API는 바로 연결도 한다 — 종료 시간 재계산 같은 부수 효과가 같은지 보려고)."""

    def __init__(self, root: Path, library_root: Path | None) -> None:
        from ap_pkg_matfit.bootstrap import AppOverrides, build_app
        from tests.fixtures.make_project import Sleeper

        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.app = build_app(self.root, PROFILE, AppOverrides(clock=FixedClock(), sleep=Sleeper(),
                                                              launch_worker=False, library_root=library_root))
        self.ps = self.app.project_service
        self.rig = self.app.rig_recipes
        self.bend = self.app.bend_recipes
        self.links: dict[str, tuple[str, str, str]] = {}      # case_id → (kind, recipe_id, hash)
        self.hashes: dict[str, dict[str, list[str]]] = {"bend": {}, "rig": {}}

    # 공통 ---------------------------------------------------------------
    def project(self, packages: Sequence[str], cases: Sequence = (), recipe: str = "", recipe_path: str = "",
                **extra) -> None:
        from ap_pkg_matfit.domain.materials import ParameterSet
        from ap_pkg_matfit.domain.specimens import Specimen
        pk = _pkgs()
        m0 = self.ps.init_project("demo", "Demo")
        specs = tuple(Specimen(f"spec_{p.removeprefix('pkg_')}", p) for p in packages)
        self.ps.save(replace(m0, packages=tuple(pk[p] for p in packages), specimens=specs, cases=tuple(cases),
                             baseline=ParameterSet.of(BASELINE), search_bounds=(), default_profile=PROFILE,
                             bounds_auto=True, **extra))
        if recipe:
            self.ps.save_recipe(recipe_path, recipe)

    def add_case(self, case) -> None:  # noqa: ANN001
        self.ps.add_case(case)

    def import_rig(self) -> None:
        self.app.rigs.import_rig(Path(self.app.standin_rig), CHIT_RIG_ID)

    def _new_draft(self, rid: str, pkg: str, load: str, side: str, edit: Callable | None, note: str):
        from ap_pkg_matfit.domain.chit_geometry import NEW_DRAFT_MESH, default_spec
        from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
        rec = self.app.rigs.get(CHIT_RIG_ID)
        chit = replace(default_spec(rec.model.parts, rec.config, load, side, rec.model.materials),
                       mesh=NEW_DRAFT_MESH)
        if edit is not None:
            chit = edit(chit)
        return RigRecipeDraft(rid, rec.config, pkg, chit, note=note)

    def _record(self, kind: str, rid: str, h: str) -> None:
        hs = self.hashes[kind].setdefault(rid, [])
        if h in hs:
            hs.remove(h)
        hs.append(h)

    def finish(self) -> None:
        """project.json을 v1 모양으로: schema 1, 연결 칸, 조건 ID 없음(바이트는 옛 저장과 같은 canonical JSON)."""
        from ap_pkg_matfit.application.project_service import PROJECT_FILE
        from ap_pkg_matfit.application.recipe_links import link_for
        m = self.ps.load()
        cases = []
        for c in m.cases:
            c = replace(c, condition_id=None)
            if c.case_id in self.links:
                kind, rid, h = self.links[c.case_id]
                link = link_for(c)
                assert link is not None and link.kind == kind
                c = link.with_link(c, rid, h)
            cases.append(c)
        self.ps._files.write_json_atomic(PROJECT_FILE, replace(m, schema_version=1, cases=tuple(cases)),  # noqa: SLF001
                                         kind="project")


class _Builder(_Backend):
    def chit_draft(self, rid: str, pkg: str, load: str, side: str, edit: Callable | None = None,
                   note: str = "") -> None:
        from ap_pkg_matfit.domain.chit_geometry import normalized_friction
        d = self._new_draft(rid, pkg, load, side, edit, note)
        d = replace(d, chit=normalized_friction(d.chit))
        self.ps._files.write_json_atomic(f"test_recipes/{rid}/draft.json", d, kind="rig_recipe_draft")  # noqa: SLF001
        self.rig._add_index(rid)          # noqa: SLF001

    def chit_confirm(self, rid: str) -> str:
        from ap_pkg_matfit.application._codec import decode
        from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
        d = decode(RigRecipeDraft, self.ps._files.read_json(f"test_recipes/{rid}/draft.json"))  # noqa: SLF001
        r = self.rig._confirm(d, "")      # noqa: SLF001
        self._record("rig", rid, r.recipe_hash)
        return r.recipe_hash

    def chit_derive(self, base: str, pkg: str, edit: Callable | None = None, rid: str | None = None) -> str:
        """S9 파생(옛 derive_for_package와 같은 초안·ID 규칙). `edit`이면 사양이 다른 파생(같은 note)."""
        r0 = self.rig.confirmed(base)
        rid = rid or f"{base[:40]}--{pkg[:20]}"
        from ap_pkg_matfit.domain.chit_geometry import normalized_friction
        from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
        chit = edit(r0.chit) if edit is not None else r0.chit
        d = RigRecipeDraft(rid, r0.rig, pkg, normalized_friction(chit),
                           note=f"S9 파생: {r0.recipe_id}@{r0.recipe_hash[:12]} → {pkg}")
        self.ps._files.write_json_atomic(f"test_recipes/{rid}/draft.json", d, kind="rig_recipe_draft")  # noqa: SLF001
        self.rig._add_index(rid)          # noqa: SLF001
        return self.chit_confirm(rid)

    def bend_confirm(self, rid: str, case_ids: Sequence[str], package: str) -> str:
        from ap_pkg_matfit.application.bend_recipes import BendRecipe, bend_recipe_hash, mesh_spec_hash
        from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
        m = self.ps.load()
        pkg = m.package(package)
        mesh = self.app.profile_catalog.mesh(MESH_ID)
        conds = self.bend._conditions([m.case(c) for c in case_ids], pkg, mesh)   # noqa: SLF001
        pgh, msh = package_geometry_hash(pkg), mesh_spec_hash(mesh)
        h = bend_recipe_hash(pgh, msh, [c.setup_hash for c in conds])
        self.bend._write(rid, BendRecipe(rid, h, package, pgh, msh, conds))       # noqa: SLF001
        self._record("bend", rid, h)
        return h

    def link(self, kind: str, case_ids: Sequence[str], rid: str, h: str) -> None:
        for c in case_ids:
            self.links[c] = (kind, rid, h)
        if kind == "rig":            # 옛 link_rig_recipe: 케이스 방향 = 레시피 side
            side = self.rig.confirmed(rid, h).chit.side
            for cid in case_ids:
                c = self.ps.load().case(cid)
                if c.orientation != side:
                    self.ps.update_case(replace(c, orientation=side))


class _OldApi(_Backend):
    def chit_draft(self, rid: str, pkg: str, load: str, side: str, edit: Callable | None = None,
                   note: str = "") -> None:
        d = self.rig.new_draft(rid, CHIT_RIG_ID, pkg, load, side)  # type: ignore[arg-type]
        if edit is not None:
            d = replace(d, chit=edit(d.chit))
        if note:
            d = replace(d, note=note)
        self.rig.save_draft(d)

    def chit_confirm(self, rid: str) -> str:
        r = self.rig.confirm(rid)
        self._record("rig", rid, r.recipe_hash)
        return r.recipe_hash

    def chit_derive(self, base: str, pkg: str, edit: Callable | None = None, rid: str | None = None) -> str:
        from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
        r0 = self.rig.confirmed(base)
        if edit is None:
            r = self.rig.derive_for_package(r0, pkg)
            self._record("rig", r.recipe_id, r.recipe_hash)
            return r.recipe_hash
        rid = rid or f"{base[:40]}--{pkg[:20]}"
        self.rig.save_draft(RigRecipeDraft(rid, r0.rig, pkg, edit(r0.chit),
                                           note=f"S9 파생: {r0.recipe_id}@{r0.recipe_hash[:12]} → {pkg}"))
        return self.chit_confirm(rid)

    def bend_confirm(self, rid: str, case_ids: Sequence[str], package: str) -> str:
        r = self.bend.confirm(rid, self._recipe_path, case_ids)
        assert r.package_id == package
        self._record("bend", rid, r.recipe_hash)
        return r.recipe_hash

    def link(self, kind: str, case_ids: Sequence[str], rid: str, h: str) -> None:
        for c in case_ids:
            self.links[c] = (kind, rid, h)
        if kind == "rig":
            self.ps.link_rig_recipe(list(case_ids), rid, h)
        else:
            self.ps.link_bend_recipe(list(case_ids), rid, h)

    _recipe_path = ""


# ---------------------------------------------------------------- 시나리오

def _tpl(b: _Backend, template_id: str) -> list[str]:
    from ap_pkg_matfit.application import project_templates as pt
    tpl = next(t for t in pt._build(PROFILE) if t.template_id == template_id)   # noqa: SLF001
    m0 = b.ps.init_project("demo", "Demo")
    b.ps.save(replace(m0, packages=(tpl.package,), specimens=tpl.specimens,
                      cases=tuple(replace(c, condition_id=None) for c in tpl.cases), baseline=tpl.baseline,
                      search_bounds=tpl.search_bounds, default_profile=PROFILE, bounds_auto=True))
    b.ps.save_recipe(f"recipes/{template_id}.yaml", tpl.recipe_yaml)
    if template_id == "bending_3point":
        return [c.case_id for c in tpl.cases]
    b.import_rig()
    b.chit_draft("chit_rear_comp", "pkg_pop", "compression", "rear")
    h = b.chit_confirm("chit_rear_comp")
    ids = ("chit_25", "chit_32")
    b.add_case(_chit("chit_25", "spec_pop", "rear", _CHIT_LOAD_25))
    b.add_case(_chit("chit_32", "spec_pop", "rear", _CHIT_LOAD_32))
    b.link("rig", ids, "chit_rear_comp", h)
    return [c.case_id for c in tpl.cases] + list(ids)


def _small_r(b: _Backend) -> list[str]:
    rp = "recipes/small_r.yaml"
    cases = (
        _bend("sr_front", "spec_w", "front", jig_overrides=(("punch_radius_mm", 0.1), ("support_radius_mm", 0.1)),
              support_material="steel", punch_material="steel"),
        _bend("sr_rear", "spec_w", "rear", jig_overrides=(("punch_radius_mm", 0.05), ("support_radius_mm", 0.05)),
              support_material="aluminum", punch_material="aluminum", bend_line="along_length", span_offset_mm=1.5),
        _bend("sr_4pt", "spec_w", "front", "bending.4point@1"),
    )
    b.project(["pkg_w"], cases, _recipe_yaml("small_r", "pkg_w", _bend_stage("bending.3point@1", ["sr_front", "sr_rear"])
                                             + _bend_stage("bending.4point@1", ["sr_4pt"], "four_fit")), rp)
    b._recipe_path = rp       # type: ignore[attr-defined]
    ids = [c.case_id for c in cases]
    h = b.bend_confirm("bend_small_r", ids, "pkg_w")
    b.link("bend", ids, "bend_small_r", h)
    return ids


def _friction(mu: float) -> Callable:
    def edit(chit):  # noqa: ANN001, ANN202
        return replace(chit, contacts=replace(chit.contacts, friction=mu))
    return edit


def _tip_offset(a: float) -> Callable:
    def edit(chit):  # noqa: ANN001, ANN202
        return replace(chit, tip=replace(chit.tip, offset_a_mm=a))
    return edit


def _chit_sides(b: _Backend) -> list[str]:
    b.project(["pkg_pop"], (), _recipe_yaml("chit_sides", "pkg_pop", _chit_stage()), "recipes/chit_sides.yaml")
    b.import_rig()
    b.chit_draft("cs_front", "pkg_pop", "compression", "front", _friction(0.2))
    hf = b.chit_confirm("cs_front")
    b.chit_draft("cs_rear", "pkg_pop", "bending", "rear", _friction(0.2))
    hr = b.chit_confirm("cs_rear")
    for c in (_chit("cs_f1", "spec_pop", "front"), _chit("cs_f2", "spec_pop", "front", _CHIT_LOAD_32),
              _chit("cs_r1", "spec_pop", "rear")):
        b.add_case(c)
    b.link("rig", ["cs_f1", "cs_f2"], "cs_front", hf)
    b.link("rig", ["cs_r1"], "cs_rear", hr)
    b.chit_draft("cs_front", "pkg_pop", "compression", "front", _friction(0.3))   # 초안만 고침(확정 안 함)
    return ["cs_f1", "cs_f2", "cs_r1"]


def _s9(b: _Backend) -> list[str]:
    b.project(["pkg_pop", "pkg_b", "pkg_c", LONG_PKG], (),
              _recipe_yaml("s9", "pkg_pop", _chit_stage()), "recipes/s9.yaml")
    b.import_rig()
    b.chit_draft("s9_base", "pkg_pop", "compression", "rear")
    h0 = b.chit_confirm("s9_base")
    hb = b.chit_derive("s9_base", "pkg_b")                              # 같은 사양 → 기준 방법에 합침
    hc = b.chit_derive("s9_base", "pkg_c", edit=_tip_offset(0.5))       # 다른 사양 → 자기 방법
    b.chit_draft(LONG_RECIPE, "pkg_pop", "compression", "rear", _tip_offset(-0.5))
    hl0 = b.chit_confirm(LONG_RECIPE)
    hl = b.chit_derive(LONG_RECIPE, LONG_PKG)                          # 잘린 파생 ID(PKG 20자)
    cases = [_chit("s9_pop", "spec_pop", "rear"), _chit("s9_b", "spec_b", "rear"), _chit("s9_c", "spec_c", "rear"),
             _chit("s9_lpop", "spec_pop", "rear", _CHIT_LOAD_32),
             _chit("s9_long", f"spec_{LONG_PKG.removeprefix('pkg_')}", "rear")]
    for c in cases:
        b.add_case(c)
    b.link("rig", ["s9_pop"], "s9_base", h0)
    b.link("rig", ["s9_b"], f"s9_base--pkg_b", hb)
    b.link("rig", ["s9_c"], "s9_base--pkg_c", hc)
    b.link("rig", ["s9_lpop"], LONG_RECIPE, hl0)
    b.link("rig", ["s9_long"], f"{LONG_RECIPE}--{LONG_PKG[:20]}", hl)
    return [c.case_id for c in cases]


def _unlinked(b: _Backend) -> list[str]:
    cases = (_bend("u_b3", "spec_a", "front"), _bend("u_b4", "spec_a", "rear", "bending.4point@1"),
             _bend("u_b3_rear", "spec_a", "rear"))
    b.project(["pkg_a", "pkg_pop"], cases,
              _recipe_yaml("unlinked", "pkg_a", _bend_stage("bending.3point@1", ["u_b3", "u_b3_rear"])
                           + _bend_stage("bending.4point@1", ["u_b4"], "four_fit") + _chit_stage()),
              "recipes/unlinked.yaml")
    b.import_rig()
    b.chit_draft("u_rear", "pkg_pop", "compression", "rear")             # 초안만(확정 없음)
    b.chit_draft("u_front1", "pkg_pop", "compression", "front")
    b.chit_draft("u_front2", "pkg_pop", "bending", "front")
    b.add_case(_chit("u_c_rear", "spec_pop", "rear"))                    # 배정 1(rear 방법이 하나)
    b.add_case(_chit("u_c_front", "spec_pop", "front"))                  # 모호(front 방법이 둘)
    return [c.case_id for c in cases] + ["u_c_rear", "u_c_front"]


def _mixed(b: _Builder) -> list[str]:
    """E로 만든 방법·확정 조합(bend_std, bend_std--pkg_a) + 같은 ID의 v1 굽힘 레시피(같은 폴더, 저수준으로만 가능)."""
    from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition
    rp = "recipes/mixed.yaml"
    b.project(["pkg_a"], (_bend("mx_v1", "spec_a", "front", jig_overrides=(("punch_radius_mm", 0.1),)),),
              _recipe_yaml("mixed", "pkg_a", _bend_stage("bending.3point@1", ["mx_v1", "mx_front", "mx_rear"])), rp)
    links = b.app.recipe_links
    links.save_method("bend", BendMethod("bend_std", "bending.3point@1", "jig.3pt.std@1", (), MESH_ID,
                                         (BendMethodCondition("front", "front"), BendMethodCondition("rear", "rear")),
                                         ("pkg_a",)))
    for cid, key in (("mx_front", "front"), ("mx_rear", "rear")):
        b.ps.add_case(links.case_for_condition("bend", f"bend_std:{key}", cid, "spec_a"), join_stages=False)
    res = links.confirm_combos("bend", "bend_std", ["pkg_a"])
    assert all(r.error is None for r in res), res
    h = b.bend_confirm("bend_std", ["mx_v1"], "pkg_a")       # 같은 폴더(bend_recipes/bend_std/)에 v1 확정본
    b.link("bend", ["mx_v1"], "bend_std", h)
    # finish()는 조건 ID를 지우므로 E 케이스의 조건·조합 연결을 다시 넣는다
    return ["mx_v1", "mx_front", "mx_rear"]


def _register_truth(b: _Backend, case_ids: Sequence[str]) -> None:
    from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
    from ap_pkg_matfit.domain.materials import ParameterSet
    from tests.fixtures.make_project import truth_curve
    m = b.ps.load()
    pkg = m.package("pkg_a")
    params = ParameterSet.of(BASELINE).merged(ParameterSet.of({"die.static_e": 1.25e5, "emc.static_e": 2.1e4}))
    for cid in case_ids:
        c = truth_curve(b.app, pkg, m.case(cid), params)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None, synthetic=True,
                            label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        b.ps._register_dataset(cid, reps, BandSpec())          # noqa: SLF001


RUN_STATES = ("succeeded", "queued", "interrupted", "awaiting_lock", "running")


def _runs(b: _Builder) -> tuple[list[str], list[str], list[str]]:
    """Mock 실행 1개를 끝까지(연결 없는 굽힘 — 레시피 연결과 무관하게 D3b 뒤에도 돈다) + 끝나지 않은 4개(행과 계획만)."""
    from ap_pkg_matfit.application.run_service import RunRequest
    rp = "recipes/runs.yaml"
    cases = (_bend("bend_a_front", "spec_a", "front"), _bend("bend_a_rear", "spec_a", "rear"))
    b.project(["pkg_a"], cases, _recipe_yaml("runs", "pkg_a", _bend_stage("bending.3point@1",
                                                                         [c.case_id for c in cases], budget=3)), rp)
    _register_truth(b, [c.case_id for c in cases])
    store = b.app.run_service._store                          # noqa: SLF001
    clock: FixedClock = store._clock                          # noqa: SLF001
    run0 = b.app.run_service.submit(RunRequest("recipe", rp))
    assert b.app.worker.run_once() == run0
    assert str(b.app.run_service.status(run0).status) in ("succeeded", "completed_with_warnings"), \
        b.app.run_service.status(run0)
    run_dir = b.root / "runs" / run0
    (run_dir / "notes.log").write_text("v1 실행 기록(예시)\n", encoding="utf-8")
    pub = sorted(p for p in (run_dir / "publish").rglob("*") if p.is_file())
    assert pub, "publish 파일 없음"
    os.chmod(pub[0], stat.S_IREAD)                            # 읽기 전용 publish 파일
    plan = (run_dir / "snapshot" / "plan.json").read_bytes()
    runs, unfinished = [run0], []
    for i, state in enumerate(RUN_STATES[1:], start=1):
        clock.t = clock.t.replace(minute=10 + i)
        rid = f"run-20261208T09{10 + i:02d}00Z-v1run{i}"
        store.create_run(rid, f"{i:064x}", f"{i:064x}", None)
        d = b.root / "runs" / rid / "snapshot"
        d.mkdir(parents=True)
        (d / "plan.json").write_bytes(plan)
        runs.append(rid)
        unfinished.append(rid)
    store.close()
    con = sqlite3.connect(b.root / ".runtime" / "runs.sqlite3", isolation_level=None)
    try:
        for rid, state in zip(runs[1:], RUN_STATES[1:]):
            if state == "running":       # 리스 만료된 실행(소유 작업자 없음)
                con.execute("UPDATE runs SET status=?, owner='w-gone', generation=1, heartbeat_utc=?, "
                            "lease_expires_utc=? WHERE run_id=?",
                            (state, "2026-12-08T09:00:00.000000Z", "2026-12-08T09:01:00.000000Z", rid))
            elif state != "queued":
                con.execute("UPDATE runs SET status=? WHERE run_id=?", (state, rid))
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    return [c.case_id for c in cases], runs, unfinished


def _extras(b: _Builder) -> list[str]:
    from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
    from tests.fixtures.material_card_files import BILINEAR_B, ELASTIC_A
    cases = (_bend("bend_a_front", "spec_a", "front"),)
    b.project(["pkg_a"], cases, _recipe_yaml("extras", "pkg_a", _bend_stage("bending.3point@1", ["bend_a_front"])),
              "recipes/extras.yaml")
    src = b.root.parent / f"_{b.root.name}_cards.k"
    src.write_text(ELASTIC_A + BILINEAR_B, encoding="utf-8")
    entries = b.app.material_cards.commit(src)
    src.unlink()
    by_mid = {e.source_mid: e.card_id for e in entries}
    b.ps.apply_material_card("die", by_mid[101])
    b.ps.apply_material_card("emc", by_mid[102])
    b.app.verify.save_study(VerifyStudy((VerifyVariant("base", "기본", "pkg_a"),), ("bend_a_front",)))
    ds = b.root / "design_studies" / "ds_example"
    ds.mkdir(parents=True)
    (ds / "study.json").write_text(json.dumps({"study_id": "ds_example", "note": "예시"}, ensure_ascii=False) + "\n",
                                   encoding="utf-8")
    (b.root / "notes").mkdir()
    (b.root / "notes" / "readme_unknown.txt").write_text("모르는 파일(예시)\n", encoding="utf-8")
    return ["bend_a_front"]


def _build(b: _Backend, scenario: str) -> V1Info:
    runs: list[str] = []
    unfinished: list[str] = []
    if scenario.startswith("tpl_"):
        cases = _tpl(b, scenario.removeprefix("tpl_"))
    elif scenario == "small_r":
        cases = _small_r(b)
    elif scenario == "chit_sides":
        cases = _chit_sides(b)
    elif scenario == "s9":
        cases = _s9(b)
    elif scenario == "unlinked":
        cases = _unlinked(b)
    elif scenario == "mixed":
        assert isinstance(b, _Builder)
        cases = _mixed(b)
    elif scenario == "runs":
        assert isinstance(b, _Builder)
        cases, runs, unfinished = _runs(b)
    elif scenario == "extras":
        assert isinstance(b, _Builder)
        cases = _extras(b)
    else:
        raise KeyError(scenario)
    keep = {}
    if scenario == "mixed":           # E 케이스의 조건·조합 연결은 v2 값이라 그대로 둔다(§4.6)
        keep = {c.case_id: c for c in b.ps.load().cases if c.condition_id}
    b.finish()
    if keep:
        from ap_pkg_matfit.application.project_service import PROJECT_FILE
        raw = json.loads((b.root / PROJECT_FILE).read_text(encoding="utf-8"))
        m = _decode_manifest(raw)
        m = replace(m, cases=tuple(keep.get(c.case_id, c) for c in m.cases))
        b.ps._files.write_json_atomic(PROJECT_FILE, m, kind="project")      # noqa: SLF001
    m = _decode_manifest(json.loads((b.root / "project.json").read_text(encoding="utf-8")))
    deck = tuple(c.case_id for c in m.cases if c.test_id.startswith("bending.") or c.test_recipe_id)
    return V1Info(b.root, scenario, {k: {r: tuple(h) for r, h in v.items()} for k, v in b.hashes.items()},
                  tuple(cases), deck, tuple(runs), tuple(unfinished))


def _decode_manifest(raw: object):  # noqa: ANN202
    from ap_pkg_matfit.application._codec import decode
    from ap_pkg_matfit.application.project_service import ProjectManifest
    return decode(ProjectManifest, raw)


def build_v1(root: Path, scenario: str, *, library_root: Path | None = None) -> V1Info:
    """v1(schema 1) 프로젝트를 `root`에 만든다(폴더가 없거나 비어 있어야 한다)."""
    b = _Builder(root, library_root)
    info = _build(b, scenario)
    b.app.run_service._store.close()       # noqa: SLF001 - 시험이 원본 .runtime을 sha로 비교한다
    return replace(info, library_root=library_root)


def build_v1_old_api(root: Path, scenario: str, *, library_root: Path | None = None) -> V1Info:
    """같은 시나리오를 옛 공개 API로(커밋 1 동등성 테스트, D3b에서 지운다)."""
    if scenario not in OLD_API_SCENARIOS:
        raise KeyError(f"옛 API로 만들 수 없는 시나리오: {scenario}")
    b = _OldApi(root, library_root)
    info = _build(b, scenario)
    b.app.run_service._store.close()       # noqa: SLF001
    return info


# ---------------------------------------------------------------- 지문·덱

def tree_digest(root: Path, *, skip: Sequence[str] = (".runtime",)) -> dict[str, str]:
    """상대 경로(POSIX) → sha256. `skip` 최상위 폴더는 뺀다."""
    out: dict[str, str] = {}
    root = Path(root)
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if rel.split("/")[0] in skip or not p.is_file():
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def digest_hash(d: Mapping[str, str]) -> str:
    return hashlib.sha256(json.dumps(dict(sorted(d.items())), sort_keys=True).encode("utf-8")).hexdigest()


def deck_files(root: Path, case_id: str, scratch: Path) -> dict[str, str]:
    """케이스 덱의 `.k` 파일 → sha256(덱 manifest 제외). `root`의 scratch 복사본(`.runtime` 제외)에서 만든다 — 원본에는
    쓰지 않는다. 케이스·PKG·시험 레시피 스냅샷은 project.json(스키마 무관)과 연결 칸에서 읽고, 메쉬 설정은 MESH_ID다.
    v1 쪽(원본)과 v2 쪽(변환·확정 뒤) 모두 같은 틀(같은 WorkspaceRef 상대 경로)을 쓴다."""
    from ap_pkg_matfit.application.evaluations import ModelBuilder, _mid_card_context
    from ap_pkg_matfit.application.package_import import package_mesh_loader
    from ap_pkg_matfit.application.ports import SimulationCase
    from ap_pkg_matfit.application.recipe_links import link_for
    from ap_pkg_matfit.bootstrap import build_registry
    from ap_pkg_matfit.domain.refs import WorkspaceRef
    from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

    scratch = Path(scratch)
    if scratch.exists():
        _rmtree(scratch)
    shutil.copytree(root, scratch, ignore=shutil.ignore_patterns(".runtime"))
    files = LocalProjectFiles(scratch)
    m = _decode_manifest(json.loads((scratch / "project.json").read_text(encoding="utf-8")))
    case = m.case(case_id)
    assert case is not None, case_id
    spec_pkg = next(s.package_id for s in m.specimens if s.specimen_id == case.specimen_id)
    pkg = m.package(spec_pkg)
    reg = build_registry(files, None, FixedClock())
    link = link_for(case)
    snaps = {}
    if link is not None and link.builds_model and link.linked(case) is not None:
        snap = link.load(files, *link.linked(case))
        snaps[snap.recipe_hash] = snap
    builder = ModelBuilder(reg, pkg, FileProfileCatalog(scratch).mesh(MESH_ID), snaps,
                           package_mesh=package_mesh_loader(files))
    built = builder.build(case)
    ctx = builder.card_context(_mid_card_context("lsdyna@1", pkg), case)
    from ap_pkg_matfit.domain.materials import ParameterSet
    state = PlasticErosion().resolve(ParameterSet.of(BASELINE))
    sc = SimulationCase(f"job.{case_id}", case, built.setup, built.geometry, built.mesh, state, ctx)
    target = WorkspaceRef("deck_out")
    LsDynaDeckBuilder(files, Mat024ErosionEncoder()).build(sc, built.setup.output_request, target)
    out = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
           for p in sorted((scratch / "deck_out").iterdir()) if p.suffix == ".k"}
    _rmtree(scratch)
    return out


def _rmtree(p: Path) -> None:
    def onerror(fn, path, _exc):  # noqa: ANN001, ANN202
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        fn(path)
    shutil.rmtree(p, onerror=onerror)  # noqa: B026 - 3.11 호환(onexc는 3.12+)


def environment() -> dict[str, str]:
    from tests.fixtures.legacy_bend import environment as env
    return env()


def generate() -> dict:
    out: dict = {"_comment": "stage18d3 §7.1 v1 빌더 골든(삭제 전 코드). tests/fixtures/v1_projects.py로 만든다.",
                 "_environment": environment(),
                 "_generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "scenarios": {}}
    with tempfile.TemporaryDirectory() as d:
        os.environ["APPDATA"] = str(Path(d) / "_appdata")
        os.environ["AP_PKG_MATFIT_SETTINGS"] = str(Path(d) / "_appdata" / "settings.json")
        os.environ.pop("AP_PKG_MATFIT_MACHINE_PROFILE", None)
        for name in SCENARIOS:
            info = build_v1(Path(d) / name, name)
            tree = tree_digest(info.root, skip=(".runtime", "runs"))
            out["scenarios"][name] = {
                "v1_tree": digest_hash(tree),
                "files": len(tree),
                "recipe_hashes": {k: {r: list(h) for r, h in v.items()} for k, v in info.recipes.items() if v},
                "decks": {c: deck_files(info.root, c, Path(d) / f"_scratch_{name}") for c in info.deck_cases},
            }
            print(f"{name}: {len(tree)} files, {len(info.deck_cases)} decks", file=sys.stderr)
    return out


if __name__ == "__main__":
    data = generate()
    GOLDEN_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(data['scenarios'])} scenarios → {GOLDEN_PATH}", file=sys.stderr)


__all__ = ["SCENARIOS", "OLD_API_SCENARIOS", "V1Info", "build_v1", "build_v1_old_api", "tree_digest", "digest_hash",
           "deck_files", "environment", "GOLDEN_PATH", "LONG_RECIPE", "LONG_PKG", "FixedClock", "BASELINE",
           "dataclasses", "field"]
