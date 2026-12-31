"""LS-DYNA `binout`(LSDA 형식) 최소 판독기: rcforc·secforc·nodout·rbdout 이력만 꺼낸다(이슈 #15).

MPP 실행은 ASCII `rcforc`·`nodout`·`rbdout`을 쓰지 않고 `binout0000`, `binout0001`, … 에만 쓴다. 외부 패키지 없이
LSDA 기호표(symbol table)를 읽어 `경로 → 배열`을 만든다.

LSDA 구조(LSTC `lsda.py`와 같은 해석):
- 머리 8바이트: [머리 길이, length 크기, offset 크기, command 크기, type 크기, 바이트 순서(0=big, 1=little), …].
- 레코드: length(레코드 전체 길이) + command + 본문.
  CD(2)=경로 문자열, DATA(3)=type·이름 길이(1바이트)·이름·값, VARIABLE(4)=기호표 항목(이름·type·offset·개수),
  BEGINSYMBOLTABLE(5), ENDSYMBOLTABLE(6)=다음 기호표 offset, SYMBOLTABLEOFFSET(7)=첫 기호표 offset.
- 기호표 안의 CD는 절대(`/rcforc/d000001`) 또는 상대(`../d000002`) 경로다.

rcforc: `/rcforc/metadata/ids`·`side`(0=slave, 그 외=master), `/rcforc/dNNNNNN/time`·`x_force`·`y_force`·`z_force`.
secforc: `/secforc/metadata/ids`(단면 ID), `/secforc/dNNNNNN/time`·`x_force`·`y_force`·`z_force`(실파일 미검증).
nodout: `/nodout/metadata/ids`, `/nodout/dNNNNNN/time`·`x_displacement`·`y_displacement`·`z_displacement`.
rbdout: `/rbdout/metadata/ids`(강체 PID), `/rbdout/dNNNNNN/time`·`global_dx`·`global_dy`·`global_dz`(전역 좌표계 변위).
변수 이름은 공개된 binout 판독 도구들의 이름과 맞춘 것이고 실파일로는 확인하지 않았다. 다르면 오류 글에 들어 있는 이름을 적는다.
실파일(R16 MPP) 1건으로 rcforc `ids`에 센서·생성 접촉 ID가 들어 있는 것은 확인되었다(이슈 #15 검토). 힘 부호와
nodout 변수 이름은 실파일로 다시 확인해야 한다.
"""
from __future__ import annotations

import posixpath
import struct
from collections.abc import Iterable

import numpy as np

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

CD, DATA, VARIABLE, BEGIN_ST, END_ST, ST_OFFSET = 2, 3, 4, 5, 6, 7
_INT = {1: "b", 2: "h", 4: "i", 8: "q"}
# LSDA type id → numpy 형식(1 I1, 2 I2, 3 I4, 4 I8, 5 U1, 6 U2, 7 U4, 8 U8, 9 R4, 10 R8, 11 LINK)
_DTYPE = {1: "i1", 2: "i2", 3: "i4", 4: "i8", 5: "u1", 6: "u2", 7: "u4", 8: "u8", 9: "f4", 10: "f8"}


def _bad(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.OUTPUT_MISSING, f"binout 읽기 실패: {msg}")


class _File:
    def __init__(self, data: bytes) -> None:
        if len(data) < 8:
            raise _bad("머리가 짧다")
        h = data[:8]
        self.data = data
        self.head = max(8, h[0])
        self.ls, self.os, self.cs, self.ts = h[1], h[2], h[3], h[4]
        if self.ls not in _INT or self.os not in _INT or self.cs not in _INT or self.ts not in _INT:
            raise _bad("LSDA 머리가 아니다")
        self.order = "<" if h[5] else ">"

    def _int(self, pos: int, size: int) -> int:
        if pos + size > len(self.data):
            raise _bad("파일이 잘렸다")
        return struct.unpack_from(self.order + _INT[size], self.data, pos)[0]

    def command(self, pos: int) -> tuple[int, int]:
        return self._int(pos, self.ls), self._int(pos + self.ls, self.cs)

    def symbols(self) -> Iterable[tuple[str, int, int, int]]:
        """(절대 경로, type, DATA offset, 개수)."""
        length, cmd = self.command(self.head)
        if cmd != ST_OFFSET:
            raise _bad("기호표 위치 레코드가 없다")
        link = self.head + self.ls + self.cs          # 다음 기호표 offset이 적힌 자리
        seen: set[int] = set()
        cwd = "/"
        while True:
            offset = self._int(link, self.os)
            if offset == 0 or offset in seen:
                return
            seen.add(offset)
            _, cmd = self.command(offset)
            if cmd != BEGIN_ST:
                return
            pos = offset + self.ls + self.cs
            while True:
                length, cmd = self.command(pos)
                body = pos + self.ls + self.cs
                n = length - self.ls - self.cs
                if length <= 0:
                    raise _bad("레코드 길이 0")
                if cmd == CD:
                    path = self.data[body:body + n].split(b"\0", 1)[0].decode("latin-1")
                    cwd = posixpath.normpath(posixpath.join(cwd, path))
                    cwd = "/" + cwd.lstrip("/")
                elif cmd == VARIABLE:
                    k = n - self.ts - self.os - self.ls
                    name = self.data[body:body + k].split(b"\0", 1)[0].decode("latin-1")
                    typ = self._int(body + k, self.ts)
                    off = self._int(body + k + self.ts, self.os)
                    cnt = self._int(body + k + self.ts + self.os, self.ls)
                    yield posixpath.join(cwd, name), typ, off, cnt
                else:                                   # ENDSYMBOLTABLE: 본문이 다음 기호표 offset
                    link = body
                    break
                pos += length

    def read(self, name: str, typ: int, off: int, cnt: int) -> np.ndarray:
        if typ not in _DTYPE:
            raise _bad(f"지원하지 않는 자료형 {typ}")
        start = off + self.ls + self.cs + self.ts + 1 + len(name.encode("latin-1"))
        dt = np.dtype(_DTYPE[typ]).newbyteorder(self.order)
        end = start + dt.itemsize * cnt
        if end > len(self.data):
            raise _bad("자료가 파일 끝을 넘는다")
        return np.frombuffer(self.data, dtype=dt, count=cnt, offset=start).astype(dt.newbyteorder("="))


def read_lsda(blobs: Iterable[bytes]) -> dict[str, np.ndarray]:
    """여러 binout 조각을 합쳐 `절대 경로 → 배열`. 같은 경로는 뒤 조각이 이긴다."""
    out: dict[str, np.ndarray] = {}
    for blob in blobs:
        f = _File(blob)
        for path, typ, off, cnt in f.symbols():
            if typ == 11:      # LINK는 쓰지 않는다
                continue
            out[path] = f.read(posixpath.basename(path), typ, off, cnt)
    return out


def _history(tree: dict[str, np.ndarray], top: str, comps: tuple[str, str, str]) -> tuple[np.ndarray, list[np.ndarray]]:
    """`/top/dNNNNNN` 묶음 → (시각 [n], 성분별 [n, m])."""
    pre = f"/{top}/"
    dirs = sorted({p[len(pre):].split("/", 1)[0] for p in tree if p.startswith(pre)} - {"metadata"})
    t: list[float] = []
    cols: list[list[np.ndarray]] = [[], [], []]
    for d in dirs:
        base = f"{pre}{d}/"
        if base + "time" not in tree or any(base + c not in tree for c in comps):
            continue
        t.append(float(tree[base + "time"][0]))
        for i, c in enumerate(comps):
            cols[i].append(np.asarray(tree[base + c], dtype=float))
    if not t:
        found = sorted({posixpath.basename(p) for d in dirs[:1] for p in tree if p.startswith(f"{pre}{d}/")})
        raise _bad(f"{top} 이력이 없다" + (f"(필요한 이름 {', '.join(comps)}, 들어 있는 이름 {', '.join(found)})" if found else ""))
    order = np.argsort(np.asarray(t), kind="stable")
    return np.asarray(t)[order], [np.vstack(c)[order] for c in cols]


def binout_rcforc(tree: dict[str, np.ndarray]) -> dict[tuple[str, int], np.ndarray]:
    """ASCII `parse_rcforc`와 같은 모양: (master|slave, 접촉 ID) → [[t, fx, fy, fz], …]."""
    ids = tree.get("/rcforc/metadata/ids")
    side = tree.get("/rcforc/metadata/side")
    if ids is None:
        raise _bad("rcforc 메타데이터(ids)가 없다")
    side = np.zeros_like(ids) if side is None else side
    t, (fx, fy, fz) = _history(tree, "rcforc", ("x_force", "y_force", "z_force"))
    if fx.shape[1] != ids.size or side.size != ids.size:
        raise _bad("rcforc ids와 힘 배열 길이가 다르다")
    return {("master" if s else "slave", int(i)): np.column_stack((t, fx[:, j], fy[:, j], fz[:, j]))
            for j, (i, s) in enumerate(zip(ids.tolist(), side.tolist()))}


def binout_secforc(tree: dict[str, np.ndarray]) -> dict[int, np.ndarray]:
    """단면 ID → [[t, fx, fy, fz], …]."""
    ids = tree.get("/secforc/metadata/ids")
    if ids is None:
        raise _bad("secforc 메타데이터(ids)가 없다")
    t, (fx, fy, fz) = _history(tree, "secforc", ("x_force", "y_force", "z_force"))
    if fx.shape[1] != ids.size:
        raise _bad("secforc ids와 힘 배열 길이가 다르다")
    return {int(i): np.column_stack((t, fx[:, j], fy[:, j], fz[:, j])) for j, i in enumerate(ids.tolist())}


def binout_nodout(tree: dict[str, np.ndarray]) -> dict[int, np.ndarray]:
    """ASCII `parse_nodout`와 같은 모양: 절점 ID → [[t, dx, dy, dz], …]."""
    ids = tree.get("/nodout/metadata/ids")
    if ids is None:
        raise _bad("nodout 메타데이터(ids)가 없다")
    t, (dx, dy, dz) = _history(tree, "nodout", ("x_displacement", "y_displacement", "z_displacement"))
    if dx.shape[1] != ids.size:
        raise _bad("nodout ids와 변위 배열 길이가 다르다")
    return {int(i): np.column_stack((t, dx[:, j], dy[:, j], dz[:, j])) for j, i in enumerate(ids.tolist())}


def binout_rbdout(tree: dict[str, np.ndarray]) -> dict[int, np.ndarray]:
    """ASCII `parse_rbdout`와 같은 모양: 강체 PID → [[t, dx, dy, dz], …](전역 좌표계)."""
    ids = tree.get("/rbdout/metadata/ids")
    if ids is None:
        raise _bad("rbdout 메타데이터(ids)가 없다")
    t, (dx, dy, dz) = _history(tree, "rbdout", ("global_dx", "global_dy", "global_dz"))
    if dx.shape[1] != ids.size:
        raise _bad("rbdout ids와 변위 배열 길이가 다르다")
    return {int(i): np.column_stack((t, dx[:, j], dy[:, j], dz[:, j])) for j, i in enumerate(ids.tolist())}
