"""테이프 정적 시험(DCB·ENF) 확인 덱: 화면에 연결하기 전에 LS-DYNA로 한 번 돌려 덱 설정을 확인한다(계약 stage27 §4·§9).

사용(저장소 루트에서):
    python tools/tape_static_decks.py deck --out <새 폴더>      # <새 폴더>/dcb·enf에 덱, 위에 check.json
    (dcb·enf 폴더에서 각각 LS-DYNA로 main.k를 돌린다 — 결과 파일은 그 폴더에 생긴다)
    python tools/tape_static_decks.py compare <폴더>            # 하중–변위를 1차원 계산기와 비교

`compare`는 프로그램이 쓰는 판독기(OutputMapping → LsDynaResultReader)로 결과를 읽는다. 종료 코드: 0 = 두 시편 모두 통과,
1 = 확인할 것이 있거나 결과가 없는 시편이 있음, 2 = 입력 오류. 시편·지그·재료 값은 모두 일반 예시값이고 check.json에 남긴다.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ap_pkg_matfit.application._codec import decode  # noqa: E402
from ap_pkg_matfit.application.ports import CardContext, OutputMapping, RawResultRef  # noqa: E402
from ap_pkg_matfit.domain import units as U  # noqa: E402
from ap_pkg_matfit.domain.cohesive import COHESIVE, law_from_fields  # noqa: E402
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, FailureRule, metric_summary  # noqa: E402
from ap_pkg_matfit.domain.energy_check import (  # noqa: E402
    INVALID_FLAG, KINETIC_FLAG, KINETIC_LIMIT, EnergyHistory, energy_flags, kinetic_ratio,
)
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError  # noqa: E402
from ap_pkg_matfit.domain.hashing import to_jsonable  # noqa: E402
from ap_pkg_matfit.domain.materials import ParameterSet  # noqa: E402
from ap_pkg_matfit.domain.refs import WorkspaceRef  # noqa: E402
from ap_pkg_matfit.domain.tape_beam import beam_curve  # noqa: E402
from ap_pkg_matfit.domain.tape_mesh import mesh_assembly  # noqa: E402
from ap_pkg_matfit.domain.tape_plan import (  # noqa: E402
    ArmElastic, TapeLoad, beam_case, carried_energy, carried_mass, deck_issues, estimate_steps, plan_load,
)
from ap_pkg_matfit.domain.tape_static import (  # noqa: E402
    TapeStaticJig, build_assembly, default_coupon, validate_assembly,
)
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.energies import binout_energies, parse_glstat_energies  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import read_lsda  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.output import LsDynaResultReader  # noqa: E402
from ap_pkg_matfit.infrastructure.solvers.lsdyna.tape_deck import (  # noqa: E402
    TapeDeckInput, main_text, model_text, output_mapping,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion  # noqa: E402

CHECK_FILE = "check.json"
CHECK_KIND = "matfit_tape_static_check"
CHECK_SCHEMA = 1
STIFFNESS_RANGE = (-0.05, 0.15)        # 판은 폭이 넓어 보 이론보다 뻣뻣하므로 + 쪽을 넓게 둔다
MAX_LOAD_TOLERANCE = 0.10
STIFFNESS_FRACTION = 0.5               # 초기 강성은 최대 하중의 50 %까지로 잰다(20 %면 진동 때문에 2 ~ 8 % 흔들린다)
GRID = 200                             # 비교하는 변위 칸 수
END_REACHED = 0.99                     # 기록이 덱 종료 시각의 이 몫까지 있어야 끝까지 돈 것으로 본다
RESULT_FILES = ("glstat", "nodout", "rcforc")
TRACES = ("messag", "mes0", "d3hsp", "d3plot", "d3dump", "status.out", "secforc")      # LS-DYNA를 돌린 흔적(이름의 앞부분)

# 팔 = 알루미늄(탄성). 항복 응력은 넣지 않아 팔의 최대 응력을 알려 주기만 한다.
ARM = ArmElastic(70000.0, 0.33, 2.7e-9)


@dataclass(frozen=True)
class Example:
    kind: str
    end_mm: float
    tape: tuple[tuple[str, float], ...]      # 재료 파라미터(두께 0.2 mm에서 강성 K = 강성 계수/0.2)


EXAMPLES = (
    # DCB: 연질 테이프(K 38.5 N/mm³, 0.48 MPa, 0.5 N/mm) — 계약 §8의 기준 곡선과 같은 값이다. 벌어짐 15 mm면 7.5 mm 근처에서
    # 최대 하중을 지나 균열이 50 mm쯤 자라고, 붙은 끝(90 mm)에는 닿지 않는다.
    Example("dcb", 15.0, (("rho", 1.0e-9), ("nu", 0.45), ("static_e", 7.7), ("coh_e", 7.7), ("coh_g", 2.66),
                          ("coh_t0", 0.48), ("coh_s0", 0.5), ("coh_g1c", 0.5), ("coh_g2c", 1.0), ("coh_fg1", 0.3),
                          ("coh_fg2", 0.3))),
    # ENF: 구조용 테이프 수준(K 400 N/mm³, 15 MPa, 1 N/mm). 연질 테이프는 팔이 휘는 동안 미끄럼이 파단에 못 미쳐(계약 §6)
    # 최대 하중이 테이프를 보지 못한다. 1.9 mm면 1.6 mm 근처의 첫 최대 하중과 그 뒤 하중이 떨어지는 구간까지 본다(더 누르면
    # 하중이 다시 올라 최댓값이 팔 강성만 나타낸다).
    Example("enf", 1.9, (("rho", 1.2e-9), ("nu", 0.4), ("static_e", 224.0), ("coh_e", 224.0), ("coh_g", 80.0),
                         ("coh_t0", 15.0), ("coh_s0", 15.0), ("coh_g1c", 0.5), ("coh_g2c", 1.0), ("coh_fg1", 0.2),
                         ("coh_fg2", 0.2))),
)


def _curve(x: np.ndarray, y: np.ndarray) -> CurveSeries:
    return CurveSeries(x, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, U.LENGTH, U.FORCE, None)


def _metrics(x: np.ndarray, y: np.ndarray) -> tuple[float | None, float]:
    """(초기 강성 N/mm, 최대 하중 N)."""
    m = metric_summary(_curve(x, y), None, FailureRule(), STIFFNESS_FRACTION)
    return m.stiffness, float(m.max_load or 0.0)


# ---------------------------------------------------------------- 덱 쓰기

def _case(ex: Example) -> tuple[dict[str, Any], dict[str, str], tuple[Issue, ...]]:
    """시편 하나의 check.json 항목, 파일 글, 경고."""
    coupon, jig = default_coupon(ex.kind), TapeStaticJig()        # type: ignore[arg-type]
    asm = build_assembly(coupon, jig)
    mesh = mesh_assembly(asm)
    values = {f"{coupon.tape_material}.{k}": v for k, v in ex.tape}
    values |= {f"{coupon.arm_material}.{k}": v for k, v in (("rho", ARM.rho), ("nu", ARM.nu), ("static_e", ARM.e_mpa))}
    state = PlasticErosion().resolve(ParameterSet.of(values),
                                     ((coupon.arm_material, "elastic"), (coupon.tape_material, COHESIVE)), "static")
    law = law_from_fields(dict(next(m for m in state.materials if m.material == coupon.tape_material).fields))
    load = plan_load(asm, ARM, ex.end_mm)
    issues = (*validate_assembly(coupon, jig), *deck_issues(asm, mesh, ARM, law, load))
    errors = tuple(i for i in issues if i.severity == "error")
    if errors or law is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{ex.kind}: {errors[0].message if errors else '테이프 재료가 없습니다'}",
                          issues=errors)
    mids = ((coupon.arm_material, 1), (coupon.tape_material, 2))
    inp = TapeDeckInput(asm, mesh, mids, load)
    mode = law.mode1 if ex.kind == "dcb" else law.mode2
    calc = beam_curve(beam_case(asm, ARM), mode, load.end_mm, steps=GRID)
    stiffness, max_load = _metrics(calc.displacement, calc.force)
    est = estimate_steps(asm, mesh, ARM, law, load)
    files = {
        "main.k": main_text(inp, ("model.k", "material.k")),
        "model.k": model_text(inp),
        "material.k": Mat024ErosionEncoder().encode(state, CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, mids)).text,
        "deck_meta.json": json.dumps({"end_time_s": load.time_s}) + "\n",       # 판독기가 조기 종료를 알아본다
    }
    body = {"name": ex.kind, "coupon": coupon, "jig": jig, "arm": ARM, "tape": dict(ex.tape), "load": load,
            "estimated_steps": est.steps, "estimated_dt_s": est.dt_s, "mesh_fingerprint": mesh.fingerprint(),
            "carried_mass_t": carried_mass(asm, mesh), "mapping": output_mapping(inp),
            "expected": {"stiffness_n_mm": stiffness, "max_load_n": max_load}}
    return to_jsonable(body), files, issues                                     # type: ignore[return-value]


def write_decks(folder: Path) -> list[str]:
    """새(또는 빈) 폴더에 덱을 쓴다. 글을 모두 만든 뒤에 `check.json`부터 쓴다. 쓰다가 실패하면 쓴 것을 지워 폴더를 처음대로
    두고, 지우지도 못하고 멈춘 폴더에는 `check.json`이 있으므로 다시 쓸 수 있다(점착 요소 확인 덱과 같은 방식)."""
    files = LocalProjectFiles(folder)
    existed = folder.exists()
    fresh = not existed or (folder.is_dir() and not any(folder.iterdir()))
    if not fresh:
        if not (folder.is_dir() and files.exists(CHECK_FILE)):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이미 파일이 있는 자리에는 쓰지 않습니다: {folder} — 새 폴더 이름을 주세요")
        _check_body(files)
    cases = [_case(ex) for ex in EXAMPLES]
    check = {"kind": CHECK_KIND, "schema": CHECK_SCHEMA, "unit_system": U.REQUIRED_UNIT_SYSTEM,
             "cases": [body for body, _texts, _issues in cases]}
    texts = {CHECK_FILE: json.dumps(check, ensure_ascii=False, indent=2) + "\n"}
    texts |= {f"{body['name']}/{name}": text for body, decks, _issues in cases for name, text in decks.items()}
    try:
        for name, text in texts.items():
            files.write_bytes_atomic(name, text.encode("utf-8"), "tape_static_check_deck")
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
        lines.append(f"{body['name']}\t끝 변위 {load['end_mm']:g} mm\t하중 시간 {load['time_s']:.4g} s\t추정 스텝 "
                     f"{body['estimated_steps']:,}\t계산기 초기 강성 {want['stiffness_n_mm']:.4g} N/mm\t최대 하중 "
                     f"{want['max_load_n']:.4g} N")
        lines += [f"주의({body['name']}): {i.message}" for i in issues]
    lines.append("dcb·enf 폴더에서 각각 LS-DYNA로 main.k를 돌린 뒤 compare로 비교하세요")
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
        return [{"name": str(c["name"]), "load": decode(TapeLoad, c["load"]), "mapping": decode(OutputMapping, c["mapping"]),
                 "carried_mass": float(c["carried_mass_t"]), "stiffness": float(c["expected"]["stiffness_n_mm"]),
                 "max_load": float(c["expected"]["max_load_n"])}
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
        return (f"LS-DYNA를 돌린 흔적({', '.join(left[:4])})은 있지만 결과 파일(binout*)이 없습니다 — 오류로 멈췄는지 messag를 "
                "확인하세요")
    return f"{name} 폴더에서 아직 LS-DYNA를 돌리지 않았습니다(결과 파일 binout* 없음)"


def _energies(files: LocalProjectFiles, name: str) -> EnergyHistory | None:
    names = _binout(files, name)
    hist = binout_energies(read_lsda(files.read_bytes(n) for n in names)) if names else None
    if hist is None and files.exists(f"{name}/glstat"):
        hist = parse_glstat_energies(files.read_bytes(f"{name}/glstat").decode("latin-1"))
    return hist


def _compare_case(files: LocalProjectFiles, case: dict[str, Any]) -> tuple[str, str]:
    """(판정, 표의 한 줄). 판정: 통과 | 확인 필요 | 실패 | 결과 없음."""
    name, load = case["name"], case["load"]
    if not _results(files, name):
        return "결과 없음", f"{name}\t결과 없음\t\t\t\t{_why_no_result(files, name)}"
    try:
        result = LsDynaResultReader(files).read(RawResultRef(name, WorkspaceRef(name), ()), case["mapping"])
        hist = _energies(files, name)
    except MatfitError as e:
        return "실패", f"{name}\t실패\t\t\t\t{e.message}"
    start, ratio, flags = load.time_at(0.1), None, ()
    if hist is not None:                                        # 끌려가는 블록·롤러의 몫은 정적인지와 무관해 뺀다
        carried = carried_energy(load, case["carried_mass"], hist.time)
        ratio, flags = kinetic_ratio(hist, start, carried), energy_flags(hist, start, carried=carried)
    if INVALID_FLAG in flags:
        return "실패", f"{name}\t실패\t\t\t\tglstat의 에너지에 숫자가 아닌 값(NaN·무한대)이 있습니다 — 계산이 발산했습니다"
    curve = dict(result.curves)["force_displacement"]
    moved, why = float(curve.x[-1]), []
    ended = load.time_at(min(moved / load.end_mm, 1.0)) if hist is None else float(hist.time[-1])
    if result.termination != "normal" or ended < END_REACHED * load.time_s:
        why.append(f"계산이 끝까지 가지 않았습니다(기록이 {ended:.4g} s까지, 덱의 종료 시각 {load.time_s:.4g} s) — LS-DYNA 메시지를 "
                   "확인하세요")
    elif moved < END_REACHED * load.end_mm:
        why.append(f"변위 기록이 {moved:.4g} mm까지뿐입니다(끝 변위 {load.end_mm:g} mm)")
    y = curve.y
    if -y.min() > y.max():
        why.append(f"하중 부호가 반대입니다(최소 {y.min():.4g} N) — 덱 작성기의 하중 채널 부호를 바꿔야 합니다. 아래 수치는 부호를 "
                   "뒤집어 구했습니다")
        y = -y
    x = np.linspace(0.0, load.end_mm, GRID + 1)
    x = x[x <= curve.x[-1] + load.end_mm / GRID / 2]
    if len(x) < 2:
        return "실패", f"{name}\t실패\t\t\t\t변위 기록이 {curve.x[-1]:.4g} mm까지뿐이라 비교할 수 없습니다"
    stiffness, max_load = _metrics(x, np.interp(x, curve.x, y))
    dk = None if stiffness is None else stiffness / case["stiffness"] - 1.0
    dp = max_load / case["max_load"] - 1.0
    if dk is None or not STIFFNESS_RANGE[0] <= dk <= STIFFNESS_RANGE[1]:
        why.append("초기 강성을 구할 수 없습니다" if dk is None else
                   f"초기 강성 차이 {dk:+.1%}(허용 {STIFFNESS_RANGE[0]:+.0%} ~ {STIFFNESS_RANGE[1]:+.0%})")
    if not abs(dp) <= MAX_LOAD_TOLERANCE:
        why.append(f"최대 하중 차이 {dp:+.1%}(허용 ±{MAX_LOAD_TOLERANCE:.0%})")
    if ratio is None:
        why.append("glstat에 볼 기록이 없어 운동 에너지를 점검하지 못했습니다")
    elif KINETIC_FLAG in flags:
        why.append(f"운동 에너지가 내부 에너지의 {ratio:.1%}입니다({KINETIC_LIMIT:.0%} 초과) — 하중 시간을 늘려야 합니다")
    status = "확인 필요" if why else "통과"
    k_text = "-" if stiffness is None else f"{stiffness:.4g} / {case['stiffness']:.4g} ({dk:+.1%})"
    r_text = "-" if ratio is None else f"{ratio:.2%}"
    return status, f"{name}\t{status}\t{k_text}\t{max_load:.4g} / {case['max_load']:.4g} ({dp:+.1%})\t{r_text}\t{'; '.join(why)}"


def compare(folder: Path) -> tuple[bool, list[str]]:
    files = LocalProjectFiles(folder)
    rows = [_compare_case(files, c) for c in _read_check(files)]
    lines = ["시편\t판정\t초기 강성 결과/계산기(N/mm)\t최대 하중 결과/계산기(N)\t운동 에너지 비율\t이유", *(ln for _s, ln in rows)]
    states = {s for s, _ln in rows}
    if states == {"결과 없음"}:
        lines.append("결과 파일(binout*, glstat·nodout·rcforc)이 하나도 없습니다 — dcb·enf 폴더에서 main.k를 돌린 뒤 다시 비교하세요")
    return states == {"통과"}, lines


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("deck", help="기본 DCB·ENF 덱 쓰기")
    sp.add_argument("--out", required=True, type=Path, help="새 폴더(이미 있으면 비어 있어야 함)")
    sp = sub.add_parser("compare", help="돌린 결과를 1차원 계산기와 비교")
    sp.add_argument("folder", type=Path, help="deck으로 만든 폴더")
    args = ap.parse_args(argv)
    try:
        ok, lines = (True, write_decks(args.out.resolve())) if args.command == "deck" else compare(args.folder.resolve())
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


if __name__ == "__main__":
    raise SystemExit(main())
