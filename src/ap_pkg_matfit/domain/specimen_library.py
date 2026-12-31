"""시편 라이브러리(단계 40)의 표준 형식과 순수 계산: 종류, 재료 이름 바꾸기, 비교할 값, 치수 요약. IO 없음.

계약: docs/contracts/stage40-specimen-library.md. '시편'은 시편 설계 탭에서 만드는 모든 것(PKG·가져온 PKG·테이프 시편·압축
시편)이다.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

from .compression_spec import SHAPE_SIZES
from .geometry import PackageSpec, is_imported, material_slots, package_height
from .hashing import OMIT_DEFAULT
from .recipe_library import ValueChange, diff_values

# 종류 → 시편 설계 탭의 쪽
SIDE_KINDS: Mapping[str, tuple[str, ...]] = {
    "pkg": ("layered", "imported"), "tape": ("dcb", "enf", "dupont"), "compression": tuple(SHAPE_SIZES)}
KIND_KO: Mapping[str, str] = {"layered": "PKG", "imported": "가져온 PKG", "dcb": "DCB", "enf": "ENF", "dupont": "듀폰 프레임",
                              "cylinder": "원기둥", "box": "직육면체", "frustum": "원뿔대"}
_VALUE_TOL = 1e-9


# ---------------------------------------------------------------- 표준 형식(버전 파일의 body)

@dataclass(frozen=True, slots=True)
class CardRef:
    """등록할 때 그 재료에 연결돼 있던 재료카드. 같은 카드인지는 ID와 card.k의 sha256으로 본다."""
    card_id: str
    name: str
    sha256: str
    kind: str                                # value | raw


@dataclass(frozen=True, slots=True)
class SpecimenMaterial:
    """시편이 쓰는 재료 하나. values = (파라미터 이름, 초기값) 정렬 쌍(없으면 빈 튜플)."""
    name: str
    values: tuple[tuple[str, float], ...] = ()
    family: str = field(default="", metadata={OMIT_DEFAULT: True})
    card: CardRef | None = field(default=None, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class LibrarySpecimen:
    """라이브러리 버전 하나: 이름을 비운 PKG·시편과 그 재료(이름 순서)."""
    package: PackageSpec
    materials: tuple[SpecimenMaterial, ...] = ()


@dataclass(frozen=True, slots=True)
class SpecimenLink:
    """프로젝트의 PKG·시편이 어느 라이브러리 버전에서 왔는지. materials = 새 이름으로 넣은 재료(라이브러리 이름, 이 프로젝트 이름)."""
    package_id: str
    ref: str                                 # `recipe_library.format_ref`
    materials: tuple[tuple[str, str], ...] = field(default=(), metadata={OMIT_DEFAULT: True})


# ---------------------------------------------------------------- 종류·재료

def specimen_kind(pkg: PackageSpec) -> str:
    """시편의 종류(`KIND_KO`의 키). 라이브러리의 한 항목은 종류가 바뀌지 않는다."""
    if pkg.tape is not None:
        return str(pkg.tape.kind)
    if pkg.frame is not None:
        return "dupont"
    if pkg.compression is not None:
        return str(pkg.compression.shape)
    return "imported" if is_imported(pkg) else "layered"


def material_names(pkg: PackageSpec) -> tuple[str, ...]:
    """시편이 쓰는 재료 이름(처음 나온 순서)."""
    links = pkg.imported.links if pkg.imported is not None else ()
    return tuple(dict.fromkeys([*(la.material for la in pkg.layers if la.material), *(lk.material for lk in links if lk.material)]))


def rename_materials(pkg: PackageSpec, names: Mapping[str, str]) -> PackageSpec:
    """재료 이름을 바꾼 시편(`names`에 없는 이름은 그대로)."""
    if not any(k != v for k, v in names.items()):
        return pkg

    def new(name: str) -> str:
        return names.get(name, name)

    if pkg.imported is not None:             # 재료 칸은 연결에서 다시 만드는 파생값이다(이름 순서)
        imp = replace(pkg.imported, links=tuple(replace(lk, material=new(lk.material)) for lk in pkg.imported.links))
        modes = {new(la.material): la.material_model for la in pkg.layers}
        return replace(pkg, imported=imp, layers=material_slots(imp.link_keys(), imp.height_mm, modes))
    changes: dict[str, object] = {"layers": tuple(replace(la, material=new(la.material)) for la in pkg.layers)}
    if pkg.tape is not None:
        changes["tape"] = replace(pkg.tape, arm_material=new(pkg.tape.arm_material), tape_material=new(pkg.tape.tape_material))
    if pkg.frame is not None:
        changes["frame"] = replace(pkg.frame, panel_material=new(pkg.frame.panel_material),
                                   tape_material=new(pkg.frame.tape_material))
    if pkg.compression is not None:
        changes["compression"] = replace(pkg.compression, material=new(pkg.compression.material))
    return replace(pkg, **changes)  # type: ignore[arg-type]


def back_names(pkg: PackageSpec, materials: Iterable[tuple[str, str]]) -> dict[str, str]:
    """프로젝트 재료 이름 → 라이브러리 이름(`SpecimenLink.materials`를 뒤집은 것). 되돌리면 이 시편의 다른 재료와 이름이 겹치는 것은
    뺀다(두 재료가 하나로 합쳐진다)."""
    used = material_names(pkg)
    out = {mine: lib for lib, mine in materials if mine in used}
    while True:
        names = [out.get(n, n) for n in used]
        double = [n for n in used if n in out and names.count(out[n]) > 1]
        if not double:
            return out
        for n in double:                     # 빼면 제 이름으로 돌아와 다른 것과 또 겹칠 수 있어 다시 본다
            del out[n]


# ---------------------------------------------------------------- 비교할 값

def shape_values(pkg: PackageSpec) -> dict[str, object]:
    """형상·재료 이름·재료 모델을 `경로 → 값`으로 편다(화면에서 고치는 칸 단위, 파생값은 빼고). 층과 블록은 1부터 센다."""
    out: dict[str, object] = {"kind": specimen_kind(pkg)}
    if pkg.tape is not None:
        return out | _fields("tape", pkg.tape, skip=("kind",))
    if pkg.frame is not None:
        return out | _fields("frame", pkg.frame)
    if pkg.compression is not None:
        sizes = SHAPE_SIZES.get(pkg.compression.shape, ())
        return out | {f"compression.{n}": getattr(pkg.compression, n) for n in (*sizes, "material")}
    imp = pkg.imported
    if imp is not None:
        out |= {"imported.source": f"{imp.source_name}({imp.source_sha256[:8]})", "imported.mount": imp.mount,
                "imported.mount_tol_mm": imp.mount_tol_mm} | _fields("placement", imp.placement)
        out |= {f"links.{lk.pid}": lk.material if lk.mode == "link" else "" for lk in imp.links}
        return out | {f"modes.{la.material}": la.material_model for la in pkg.layers}
    if not pkg.blocks:                       # 블록이 있으면 외곽은 첫 블록의 크기다
        out |= {"pkg.length_mm": pkg.length_mm, "pkg.width_mm": pkg.width_mm}
    for k, b in enumerate(pkg.blocks, 1):
        out |= {f"blocks.{k}.{n}": v for n, v in (
            ("name", b.name), ("length_mm", b.length_mm), ("width_mm", b.width_mm), ("on_block", b.on_block + 1),
            ("offset_x_mm", b.offset_x_mm), ("offset_y_mm", b.offset_y_mm), ("overmold", b.overmold))}
    for k, la in enumerate(pkg.layers, 1):
        out |= {f"layers.{k}.{n}": getattr(la, n) for n in ("name", "thickness_mm", "material", "bonded_to_below", "material_model")}
        if pkg.blocks:
            out[f"layers.{k}.block"] = la.block + 1
    if pkg.balls is not None:
        out |= {"balls.diameter_mm": pkg.balls.diameter_mm, "balls.pitch_mm": pkg.balls.pitch_mm}
        for k, mask in enumerate(pkg.balls.masks, 1):
            out |= _fields(f"masks.{k}", mask)
    return out


def material_values(materials: Iterable[SpecimenMaterial]) -> dict[str, object]:
    """재료 초기값·재료 종류·재료카드를 `materials.<이름>.<칸>` → 값으로 편다."""
    out: dict[str, object] = {}
    for m in materials:
        out |= {f"materials.{m.name}.{k}": v for k, v in m.values}
        if m.family:
            out[f"materials.{m.name}.family"] = m.family
        if m.card is not None:
            out[f"materials.{m.name}.card"] = m.card.name or m.card.card_id
    return out


def changed_values(a: Mapping[str, object], b: Mapping[str, object]) -> tuple[ValueChange, ...]:
    """편 값 두 벌의 차이(a → b). 화면 단위로 바꿨다 되돌린 값의 끝자리 차이(상대 1e-9)는 같은 값으로 본다."""
    return tuple(c for c in diff_values(a, b) if not _close(c.old, c.new))


def _close(a: object, b: object) -> bool:
    def number(v: object) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return number(a) and number(b) and math.isclose(a, b, rel_tol=_VALUE_TOL)  # type: ignore[arg-type]


def _fields(prefix: str, dto: object, skip: tuple[str, ...] = ()) -> dict[str, object]:
    return {f"{prefix}.{n}": getattr(dto, n) for n in type(dto).__dataclass_fields__ if n not in skip}  # type: ignore[attr-defined]


# ---------------------------------------------------------------- 치수 요약

def size_text(pkg: PackageSpec) -> str:
    """불러오기 목록의 치수 한 줄(mm)."""
    def by(*values: float) -> str:
        return " × ".join(f"{float(v):g}" for v in values)

    if pkg.tape is not None:
        t = pkg.tape
        return f"{by(t.length_mm, t.width_mm)} · 판 {t.arm_thickness_mm:g} · 테이프 {t.tape_thickness_mm:g}"
    if pkg.frame is not None:
        f = pkg.frame
        return f"테두리 {by(f.tape_a_mm, f.tape_b_mm)} · 폭 {f.tape_width_mm:g} · 테이프 {f.tape_thickness_mm:g}"
    if pkg.compression is not None:
        c = pkg.compression
        flat = {"cylinder": f"지름 {c.diameter_mm:g}", "frustum": f"지름 {c.diameter_mm:g}/{c.top_diameter_mm:g}"}
        return f"{flat.get(c.shape, by(c.length_mm, c.width_mm))} · 높이 {c.height_mm:g}"
    outer = by(pkg.length_mm, pkg.width_mm, round(package_height(pkg), 6))
    if pkg.imported is not None:
        return f"{outer} · 파트 {len(pkg.imported.parts)}개"
    return (outer + (f" · 블록 {len(pkg.blocks)}개" if pkg.blocks else "") + f" · {len(pkg.layers)}층"
                    + (" · 볼 배열" if pkg.balls is not None else ""))


__all__ = ["CardRef", "KIND_KO", "LibrarySpecimen", "SIDE_KINDS", "SpecimenLink", "SpecimenMaterial", "back_names",
           "changed_values", "material_names", "material_values", "rename_materials", "shape_values", "size_text",
           "specimen_kind"]
