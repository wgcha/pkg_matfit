"""CHIT 메쉬 검사 실패 진단: 실패 항목마다 위치(하이라이트 영역·파트)와 수정 가이드.

검사 판정(`chit_mesh._checks`)은 바꾸지 않는다. 미리보기 결과(조립·메쉬·시험기 장면)에서 실패 원인을
다시 찾아 사람이 읽을 위치와 "어느 칸을 얼마나" 바꿀지를 만든다. 좌표는 전역(뷰어와 같은 좌표).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .chit_spec import ChitAssembly
from .mesh import CheckResult, MeshResult, aspect_ratios, scaled_jacobians
from .overmold import CLOSE_EDGES
from .rig import RigPart, RigScene, frame

Vec3 = tuple[float, float, float]
_AX = ("n", "a", "b")
_AX_LABEL = {"n": "충격 축 n", "a": "a", "b": "b"}


@dataclass(frozen=True, slots=True)
class CheckIssue:
    check: str                       # 검사 이름(CheckResult.name)
    title: str                       # 무엇과 무엇(예: "팁 ↔ 시험기 22 BASE")
    amount: float | None             # 겹침·벗어남 [mm] 등
    lo: Vec3 | None                  # 하이라이트 영역(전역 bbox)
    hi: Vec3 | None
    parts: tuple[int, ...]           # 강조할 생성 파트 ID
    rig_pids: tuple[int, ...]        # 강조할 시험기 파트 PID
    fields: tuple[str, ...]          # 고칠 입력 칸 키(chit_model.FIELDS)
    guide: str                       # 수정 가이드(한두 문장)
    suggest_drop: bool = False       # 시험기 파트가 원래 시험품으로 보임(생성 파트가 두께 전체를 관통) → '제외' 권고


def _v3(a: np.ndarray) -> Vec3:
    return (float(a[0]), float(a[1]), float(a[2]))


def _part_fields(role: str, load_type: str) -> tuple[str, ...]:
    if role == "fixture":
        g = "supports" if load_type == "bending" else "plate"
        return (f"{g}.offset_a_mm", f"{g}.offset_b_mm", f"{g}.thickness_mm")
    if role == "board":
        return ("pcb.offset_a_mm", "pcb.offset_b_mm", "pcb.size_a_mm", "pcb.size_b_mm", "pcb.thickness_mm")
    if role == "layer":
        return ("placement.offset_a_mm", "placement.offset_b_mm")
    if role == "impactor":
        return ("tip.offset_a_mm", "tip.offset_b_mm", "tip.initial_gap_mm", "tip.diameter_mm")
    return ()


_GROUP_LABEL = {"supports": "지그 지지", "plate": "받침판", "pcb": "PCB", "placement": "패키지 위치", "tip": "충격체 팁"}


def _field_label(key: str) -> str:
    g, _, f = key.partition(".")
    name = {"offset_a_mm": "오프셋 a", "offset_b_mm": "오프셋 b", "thickness_mm": "두께", "size_a_mm": "크기 a",
            "size_b_mm": "크기 b", "initial_gap_mm": "초기 간격", "diameter_mm": "지름",
            "pin_diameter_mm": "돌출 지름", "pin_length_mm": "돌출 길이",
            "pocket_clearance_mm": "창 여유", "groove_width_mm": "홈 폭", "groove_offset_mm": "음각 오프셋",
            "span_mm": "간격"}.get(f, f)
    return f"{_GROUP_LABEL.get(g, g)} {name}"


class _Parts:
    """생성 파트별 전역 bbox·이름·역할."""

    def __init__(self, mesh: MeshResult) -> None:
        ids = np.asarray(mesh.node_ids)
        order = np.argsort(ids, kind="stable")
        self.eidx = order[np.searchsorted(ids, np.asarray(mesh.elements), sorter=order)]
        self.nodes = np.asarray(mesh.nodes, dtype=np.float64)
        self.epid = np.asarray(mesh.element_part_ids)
        self.info = {int(p.part_id): p for p in mesh.parts}
        self.box: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        for pid in self.info:
            sel = self.eidx[self.epid == pid]
            if len(sel):
                pts = self.nodes[np.unique(sel)]
                self.box[pid] = (pts.min(axis=0), pts.max(axis=0))

    def find(self, name: str) -> int | None:
        """검사 상세의 파트 이름 → 생성 파트 ID("tip"은 충격체)."""
        for pid, p in self.info.items():
            if p.name == name or (name.lower() == "tip" and p.role == "impactor"):
                return pid if pid in self.box else None
        return None

    def by_role(self, role: str) -> list[int]:
        return [pid for pid, p in self.info.items() if p.role == role and pid in self.box]

    def name(self, pid: int) -> str:
        p = self.info.get(pid)
        return p.name if p is not None else str(pid)


def _canon_extent(axis: str, d: np.ndarray) -> np.ndarray:
    """전역 길이 벡터 → 정준 (n, a, b) 길이(부호 있는 축 순열이라 절댓값만 바뀐다)."""
    return np.abs(np.asarray(frame(axis), dtype=np.float64) @ d)  # type: ignore[arg-type]


def _canon_dir(axis: str, d: np.ndarray) -> np.ndarray:
    return np.asarray(frame(axis), dtype=np.float64) @ d  # type: ignore[arg-type]


def _move_guide(axis: str, name: str, glo: np.ndarray, ghi: np.ndarray, olo: np.ndarray, ohi: np.ndarray,
                tol: float, role: str, load_type: str) -> tuple[str, tuple[str, ...]]:
    """겹침을 없애는 가장 짧은 이동 축과 양·부호 → 가이드 문장, 고칠 칸."""
    over = np.minimum(ghi, ohi) - np.maximum(glo, olo)            # 전역 겹침 길이(> 0)
    ext = _canon_extent(axis, over)
    gc = _canon_dir(axis, (glo + ghi) / 2 - (olo + ohi) / 2)    # 생성 파트가 상대 쪽에서 떨어진 방향
    k = min((1, 2), key=lambda i: ext[i])                     # a·b 이동은 오프셋 칸 하나로 바로 고쳐진다
    sign = 1.0 if gc[k] >= 0 else -1.0
    need = float(ext[k]) + max(tol, 0.0)
    fields = _part_fields(role, load_type)
    key = next((f for f in fields if f.endswith(f"offset_{_AX[k]}_mm")), None)
    parts = [f"{name}를 {_AX[k]} 방향으로 {sign * need:+.3g} mm 이상 옮기세요"]
    if key:
        parts[0] += f"('{_field_label(key)}' 값에 {sign * need:+.3g} 더하기)"
    if ext[0] < ext[k]:
        parts.append(f"또는 충격 축 n 방향 겹침 {ext[0]:.3g} mm를 두께·간격으로 줄이세요")
    return ". ".join(parts) + ".", ((key,) if key else ()) + tuple(f for f in fields if f != key)


_UV = np.array([(u, v) for u in np.linspace(0, 1, 5) for v in np.linspace(0, 1, 5)])


def _faces_inside(nodes: np.ndarray, quads: np.ndarray, lo: np.ndarray, hi: np.ndarray, tol: float) -> int:
    """영역(lo, hi)을 tol만큼 줄인 상자 안으로 들어오는 면 수. 면마다 5×5 점(쌍선형)으로 본다."""
    if not len(quads):
        return 0
    q = nodes[quads]                                              # (F, 4, 3)
    qlo, qhi = q.min(axis=1), q.max(axis=1)
    near = np.all(qhi > lo + tol, axis=1) & np.all(qlo < hi - tol, axis=1)
    q = q[near]
    if not len(q):
        return 0
    u, v = _UV[:, 0][None, :, None], _UV[:, 1][None, :, None]
    p = ((1 - u) * (1 - v) * q[:, None, 0] + u * (1 - v) * q[:, None, 1]
         + u * v * q[:, None, 2] + (1 - u) * v * q[:, None, 3])     # (F, 25, 3)
    inside = np.all(p > lo + tol, axis=2) & np.all(p < hi - tol, axis=2)
    return int(np.count_nonzero(inside.any(axis=1)))


def diagnose(checks: Sequence[CheckResult], asm: ChitAssembly, mesh: MeshResult, rig_parts: Sequence[RigPart],
             scene: RigScene | None, load_type: str, tol: float = 1e-4, min_sj: float = 0.2, max_ar: float = 20.0) -> list[CheckIssue]:
    """실패한 검사마다 CheckIssue 목록(통과한 검사는 건너뛴다)."""
    failed = {c.name for c in checks if not c.passed}
    if not failed:
        return []
    P = _Parts(mesh)
    out: list[CheckIssue] = []
    axis = asm.axis

    if "rig_clearance" in failed:
        has_scene = scene is not None and len(scene.quads) > 0
        rn = np.asarray(scene.nodes, dtype=np.float64) if has_scene else np.zeros((0, 3))
        rq = np.asarray(scene.quads, dtype=np.int64) if has_scene else np.zeros((0, 4), dtype=np.int64)
        rf = np.asarray(scene.face_part_ids) if has_scene else np.zeros(0, dtype=np.int64)
        for rp in sorted(rig_parts, key=lambda p: p.pid):
            if rp.bbox is None:
                continue
            rl, rh = np.asarray(rp.bbox.lo, dtype=np.float64), np.asarray(rp.bbox.hi, dtype=np.float64)
            for pid, (gl, gh) in sorted(P.box.items()):
                over = np.minimum(gh, rh) - np.maximum(gl, rl)
                d = float(over.min())
                if d <= tol:
                    continue
                role = P.info[pid].role
                lo, hi = np.maximum(gl, rl), np.minimum(gh, rh)
                guide, fields = _move_guide(axis, P.name(pid), gl, gh, rl, rh, tol, role, load_type)
                # 오탐 판별: 시험기 파트의 실제 경계면이 겹침 영역을 지나는가(경계면이 없으면 판별 안 함)
                n_in = _faces_inside(rn, rq[rf == rp.pid], lo, hi, tol) if has_scene and np.any(rf == rp.pid) else -1
                if n_in == 0:
                    guide = (f"오탐 가능성 높음: bbox(외곽 상자)만 겹치고 시험기 {rp.pid}의 실제 면은 이 영역을 "
                             "지나지 않습니다(창·홈 안에 들어간 경우). 3D에서 확인하세요. 실제 간섭이면: " + guide)
                elif n_in > 0:
                    guide = f"시험기 {rp.pid}의 실제 면 {n_in}개가 겹침 영역 안을 지납니다(실제 간섭). " + guide
                # 생성 팁·패키지·PCB가 시험기 파트를 n 방향 두께 전체로 관통 → 시험기 파일에 남은 원래 시험품일 가능성
                ext_over = _canon_extent(axis, over)
                ext_rig = _canon_extent(axis, rh - rl)
                dut = role in ("impactor", "layer", "board") and bool(ext_over[0] >= ext_rig[0] - max(tol, 1e-6))
                if dut and n_in != 0:
                    guide = (f"시험기 {rp.pid} {rp.name.strip()}를 {P.name(pid)}가 두께 전체로 관통합니다. 시험기 파일에 "
                             "남은 원래 시험품(패키지·메모리 등)이면 이 파트의 역할을 '제외'로 바꾸세요. "
                             "시험기 부품이면: " + guide)
                out.append(CheckIssue("rig_clearance", f"{P.name(pid)} ↔ 시험기 {rp.pid} {rp.name.strip()}", d,
                                      _v3(lo), _v3(hi), (pid,), (int(rp.pid),), fields, guide,
                                      suggest_drop=dut and n_in != 0))

    if "penetration" in failed:
        # 판정은 창(관통 구멍)·원기둥 팁을 고려한 조립 형상으로 하므로, 쌍은 검사 상세에서 그대로 가져온다
        c = next(c for c in checks if c.name == "penetration")
        for item in filter(None, (x.strip() for x in c.detail.split(";"))):
            pair, _, val = item.rpartition(":")
            na, _, nb = pair.partition("/")
            a, b = P.find(na.strip()), P.find(nb.strip())
            if a is None or b is None:
                continue
            try:
                d = float(val)
            except ValueError:
                d = None  # type: ignore[assignment]
            (al, ah), (bl, bh) = P.box[a], P.box[b]
            mover, other = (b, a) if P.info[b].role in ("impactor", "layer") else (a, b)
            (ml, mh), (ol, oh) = P.box[mover], P.box[other]
            guide, fields = _move_guide(axis, P.name(mover), ml, mh, ol, oh, tol, P.info[mover].role, load_type)
            lo, hi = np.maximum(al, bl), np.minimum(ah, bh)
            if np.any(hi < lo):
                lo, hi = np.minimum(al, bl), np.maximum(ah, bh)
            out.append(CheckIssue("penetration", f"{P.name(a)} ↔ {P.name(b)}", d, _v3(lo), _v3(hi),
                                  (a, b), (), fields, guide))

    if "tip_gap" in failed:
        tips = P.by_role("impactor")
        tgt = P.by_role("layer") if asm.target == "package" else P.by_role("board")
        if tips:
            tl, th = P.box[tips[0]]
            out.append(CheckIssue("tip_gap", "팁 ↔ " + ("패키지 윗면" if asm.target == "package" else "PCB"),
                                  None, _v3(tl), _v3(th), (tips[0], *tgt), (), ("tip.initial_gap_mm",),
                                  "팁 앞 꼭짓점과 대상 면 사이 간격이 설계값과 다르거나 음수입니다. '충격체 팁 초기 간격'을 "
                                  "0보다 크게 두고, 팁 곡률 R이 지름보다 작으면 키우세요."))

    if "tie_gap" in failed:
        boards = P.by_role("board") + P.by_role("fixture")
        pk = P.by_role("layer")
        sel = tuple(boards + pk)
        if sel and asm.direct:
            lo = np.min([P.box[p][0] for p in sel], axis=0)
            hi = np.max([P.box[p][1] for p in sel], axis=0)
            out.append(CheckIssue("tie_gap", "패키지 ↔ 시험기 충격면", None, _v3(lo), _v3(hi), sel, (asm.mount_pid,), (),
                                  "패키지가 시험기 충격면에서 떨어져 있거나 겹칩니다. 가져온 패키지면 시편 설계 탭의 '장착면'을, "
                                  "시험기는 '시험기' 탭의 장착 파트를 확인하세요."))
        elif sel:
            lo = np.min([P.box[p][0] for p in sel], axis=0)
            hi = np.max([P.box[p][1] for p in sel], axis=0)
            out.append(CheckIssue("tie_gap", "장착면 · 지그 · PCB · 패키지 접합면", None, _v3(lo), _v3(hi), sel, (),
                                  ("pcb.thickness_mm", "supports.thickness_mm", "plate.thickness_mm"),
                                  "TIED로 붙을 면끼리 n 방향으로 떨어져 있습니다. 상세 칸의 Δn이 큰 쌍을 보고, "
                                  "해당 부품 두께를 그 값만큼 조정하거나 메쉬 크기를 두께의 약수로 맞추세요."))

    if "rear_clearance" in failed:
        fx = P.by_role("fixture")
        pk = P.by_role("layer")
        sel = tuple(fx + pk)
        if pk:
            lo = np.min([P.box[p][0] for p in pk], axis=0)
            hi = np.max([P.box[p][1] for p in pk], axis=0)
            out.append(CheckIssue("rear_clearance", "후면 패키지 ↔ 받침판 홈·지지", None, _v3(lo), _v3(hi), sel, (),
                                  ("plate.groove_width_mm", "plate.offset_a_mm", "plate.offset_b_mm",
                                   "supports.span_mm"),
                                  "후면 패키지가 받침판 홈(또는 지지 사이)에 들어가지 않습니다. '받침판 홈 폭'이나 "
                                  "'지그 지지 간격'을 키우거나, 패키지와 받침판의 오프셋 a·b를 맞추세요."))

    if failed & {"scaled_jacobian", "aspect_ratio"} and len(P.eidx):
        sj = scaled_jacobians(P.nodes, P.eidx)
        ar = aspect_ratios(P.nodes, P.eidx)
        bad = np.flatnonzero(~(sj >= min_sj) | (ar > max_ar))
        if len(bad):
            pts = P.nodes[np.unique(P.eidx[bad])]
            pids = tuple(sorted({int(p) for p in P.epid[bad]}))
            roles = {P.info[p].role for p in pids if p in P.info}
            key = {"impactor": "mesh.tip_axial_size_mm", "layer": "mesh.pkg_size_mm",
                   "board": "mesh.pcb_size_mm", "fixture": "mesh.fixture_size_mm"}
            fields = tuple(key[r] for r in sorted(roles) if r in key)
            pin = ""
            if "impactor" in roles and asm.tip.pin_diameter > 0:
                fields = ("tip.pin_length_mm", "tip.cap_radius_mm", "mesh.tip_cap_angle_deg", *fields)
                pin = (" 돌출 핀은 끝이 반구에 가깝고 둥근 부분을 뺀 길이가 짧으면 요소가 납작해집니다: '충격체 팁 돌출 길이'나 끝 곡률 R을 "
                       "키우거나 '팁 곡면 각도'를 키우세요.")
            thin = ""
            if "layer" in roles and "aspect_ratio" in failed:
                fields = (*fields, "mesh.min_elements_per_layer", "mesh.max_aspect_ratio")
                thin = " 패키지의 얇은 층 때문이면 '패키지 층당 최소'를 줄이거나 '종횡비 한도'를 올리세요."
                close = next(c.detail for c in checks if c.name == "aspect_ratio")
                thin = f" {close}." if close else thin      # 몰딩 안에서 엣지·층 경계가 아주 가까운 두 블록(stage34 §4)
            out.append(CheckIssue("scaled_jacobian" if "scaled_jacobian" in failed else "aspect_ratio",
                                  "요소 품질 불량: " + ", ".join(P.name(p) for p in pids), float(len(bad)),
                                  _v3(pts.min(axis=0)), _v3(pts.max(axis=0)), pids, (), fields,
                                  f"품질이 나쁜 요소 {len(bad)}개. 얇은 방향(층 두께 등)에 비해 요소가 크면 종횡비가 "
                                  "커집니다. 해당 파트의 메쉬 크기를 줄이세요(팁은 사분면·반경 분할도 확인)." + thin + pin))

    if "tied_interface" in failed:        # 블록 PKG만(계약 stage16b §5)
        c = next(c for c in checks if c.name == "tied_interface")
        pk = P.by_role("layer")
        t_lo = _v3(np.min([P.box[p][0] for p in pk], axis=0)) if pk else None
        t_hi = _v3(np.max([P.box[p][1] for p in pk], axis=0)) if pk else None
        out.append(CheckIssue("tied_interface", "블록 TIED 면(위 블록 밑면 ↔ 놓이는 블록 윗면)", c.value, t_lo, t_hi,
                              tuple(pk), (), (),
                              "위 블록 밑면 절점이 놓이는 블록 윗면(평면·범위) 밖이거나 블록끼리 절점을 공유합니다"
                              f"(상세: {c.detail or '-'}). 시편 설계 탭에서 그 블록의 dx·dy·크기를 놓이는 블록 평면 안으로 "
                              "맞추세요."))

    if "min_inplane_size" in failed:      # 블록 PKG만: 블록 엣지와 팁 축 선이 가까운 얇은 요소
        c = next(c for c in checks if c.name == "min_inplane_size")
        mask = np.isin(P.epid, P.by_role("layer"))
        m_lo: Vec3 | None = None
        m_hi: Vec3 | None = None
        pids: tuple[int, ...] = ()
        if mask.any():
            cn = P.nodes[P.eidx[mask]] @ np.asarray(frame(axis), dtype=np.float64).T     # (요소, 절점, 정준 n·a·b)
            w = np.minimum(np.ptp(cn[..., 1], axis=1), np.ptp(cn[..., 2], axis=1))
            sel = np.flatnonzero(mask)[w <= w.min() * (1.0 + 1e-6) + 1e-12]           # 가장 얇은 요소
            pts = P.nodes[np.unique(P.eidx[sel])]
            m_lo, m_hi = _v3(pts.min(axis=0)), _v3(pts.max(axis=0))
            pids = tuple(sorted({int(p) for p in P.epid[sel]}))
        out.append(CheckIssue("min_inplane_size", "얇은 패키지 요소(a·b 폭)", c.value, m_lo, m_hi, pids, (),
                              ("tip.offset_a_mm", "tip.offset_b_mm", "mesh.pkg_size_mm"),
                              f"{c.detail}. 시편 설계 탭에서 두 블록의 크기나 dx·dy를 고치세요."
                              if CLOSE_EDGES in c.detail else
                              "블록 엣지와 팁 축 선이 가까워 a·b 폭이 얇은 요소가 생겼습니다. '충격체 팁 오프셋 a·b'로 "
                              "팁 축을 블록 엣지에서 패키지 메쉬 크기의 0.1배 이상 떼거나, 시편 설계 탭에서 블록 dx·dy를 "
                              f"조정하세요(상세: {c.detail or '-'})."))

    if "id_range" in failed:
        out.append(CheckIssue("id_range", "ID 범위", None, None, None, (), (), (),
                              "생성 ID가 한도를 넘거나 시험기 ID와 겹칩니다. 상세 칸의 종류(node·element 등)를 보고 "
                              "시험 레시피의 ID 시작값을 시험기 최대 ID보다 크게 두세요."))
    for name in sorted(failed - {"rig_clearance", "penetration", "tip_gap", "tie_gap", "rear_clearance",
                                  "scaled_jacobian", "aspect_ratio", "id_range", "tied_interface",
                                  "min_inplane_size"}):
        c = next(c for c in checks if c.name == name)
        out.append(CheckIssue(name, name, c.value, None, None, (), (), (),
                              f"기준 {c.limit}. 상세: {c.detail or '-'}"))
    return out


__all__ = ["CheckIssue", "diagnose"]
