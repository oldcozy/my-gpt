"""홈 화면 아이콘(PNG)을 만든다. icon.svg와 같은 그림을 따로 설치할 것 없이 그린다.

사용: python tools/make_icons.py   (app/static/icon-180.png, icon-192.png, icon-512.png)
"""

import struct
import zlib
from pathlib import Path

BACK = (200, 85, 61)
FRONT = (250, 246, 239)
SAMPLES = 3  # 가장자리를 부드럽게 하려고 한 점을 3x3으로 나눠 본다


def in_round_rect(x, y, left, top, right, bottom, radius):
    if not (left <= x <= right and top <= y <= bottom):
        return False
    cx = min(max(x, left + radius), right - radius)
    cy = min(max(y, top + radius), bottom - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius**2


def in_triangle(x, y, a, b, c):
    def side(p, q):
        return (x - q[0]) * (p[1] - q[1]) - (p[0] - q[0]) * (y - q[1])

    d1, d2, d3 = side(a, b), side(b, c), side(c, a)
    return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))


def color_at(x, y):
    """512 기준 좌표의 색."""
    for cx in (200, 312):
        if (x - cx) ** 2 + (y - 248) ** 2 <= 400:
            return BACK
    if in_round_rect(x, y, 96, 136, 416, 360, 50) or in_triangle(x, y, (174, 350), (260, 350), (174, 420)):
        return FRONT
    return BACK


def render(size: int) -> bytes:
    scale = 512 / size
    raw = bytearray()
    for py in range(size):
        raw.append(0)
        for px in range(size):
            total = [0, 0, 0]
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    color = color_at((px + (sx + 0.5) / SAMPLES) * scale, (py + (sy + 0.5) / SAMPLES) * scale)
                    for i in range(3):
                        total[i] += color[i]
            raw += bytes(value // SAMPLES**2 for value in total)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")


if __name__ == "__main__":
    static = Path(__file__).resolve().parent.parent / "app" / "static"
    for size in (180, 192, 512):
        (static / f"icon-{size}.png").write_bytes(render(size))
        print(f"icon-{size}.png")
