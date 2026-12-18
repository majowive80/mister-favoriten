"""Zeichnet das Symbol der App (ein Pixel-Controller) und schreibt es als .ico.

Aufruf:  python make_icon.py [ziel.ico] [vorschau.png]
Nur Standardbibliothek: PNG und ICO werden von Hand geschrieben."""
import struct
import sys
import zlib
from pathlib import Path

N = 32
NIGHT, SCREEN, STEEL = (3, 4, 10), (9, 12, 23), (70, 78, 120)
BODY, BODY_DARK, OUTLINE = (176, 186, 220), (112, 122, 160), (3, 4, 10)
PAD, ORANGE, GREEN, CYAN, RED = (43, 48, 82), (232, 137, 43), (82, 217, 147), (70, 185, 196), (224, 72, 79)
CLEAR = (0, 0, 0, 0)


def draw():
    grid = [[CLEAR] * N for _ in range(N)]

    def put(x, y, color):
        if 0 <= x < N and 0 <= y < N:
            grid[y][x] = color if len(color) == 4 else (*color, 255)

    def rect(x0, y0, x1, y1, color):
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                put(x, y, color)

    # dunkle Kachel mit Stahlrand und abgeschnittenen Ecken
    for y in range(N):
        for x in range(N):
            if min(x, N - 1 - x) + min(y, N - 1 - y) >= 3:
                put(x, y, STEEL if min(x, y, N - 1 - x, N - 1 - y) == 0 or
                    min(x, N - 1 - x) + min(y, N - 1 - y) == 3 else SCREEN)
    # Controller: abgerundetes Rechteck, Rand dunkel, unten eine Schattenzeile
    left, right, top, bottom, radius = 4, 27, 10, 23, 5

    def inside(x, y):
        if not (left <= x <= right and top <= y <= bottom):
            return False
        cx = min(max(x, left + radius - 1), right - radius + 1)
        cy = min(max(y, top + radius - 1), bottom - radius + 1)
        return (x - cx) ** 2 + (y - cy) ** 2 <= (radius - 0.5) ** 2 + 1

    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            if not inside(x, y):
                continue
            edge = not all(inside(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
            put(x, y, OUTLINE if edge else BODY_DARK if y >= bottom - 2 else BODY)
    # Steuerkreuz links
    rect(7, 15, 11, 17, PAD)
    rect(8, 13, 10, 19, PAD)
    put(9, 16, STEEL)
    # vier Knoepfe rechts im Karo
    for cx, cy, color in ((22, 13, ORANGE), (25, 16, GREEN), (22, 19, CYAN), (19, 16, RED)):
        rect(cx - 1, cy - 1, cx + 1, cy + 1, color)
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):  # Ecken abrunden
            put(cx + dx, cy + dy, BODY)
    # Start und Select
    rect(13, 18, 14, 18, PAD)
    rect(16, 18, 17, 18, PAD)
    return grid


def scale(grid, size):
    if size >= N:
        k = size // N
        return [[grid[y // k][x // k] for x in range(size)] for y in range(size)]
    k = N // size  # verkleinern: Mittelwert aus k*k Pixeln
    out = []
    for y in range(size):
        row = []
        for x in range(size):
            block = [grid[y * k + j][x * k + i] for j in range(k) for i in range(k)]
            alpha = sum(p[3] for p in block)
            row.append(tuple(sum(p[c] * p[3] for p in block) // alpha for c in range(3)) + (alpha // len(block),)
                       if alpha else CLEAR)
        out.append(row)
    return out


def png(pixels):
    size = len(pixels)
    raw = b"".join(b"\x00" + bytes(v for p in row for v in p) for row in pixels)

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico(images):
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b"", b""
    for size, content in images:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(content), offset + len(data))
        data += content
    return head + entries + data


def main():
    target = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("mister-favoriten.ico"))
    grid = draw()
    sizes = (16, 32, 64, 128, 256)
    target.write_bytes(ico([(s, png(scale(grid, s))) for s in sizes]))
    for size in (192, 512):  # fuer den Startbildschirm des Handys (manifest.json)
        target.with_name(f"icon-{size}.png").write_bytes(png(scale(grid, size)))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_bytes(png(scale(grid, 256)))
    print(f"{target} ({target.stat().st_size} Bytes)")


if __name__ == "__main__":
    main()
