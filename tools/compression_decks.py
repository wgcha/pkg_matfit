"""압축 시험(원기둥·직육면체·원뿔대) 확인 덱: 화면에 연결하기 전에 LS-DYNA로 한 번 돌려 덱 설정을 확인한다(계약 stage29 §6.2·§14.2).

사용(저장소 루트에서):
    python tools/compression_decks.py deck --out <새 폴더>       # <새 폴더>/<예시 이름>에 덱, 위에 check.json
    python tools/compression_decks.py deck --out <새 폴더> --shape frustum --height 10 --diameter 10 --top-diameter 8 \\
        --friction 0.2 --mass 0.001                                # 모양·치수·마찰·위 평판 질량을 정한 덱 하나
    (각 폴더에서 LS-DYNA로 main.k를 돌린다 — 결과 파일은 그 폴더에 생긴다)
    python tools/compression_decks.py compare <폴더>             # 위·아래 평판 하중 차이, 에너지, Mock 곡선과 비교

`compare`는 프로그램이 쓰는 판독기(OutputMapping → LsDynaResultReader)로 결과를 읽는다. 종료 코드: 0 = 모두 통과,
1 = 확인할 것이 있거나 결과가 없는 덱이 있음, 2 = 입력 오류. 시편·재료 값은 교과서 예시값(알루미늄)이고 check.json에 남긴다.
Mock 곡선은 마찰 보정을 넣은 간단한 식이라 최대 하중 차이는 넓게(±15 %) 보고, 처음 기울기는 접촉 강성이 섞여 판정 없이 적기만 한다.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ap_pkg_matfit.application._codec import decode  # noqa: E402
from ap_pkg_matfit.application.ports import CardContext, OutputMapping, RawResultRef  # noqa: E402
from ap_pkg_matfit.domain import units as U  # noqa: E402
from ap_pkg_matfit.domain.compression_case import (  # noqa: E402
    CompressionLoad, curve_of, estimate_steps, law_of, load_issues, load_of,
)
from ap_pkg_matfit.domain.compression_mesh import mesh_assembly  # noqa: E402
from ap_pkg_matfit.domain.compression_spec import (  # noqa: E402
    SHAPES, CompressionJig, CompressionMeshSpec, CompressionSpecimen, assembly_warnings, build_assembly, specimen_warnings,
)
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, FailureRule, metric_summary  # noqa: E402
from ap_pkg_matfit.domain.energy_check import EnergyHistory  # noqa: E402
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError  # noqa: E402
from ap_pkg_matfit.domain.hashing import to_jsonable  # noqa: E402
from ap_pkg_matfit.domain.materials import ParameterSet  # noqa: E402
from ap_pkg_matfit.domain.refs import WorkspaceRef  # noqa: E402
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.compression_deck import (  # noqa: E402
    CONTACT_IDS, CompressionDeckInput, main_text, meta_of, model_text, output_mapping, top_density,
)
from ap_pkg_matfit.infrastructure.solvers.lsdyna.energies import binout_energies, parse_glstat_energies  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import read_lsda  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader  # noqa: E402
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion  # noqa: E402

CHECK_FILE = "check.json"
CHECK_KIND = "matfit_compression_check"
CHECK_SCHEMA = 1
MATERIAL = "al"
MIDS = ((MATERIAL, 1),)
# 교과서 알루미늄(탄성계수 70 GPa, 푸아송비 0.33, 밀도 2.7 g/cm³)과 예시 항복 응력·접선계수
VALUES = {"rho": 2.7e-9, "nu": 0.33, "static_e": 7.0e4, "sigma_y": 250.0, "etan": 700.0}
STIFFNESS_FRACTION = 0.2
MAX_LOAD_TOLERANCE = 0.15              # Mock 식(마찰 보정 근사)과 최대 하중 차이
TOP_BOTTOM_TOLERANCE = 0.05            # 위·아래 평판 하중 차이(관성 하중이 섞였는지)
HOURGLASS_LIMIT = 0.10                 # 아워글라스 에너지 / 내부 에너지
KINETIC_LIMIT = 0.05                   # 시편 운동 에너지 / 내부 에너지(위 평판 몫은 뺀다)
GRID = 200
END_REACHED = 0.99
RESULT_FILES = ("glstat", "nodout", "rcforc", "rbdout")
TRACES = ("messag", "mes0", "d3hsp", "d3plot", "d3dump", "status.out")


@dataclass(frozen=True)
class Example:
    name: str
    specimen: CompressionSpecimen
    jig: CompressionJig = field(default_factory=CompressionJig)
    end_mm: float = 3.0
    velocity: float = 100.0
    mass_t: float | None = None


EXAMPLES = (
    Example("cylinder", CompressionSpecimen("cylinder", 10.0, 10.0, material=MATERIAL)),
    Example("box", CompressionSpecimen("box", 10.0, length_mm=10.0, width_mm=8.0, material=MATERIAL), mass_t=1.0e-3),
    Example("frustum", CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material=MATERIAL),
            CompressionJig(friction_static=0.2)),
)


def _curve(x: np.ndarray, y: np.ndarray) -> CurveSeries:
    return CurveSeries(x, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, U.LENGTH, U.FORCE, None)


def _metrics(x: np.ndarray, y: np.ndarray) -> tuple[float | None, float]:
    """(처음 기울기 N/mm, 최대 하중 N)."""
    m = metric_summary(_curve(x, y), None, FailureRule(), STIFFNESS_FRACTION)
    return m.stiffness, float(m.max_load or 0.0)


def material_state():  # noqa: ANN201 - MaterialState
    return PlasticErosion().resolve(ParameterSet.of({f"{MATERIAL}.{k}": v for k, v in VALUES.items()}),
                                    ((MATERIAL, "plastic"),), "static")


def example_load(ex: Example) -> CompressionLoad:
    return load_of(ex.velocity, ex.end_mm / ex.velocity, ex.mass_t)


# ---------------------------------------------------------------- 덱 쓰기

def _case(ex: Example) -> tuple[dict[str, Any], dict[str, str], tuple[Issue, ...]]:
    """덱 하나의 check.json 항목, 파일 글, 경고."""
    asm = build_assembly(ex.specimen, ex.jig)
    mesh = mesh_assembly(asm)
    state = material_state()
    law = law_of(dict(state.materials[0].fields))
    load = example_load(ex)
    issues = (*specimen_warnings(asm.specimen), *assembly_warnings(asm), *load_issues(asm, law, load))   # type: ignore[arg-type]
    errors = tuple(i for i in issues if i.severity == "error")
    if errors or not mesh.ok:
        why = errors[0].message if errors else "메쉬 검사를 통과하지 못했습니다"
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{ex.name}: {why}", issues=errors)
    inp = CompressionDeckInput(asm, mesh, MIDS, load)
    delta, force = curve_of(asm, law, load)
    stiffness, max_load = _metrics(delta, force)
    files = {
        "main.k": main_text(inp, ("model.k", "material.k")),
        "model.k": model_text(inp),
        "material.k": Mat024ErosionEncoder().encode(state, CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, MIDS)).text,
        "deck_meta.json": json.dumps({"end_time_s": load.end_time_s}) + "\n",       # 판독기가 조기 종료를 알아본다
    }
    body = {"name": ex.name, "specimen": asm.specimen, "jig": asm.jig, "material": VALUES, "load": load,
            "elements": int(mesh.element_ids.size), "estimated_steps": estimate_steps(asm, law, load),
            "mesh_fingerprint": mesh.fingerprint(), "platen_top_density": top_density(inp),
            "carried_energy_mj": 0.5 * top_density(inp) * asm.platen_volume_mm3 * ex.velocity ** 2,
            "mapping": output_mapping(inp), "meta": meta_of(inp),
            "expected": {"stiffness_n_mm": stiffness, "max_load_n": max_load}}
    return to_jsonable(body), files, issues                                     # type: ignore[return-value]


def write_decks(folder: Path, examples: tuple[Example, ...] = EXAMPLES) -> list[str]:
    """새(또는 빈) 폴더에 덱을 쓴다. 글을 모두 만든 뒤에 `check.json`부터 쓴다. 쓰다가 실패하면 쓴 것을 지워 폴더를 처음대로
    두고, 지우지도 못하고 멈춘 폴더에는 `check.json`이 있으므로 다시 쓸 수 있다(테이프 확인 덱과 같은 방식)."""
    files = LocalProjectFiles(folder)
    existed = folder.exists()
    fresh = not existed or (folder.is_dir() and not any(folder.iterdir()))
    if not fresh:
        if not (folder.is_dir() and files.exists(CHECK_FILE)):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이미 파일이 있는 자리에는 쓰지 않습니다: {folder} — 새 폴더 이름을 주세요")
        _check_body(files)
    cases = [_case(ex) for ex in examples]
    check = {"kind": CHECK_KIND, "schema": CHECK_SCHEMA, "unit_system": U.REQUIRED_UNIT_SYSTEM,
             "cases": [body for body, _texts, _issues in cases]}
    texts = {CHECK_FILE: json.dumps(check, ensure_ascii=False, indent=2) + "\n"}
    texts |= {f"{body['name']}/{name}": text for body, decks, _issues in cases for name, text in decks.items()}
    try:
        for name, text in texts.items():
            files.write_bytes_atomic(name, text.encode("utf-8"), "compression_check_deck")
    except BaseException:
        if fresh:
            _undo(folder, tuple(texts), existed)
        raise
    lines = [f"확인 덱: {folder}"]
    old = [str(body["name"]) for body, _texts, _issues in cases if _results(files, str(body["name"]))]
    if old:
        lines.append(f"주의: 예전 결과 파일이 남아 있습니다({', '.join(old)}) — 다시 돌린 뒤 비교하세요")
    for body, _texts, issues in cases:
        load, want = body["load"], body["expected"]
        lines.append(f"{body['name']}\t끝 변위 {load['velocity_mm_s'] * load['end_time_s']:g} mm\t종료 시간 "
                     f"{load['end_time_s']:.4g} s\t요소 {body['elements']:,}\t어림 스텝 {body['estimated_steps']:,.0f}\t"
                     f"위 평판 밀도 {body['platen_top_density']:.4g} t/mm³\tMock 최대 하중 {want['max_load_n']:.4g} N")
        lines += [f"주의({body['name']}): {i.message}" for i in issues]
    lines.append("각 폴더에서 LS-DYNA로 main.k를 돌린 뒤 compare로 비교하세요")
    return lines


def _undo(folder: Path, names: tuple[str, ...], existed: bool) -> None:
    """이번에 쓴 파일과, 그래서 비게 된 폴더를 지운다. 지울 수 없는 것은 남긴다."""
    files = [folder / n for n in names]
    for path in files:
        with contextlib.suppress(OSError):
            path.unlink()
    for path in (*{p.parent for p in files if p.parent != folder}, *(() if existed else (folder,))):
        with contextlib.suppress(OSError):
            path.rmdir()


# ---------------------------------------------------------------- 비교

def _check_body(files: LocalProjectFiles) -> dict[str, Any]:
    d = files.read_json(CHECK_FILE)
    if not isinstance(d, dict) or d.get("kind") != CHECK_KIND or d.get("schema") != CHECK_SCHEMA:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{CHECK_FILE}이 이 도구가 쓴 형식이 아닙니다 — deck으로 다시 만드세요")
    return d


def _read_check(files: LocalProjectFiles) -> list[dict[str, Any]]:
    if not files.exists(CHECK_FILE):
        raise MatfitError(ErrorCode.NOT_FOUND, f"{CHECK_FILE}이 없습니다: {files.root} — deck으로 만든 폴더를 주세요")
    d = _check_body(files)
    try:
        return [{"name": str(c["name"]), "load": decode(CompressionLoad, c["load"]),
                 "mapping": decode(OutputMapping, c["mapping"]), "carried": float(c["carried_energy_mj"]),
                 "stiffness": c["expected"]["stiffness_n_mm"], "max_load": float(c["expected"]["max_load_n"])}
                for c in d["cases"]]
    except (KeyError, TypeError, ValueError) as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{CHECK_FILE}을 읽을 수 없습니다({e}) — deck으로 다시 만드세요") from e


def _binout(files: LocalProjectFiles, name: str) -> list[str]:
    return [n for n in files.list_names(name, "binout") if not n.endswith((".tmp", ".lock"))]


def _results(files: LocalProjectFiles, name: str) -> bool:
    return bool(_binout(files, name)) or any(files.exists(f"{name}/{f}") for f in RESULT_FILES)


def _why_no_result(files: LocalProjectFiles, name: str) -> str:
    if not files.exists(f"{name}/main.k"):
        return f"{name} 폴더에 덱(main.k)이 없습니다"
    left = sorted({n.rsplit("/", 1)[1] for prefix in TRACES for n in files.list_names(name, prefix)})
    if left:
        return (f"LS-DYNA를 돌린 흔적({', '.join(left[:4])})은 있지만 결과 파일이 없습니다 — 오류로 멈췄는지 messag를 확인하세요")
    return f"{name} 폴더에서 아직 LS-DYNA를 돌리지 않았습니다(결과 파일 binout*·rcforc 없음)"


def _energies(files: LocalProjectFiles, name: str) -> EnergyHistory | None:
    names = _binout(files, name)
    hist = binout_energies(read_lsda(files.read_bytes(n) for n in names)) if names else None
    if hist is None and files.exists(f"{name}/glstat"):
        hist = parse_glstat_energies(files.read_bytes(f"{name}/glstat").decode("latin-1"))
    return hist


def _top_mapping(mapping: OutputMapping) -> OutputMapping:
    """위 평판 접촉(1)의 하중을 같은 부호(누르는 쪽 +)로 읽는 출력 정의: 시편 쪽 반력이 −z라 −1."""
    force = next(c for c in mapping.channels if c.channel == "punch_force")
    top = replace(force, entity_id=CONTACT_IDS["platen_top"], sign=-force.sign)
    return OutputMapping(tuple(top if c is force else c for c in mapping.channels), mapping.curves)


def _ratios(hist: EnergyHistory | None, carried: float, t_from: float) -> tuple[float | None, float | None]:
    """(시편 운동 에너지 / 내부 에너지 최댓값, 마지막 아워글라스 / 내부 에너지). 볼 기록이 없으면 None."""
    if hist is None or not hist.finite:
        return None, None
    sel = (hist.time >= t_from) & (hist.internal > 0)
    if not sel.any():
        return None, None
    kinetic = np.maximum(hist.kinetic[sel] - carried, 0.0) / hist.internal[sel]
    return float(kinetic.max()), float(hist.hourglass[sel][-1] / hist.internal[sel][-1])


def _compare_case(files: LocalProjectFiles, case: dict[str, Any]) -> tuple[str, str]:
    """(판정, 표의 한 줄). 판정: 통과 | 확인 필요 | 실패 | 결과 없음."""
    name, load = case["name"], case["load"]
    if not _results(files, name):
        return "결과 없음", f"{name}\t결과 없음\t\t\t\t\t{_why_no_result(files, name)}"
    reader = LsDynaResultReader(files)
    ref = RawResultRef(name, WorkspaceRef(name), ())
    try:
        bottom = dict(reader.read(ref, case["mapping"]).curves)["force_displacement"]
        result = reader.read(ref, _top_mapping(case["mapping"]))
        top = dict(result.curves)["force_displacement"]
        hist = _energies(files, name)
    except MatfitError as e:
        return "실패", f"{name}\t실패\t\t\t\t\t{e.message}"
    why: list[str] = []
    moved = float(bottom.x[-1])
    if result.termination != "normal" or moved < END_REACHED * load.end_mm:
        why.append(f"계산이 끝까지 가지 않았습니다(변위 기록 {moved:.4g} mm, 끝 변위 {load.end_mm:g} mm) — LS-DYNA 메시지를 "
                   "확인하세요")
    y = bottom.y
    if -y.min() > y.max():
        why.append(f"하중 부호가 반대입니다(최소 {y.min():.4g} N) — 덱 작성기의 FORCE_SIGN을 바꿔야 합니다. 아래 수치는 부호를 "
                   "뒤집어 구했습니다")
        y = -y
    x = np.linspace(0.0, load.end_mm, GRID + 1)
    x = x[x <= bottom.x[-1] + load.end_mm / GRID / 2]
    if len(x) < 2:
        return "실패", f"{name}\t실패\t\t\t\t\t변위 기록이 {bottom.x[-1]:.4g} mm까지뿐이라 비교할 수 없습니다"
    f_bottom = np.interp(x, bottom.x, y)
    f_top = np.abs(np.interp(x, top.x, top.y))
    stiffness, max_load = _metrics(x, f_bottom)
    dp = max_load / case["max_load"] - 1.0
    gap = float(np.max(np.abs(f_top - f_bottom))) / max(max_load, 1e-30)
    if not abs(dp) <= MAX_LOAD_TOLERANCE:
        why.append(f"최대 하중 차이 {dp:+.1%}(허용 ±{MAX_LOAD_TOLERANCE:.0%})")
    if gap > TOP_BOTTOM_TOLERANCE:
        why.append(f"위·아래 평판 하중 차이가 최대 하중의 {gap:.1%}입니다(허용 {TOP_BOTTOM_TOLERANCE:.0%}) — 관성 하중이 섞였습니다. "
                   "속도를 낮추세요")
    kinetic, hourglass = _ratios(hist, case["carried"], 0.1 * load.end_time_s)
    if kinetic is None:
        why.append("glstat에 볼 기록이 없어 에너지를 점검하지 못했습니다")
    else:
        if kinetic > KINETIC_LIMIT:
            why.append(f"시편 운동 에너지가 내부 에너지의 {kinetic:.1%}입니다({KINETIC_LIMIT:.0%} 초과) — 속도를 낮추세요")
        if hourglass is not None and hourglass > HOURGLASS_LIMIT:
            why.append(f"아워글라스 에너지가 내부 에너지의 {hourglass:.1%}입니다({HOURGLASS_LIMIT:.0%} 초과) — 요소를 줄이거나 "
                       "아워글라스 제어를 바꿔야 합니다")
    status = "확인 필요" if why else "통과"
    want_k = case["stiffness"]
    k_text = "-" if stiffness is None else f"{stiffness:.4g}" + ("" if want_k is None else f" / {float(want_k):.4g}")
    e_text = "-" if kinetic is None else f"{kinetic:.2%} / {hourglass:.2%}"
    return status, (f"{name}\t{status}\t{max_load:.4g} / {case['max_load']:.4g} ({dp:+.1%})\t{gap:.2%}\t{k_text}\t{e_text}\t"
                    f"{'; '.join(why)}")


def compare(folder: Path) -> tuple[bool, list[str]]:
    files = LocalProjectFiles(folder)
    rows = [_compare_case(files, c) for c in _read_check(files)]
    lines = ["덱\t판정\t최대 하중 결과/Mock(N)\t위·아래 하중 차이\t처음 기울기 결과/Mock(N/mm, 판정 안 함)\t"
             "운동/아워글라스 에너지 비율\t이유", *(ln for _s, ln in rows)]
    states = {s for s, _ln in rows}
    if states == {"결과 없음"}:
        lines.append("결과 파일(binout*, glstat·nodout·rcforc)이 하나도 없습니다 — 각 폴더에서 main.k를 돌린 뒤 다시 비교하세요")
    return states == {"통과"}, lines


def _custom(args: argparse.Namespace) -> tuple[Example, ...]:
    """명령줄 모양·치수로 만든 예시 하나(모양을 주지 않으면 기본 예시 셋)."""
    if args.shape is None:
        return EXAMPLES
    if args.shape not in SHAPES:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"모양은 {', '.join(SHAPES)} 가운데 하나여야 합니다: {args.shape!r}")
    sizes = {"height_mm": args.height, "diameter_mm": args.diameter, "top_diameter_mm": args.top_diameter,
             "length_mm": args.length, "width_mm": args.width}
    spec = CompressionSpecimen(args.shape, **{k: float(v) for k, v in sizes.items() if v is not None},  # type: ignore[arg-type]
                               material=MATERIAL)
    jig = CompressionJig(friction_static=args.friction, mesh=CompressionMeshSpec(args.size))
    return (Example(args.shape, spec, jig, args.end_mm, args.velocity, args.mass),)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("deck", help="압축 확인 덱 쓰기(모양을 주지 않으면 원기둥·직육면체·원뿔대 셋)")
    sp.add_argument("--out", required=True, type=Path, help="새 폴더(이미 있으면 비어 있어야 함)")
    sp.add_argument("--shape", choices=SHAPES, help="모양 하나만 쓸 때")
    for name, what in (("height", "높이"), ("diameter", "지름(원뿔대는 아랫면)"), ("top-diameter", "원뿔대 윗면 지름"),
                       ("length", "직육면체 길이"), ("width", "직육면체 폭")):
        sp.add_argument(f"--{name}", type=float, help=f"{what} mm")
    sp.add_argument("--friction", type=float, default=0.1, help="평판 ↔ 시편 정지 마찰(기본 0.1)")
    sp.add_argument("--size", type=float, default=0.5, help="요소 크기 mm(기본 0.5)")
    sp.add_argument("--end-mm", type=float, default=3.0, help="끝 변위 mm(기본 3)")
    sp.add_argument("--velocity", type=float, default=100.0, help="위 평판 속도 mm/s(기본 100)")
    sp.add_argument("--mass", type=float, help="위 평판 질량 t(주지 않으면 강 밀도)")
    sp = sub.add_parser("compare", help="돌린 결과를 Mock 곡선과 비교")
    sp.add_argument("folder", type=Path, help="deck으로 만든 폴더")
    args = ap.parse_args(argv)
    try:
        if args.command == "deck":
            ok, lines = True, write_decks(args.out.resolve(), _custom(args))
        else:
            ok, lines = compare(args.folder.resolve())
    except MatfitError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        for i in e.issues:
            print(f"  [{i.severity}] {i.path}: {i.message}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"파일을 쓰거나 읽을 수 없습니다: {e}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0 if ok else 1


__all__ = ["EXAMPLES", "Example", "compare", "example_load", "main", "material_state", "write_decks"]

if __name__ == "__main__":
    raise SystemExit(main())
