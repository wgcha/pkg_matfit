"""시험용 최소 LSDA(binout) 작성기: `{절대 경로: 값 목록}` → 바이트. 표준 라이브러리만 쓴다.

`lsda.py` 판독기와 같은 해석(머리 8바이트, length·offset 8바이트, command·type 1바이트, little endian)으로
DATA 레코드를 쓰고, 기호표 하나(BEGIN → 경로마다 CD·VARIABLE → END, 다음 기호표 없음)를 붙인다.
값이 모두 int면 I4(type 3), 아니면 R8(type 10). 가짜 솔버 스크립트가 이 파일 본문을 그대로 붙여 쓴다.
"""
import posixpath
import struct

_LS = _OS = 8
_CS = _TS = 1


def _rec(cmd, body):
    return struct.pack("<qB", _LS + _CS + len(body), cmd) + body


def lsda_bytes(items):
    out = bytearray(bytes((8, _LS, _OS, _CS, _TS, 1, 0, 0)))
    st_link = len(out) + _LS + _CS
    out += _rec(7, struct.pack("<q", 0))                  # 첫 기호표 offset(뒤에서 채움)
    table = []
    for path, values in items.items():
        values = list(values)
        ints = all(isinstance(v, int) for v in values)
        typ, fmt = (3, "i") if ints else (10, "d")
        name = posixpath.basename(path).encode("latin-1")
        off = len(out)
        out += _rec(3, bytes((typ, len(name))) + name + struct.pack(f"<{len(values)}{fmt}", *values))
        table.append((posixpath.dirname(path), name, typ, off, len(values)))
    st = len(out)
    out[st_link:st_link + _OS] = struct.pack("<q", st)
    out += _rec(5, b"")
    for d, name, typ, off, cnt in table:
        out += _rec(2, d.encode("latin-1"))
        out += _rec(4, name + struct.pack("<Bqq", typ, off, cnt))
    out += _rec(6, struct.pack("<q", 0))
    return bytes(out)
