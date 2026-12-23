"""판·테이프 적층 육면체의 절점 공유와 번호 규칙(계약 stage27-tape-static §3)."""
from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.domain import tape_stack
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.mesh import scaled_jacobians
from ap_pkg_matfit.domain.tape_stack import StackLayer, build_stack

XS, YS = (0.0, 1.0, 2.0, 4.0), (0.0, 1.0, 3.0)
FULL = np.ones((3, 2), dtype=bool)
LEFT = np.array([[True, True], [False, False], [False, False]])


def three_layers():
    """아래 판 + 오른쪽 두 칸의 테이프 + 위 판."""
    return [StackLayer("low", (0.0, 1.0, 2.0), FULL),
            StackLayer("tape", (2.0, 2.5), ~LEFT, ("low",)),
            StackLayer("up", (2.5, 3.5), FULL, ("tape",))]


def test_numbering_is_layer_plane_y_x_and_only_used_nodes():
    m = build_stack(XS, YS, three_layers())
    assert m.nodes.shape == (12 * 3 + 9 + 3 + 12, 3) and m.elements.shape == (12 + 4 + 6, 8)
    assert np.array_equal(m.nodes[:5], [[0, 0, 0], [1, 0, 0], [2, 0, 0], [4, 0, 0], [0, 1, 0]])      # x가 가장 빠르다
    assert np.array_equal(m.layer_of, [0] * 12 + [1] * 4 + [2] * 6)
    assert np.array_equal(np.unique(m.elements), np.arange(len(m.nodes)))                           # 안 쓰는 절점 없음
    new_z = [m.nodes[g[g >= 0].max(), 2] for g in m.grids.values()]
    assert new_z == [2.0, 2.5, 3.5]
    assert scaled_jacobians(m.nodes, m.elements).min() == pytest.approx(1.0)
    e = m.nodes[m.elements]
    assert np.all(e[:, 4:, 2] > e[:, :4, 2])                                                        # 1~4 아래, 5~8 위
    again = build_stack(XS, YS, three_layers())
    assert m.nodes.tobytes() == again.nodes.tobytes() and m.elements.tobytes() == again.elements.tobytes()


def test_nodes_are_shared_only_where_the_layer_below_exists():
    m = build_stack(XS, YS, three_layers())
    low, tape, up = (m.grids[n] for n in ("low", "tape", "up"))
    assert np.array_equal(tape[0][1:], low[-1][1:]) and np.all(tape[:, 0] == -1)
    assert np.array_equal(up[0][1:], tape[-1][1:])                  # 균열 끝 줄(i = 1)도 테이프와 나눠 쓴다
    assert np.all(up[0][0] > tape.max())                            # 테이프가 없는 자리는 새 절점
    assert not set(low[low >= 0]) & set(up[up >= 0])


def test_layer_without_bond_is_separate_and_first_bond_wins():
    layers = [StackLayer("a", (0.0, 1.0), FULL), StackLayer("b", (0.5, 1.0), FULL),
              StackLayer("free", (1.0, 2.0), FULL), StackLayer("both", (1.0, 2.0), FULL, ("b", "a")),
              StackLayer("mix", (1.0, 2.0), FULL, ("part", "a"))]
    layers.insert(2, StackLayer("part", (0.5, 1.0), LEFT))
    g = build_stack(XS, YS, layers).grids
    assert np.all(g["free"][0] > g["part"].max())
    assert np.array_equal(g["both"][0], g["b"][-1])
    assert np.array_equal(g["mix"][0][:2], g["part"][-1][:2]) and np.array_equal(g["mix"][0][2:], g["a"][-1][2:])


@pytest.mark.parametrize(("side", "sign"), [("top", 1.0), ("bottom", -1.0)])
def test_face_points_outward_and_can_be_limited_to_cells(side, sign):
    m = build_stack(XS, YS, three_layers())
    for layer, n in (("low", 6), ("tape", 4), ("up", 6)):
        f = m.face(layer, side)
        p = m.nodes[f]
        normal = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
        assert len(f) == n and np.all(sign * normal[:, 2] > 0) and np.allclose(normal[:, :2], 0.0)
        assert set(f.ravel()) <= set(m.grids[layer][-1 if side == "top" else 0].ravel())
    part = m.nodes[m.face("low", side, LEFT)]
    assert len(part) == 2 and part[:, :, 0].max() == 1.0
    assert len(m.face("tape", side, LEFT)) == 0
    with pytest.raises(MatfitError):
        m.face("low", "left")


@pytest.mark.parametrize(("xs", "layers", "text"), [
    ((0.0, 1.0, 1.0, 2.0), three_layers(), "x 눈금"),
    (XS, [], "층이 하나 이상"),
    (XS, [three_layers()[0]] * 2, "겹칩니다"),
    (XS, [StackLayer("a", (1.0, 0.0), FULL)], "높이"),
    (XS, [StackLayer("a", (0.0, 1.0), FULL.T)], "(3, 2)"),
    (XS, [StackLayer("a", (0.0, 1.0), ~FULL)], "하나 이상 차"),
    (XS, [StackLayer("a", (0.0, 1.0), FULL, ("b",)), StackLayer("b", (0.0, 1.0), FULL)], "'b'"),
    (XS, [StackLayer("a", (0.0, 1.0), FULL), StackLayer("b", (1.1, 2.0), FULL, ("a",))], "1.1 mm"),
])
def test_bad_layers_are_rejected(xs, layers, text):
    with pytest.raises(MatfitError) as e:
        build_stack(xs, YS, layers)
    assert e.value.code is ErrorCode.INVALID_INPUT and text in e.value.message


def test_stack_does_not_know_the_specimen():
    """T3(듀폰)가 DCB·ENF를 끌어오지 않게 다른 tape_* 모듈을 쓰지 않는다."""
    tree = ast.parse(Path(tape_stack.__file__).read_text(encoding="utf-8"))
    used = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not [n for n in used if n.startswith(("tape_", "chit_", "rig"))]
