"""3D 메쉬 뷰어용 기하(Qt 비의존): hexa 외곽면 추출, 회전 행렬, 면 정렬·음영 계산."""
from __future__ import annotations

import numpy as np

# hexa(0-3 아래, 4-7 위) 6면. 바깥 법선이 나오도록 감은 순서.
HEX_FACES = np.array([(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
                     dtype=np.int64)


def boundary_quads(elements: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """외곽면(한 요소에만 속한 면)만 고른다. 반환: (faces (F,4) 노드 인덱스, 각 면의 요소 번호 (F,)).

    면을 정렬한 노드 번호 묶음으로 해시해 한 번에 센다(numpy unique, 파이썬 반복 없음).
    """
    el = np.asarray(elements, dtype=np.int64).reshape(-1, 8)
    if el.size == 0:
        return np.zeros((0, 4), dtype=np.int64), np.zeros(0, dtype=np.int64)
    faces = el[:, HEX_FACES].reshape(-1, 4)                      # (6M, 4)
    owner = np.repeat(np.arange(len(el)), 6)
    key = np.sort(faces, axis=1)
    _, inv, counts = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    keep = counts[inv.reshape(-1)] == 1
    return faces[keep], owner[keep]


def rotation(yaw_deg: float, pitch_deg: float) -> np.ndarray:
    """화면 좌표계 회전: z축(yaw) 후 x축(pitch)."""
    a, b = np.radians(yaw_deg), np.radians(pitch_deg)
    rz = np.array([[np.cos(a), -np.sin(a), 0.0], [np.sin(a), np.cos(a), 0.0], [0.0, 0.0, 1.0]])
    rx = np.array([[1.0, 0.0, 0.0], [0.0, np.cos(b), -np.sin(b)], [0.0, np.sin(b), np.cos(b)]])
    return rx @ rz


def project(nodes: np.ndarray, faces: np.ndarray, rot: np.ndarray, perspective: float = 0.0
            ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """회전·투영: (2D 점 (N,2), 면 깊이 (F,), 면 음영 0..1 (F,)). 깊이는 큰 값이 뒤(먼저 그림).

    모델 좌표: x 길이, y 폭, z 두께(위). 화면: 오른쪽 x, 위 y, 앞쪽 -z.
    """
    p = np.asarray(nodes, dtype=float) @ rot.T
    # 모델 z(위)를 화면 위로: 화면 좌표 (x, z) 평면을 보고 y가 깊이
    sx, sy, depth = p[:, 0], p[:, 2], p[:, 1]
    if perspective > 0:
        span = float(np.ptp(depth)) or 1.0
        s = 1.0 / (1.0 + perspective * (depth - depth.min()) / span)
        sx, sy = sx * s, sy * s
    pts = np.stack([sx, sy], axis=1)
    if len(faces) == 0:
        return pts, np.zeros(0), np.zeros(0)
    q = p[faces]                                                # (F,4,3)
    d = q[:, :, 1].mean(axis=1)
    n = np.cross(q[:, 2] - q[:, 0], q[:, 3] - q[:, 1])
    nn = np.linalg.norm(n, axis=1)
    nn[nn == 0] = 1.0
    light = np.array([0.35, -0.8, 0.5])
    light /= np.linalg.norm(light)
    shade = 0.45 + 0.55 * np.abs(n @ light) / nn
    return pts, d, shade


VIEWS = {"등각": (-35.0, 25.0), "정면": (0.0, 0.0), "측면": (-90.0, 0.0), "평면": (0.0, 89.9)}
