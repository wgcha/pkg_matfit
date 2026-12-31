"""모델 도구(단계 20 A2 §9.3, since 0.5.0): 2. 모델 탭(PKG·시험 레시피 조합)과 3. 케이스 하중.

- 읽기(R0): `package_get`(PKG 형상·층·블록·조합 상태), `model_preview`(방법 × PKG 모델 미리보기 — 메쉬 검사 실패는 오류가
  아니라 `ok: false`, 파일 쓰기 없음), `combo_status`(조합 표·방법·재확정이 필요한 케이스, core).
- 시험 레시피 값(단계 27 T2-2, since 0.9.0): `method_get`(R0)·`method_patch`(R1), 하중 케이스 만들기 `case_add`(R1).
  종류마다 다른 것은 `application/method_fields.METHOD_RULES`에만 있다(여기에는 종류 이름이 없다). 케이스마다 시험 방식을
  고르는 연결(압축: 준정적·충격, `RecipeLink.per_case_test`)은 `case_add`의 `test`로 고른다(단계 29 C3b, 0.13.0).
- 압축 시편(단계 29 C3b, 0.13.0): `package_get`이 `compression`(모양·치수·재료)을 내고 `package_patch`가 그 칸만 고친다.
- 쓰기: `package_patch`(R1, 지금 PKG의 칸만 덮기 — 층·블록 추가·삭제·순서 변경 없음), `case_set`(R1, 하중·종료 시간·마찰을
  한 잠금 안에서 전부 쓰거나 아무것도 안 씀), `combo_confirm`(R2, core, 적용 PKG를 더하기만 하고 조합 확정). 모두
  `expected_manifest_hash` 필수(§9.4 4단계 `guard.write_project`), 결과에 `manifest_hash`·`project_root`.

등록: 이 모듈은 `MODEL_TOOLS`만 정의한다. `toolset.build_toolset()`에 넣는 일은 P4 몫이다(§9.13).
"""
from __future__ import annotations

import math
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from types import MappingProxyType
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from ap_pkg_matfit.application import method_fields as mf
from ap_pkg_matfit.application.recipe_combos import combo_id, condition_key, condition_method
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, link_for, link_kind
from ap_pkg_matfit.domain.data_digest import data_flags, end_time_nondefault
from ap_pkg_matfit.domain.digest import clip_text
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.friction import friction_issues
from ap_pkg_matfit.domain.compression_spec import SHAPE_SIZES, SHAPES, specimen_warnings
from ap_pkg_matfit.domain.geometry import (
    LAYER_MATERIAL_MODES, PackageSpec, compression_package, frame_package, is_compression, is_imported, is_tape, package_balls,
    package_height, tape_package,
)
from ap_pkg_matfit.domain.material_modes import MODE_KO
from ap_pkg_matfit.domain.tape_coupon import COUPON_SIZES, coupon_issues
from ap_pkg_matfit.domain.tape_frame import FRAME_SIZES
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import DT2MS_KEY, friction_allowed, friction_only_message

from .. import guard
from ..messages import internal_error
from ..spec import Tier, ToolContext, ToolSpec
from .common import ID_MAX, fit_budget, folder_name_issue, id_prop, invalid, object_schema, with_hash

SINCE = "0.5.0"
SINCE_METHOD = "0.9.0"          # method_get·method_patch·case_add
COMBO_STATES: Mapping[str, str] = MappingProxyType({"확정": "confirmed", "재확정 필요": "reconfirm", "미확정": "unconfirmed"})
G_PER_TON = 1.0e6               # 질량 입력·출력은 g(GUI 하중 표와 같음), 저장은 ton(해석 단위계)
MAX_PACKAGES = 20
MAX_COMBOS = 40
MAX_METHODS = 20
MAX_STALE = 20
MAX_CHECKS = 40
MAX_LAYER_PATCH = 40
MAX_BLOCK_PATCH = 20
MAX_CASE_IDS = 50
MAX_PACKAGE_IDS = 20
MAX_CHANGES = 40
MAX_METHOD_ISSUES = 10
PATH_TEXT_MAX = 120
VALUE_TEXT_MAX = 2000
REASON_MAX = 160
# 테이프 시편의 응답·입력 칸 → (치수 칸, 재료 이름 칸). DCB·ENF = tape, 듀폰 프레임 = frame
_SPECIMENS: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]] = MappingProxyType({
    "tape": (tuple(name for name, _label in COUPON_SIZES), ("arm_material", "tape_material")),
    "frame": ((*(row[0] for row in FRAME_SIZES), "panel_shift_b_mm"), ("panel_material", "tape_material"))})
_SIGNED_SIZES = ("panel_shift_b_mm",)                 # 0과 음수도 되는 치수 칸
HUMAN_HINT = ("request_human_action",)
COMBO_HINT = ("combo_status",)


def _hints(**by_code: tuple[str, ...]) -> Mapping[str, tuple[str, ...]]:
    return MappingProxyType(dict(by_code))


def _not_found(path: str, message: str, hint: Sequence[str] | None = None) -> MatfitError:
    err = MatfitError(ErrorCode.NOT_FOUND, message, issues=(Issue(ErrorCode.NOT_FOUND, path, message),))
    if hint is not None:
        err.hint = tuple(hint)  # type: ignore[attr-defined]
    return err


def _state(text: str) -> str:
    return COMBO_STATES.get(text, "unknown")


def _links(app: Any) -> Any:
    links = getattr(app, "recipe_links", None)
    if links is None:
        raise MatfitError(ErrorCode.INTERNAL, internal_error("recipe_links 서비스가 없음"))
    return links


def _combo_kinds(links: Any) -> tuple[str, ...]:
    return tuple(k for k in links.kinds() if callable(getattr(links.service(k), "combo_status", None)))


def _source(links: Any, kind: str, path: str = "kind") -> Any:
    """연결 종류의 조합 확정 서비스. 모르는 종류(또는 조합 서비스 없음) → INVALID_INPUT(hint combo_status)."""
    known = _combo_kinds(links)
    if kind not in known:
        raise invalid(path, f"알 수 없는 시험 종류 {kind!r} — {', '.join(known) or '(없음)'} 중 하나를 쓰세요", hint=COMBO_HINT)
    return links.service(kind)


@contextmanager
def _undo_on_error(app: Any, *methods: tuple[str, Any, Any]) -> Iterator[None]:
    """블록이 실패하면 project.json과 `methods`((종류, 서비스, 방법) — 대상과 지그 값이 사는 파일, project.json 밖)를 처음 내용으로
    되돌린다. 하나씩 따로 되돌리고(하나를 못 써도 나머지는 되돌린다) 되돌리지 못한 것은 오류 글에 적는다. 한 잠금 안이라 그사이
    다른 쓰기는 없다. 확정본 파일은 남을 수 있다: 연결되지 않은 확정본은 GUI 배경 확정과 같은 상태다."""
    ps, files = app.project_service, app.project_files
    before, before_hash = ps.load(), ps.manifest_hash()

    def put_project() -> None:
        if ps.manifest_hash() != before_hash:
            ps.save(before)

    def put_file(rel: str, data: bytes) -> None:
        if not files.exists(rel) or files.read_bytes(rel) != data:
            files.write_bytes_atomic(rel, data, kind="method")

    undo: list[tuple[str, Callable[[], object]]] = [("project.json", put_project)]
    for kind, svc, method in methods:
        path = mf.rules_for(kind).method_path
        rel = path(method.method_id) if path is not None else None
        if rel is not None and files.exists(rel):
            undo.append((rel, partial(put_file, rel, files.read_bytes(rel))))
        else:
            undo.append((f"시험 레시피 {method.method_id}", partial(svc.save_method, method)))
    try:
        yield
    except BaseException as e:
        left = []
        for name, put in undo:
            try:
                put()
            except Exception:  # noqa: BLE001 - 나머지도 되돌리고, 못 되돌린 것은 아래에서 알린다
                left.append(name)
        if not left or not isinstance(e, Exception):
            raise
        note = f"처음 값으로 되돌리지 못한 파일이 있습니다: {', '.join(left)}. 사람에게 알리고 화면에서 그 값을 확인하세요"
        if not isinstance(e, MatfitError):
            raise MatfitError(ErrorCode.INTERNAL, f"{internal_error(f'{type(e).__name__}: {e}')} {note}") from e
        e.message = f"{e.message}. {note}"
        raise


def _finite(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _positive(args: Mapping[str, Any], key: str, path: str | None = None) -> float | None:
    v = args.get(key)
    if v is None:
        return None
    if not (_finite(v) and float(v) > 0):
        raise invalid(path or key, f"0보다 큰 유한한 수여야 합니다: {v!r}")
    return float(v)


def _number(args: Mapping[str, Any], key: str, path: str | None = None) -> float | None:
    v = args.get(key)
    if v is None:
        return None
    if not _finite(v):
        raise invalid(path or key, f"유한한 수여야 합니다: {v!r}")
    return float(v)


# ---------------------------------------------------------------- package_get

def _combo_rows(links: Any) -> dict[str, list[dict[str, Any]]]:
    """PKG ID → 조합 상태 행(종류·방법 순서). 조합 표를 못 읽으면 빈 것."""
    try:
        table = links.combo_table()
    except MatfitError:
        table = ()
    out: dict[str, list[dict[str, Any]]] = {}
    for st in table:
        if st.package_id:
            out.setdefault(st.package_id, []).append({"kind": st.kind, "method_id": st.method_id,
                                                      "state": _state(st.state)})
    return out


def _height(pkg: PackageSpec) -> float | None:
    try:
        return float(package_height(pkg))
    except (MatfitError, ValueError, TypeError, IndexError):
        return None


def _package_row(pkg: PackageSpec, combos: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"package_id": pkg.package_id, "kind": pkg.kind, "length_mm": float(pkg.length_mm),
            "width_mm": float(pkg.width_mm), "height_mm": _height(pkg), "layers_n": len(pkg.layers),
            "blocks_n": len(pkg.blocks), "materials": sorted({la.material for la in pkg.layers}),
            "combos": list(combos)}


def _part(pkg: PackageSpec) -> str | None:
    """테이프 시편의 치수가 든 칸 이름("tape" | "frame"). 테이프 시편이 아니거나 치수가 없으면 None."""
    return next((k for k in _SPECIMENS if getattr(pkg, k) is not None), None)


_COMPRESSION_SIZES = ("height_mm", "diameter_mm", "top_diameter_mm", "length_mm", "width_mm")


def _compression_row(pkg: PackageSpec) -> dict[str, Any]:
    """압축 시편의 모양·그 모양이 쓰는 치수·재료(계약 stage29 §11). 압축 시편이 아니면 빈 것."""
    c = pkg.compression
    if c is None:
        return {}
    return {"compression": {"shape": c.shape, **{k: float(getattr(c, k)) for k in SHAPE_SIZES.get(c.shape, ())},
                            "material": c.material}}


def _specimen_row(pkg: PackageSpec) -> dict[str, Any]:
    part = _part(pkg)
    if part is None:
        return _compression_row(pkg)
    (sizes, materials), c = _SPECIMENS[part], getattr(pkg, part)
    return {part: {**({"kind": c.kind} if part == "tape" else {}), **{k: float(getattr(c, k)) for k in sizes},
                   **{k: getattr(c, k) for k in materials}}}


def _balls_row(pkg: PackageSpec) -> dict[str, Any]:
    """볼 배열(계약 ball-array §7). 볼 배열이 아니면 빈 것."""
    b = pkg.balls
    if b is None:
        return {}
    try:
        plan = package_balls(pkg)
        count = plan.count if plan is not None else None
    except (ValueError, TypeError, IndexError, ZeroDivisionError, OverflowError):      # 손으로 고친 파일의 틀린 값
        count = None
    return {"balls": {"diameter_mm": float(b.diameter_mm), "pitch_mm": float(b.pitch_mm), "count": count,
                      "masks": [{k: float(getattr(m, k)) for k in ("length_mm", "width_mm", "offset_x_mm", "offset_y_mm")}
                                for m in b.masks]}}


def _package_detail(pkg: PackageSpec, combos: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "package_id": pkg.package_id, "kind": pkg.kind, "length_mm": float(pkg.length_mm),
        "width_mm": float(pkg.width_mm), "height_mm": _height(pkg),
        "layers": [{"index": i, "name": la.name, "thickness_mm": float(la.thickness_mm), "material": la.material,
                    "material_model": la.material_model, "block": int(la.block)} for i, la in enumerate(pkg.layers)],
        "blocks": [{"index": i, "name": b.name, "length_mm": float(b.length_mm), "width_mm": float(b.width_mm),
                    "on_block": int(b.on_block), "offset_x_mm": float(b.offset_x_mm),
                    "offset_y_mm": float(b.offset_y_mm), "overmold": bool(b.overmold)}
                   for i, b in enumerate(pkg.blocks)],
        **_balls_row(pkg),
        **_specimen_row(pkg),
        "combos": list(combos)}


def _package_get(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    m = app.project_service.load()
    combos = _combo_rows(_links(app))
    pid = args.get("package_id")
    if pid:
        pkg = m.package(str(pid))
        if pkg is None:
            raise _not_found("package_id", f"PKG를 찾을 수 없습니다: {pid} — project_overview의 packages에서 고르세요")
        return fit_budget(_package_detail(pkg, combos.get(pkg.package_id, [])), ("combos", "blocks", "layers"))
    rows = [_package_row(p, combos.get(p.package_id, [])) for p in m.packages[:MAX_PACKAGES]]
    data = {"packages": rows, "packages_more": max(len(m.packages) - MAX_PACKAGES, 0)}
    return fit_budget(data, ("packages",))


PACKAGE_GET = ToolSpec(
    name="package_get", title="PKG 형상 읽기", tier=Tier.R0, since=SINCE, handler=_package_get,
    input_schema=object_schema({"package_id": id_prop("PKG ID(안 주면 PKG 목록)")}),
    hints=_hints(NOT_FOUND=("project_overview",)),
    description=(
        "화면: 2. 모델(시편 설계). PKG와 테이프·압축 시편의 형상을 읽는다. package_id를 안 주면 목록(최대 20): "
        "package_id, kind(layered|imported|tape|compression), length_mm·width_mm·height_mm, layers_n·blocks_n, materials, "
        "combos[{kind, method_id, state}](시험 모델 확정 상태: confirmed|reconfirm 다시 확정 필요|unconfirmed). "
        "주면 그 PKG의 layers[{index, name, thickness_mm, material, material_model, block}]·blocks[{index, name, "
        "length_mm, width_mm, on_block, offset_x_mm, offset_y_mm, overmold(다이를 감싸는 몰딩, 두께는 놓이는 면부터)}]·"
        "balls{지름·간격·개수, masks[]}까지 "
        "준다. 테이프 시편(kind=tape)이면 tape{kind(dcb|enf), "
        "length_mm, width_mm, arm_thickness_mm(판 한 장), tape_thickness_mm, crack_length_mm, arm_material, "
        "tape_material}이나, 듀폰 프레임이면 frame{tape_a_mm·tape_b_mm(바깥 가로·세로), tape_width_mm, "
        "tape_thickness_mm, panel_a_mm·panel_b_mm·panel_thickness_mm(창판), panel_shift_b_mm(창판 벗어남, 고속 전단용), "
        "panel_material, tape_material}도 준다(지그 판·구멍은 method_get kind tape_impact·tape_shear). 압축 시편이면 "
        "compression{shape(cylinder|box|frustum), 치수(_mm), material}도 준다. 고치기는 package_patch(이 index나 "
        "tape·frame·compression 칸)."))


# ---------------------------------------------------------------- package_patch

_LAYER_FIELDS = ("thickness_mm", "material", "material_model")
_BLOCK_FIELDS = ("length_mm", "width_mm", "offset_x_mm", "offset_y_mm")


def _indexed(items: Sequence[Mapping[str, Any]], n: int, what: str) -> dict[int, Mapping[str, Any]]:
    out: dict[int, Mapping[str, Any]] = {}
    for i, it in enumerate(items):
        idx = it.get("index")
        if not isinstance(idx, int) or isinstance(idx, bool) or not 0 <= idx < n:
            raise invalid(f"{what}[{i}].index", f"지금 PKG에 없는 {what} index {idx!r}(0~{n - 1}) — 층·블록 추가·삭제·"
                          "순서 변경은 사람이 GUI에서 합니다", hint=HUMAN_HINT)
        if idx in out:
            raise invalid(f"{what}[{i}].index", f"같은 {what} index {idx}가 두 번 있습니다")
        out[idx] = it
    return out


def _patched(pkg: PackageSpec, args: Mapping[str, Any]) -> tuple[PackageSpec, list[str]]:
    """지금 PKG에 준 칸만 덮은 PKG와 실제로 바뀐 칸 경로(값이 같으면 빠짐)."""
    changed: list[str] = []
    length = _positive(args, "length_mm")
    width = _positive(args, "width_mm")
    layers = list(pkg.layers)
    for idx, it in sorted(_indexed(args.get("layers") or (), len(layers), "layers").items()):
        la = layers[idx]
        upd: dict[str, Any] = {}
        t = _positive(it, "thickness_mm", f"layers[{idx}].thickness_mm")
        if t is not None:
            upd["thickness_mm"] = t
        if it.get("material") is not None:
            upd["material"] = str(it["material"])
        if it.get("material_model") is not None:
            if it["material_model"] not in LAYER_MATERIAL_MODES:
                raise invalid(f"layers[{idx}].material_model", f"알 수 없는 재료 모델 종류입니다: {it['material_model']!r}")
            upd["material_model"] = str(it["material_model"])
        for k, v in upd.items():
            if getattr(la, k) != v:
                changed.append(f"layers[{idx}].{k}")
        layers[idx] = replace(la, **upd)
    blocks = list(pkg.blocks)
    raw_blocks = args.get("blocks") or ()
    if raw_blocks and not blocks:
        raise invalid("blocks", f"PKG {pkg.package_id}는 블록(복합재) PKG가 아닙니다. 블록 추가는 사람이 GUI에서 합니다",
                      hint=HUMAN_HINT)
    by_block = _indexed(raw_blocks, len(blocks), "blocks")
    for idx, it in sorted(by_block.items()):
        b = blocks[idx]
        upd = {}
        for k in ("length_mm", "width_mm"):
            v = _positive(it, k, f"blocks[{idx}].{k}")
            if v is not None:
                upd[k] = v
        for k in ("offset_x_mm", "offset_y_mm"):
            v = _number(it, k, f"blocks[{idx}].{k}")
            if v is not None:
                upd[k] = v
        for k, v in upd.items():
            if getattr(b, k) != v:
                changed.append(f"blocks[{idx}].{k}")
        blocks[idx] = replace(b, **upd)
    # 블록 PKG: PKG 길이·폭 = 바닥 블록(blocks[0]) 길이·폭(단계 16). 한쪽만 주면 다른 쪽도 같이 바꾼다.
    if blocks:
        b0 = blocks[0]
        for key, top in (("length_mm", length), ("width_mm", width)):
            given = by_block.get(0, {}).get(key) is not None
            if top is not None and not given and getattr(b0, key) != top:
                b0 = replace(b0, **{key: top})
                changed.append(f"blocks[0].{key}")
            elif top is None and given:
                if key == "length_mm":
                    length = float(getattr(b0, key))
                else:
                    width = float(getattr(b0, key))
        blocks[0] = b0
    new = replace(pkg, length_mm=pkg.length_mm if length is None else length,
                  width_mm=pkg.width_mm if width is None else width, layers=tuple(layers), blocks=tuple(blocks))
    for k in ("length_mm", "width_mm"):
        if getattr(new, k) != getattr(pkg, k):
            changed.insert(0, k)
    return new, list(dict.fromkeys(changed))


def _patched_specimen(pkg: PackageSpec, part: str, args: Mapping[str, Any]) -> tuple[PackageSpec, list[str]]:
    """지금 테이프 시편에 준 `part`("tape" | "frame") 칸만 덮은 시편과 실제로 바뀐 칸 경로."""
    others = ("length_mm", "width_mm", "layers", "blocks", *(k for k in _SPECIMENS if k != part))
    if any(args.get(k) not in (None, [], {}) for k in others):
        raise invalid(part, f"{'듀폰 프레임' if part == 'frame' else '테이프'} 시편은 {part} 칸으로 고칩니다")
    (sizes, materials), now, given = _SPECIMENS[part], getattr(pkg, part), args.get(part) or {}
    upd: dict[str, Any] = {k: (_number if k in _SIGNED_SIZES else _positive)(given, k, f"{part}.{k}") for k in sizes}
    upd.update({k: given.get(k) for k in materials})
    upd = {k: v for k, v in upd.items() if v is not None and v != getattr(now, k)}
    build = tape_package if part == "tape" else frame_package
    return build(pkg.package_id, replace(now, **upd)), [f"{part}.{k}" for k in upd]


def _patched_compression(pkg: PackageSpec, args: Mapping[str, Any]) -> tuple[PackageSpec, list[str]]:
    """지금 압축 시편에 준 `compression` 칸만 덮은 시편과 실제로 바뀐 칸 경로. 모양을 바꾸면 새 모양이 쓰지 않는 칸은 처음
    값으로 돌아간다(`compression_package`). 치수 검사는 저장(`update_package`)이 한다."""
    others = ("length_mm", "width_mm", "layers", "blocks", *_SPECIMENS)
    if any(args.get(k) not in (None, [], {}) for k in others):
        raise invalid("compression", "압축 시편은 compression 칸으로 고칩니다")
    now, given = pkg.compression, args.get("compression") or {}
    shape = given.get("shape")
    if shape is not None and shape not in SHAPES:
        raise invalid("compression.shape", f"알 수 없는 모양입니다: {shape!r} — {', '.join(SHAPES)} 중 하나")
    upd: dict[str, Any] = {k: _positive(given, k, f"compression.{k}") for k in _COMPRESSION_SIZES}
    upd.update(shape=shape, material=given.get("material"))
    new = compression_package(pkg.package_id, replace(now, **{k: v for k, v in upd.items() if v is not None}))
    shown = ("shape", *SHAPE_SIZES.get(new.compression.shape, ()), "material")
    changed = [f"compression.{k}" for k in shown if getattr(new.compression, k) != getattr(now, k)]
    return new, changed


def _classified_rekey(m: Any, old: PackageSpec, new: PackageSpec) -> None:
    """분류된 재료 키를 쓰던 층의 재료 키를 바꾸면(단계 22 K5 검증 수정) POLICY_DENIED `MATERIAL_CLASSIFIED`.

    바꾼 키가 분류되지 않았거나 다른 계열이면 그 층은 분류(물리 타당성 가드·카탈로그 기본 한계)를 잃는다 — 그 뒤 카탈로그
    한계 밖 범위·한계가 NONDEFAULT·미판정으로만 드러났다. 분류를 새 키로 옮기지 않고 거절한다: 같은 재료인지(기준값·
    범위·한계·카드 연결도 같이 옮길지, 옛 키를 다른 층·PKG가 쓰는지)는 사람이 판단할 일이라서다. 새 키가 같은 계열로
    분류돼 있으면 가드가 그대로라 허용한다. 재료 키 바꾸기는 사람이 GUI에서 한다."""
    fams = {f.material: f.family_id for f in getattr(m, "material_families", ())}
    part = _part(old)
    if old.compression is not None and new.compression is not None:
        pairs = [("compression.material", old.compression.material, new.compression.material)]
    elif part is not None:
        pairs = [(f"{part}.{k}", getattr(getattr(old, part), k), getattr(getattr(new, part), k)) for k in _SPECIMENS[part][1]]
    else:
        pairs = [(f"layers[{i}].material", a.material, b.material) for i, (a, b) in enumerate(zip(old.layers, new.layers))]
    for i, (path, was, now) in enumerate(pairs):
        fid = fams.get(was)
        if was == now or not fid or fams.get(now) == fid:
            continue
        raise guard.GuardError(
            ErrorCode.POLICY_DENIED,
            f"{path}: 종류가 지정된 재료 이름 {was}({fid})를 {now}(으)로 바꿀 수 없습니다. 바꾸면 그 층이 "
            "재료 종류(물리 타당성 검사·참고값표의 물리 한계)를 잃습니다. 재료 이름 바꾸기는 사람이 GUI에서 합니다"
            "(request_human_action)", hint=HUMAN_HINT, retryable=False,
            detail=(("reason", "MATERIAL_CLASSIFIED"), *((("index", str(i)),) if path.startswith("layers") else ()),
                    ("material", was), ("family_id", fid), ("new_material", now)),
            issues=(Issue(ErrorCode.POLICY_DENIED, path, f"종류가 지정된 재료 이름 {was}({fid})는 도구로 바꾸지 않습니다"),))


def _package_patch(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    with guard.write_project(ctx, args) as app:
        ps = app.project_service
        pid = str(args["package_id"])
        m = ps.load()
        pkg = m.package(pid)
        if pkg is None:
            raise _not_found("package_id", f"PKG를 찾을 수 없습니다: {pid}", hint=("package_get",))
        if is_imported(pkg):
            raise invalid("package_id", f"가져온 PKG(kind=imported) {pid}는 도구로 고치지 않습니다. 사람이 GUI에서 "
                          "가져오기를 다시 합니다(request_human_action kind setup)", hint=HUMAN_HINT)
        part = _part(pkg)
        if is_tape(pkg) and part is None:                       # 손상된 파일: 층도 치수도 없다
            raise invalid("package_id", f"테이프 시편 {pid}에 치수와 재료 정보가 없어 도구로 고칠 수 없습니다. 사람이 GUI의 "
                          "시편 설계 탭에서 지우고 새로 만듭니다(request_human_action kind setup)", hint=HUMAN_HINT)
        squeeze = is_compression(pkg) and pkg.compression is not None
        wrong = next((k for k in _SPECIMENS if args.get(k)), None) if part is None else None
        if wrong is not None:
            raise invalid(wrong, f"PKG {pid}는 테이프 시편이 아닙니다")
        if args.get("compression") and not squeeze:
            raise invalid("compression", f"PKG {pid}는 압축 시편이 아닙니다")
        new, changed = (_patched_compression(pkg, args) if squeeze else
                        _patched(pkg, args) if part is None else _patched_specimen(pkg, part, args))
        _classified_rekey(m, pkg, new)
        if changed:
            ps.update_package(new, allow_drop_blocks=False)
        after = ps.load().package(pid) or new
        stale = [row for row in _combo_rows(_links(app)).get(pid, []) if row["state"] != "confirmed"]
        found = coupon_issues(after.tape) if after.tape is not None else \
            specimen_warnings(after.compression) if after.compression is not None else None
        warnings = {} if found is None else {"warnings": [i.message for i in found if i.severity == "warning"]}
        data = {"package_id": pid, "changed": changed, "height_mm": _height(after), "stale_combos": stale, **warnings,
                **guard.result_meta(app)}
    return fit_budget(data, ("stale_combos", "changed"))


MODE_HELP = (f"재료 모델 종류: {', '.join(f'{m} {MODE_KO[m]}' for m in LAYER_MATERIAL_MODES)}. brittle은 소성 없이 인장 파단응력"
             "(tens_stress, 필수)에서 깨진다. ball_layer는 솔더 볼이 띄엄띄엄 놓인 층을 방향별 등가 탄성으로 바꾼다"
             "(솔더 본래 rho·static_e와 채움 비율 ball_fill 필수)")
_LAYER_ITEM = {"type": "object", "additionalProperties": False, "required": ["index"], "properties": {
    "index": {"type": "integer", "minimum": 0, "description": "package_get layers[].index(지금 있는 층만)"},
    "thickness_mm": {"type": "number", "description": "두께 mm(> 0)"},
    "material": {"type": "string", "maxLength": 32, "description": "재료 이름(영문 소문자·숫자·_)"},
    "material_model": {"type": "string", "enum": list(LAYER_MATERIAL_MODES), "description": MODE_HELP}}}
_BLOCK_ITEM = {"type": "object", "additionalProperties": False, "required": ["index"], "properties": {
    "index": {"type": "integer", "minimum": 0, "description": "package_get blocks[].index(지금 있는 블록만)"},
    "length_mm": {"type": "number", "description": "블록 길이 mm(> 0)"},
    "width_mm": {"type": "number", "description": "블록 폭 mm(> 0)"},
    "offset_x_mm": {"type": "number", "description": "놓이는 블록 중심 → 이 블록 중심 x mm"},
    "offset_y_mm": {"type": "number", "description": "놓이는 블록 중심 → 이 블록 중심 y mm"}}}

_TAPE_ITEM = {"type": "object", "additionalProperties": False, "properties": {
    "length_mm": {"type": "number", "description": "시편 길이 mm(> 0)"},
    "width_mm": {"type": "number", "description": "시편 폭 mm(> 0)"},
    "arm_thickness_mm": {"type": "number", "description": "판 한 장의 두께 mm(> 0, 위아래 판이 같다)"},
    "tape_thickness_mm": {"type": "number", "description": "테이프 두께 mm(> 0)"},
    "crack_length_mm": {"type": "number", "description": "초기 균열 길이 mm(시편 끝에서 테이프가 시작하는 곳까지, 시편 길이보다 짧게)"},
    "arm_material": {"type": "string", "maxLength": 32, "description": "판의 재료 이름(영문 소문자·숫자·_)"},
    "tape_material": {"type": "string", "maxLength": 32, "description": "테이프의 재료 이름(판과 다르게)"}}}

_COMPRESSION_ITEM = {"type": "object", "additionalProperties": False, "properties": {
    "shape": {"type": "string", "enum": list(SHAPES),
              "description": "모양(cylinder 원기둥, box 직육면체, frustum 원뿔대). 바꾸면 새 모양이 쓰지 않는 치수는 처음 값으로"},
    "height_mm": {"type": "number", "description": "높이 mm(> 0, 평판 사이 방향)"},
    "diameter_mm": {"type": "number", "description": "지름 mm(원기둥) 또는 아랫면 지름 mm(원뿔대, 아래 평판에 닿는 면)"},
    "top_diameter_mm": {"type": "number", "description": "윗면 지름 mm(원뿔대만)"},
    "length_mm": {"type": "number", "description": "길이 mm(직육면체만)"},
    "width_mm": {"type": "number", "description": "폭 mm(직육면체만)"},
    "material": {"type": "string", "maxLength": 32, "description": "재료 이름(영문 소문자·숫자·_)"}}}

_FRAME_ITEM = {"type": "object", "additionalProperties": False, "properties": {
    **{name: {"type": "number", "description": f"{label} mm({lo:g} ~ {hi:g})"} for name, label, lo, hi in FRAME_SIZES},
    "panel_shift_b_mm": {"type": "number", "description": "창판 벗어남(위로) mm: 테이프 중심에서 창판 중심까지. 고속 전단용 시편만 쓰고 "
                         "테이프 고속(노멀)은 0"},
    "panel_material": {"type": "string", "maxLength": 32, "description": "창판의 재료 이름(영문 소문자·숫자·_)"},
    "tape_material": {"type": "string", "maxLength": 32, "description": "테이프의 재료 이름(창판과 다르게)"}}}

PACKAGE_PATCH = ToolSpec(
    name="package_patch", title="PKG 칸 고치기", tier=Tier.R1, since=SINCE, handler=_package_patch,
    input_schema=with_hash({
        "package_id": id_prop("고칠 PKG ID"),
        "length_mm": {"type": "number", "description": "PKG 길이 mm(> 0)"},
        "width_mm": {"type": "number", "description": "PKG 폭 mm(> 0)"},
        "layers": {"type": "array", "maxItems": MAX_LAYER_PATCH, "items": _LAYER_ITEM,
                   "description": "고칠 층(index로 지정, 준 칸만 바뀜)"},
        "blocks": {"type": "array", "maxItems": MAX_BLOCK_PATCH, "items": _BLOCK_ITEM,
                   "description": "고칠 블록(블록 PKG만, index로 지정)"},
        "tape": {**_TAPE_ITEM, "description": "DCB·ENF 테이프 시편에서 고칠 칸(준 칸만 바뀜)"},
        "frame": {**_FRAME_ITEM, "description": "듀폰 프레임 시편에서 고칠 칸(준 칸만 바뀜)"},
        "compression": {**_COMPRESSION_ITEM, "description": "압축 시편에서 고칠 칸(준 칸만 바뀜)"},
    }, ["package_id"]),
    hints=_hints(CONFLICT=("project_overview",), NOT_FOUND=("package_get",), INVALID_INPUT=("package_get",)),
    description=(
        "화면: 2. 모델(시편 설계). 지금 PKG에 준 칸만 덮어 저장한다(길이·폭, 층 두께·재료·재료 모델 종류, 블록 치수·오프셋). "
        "층·블록의 추가·삭제·순서 변경은 하지 않는다(없는 index → INVALID_INPUT, 사람이 GUI에서). 가져온 PKG(imported)는 "
        "고치지 않는다. 테이프 시편(kind=tape)은 DCB·ENF면 tape 칸, 듀폰 프레임이면 frame 칸으로만 고친다(length_mm·width_mm·layers·blocks → "
        "INVALID_INPUT). 압축 시편(kind=compression)은 compression 칸(모양·치수·재료)으로만 고친다(치수가 틀리면 INVALID_INPUT). "
        "종류가 지정된 층의 재료 이름을 다른(같은 재료 종류로 지정되지 않은) 이름으로 바꾸면 POLICY_DENIED "
        "MATERIAL_CLASSIFIED(사람만 가능 — request_human_action). 블록 PKG는 PKG 길이·폭과 바닥 블록(blocks[0])이 같이 "
        "바뀐다. 형상이 바뀌면 그 PKG의 시험 모델은 다시 확정해야 한다(stale_combos — combo_confirm). "
        "expected_manifest_hash 필수(project_overview·직전 쓰기 결과). data: package_id, changed(바뀐 칸 경로, 비면 쓰지 "
        "않음), height_mm, stale_combos, warnings(DCB·ENF·압축 시편만, 치수 경고 글), manifest_hash, project_root. 길이 mm."))


# ---------------------------------------------------------------- model_preview

def _check_row(c: Any, case_id: str | None) -> dict[str, Any]:
    return {"name": str(c.name), "passed": bool(c.passed), "detail": clip_text(c.detail, 160), "limit": str(c.limit),
            "case_id": case_id}


def _failed_checks(e: MatfitError, case_id: str | None) -> list[dict[str, Any]]:
    """MESH_INVALID 오류의 issues(`"<detail> (한도 <limit>)"`) → 실패한 검사 행."""
    out = []
    for i in e.issues:
        detail, sep, rest = i.message.rpartition(" (한도 ")
        limit = rest[:-1] if sep and rest.endswith(")") else ""
        out.append({"name": i.path, "passed": False, "detail": clip_text(detail if sep else i.message, 160),
                    "limit": limit, "case_id": case_id})
    return out


def _mesh_counts(mesh: Any) -> tuple[int, int]:
    return int(mesh.nodes.shape[0]), int(mesh.elements.shape[0])


def _model_preview(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    links = _links(app)
    kind, method_id, pid = str(args["kind"]), str(args["method_id"]), str(args["package_id"])
    svc = _source(links, kind)
    if app.project_service.load().package(pid) is None:
        raise _not_found("package_id", f"PKG 없음: {pid}")
    method = svc.method(method_id)                      # 없으면 NOT_FOUND
    models: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    ok = True
    if callable(getattr(svc, "preview_combo", None)):   # 조건마다 모델(굽힘)
        for cond in method.conditions:
            try:
                built = svc.preview_combo(method_id, pid, keys=[cond.key])
            except MatfitError as e:
                if e.code != ErrorCode.MESH_INVALID:
                    raise
                ok = False
                checks += _failed_checks(e, f"{method_id}:{cond.key}")
                continue
            for b in built:
                nodes, elems = _mesh_counts(b.mesh)
                models.append({"model_id": b.model_id, "case_id": b.case.case_id, "nodes_n": nodes,
                               "elements_n": elems})
                checks += [_check_row(c, b.case.case_id) for c in b.mesh.checks]
                ok = ok and bool(b.mesh.ok)
    elif callable(getattr(svc, "generate_combo", None)):  # 조합 하나 = 모델 하나(시험기·테이프)
        pv = svc.generate_combo(method_id, pid)
        nodes, elems = _mesh_counts(pv.mesh)
        models.append({"model_id": combo_id(method_id, pid), "case_id": None, "nodes_n": nodes, "elements_n": elems})
        checks += [_check_row(c, None) for c in pv.checks]
        warnings += [clip_text(w.message, 200) for w in pv.warnings]
        ok = bool(pv.ok)
    else:
        raise invalid("kind", f"시험 종류 {kind}는 모델 미리보기를 지원하지 않습니다", hint=COMBO_HINT)
    failed_first = sorted(checks, key=lambda c: c["passed"])  # 실패한 검사를 앞에(줄일 때 남게)
    data = {"kind": kind, "method_id": method_id, "package_id": pid, "ok": ok, "models": models,
            "checks": failed_first[:MAX_CHECKS], "checks_more": max(len(failed_first) - MAX_CHECKS, 0),
            "warnings": warnings}
    return fit_budget(data, ("checks", "warnings", "models"))


MODEL_PREVIEW = ToolSpec(
    name="model_preview", title="모델 미리보기", tier=Tier.R0, since=SINCE, handler=_model_preview,
    input_schema=object_schema({
        "kind": {"type": "string", "maxLength": 20, "description": "시험 종류(combo_status의 kind: bend 굽힘·rig 시험기·tape 테이프 정적·tape_impact 테이프 고속·tape_shear 테이프 고속 전단·compression 압축)"},
        "method_id": id_prop("시험 레시피(방법) ID"),
        "package_id": id_prop("PKG ID"),
    }, ["kind", "method_id", "package_id"]),
    hints=_hints(NOT_FOUND=COMBO_HINT, INVALID_INPUT=COMBO_HINT),
    description=(
        "화면: 2. 모델(미리보기). 시험 레시피(방법)와 PKG 한 쌍의 해석 모델을 확정 없이 만들어 메쉬 검사를 본다(파일을 "
        "쓰지 않는다, 몇 초 걸릴 수 있다). data: ok(모든 검사 통과), models[{model_id, case_id(굽힘 조건, 시험기·테이프는 null), "
        "nodes_n, elements_n}], checks[{name, passed, detail, limit, case_id}](실패한 것 먼저), warnings(형상 경고). "
        "메쉬 검사 실패는 오류가 아니라 ok: false — PKG·방법을 고친 뒤 다시 본다. 통과하면 combo_confirm으로 확정한다."))


# ---------------------------------------------------------------- combo_status

def _method_rows(links: Any, kinds: Iterable[str]) -> list[dict[str, Any]]:
    out = []
    for k in kinds:
        svc = links.service(k)
        for mid in svc.methods():
            try:
                applies = list(svc.applies_to(mid))
                n = sum(1 for i in svc.method_issues(mid) if i.severity == "error")
            except MatfitError:
                applies, n = [], 1
            out.append({"kind": k, "method_id": mid, "applies_to": applies, "issues_n": n})
    return out


def _combo_status(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    links = _links(app)
    kind = args.get("kind") or None
    if kind is not None:
        _source(links, str(kind))
    kinds = (str(kind),) if kind is not None else _combo_kinds(links)
    table = links.combo_table(kind)
    combos = [{"kind": st.kind, "method_id": st.method_id, "package_id": st.package_id or None,
               "combo_id": st.combo_id or None, "state": _state(st.state),
               "reason": clip_text(st.reason, REASON_MAX) or None, "cases_n": len(st.cases)} for st in table]
    methods = _method_rows(links, kinds)
    m = app.project_service.load()
    stale_map = links.stale(kind)
    stale = []
    for cid, why in stale_map.items():
        case = m.case(cid)
        stale.append({"case_id": cid, "kind": link_kind(case) if case is not None else None,
                      "reason": clip_text(why, REASON_MAX)})
    data = {"combos": combos[:MAX_COMBOS], "combos_more": max(len(combos) - MAX_COMBOS, 0),
            "methods": methods[:MAX_METHODS], "methods_more": max(len(methods) - MAX_METHODS, 0),
            "stale_cases": stale[:MAX_STALE], "stale_cases_more": max(len(stale) - MAX_STALE, 0),
            "flags": sorted(f"STALE_RECIPE:{cid}" for cid in stale_map)}
    return fit_budget(data, ("combos", "stale_cases", "methods", "flags"))


COMBO_STATUS = ToolSpec(
    name="combo_status", title="PKG별 시험 모델 확정 현황", tier=Tier.R0, since=SINCE, handler=_combo_status, core=True,
    input_schema=object_schema({"kind": {"type": "string", "maxLength": 20,
                                         "description": "시험 종류(bend 굽힘, rig 시험기, tape 테이프 정적, tape_impact 테이프 고속, tape_shear 테이프 고속 전단, compression 압축). 안 주면 전부"}}),
    hints=_hints(INVALID_INPUT=("project_overview",)),
    description=(
        "화면: 2. 모델(PKG별 확정 현황). 시험 레시피 × PKG 한 쌍마다 확정 상태를 준다: combos[{kind, method_id, "
        "package_id, combo_id, state: confirmed 확정|reconfirm 다시 확정 필요|unconfirmed 미확정, reason, cases_n}]"
        "(확정 모델이 지금 방법·PKG와 맞으면 confirmed, 확정 뒤 바뀌었으면 reconfirm, 확정 전이면 unconfirmed), "
        "methods[{kind, method_id, applies_to 대상 PKG, issues_n(오류 수)}], stale_cases[{case_id, kind, reason}]"
        "(반영된 확정 모델이 지금과 달라 다시 확정해야 하는 케이스), flags[STALE_RECIPE:<case>]. 실행(run_submit) "
        "전에 계획 케이스의 PKG별 확정이 confirmed인지 본다. 확정은 combo_confirm(확정·실행 등급)."))


# ---------------------------------------------------------------- combo_confirm

def _combo_confirm(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    with guard.write_project(ctx, args) as app:
        links = _links(app)
        kind, method_id = str(args["kind"]), str(args["method_id"])
        svc = _source(links, kind)
        pids = list(dict.fromkeys(str(p) for p in args["package_ids"]))
        m = app.project_service.load()
        for i, p in enumerate(pids):
            if m.package(p) is None:
                raise _not_found(f"package_ids[{i}]", f"PKG 없음: {p}", hint=("package_get",))
        method = svc.method(method_id)                  # 방법이 없으면 NOT_FOUND
        current = list(method.applies_to)
        with _undo_on_error(app, (kind, svc, method)):
            # 확정에 성공한 PKG만 대상에 더한다(빼기는 사람 전용). 이 시험에 쓸 수 없는 PKG·시편은 확정이 `package_test_issue`로
            # 먼저 거절하므로 대상에 남지 않는다
            results = links.confirm_combos(kind, method_id, pids)
            added = [p for p, r in zip(pids, results) if r.error is None and p not in current]
            if added:
                links.set_applies_to(kind, method_id, current + added)
        info = ctx.call_info
        rows = []
        for p, r in zip(pids, results):
            err = r.error
            rows.append({"package_id": p, "combo_id": r.combo_id, "ok": err is None,
                         "error_code": None if err is None else str(err.code),
                         "message": None if err is None else clip_text(err.message, 300),
                         "linked_case_ids": list(r.linked)})
            if info is not None and err is None:
                info.add_created("combo", r.combo_id)
        data = {"results": rows, "added_applies_to": added, **guard.result_meta(app)}
    return fit_budget(data, ("results",))


COMBO_CONFIRM = ToolSpec(
    name="combo_confirm", title="PKG별 시험 모델 확정", tier=Tier.R2, since=SINCE, handler=_combo_confirm, core=True,
    input_schema=with_hash({
        "kind": {"type": "string", "maxLength": 20, "description": "시험 종류(combo_status의 kind)"},
        "method_id": id_prop("시험 레시피(방법) ID"),
        "package_ids": {"type": "array", "maxItems": MAX_PACKAGE_IDS, "items": {"type": "string", "maxLength": ID_MAX},
                        "description": "확정할 PKG ID(1~20). 방법의 대상 PKG에 없으면 확정한 뒤 더한다(빼지 않음)"},
    }, ["kind", "method_id", "package_ids"]),
    hints=_hints(CONFLICT=("project_overview",), NOT_FOUND=COMBO_HINT, INVALID_INPUT=COMBO_HINT),
    description=(
        "화면: 2. 모델(PKG별 확정, R2 실행까지 모드). 시험 레시피 × PKG 한 쌍을 확정한다(= [시험 레시피 확정]): PKG마다 "
        "모델을 만들어 메쉬 검사 → 확정 모델 저장 → 조건별 케이스에 조건 사본을 만들어 반영. 방법의 대상 PKG에 없던 PKG는 "
        "확정에 성공하면 더한다(실패하면 더하지 않음, 빼기는 사람만). 메쉬를 만들어 오래 걸릴 수 있다(그동안 GUI 저장이 "
        "기다림). PKG별 실패는 오류가 아니라 "
        "results 행(ok false, error_code·message). 먼저 model_preview로 검사를 본다. expected_manifest_hash 필수. "
        "data: results[{package_id, combo_id, ok, error_code, message, linked_case_ids(이 확정 모델이 반영된 케이스)}], "
        "added_applies_to, "
        "manifest_hash, project_root."))


# ---------------------------------------------------------------- case_set

_LOAD_KEYS = ("velocity_mm_s", "mass_g", "dt2ms_s", "clear_dt2ms")
_FRICTION_KEYS = ("friction_static", "friction_dynamic", "friction_decay")


def _case_row(ps: Any, case: Any) -> dict[str, Any]:
    ld = dict(case.load)
    mass = ld.get("mass")
    return {"case_id": case.case_id, "velocity_mm_s": ld.get("velocity"),
            "mass_g": None if mass is None else float(mass) * G_PER_TON, "dt2ms_s": ld.get(DT2MS_KEY),
            "end_time_s": ld.get("end_time"), "end_time_manual": bool(case.end_time_manual),
            "end_time_auto_s": ps.auto_end_time(case.case_id), "friction_static": float(case.friction_static),
            "friction_dynamic": case.friction_dynamic, "friction_decay": float(case.friction_decay)}


def _case_flags(row: Mapping[str, Any]) -> tuple[str, ...]:
    nd = end_time_nondefault(bool(row["end_time_manual"]), row["end_time_s"], row["end_time_auto_s"])
    return tuple(f for f in data_flags(row["case_id"], has_data=True, end_time_flag=nd))


def _check_case_set(args: Mapping[str, Any], cases: Sequence[Any]) -> None:
    """쓰기 전에 모든 입력을 검사한다(하나라도 틀리면 아무것도 쓰지 않는다)."""
    given = [k for k in (*_LOAD_KEYS, "end_time_s", *_FRICTION_KEYS) if args.get(k) not in (None, False)]
    if not given and not args.get("end_time_auto"):
        raise invalid("case_ids", "바꿀 칸이 없습니다(velocity_mm_s·mass_g·dt2ms_s·end_time_s·end_time_auto·마찰 중 하나 이상)")
    if args.get("end_time_s") is not None and args.get("end_time_auto"):
        raise invalid("end_time_auto", "end_time_s와 end_time_auto를 함께 줄 수 없습니다")
    if args.get("dt2ms_s") is not None and args.get("clear_dt2ms"):
        raise invalid("clear_dt2ms", "dt2ms_s와 clear_dt2ms를 함께 줄 수 없습니다")
    _positive(args, "velocity_mm_s")
    _positive(args, "mass_g")
    _number(args, "dt2ms_s")
    _positive(args, "end_time_s")
    fs = args.get("friction_static")
    if fs is None and (args.get("friction_dynamic") is not None or args.get("friction_decay") is not None):
        raise invalid("friction_static", "friction_dynamic·friction_decay는 friction_static과 함께 줘야 합니다")
    if fs is not None:
        bad = [i for i in friction_issues(fs, args.get("friction_dynamic"), args.get("friction_decay") or 0.0,
                                          "friction") if i.severity == "error"]
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, "마찰 값이 맞지 않습니다: " + "; ".join(i.message for i in bad),
                              issues=tuple(Issue(ErrorCode.INVALID_INPUT, "friction_static", i.message) for i in bad))
    default_friction = fs is not None and float(fs) == 0.0 and args.get("friction_dynamic") is None \
        and not args.get("friction_decay")
    for i, c in enumerate(cases):
        kind = TEST_KINDS.get(c.test_id)
        if args.get("mass_g") is not None and "mass" not in dict(c.load):
            raise invalid(f"case_ids[{i}]", f"{c.case_id}: 질량 칸이 없는 시험입니다({c.test_id}). mass_g는 충격 시험만 쓸 수 있습니다")
        if (args.get("dt2ms_s") is not None or args.get("clear_dt2ms")) and not getattr(kind, "mass_scaling", False):
            raise invalid(f"case_ids[{i}]", f"{c.case_id}: Time step(dt2ms)을 쓸 수 없는 시험입니다({c.test_id})")
        if fs is not None and not default_friction and not friction_allowed(c.test_id):
            raise invalid(f"case_ids[{i}]", f"{friction_only_message()}: {c.case_id}")


def _case_methods(app: Any, cases: Sequence[Any]) -> list[tuple[str, Any, Any]]:
    """케이스가 조건으로 쓰는 시험 레시피: (종류, 서비스, 방법). 읽을 수 없는 것은 뺀다."""
    links = getattr(app, "recipe_links", None)
    out: dict[tuple[str, str], tuple[str, Any, Any]] = {}
    for c in cases:
        kind, mid = link_kind(c), condition_method(c.condition_id) if c.condition_id else None
        svc = links.service(kind) if links is not None and kind and mid else None
        if svc is None or (kind, mid) in out:
            continue
        try:
            out[str(kind), str(mid)] = (str(kind), svc, svc.method(mid))
        except MatfitError:
            continue
    return list(out.values())


def _case_set(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    with guard.write_project(ctx, args) as app:
        ps = app.project_service
        before = ps.load()
        ids = list(dict.fromkeys(str(c) for c in args["case_ids"]))
        missing = [(i, c) for i, c in enumerate(ids) if before.case(c) is None]
        if missing:
            raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 케이스입니다: {', '.join(c for _, c in missing)}",
                              issues=tuple(Issue(ErrorCode.NOT_FOUND, f"case_ids[{i}]", c) for i, c in missing))
        cases = [before.case(c) for c in ids]
        _check_case_set(args, cases)
        mass_g = args.get("mass_g")
        # 한 잠금 안: 하나라도 실패하면 처음 내용으로 되돌린다(전부 또는 없음). 마찰은 시험 레시피 파일에도 쓴다
        with _undo_on_error(app, *(_case_methods(app, cases) if args.get("friction_static") is not None else ())):
            if any(args.get(k) not in (None, False) for k in _LOAD_KEYS):
                ps.set_case_loads(ids, velocity=args.get("velocity_mm_s"),
                                  mass=None if mass_g is None else float(mass_g) / G_PER_TON,
                                  dt2ms=args.get("dt2ms_s"), clear_dt2ms=bool(args.get("clear_dt2ms")))
            if args.get("end_time_s") is not None or args.get("end_time_auto"):
                t = None if args.get("end_time_auto") else float(args["end_time_s"])
                for cid in ids:
                    ps.set_end_time(cid, t)
            if args.get("friction_static") is not None:
                ps.set_friction(ids, float(args["friction_static"]), args.get("friction_dynamic"),
                                float(args.get("friction_decay") or 0.0))
        info = ctx.call_info
        if info is not None:
            info.warnings += [f"friction_method: {clip_text(w.message, 180)}" for w in ps.last_friction_warnings]
        after = ps.load()
        rows = [_case_row(ps, after.case(c)) for c in ids]
        changed = [c for c in ids if after.case(c) != before.case(c)]
        flags = sorted({f for r in rows for f in _case_flags(r)})
        data = {"cases": rows, "changed": changed, "flags": flags, **guard.result_meta(app)}
    return fit_budget(data, ("cases",))


_NUM = {"type": "number"}

CASE_SET = ToolSpec(
    name="case_set", title="케이스 하중·종료 시간·마찰", tier=Tier.R1, since=SINCE, handler=_case_set,
    input_schema=with_hash({
        "case_ids": {"type": "array", "maxItems": MAX_CASE_IDS, "items": {"type": "string", "maxLength": ID_MAX},
                     "description": "바꿀 케이스 ID(1~50, 같은 값을 모두에)"},
        "velocity_mm_s": {**_NUM, "description": "하중 속도 mm/s(> 0)"},
        "mass_g": {**_NUM, "description": "충격체 질량 g(> 0, 질량 칸이 있는 충격 시험만, 저장은 ton)"},
        "dt2ms_s": {**_NUM, "description": "Time step(DT2MS) s(음수 = mass scaling, 지원 시험만)"},
        "clear_dt2ms": {"type": "boolean", "default": False, "description": "Time step 지정을 지운다"},
        "end_time_s": {**_NUM, "description": "종료 시간 s(> 0)를 직접 정한다(자동 재계산 안 함)"},
        "end_time_auto": {"type": "boolean", "default": False,
                          "description": "종료 시간을 자동(시험 데이터 끝점 기준)으로 돌린다"},
        "friction_static": {**_NUM, "description": "지그↔시편 정적 마찰 μs(0~1, 굽힘 3점·4점만)"},
        "friction_dynamic": {**_NUM, "description": "동적 마찰 μd(0~1, 안 주면 = μs)"},
        "friction_decay": {**_NUM, "description": "감쇠 계수 DC s/mm(≥ 0, 안 주면 0)"},
    }, ["case_ids"]),
    hints=_hints(CONFLICT=("project_overview",), NOT_FOUND=("project_overview",), INVALID_INPUT=("data_summary",)),
    description=(
        "화면: 3. 시험 케이스·데이터(하중). 케이스 하중(속도 mm/s·질량 g·Time step s), 종료 시간(직접 s 또는 자동), 지그 마찰을 한 "
        "번에 쓴다. 준 칸만 바뀌고 같은 값이 모든 case_ids에 들어간다. 한 잠금 안에서 전부 쓰거나, 하나라도 틀리면 아무것도 "
        "쓰지 않는다. 자동 종료 시간 케이스는 하중이 바뀌면 다시 계산된다. 직접 정한 종료 시간이 자동값과 다르면 "
        "flags에 NONDEFAULT_END_TIME:<case>(경고, 결과 요약에도 남음). expected_manifest_hash 필수. data: cases[{case_id, "
        "velocity_mm_s, mass_g, dt2ms_s, end_time_s, end_time_manual, end_time_auto_s, friction_static, …}], changed, "
        "flags, manifest_hash, project_root."))


# ---------------------------------------------------------------- method_get

METHOD_HINT = ("method_get",)
_KIND_PROP = {"type": "string", "maxLength": 20, "description": "시험 종류(combo_status의 kind)"}


def _confirmed(svc: Any, method: Any) -> list[str]:
    """이 방법 값 그대로 확정돼 있는 대상(저장하지 않은 값도 볼 수 있다)."""
    return [p for p in method.applies_to
            if _state(svc.combo_status(method.method_id, p, method).state) == "confirmed"]


def _issue_rows(issues: Iterable[Issue]) -> list[dict[str, Any]]:
    """방법 검사 결과 행(오류 먼저)."""
    rows = sorted(issues, key=lambda i: i.severity != "error")
    return [{"path": i.path, "message": clip_text(i.message, REASON_MAX), "severity": i.severity}
            for i in rows[:MAX_METHOD_ISSUES]]


def _method_list(kind: str, svc: Any, prefix: str) -> dict[str, Any]:
    rows = []
    for mid in (m for m in svc.methods() if m.startswith(prefix)):
        try:
            m = svc.method(mid)
            rows.append({"method_id": mid, "applies_to": list(m.applies_to), "confirmed": _confirmed(svc, m),
                         "condition_ids": list(mf.condition_ids(m)), "error": None})
        except MatfitError as e:                # 읽을 수 없는 방법도 목록에서 빠지지 않게
            rows.append({"method_id": mid, "applies_to": [], "confirmed": [], "condition_ids": [],
                         "error": clip_text(e.message, REASON_MAX)})
    return {"kind": kind, "methods": rows[:MAX_METHODS], "methods_more": max(len(rows) - MAX_METHODS, 0)}


def _method_get(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    kind = str(args["kind"])
    svc = _source(_links(app), kind)
    mid, prefix = str(args.get("method_id") or ""), str(args.get("prefix") or "")
    if not mid:
        return fit_budget(_method_list(kind, svc, prefix), ("methods",))
    m = svc.method(mid)                                 # 없으면 NOT_FOUND
    rules = mf.rules_for(kind)
    defaults = rules.defaults(m, app.project_service.jig_defaults)
    values = [{"path": f.path, "value": f.value, "unit": f.unit, "label": f.label,
               **({"choices": list(f.choices)} if f.choices else {}),
               **({"default": defaults[f.path]} if f.value is None and f.path in defaults else {}),
               **({"read_only": f.read_only} if f.read_only else {})}
              for f in mf.method_fields(kind, m) if f.path.startswith(prefix)]
    data = {"kind": kind, "method_id": mid, "applies_to": list(m.applies_to), "confirmed": _confirmed(svc, m),
            "condition_ids": list(mf.condition_ids(m)), "base_hash": mf.method_hash(m), "values": values,
            "unused": list(rules.unused(m)), "issues": _issue_rows(svc.method_issues(mid))}
    return fit_budget(fit_budget(data, ("issues",)), ("values", "condition_ids", "applies_to", "confirmed"))


METHOD_GET = ToolSpec(
    name="method_get", title="시험 레시피 값 읽기", tier=Tier.R0, since=SINCE_METHOD, handler=_method_get,
    input_schema=object_schema({
        "kind": _KIND_PROP,
        "method_id": id_prop("시험 레시피(방법) ID(안 주면 이 종류의 목록)"),
        "prefix": {"type": "string", "maxLength": PATH_TEXT_MAX,
                   "description": "이 글로 시작하는 path만(예: chit.mesh). method_id를 안 주면 이 글로 시작하는 method_id만. "
                                  "values_more·methods_more가 0보다 클 때 나눠 읽는다"},
    }, ["kind"]),
    hints=_hints(NOT_FOUND=COMBO_HINT, INVALID_INPUT=COMBO_HINT),
    description=(
        "화면: 2. 모델(시험 레시피의 지그·마찰·메쉬 값). method_id를 안 주면 이 종류의 목록 methods[{method_id, applies_to 대상, "
        "confirmed 확정된 대상, condition_ids, error}]. 주면 고칠 수 있는 값을 모두 준다: values[{path, value(null = 비어 "
        "있음), unit, label, choices(고를 수 있는 값), default(비어 있을 때 쓰는 값, 알 때만), read_only(도구로는 못 고치는 까닭)}], unused(지금 값에서는 모델에 쓰지 않는 묶음의 path), applies_to, confirmed, "
        "condition_ids(case_add의 condition_id), issues[{path, message, severity}](값과 대상이 맞지 않는 곳), "
        "base_hash(method_patch에 그대로 넣는다). 시험기 설정·번호 시작값·시험 종류는 고칠 수 없어 values에 없다. 값은 method_patch로 "
        "고치고 combo_confirm으로 다시 확정한다. 읽기만 한다."))


# ---------------------------------------------------------------- method_patch

def _method_patch(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    with guard.write_project(ctx, args) as app:
        links = _links(app)
        kind, mid = str(args["kind"]), str(args["method_id"])
        svc = _source(links, kind)
        old = svc.method(mid)                           # 없으면 NOT_FOUND
        base = mf.method_hash(old)
        if args["base_hash"] != base:
            raise guard.GuardError(
                ErrorCode.CONFLICT, f"그사이 시험 레시피 {mid}의 값이 바뀌었습니다(base_hash가 다름). method_get으로 다시 읽은 뒤 고치세요",
                hint=METHOD_HINT, retryable=False, detail=(("reason", "method_changed"), ("current_hash", base)))
        if not args["changes"]:
            raise invalid("changes", "바꿀 값이 없습니다")
        new = mf.apply_changes(kind, old, [(str(c["path"]), str(c["value"])) for c in args["changes"]])
        if new != old:
            new = svc.check_method(new)                 # 저장할 때와 같은 검사(쓰지 않는다)
            bad = mf.new_value_issues(kind, old, new)
            if bad:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"맞지 않는 값이 {len(bad)}개 있어 아무것도 바꾸지 않았습니다: "
                                                           f"{bad[0].path}: {bad[0].message}", issues=bad)
        redo: list[str] = []
        updated: tuple[str, ...] = ()
        if new != old:
            still = _confirmed(svc, new)
            redo = [p for p in _confirmed(svc, old) if p not in still]
            if redo and not args.get("reconfirm"):
                raise guard.GuardError(
                    ErrorCode.INVALID_STATE, f"이 값을 바꾸면 확정한 대상 {', '.join(redo)}을(를) 다시 확정해야 해서 아무것도 바꾸지 "
                    "않았습니다. 그래도 바꾸려면 reconfirm: true를 넣고, 바꾼 뒤 combo_confirm으로 다시 확정하세요",
                    hint=("method_patch", "combo_confirm"), retryable=False,
                    detail=(("reason", "reconfirm_needed"), ("package_ids", redo)),
                    issues=tuple(Issue(ErrorCode.INVALID_STATE, "reconfirm", f"{p}: 다시 확정해야 합니다") for p in redo))
            with _undo_on_error(app, (kind, svc, old)):
                updated = links.save_method(kind, new)
        saved = svc.method(mid)
        rows = [{"path": c.path, "old": c.old, "new": c.new} for c in mf.changed_values(kind, old, saved)]
        data = {"kind": kind, "method_id": mid, "changed": rows, "reconfirm_packages": redo,
                "updated_cases": list(updated), "issues": _issue_rows(svc.method_issues(mid)),
                "base_hash": mf.method_hash(saved), **guard.result_meta(app)}
    return fit_budget(data, ("updated_cases", "issues", "changed"))


_CHANGE_ITEM = {"type": "object", "additionalProperties": False, "required": ["path", "value"], "properties": {
    "path": {"type": "string", "maxLength": PATH_TEXT_MAX, "description": "method_get values[].path 그대로"},
    "value": {"type": "string", "maxLength": VALUE_TEXT_MAX,
              "description": "새 값을 적은 글(숫자는 values[].unit 단위로 단위 없이, 참·거짓은 true/false, 비울 때는 빈 글)"}}}

METHOD_PATCH = ToolSpec(
    name="method_patch", title="시험 레시피 값 고치기", tier=Tier.R1, since=SINCE_METHOD, handler=_method_patch,
    input_schema=with_hash({
        "kind": _KIND_PROP,
        "method_id": id_prop("시험 레시피(방법) ID"),
        "base_hash": {"type": "string", "maxLength": 64, "description": "method_get이나 직전 method_patch 결과의 base_hash"},
        "changes": {"type": "array", "maxItems": MAX_CHANGES, "items": _CHANGE_ITEM,
                    "description": "고칠 값(1~40). 여기 없는 값은 그대로 둔다"},
        "reconfirm": {"type": "boolean", "default": False,
                      "description": "확정한 대상을 다시 확정해야 해도 고친다"},
    }, ["kind", "method_id", "base_hash", "changes"]),
    hints=_hints(CONFLICT=("project_overview",), NOT_FOUND=COMBO_HINT, INVALID_INPUT=METHOD_HINT),
    description=(
        "화면: 2. 모델(시험 레시피의 지그·마찰·메쉬 값). method_get에서 읽은 값 가운데 준 것만 바꿔 저장한다. 모두 넣은 마지막 상태로 한 번에 "
        "검사하므로 주는 순서는 상관없고, 하나라도 틀리면 아무것도 쓰지 않는다. 테이프 고속의 구멍 모양(원형·사각)을 바꿀 때는 그 모양의 "
        "치수도 함께 준다. 확정한 대상을 다시 확정해야 하는 변경이면 "
        "INVALID_STATE로 멈추고 대상을 알려 준다(detail.package_ids): 사람에게 알린 뒤 reconfirm: true로 다시 부르고 "
        "combo_confirm으로 확정한다. 시험기 설정·번호 시작값·시험 종류·대상 목록·조건의 추가와 삭제는 사람이 화면에서 한다. "
        "base_hash·expected_manifest_hash 필수. data: changed[{path, old, new}](비면 쓰지 않음), reconfirm_packages(다시 "
        "확정할 대상), updated_cases(조건 값이 바뀐 케이스), issues[{path, message, severity}](대상과 맞지 않는 곳, 고친 뒤 확정), "
        "base_hash(다음 method_patch에 쓴다), manifest_hash, project_root."))


# ---------------------------------------------------------------- case_add

def _free_case_id(kind: str, condition_id: str, package_id: str, taken: Iterable[str]) -> str:
    """새 케이스 ID: `<조건 또는 시험 레시피>_<PKG>`, 테이프 고속·고속 전단은 시편 이름만(GUI [하중 추가]와 같다). 있으면 `_l2`, `_l3` …"""
    used = set(taken)
    link = RECIPE_LINKS.get(kind)
    stem = (package_id if link is not None and link.new_case_id == "target" else f"{condition_key(condition_id) or condition_id}_{package_id}")[:56]
    cid, n = stem, 2
    while cid in used:
        cid, n = f"{stem}_l{n}", n + 1
    return cid


def _case_add(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    with guard.write_project(ctx, args) as app:
        links, ps = _links(app), app.project_service
        kind, cond, pid = str(args["kind"]), str(args["condition_id"]), str(args["package_id"])
        svc = _source(links, kind)
        project = ps.load()
        if project.package(pid) is None:
            raise _not_found("package_id", f"PKG 없음: {pid}", hint=("package_get",))
        mid = condition_method(cond)
        method = svc.method(mid)                        # 없으면 NOT_FOUND
        known = mf.condition_ids(method)
        if cond not in known:
            raise invalid("condition_id", f"시험 레시피 {mid}에 없는 조건입니다: {cond}. 쓸 수 있는 조건: "
                          f"{', '.join(known) or '(없음)'}")
        if pid not in method.applies_to:
            raise invalid("package_id", f"{pid}은(는) 시험 레시피 {mid}의 대상이 아닙니다(대상: "
                          f"{', '.join(method.applies_to) or '없음'}). combo_confirm으로 확정하면 대상이 됩니다",
                          hint=("combo_confirm", *COMBO_HINT))
        test = str(args.get("test") or "")
        _positive(args, "velocity_mm_s")
        _positive(args, "mass_g")
        cid = str(args.get("case_id") or "") or _free_case_id(kind, cond, pid, (c.case_id for c in project.cases))
        if (why := folder_name_issue(cid)) is not None:     # 케이스 이름은 폴더 이름이 된다
            raise invalid("case_id", f"쓸 수 없는 케이스 이름입니다: {cid} — {why}")
        if project.case(cid) is not None:
            raise invalid("case_id", f"이미 있는 케이스입니다: {cid}. 있는 케이스는 바꾸지 않습니다. 다른 이름을 쓰거나 "
                          "하중은 case_set으로 고치세요", hint=("project_overview",))
        with _undo_on_error(app, (kind, svc, method)):
            case = links.case_for_condition(kind, cond, cid, ps.specimen_for(pid))
            case = replace(case, role=str(args.get("role") or case.role))
            if test and test != case.test_id:           # 케이스마다 방식을 고르는 연결(압축: 준정적·충격)만 받는다
                link = link_for(case)
                if link is None:
                    raise invalid("test", f"{kind} 케이스는 시험 방식을 고를 수 없습니다")
                try:
                    case = link.retarget(case, test)
                except MatfitError as e:
                    raise invalid("test", e.message) from None
            mass_g = args.get("mass_g")
            if mass_g is not None and "mass" not in dict(case.load):
                raise invalid("mass_g", f"질량 칸이 없는 시험입니다({case.test_id}). mass_g는 충격 시험만 쓸 수 있습니다")
            ps.add_case(case, join_stages=False)
            if args.get("velocity_mm_s") is not None or mass_g is not None:
                ps.set_case_loads([cid], velocity=args.get("velocity_mm_s"),
                                  mass=None if mass_g is None else float(mass_g) / G_PER_TON)
            links.autolink_new_case(cid)                # 확정된 대상이면 확정 모델을 반영한다
        if ctx.call_info is not None:
            ctx.call_info.add_created("case", cid)
        case = ps.load().case(cid)
        link = link_for(case)
        data = {**_case_row(ps, case), "kind": kind, "condition_id": case.condition_id, "package_id": pid,
                "specimen_id": case.specimen_id, "test_id": case.test_id, "role": case.role,
                "linked": link is not None and link.linked(case) is not None,
                "combo_state": _state(svc.combo_status(mid, pid).state), **guard.result_meta(app)}
    return data


CASE_ADD = ToolSpec(
    name="case_add", title="하중 케이스 만들기", tier=Tier.R1, since=SINCE_METHOD, handler=_case_add,
    input_schema=with_hash({
        "kind": _KIND_PROP,
        "condition_id": id_prop("시험 레시피의 조건 ID(method_get의 condition_ids)"),
        "package_id": id_prop("시편으로 쓸 PKG ID(시험 레시피의 대상이어야 한다)"),
        "case_id": id_prop("새 케이스 ID(영문 소문자·숫자·_·-, 안 주면 조건과 PKG로 짓는다)"),
        "role": {"type": "string", "enum": ["fit", "validation"], "default": "fit",
                 "description": "fit 물성 맞춤에 쓰는 시험, validation 결과 확인에만 쓰는 시험"},
        "test": {"type": "string", "maxLength": 80,
                 "description": "케이스 방식(시험 ID). 케이스마다 방식을 고르는 종류만: compression이면 compression.static@1 준정적"
                                "(처음 값)·compression.impact@1 충격"},
        "velocity_mm_s": {**_NUM, "description": "하중 속도 mm/s(> 0). 충격 압축은 위 평판이 닿는 순간의 속도. 안 주면 시험 기본값"},
        "mass_g": {**_NUM, "description": "충격체 질량 g(> 0, 질량 칸이 있는 충격 시험만 — 충격 압축은 위 평판 질량)"},
    }, ["kind", "condition_id", "package_id"]),
    hints=_hints(CONFLICT=("project_overview",), NOT_FOUND=COMBO_HINT, INVALID_INPUT=METHOD_HINT),
    description=(
        "화면: 2. 모델(케이스별 하중)의 [하중 추가]. 시험 레시피의 조건 하나와 대상 PKG 하나로 새 하중 케이스를 만든다. 하중은 그 시험의 "
        "기본값이고 velocity_mm_s·mass_g로 바로 주거나 case_set으로 고친다. 압축(kind compression)은 test로 방식(준정적·충격)을 "
        "고른다(케이스 방식 칸과 같음, 데이터를 넣은 뒤에는 못 바꾼다). 확정된 대상이면 확정 모델을 바로 반영한다(linked true). 아니면 combo_confirm이 "
        "확정할 때 반영한다. 이미 있는 케이스는 바꾸지 않는다(있는 ID → INVALID_INPUT). 대상이 아닌 PKG도 INVALID_INPUT이다. "
        "해석 계획에는 넣지 않는다: 시험 데이터를 data_import로 넣은 뒤 plan_draft로 계획을 만든다. 케이스 지우기는 사람이 화면에서 "
        "한다. expected_manifest_hash 필수. data: case_id, condition_id, package_id, specimen_id, test_id, role, "
        "velocity_mm_s, mass_g, end_time_s 등 하중, linked, combo_state(confirmed|reconfirm|unconfirmed), "
        "manifest_hash, project_root."))


MODEL_TOOLS: tuple[ToolSpec, ...] = (PACKAGE_GET, PACKAGE_PATCH, MODEL_PREVIEW, COMBO_STATUS, COMBO_CONFIRM, CASE_SET,
                                     METHOD_GET, METHOD_PATCH, CASE_ADD)
