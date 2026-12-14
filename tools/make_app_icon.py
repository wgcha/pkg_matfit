"""앱 아이콘 생성: 적층 패키지(PCB·몰드·다이) + 피팅 곡선.

출력(src/ap_pkg_matfit/resources/icons):
  matfit.svg        큰 크기용 원본(48px 이상)
  matfit_small.svg  작은 크기용 단순화본(32px 이하)
  matfit.ico        16~256px 다중 크기(PNG 압축 항목)
  matfit.png        256px

실행: python tools/make_app_icon.py   (개발 시에만, 필요 패키지: cairosvg, pillow)
"""
from __future__ import annotations

import io
import struct
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "ap_pkg_matfit" / "resources" / "icons"
SMALL_MAX = 32
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

_DEFS = ('<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
         '<stop offset="0" stop-color="#1e3a5f"/><stop offset="1" stop-color="#0f1f33"/></linearGradient></defs>')


def _slab(x: float, y: float, w: float, h: float, top: str, side: str, d: float = 22) -> str:
    dy = d * 0.6
    return (f'<path d="M{x} {y} L{x + d} {y - dy} L{x + w + d} {y - dy} L{x + w} {y} Z" fill="{top}"/>'
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{side}"/>'
            f'<path d="M{x + w} {y} L{x + w + d} {y - dy} L{x + w + d} {y - dy + h} L{x + w} {y + h} Z" '
            f'fill="{side}" opacity="0.7"/>')


LARGE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">' + _DEFS
         + '<rect x="8" y="8" width="240" height="240" rx="52" fill="url(#g)"/>'
         + _slab(40, 196, 160, 20, "#5fbf7a", "#2e8b57")
         + _slab(55, 168, 130, 22, "#6c7a89", "#3d4a58")
         + _slab(80, 144, 80, 14, "#ffb347", "#e07b00")
         + '<path d="M44 112 C 80 40, 140 40, 214 58" stroke="#ffffff" stroke-width="13" fill="none" '
           'stroke-linecap="round"/>'
         + '<circle cx="60" cy="84" r="10" fill="#ffb347"/><circle cx="118" cy="50" r="10" fill="#ffb347"/>'
           '<circle cx="182" cy="52" r="10" fill="#ffb347"/></svg>')

# 32px 이하: 입체 면·데이터점을 빼고 두꺼운 평면 띠 3개 + 굵은 곡선만(픽셀 격자 8단위에 맞춤).
SMALL = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">' + _DEFS
         + '<rect x="0" y="0" width="256" height="256" rx="48" fill="url(#g)"/>'
         + '<rect x="32" y="192" width="192" height="40" fill="#4cc46e"/>'
         + '<rect x="56" y="144" width="144" height="48" fill="#8494a6"/>'
         + '<rect x="88" y="112" width="80" height="32" fill="#ffa62b"/>'
         + '<path d="M36 92 C 70 30, 150 28, 220 40" stroke="#ffffff" stroke-width="30" fill="none" '
           'stroke-linecap="round"/></svg>')


def _png(svg: str, px: int) -> bytes:
    import cairosvg

    return cairosvg.svg2png(bytestring=svg.encode(), output_width=px, output_height=px)


def _ico(entries: list[tuple[int, bytes]]) -> bytes:
    head = struct.pack("<HHH", 0, 1, len(entries))
    off = 6 + 16 * len(entries)
    dirs, blobs = b"", b""
    for px, data in entries:
        dirs += struct.pack("<BBBBHHII", px % 256, px % 256, 0, 0, 1, 32, len(data), off + len(blobs))
        blobs += data
    return head + dirs + blobs


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "matfit.svg").write_text(LARGE, encoding="utf-8")
    (OUT / "matfit_small.svg").write_text(SMALL, encoding="utf-8")
    entries = [(px, _png(SMALL if px <= SMALL_MAX else LARGE, px)) for px in SIZES]
    (OUT / "matfit.ico").write_bytes(_ico(entries))
    (OUT / "matfit.png").write_bytes(dict(entries)[256])
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
