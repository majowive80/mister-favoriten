"""Baut mister.ttf aus der eingebauten Menü-Schrift des MiSTer.

    python make_font.py <Pfad zu charrom.cpp>

Quelle: https://github.com/MiSTer-devel/Main_MiSTer, charrom.cpp (GPL-3.0).
Die Schrift kennt nur ASCII; Umlaute und ein paar Zeichen der Oberfläche sind
unten im selben Raster ergänzt. Ein Byte ist eine Spalte, Bit 0 die oberste Zeile.
"""
import re
import struct
import sys
from pathlib import Path

PIXEL = 128
EM = 8 * PIXEL
ASCENT, DESCENT = 7 * PIXEL, PIXEL


def dotted(columns):
    """Zwei Umlautpunkte in der obersten Zeile."""
    return [c | (1 if i in (0, 1, 4, 5) else 0) for i, c in enumerate(columns)]


def raised(columns):
    """Große Umlaute behalten ihre Höhe: die Punkte sitzen zwei Zeilen über dem Buchstaben.
    Bei diesen Zeichen ist Bit 0 deshalb die Zeile -2 (siehe LIFT)."""
    return dotted([c << 2 for c in columns])


LIFT = {"Ä": 2, "Ö": 2, "Ü": 2}

EXTRA = {
    "Ä": raised([0x7E, 0x7F, 0x09, 0x09, 0x7F, 0x7E]),
    "Ö": raised([0x7E, 0x7F, 0x41, 0x41, 0x7F, 0x3F]),
    "Ü": raised([0x3F, 0x7F, 0x40, 0x40, 0x7F, 0x7F]),
    "ä": dotted([0x38, 0x7C, 0x44, 0x44, 0x7C, 0x7C]),
    "ö": dotted([0x38, 0x7C, 0x44, 0x44, 0x7C, 0x38]),
    "ü": dotted([0x3C, 0x7C, 0x40, 0x40, 0x7C, 0x7C]),
    "ß": [0x7E, 0x7F, 0x01, 0x49, 0x7F, 0x36],
    "é": [0x38, 0x7C, 0x56, 0x55, 0x5C, 0x58],
    "–": [0x08] * 7,
    "—": [0x08] * 8,
    "…": [0x60, 0, 0, 0x60, 0, 0, 0x60],
    "→": [0x08, 0x08, 0x08, 0x2A, 0x1C, 0x08],
    "„": [0xA0, 0x60, 0, 0, 0xA0, 0x60],
    "“": [0x05, 0x03, 0, 0, 0x05, 0x03],
    "”": [0x05, 0x03, 0, 0, 0x05, 0x03],
    "‘": [0, 0, 0x05, 0x03],
    "’": [0, 0, 0x05, 0x03],
    "×": [0x22, 0x14, 0x08, 0x14, 0x22],
    "·": [0, 0, 0x18, 0x18],
    " ": [],
    " ": [],
}


def read_charrom(path):
    text = Path(path).read_text(encoding="latin-1")
    rows = re.findall(r"\{\s*((?:0x[0-9A-Fa-f]{2}\s*,\s*){7}0x[0-9A-Fa-f]{2})\s*\}", text)
    if len(rows) < 127:
        raise SystemExit(f"{path}: nur {len(rows)} Zeichen gefunden, das ist nicht charrom.cpp")
    return [[int(v, 16) for v in row.split(",")] for row in rows]


def outlines(columns, lift=0):
    """Umrisse der gesetzten Pixel. Außen im Uhrzeigersinn, Löcher andersherum."""
    filled = {(x, 6 + lift - row) for x, bits in enumerate(columns) for row in range(10) if bits >> row & 1}
    edges = {}
    for x, y in filled:
        for neighbour, start, end in (((x - 1, y), (x, y), (x, y + 1)),
                                      ((x, y + 1), (x, y + 1), (x + 1, y + 1)),
                                      ((x + 1, y), (x + 1, y + 1), (x + 1, y)),
                                      ((x, y - 1), (x + 1, y), (x, y))):
            if neighbour not in filled:
                edges.setdefault(start, []).append(end)
    contours = []
    while edges:
        start = min(edges)
        points, previous, here = [start], None, start
        while True:
            options = edges[here]
            if len(options) > 1 and previous:  # Pixel berühren sich nur über Eck: rechts abbiegen
                dx, dy = here[0] - previous[0], here[1] - previous[1]
                options.sort(key=lambda p: (p[0] - here[0], p[1] - here[1]) != (dy, -dx))
            following = options.pop(0)
            if not options:
                del edges[here]
            previous, here = here, following
            if here == start:
                break
            points.append(here)
        corners = [p for i, p in enumerate(points)
                   if not (points[i - 1][0] == p[0] == points[(i + 1) % len(points)][0]
                           or points[i - 1][1] == p[1] == points[(i + 1) % len(points)][1])]
        contours.append([(x * PIXEL, y * PIXEL) for x, y in corners])
    return contours


def glyph(contours):
    if not contours:
        return b""
    points = [p for c in contours for p in c]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    data = struct.pack(">hhhhh", len(contours), min(xs), min(ys), max(xs), max(ys))
    end = -1
    for contour in contours:
        end += len(contour)
        data += struct.pack(">H", end)
    data += struct.pack(">H", 0) + b"\x01" * len(points)  # keine Hints, alle Punkte auf der Kurve
    for axis in (0, 1):
        last = 0
        for point in points:
            data += struct.pack(">h", point[axis] - last)
            last = point[axis]
    return data + b"\0" * (-len(data) % 4)


def cmap(codes):
    """Format 4: je zusammenhängendem Bereich ein Segment."""
    segments = []
    for code, gid in codes:
        if segments and code == segments[-1][1] + 1 and gid - code == segments[-1][2]:
            segments[-1][1] = code
        else:
            segments.append([code, code, gid - code])
    segments.append([0xFFFF, 0xFFFF, 1])
    count = len(segments)
    power = 2 ** (count.bit_length() - 1)
    sub = struct.pack(">HHHHHHH", 4, 16 + 8 * count, 0, count * 2, power * 2, power.bit_length() - 1, (count - power) * 2)
    sub += b"".join(struct.pack(">H", s[1]) for s in segments) + b"\0\0"
    sub += b"".join(struct.pack(">H", s[0]) for s in segments)
    sub += b"".join(struct.pack(">H", s[2] & 0xFFFF) for s in segments)
    sub += b"\0\0" * count
    return struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub


def names():
    entries = {0: "MiSTer menu font, from Main_MiSTer charrom.cpp (GPL-3.0)", 1: "MiSTer", 2: "Regular",
               4: "MiSTer", 6: "MiSTer-Regular"}
    records, strings = b"", b""
    for key, value in entries.items():
        raw = value.encode("utf-16-be")
        records += struct.pack(">HHHHHH", 3, 1, 0x409, key, len(raw), len(strings))
        strings += raw
    return struct.pack(">HHH", 0, len(entries), 6 + len(records)) + records + strings


def checksum(data):
    data += b"\0" * (-len(data) % 4)
    return sum(struct.unpack(f">{len(data) // 4}I", data)) & 0xFFFFFFFF


def build(font):
    characters = {chr(code): font[code] for code in range(32, 127)}
    characters.update(EXTRA)
    ordered = sorted(characters)
    # Glyph 0 steht für unbekannte Zeichen: ein leeres Kästchen.
    shapes = [outlines([0x7F, 0x41, 0x41, 0x41, 0x41, 0x7F])] + [outlines(characters[c], LIFT.get(c, 0)) for c in ordered]
    glyphs = [glyph(s) for s in shapes]
    offsets = [0]
    for data in glyphs:
        offsets.append(offsets[-1] + len(data))
    bearings = [min((p[0] for c in s for p in c), default=0) for s in shapes]
    count = len(glyphs)
    most_points = max(sum(len(c) for c in s) for s in shapes)
    most_contours = max(len(s) for s in shapes)
    tables = {
        b"OS/2": struct.pack(">HhHHH11h10s4I4sHHHhhhHHIIhhHHH", 4, EM, 400, 5, 0,
                             512, 512, 0, 128, 512, 512, 0, 384, PIXEL, 3 * PIXEL, 0,
                             bytes([2, 0, 5, 9, 0, 0, 0, 0, 0, 0]), 3, 0, 0, 0, b"none", 0x40,
                             32, 0x2192, ASCENT, -DESCENT, 0, ASCENT, DESCENT, 1, 0,
                             5 * PIXEL, 7 * PIXEL, 0, 32, 0),
        b"cmap": cmap([(ord(c), i + 1) for i, c in enumerate(ordered)]),
        b"glyf": b"".join(glyphs),
        b"head": struct.pack(">IIIIHHqqhhhhHHhhh", 0x00010000, 0x00010000, 0, 0x5F0F3CF5, 0x000B, EM, 0, 0,
                             0, -DESCENT, EM, ASCENT + 2 * PIXEL, 0, 8, 2, 1, 0),
        b"hhea": struct.pack(">IhhhHhhhhhhhhhhhH", 0x00010000, ASCENT, -DESCENT, 0, EM, 0, 0, EM,
                             1, 0, 0, 0, 0, 0, 0, 0, count),
        b"hmtx": b"".join(struct.pack(">Hh", EM, b) for b in bearings),
        b"loca": b"".join(struct.pack(">I", o) for o in offsets),
        b"maxp": struct.pack(">IHHHHHHHHHHHHHH", 0x00010000, count, most_points, most_contours,
                             0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0),
        b"name": names(),
        b"post": struct.pack(">IIhhIIIII", 0x00030000, 0, -PIXEL, PIXEL, 1, 0, 0, 0, 0),
    }
    power = 2 ** (len(tables).bit_length() - 1)
    header = struct.pack(">IHHHH", 0x00010000, len(tables), power * 16, power.bit_length() - 1,
                         (len(tables) - power) * 16)
    offset = len(header) + 16 * len(tables)
    directory, body, positions = b"", b"", {}
    for tag in sorted(tables):
        data = tables[tag]
        positions[tag] = offset + len(body)
        directory += struct.pack(">4sIII", tag, checksum(data), positions[tag], len(data))
        body += data + b"\0" * (-len(data) % 4)
    result = bytearray(header + directory + body)
    struct.pack_into(">I", result, positions[b"head"] + 8, (0xB1B0AFBA - checksum(bytes(result))) & 0xFFFFFFFF)
    return bytes(result)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    target = Path(__file__).resolve().parent / "mister.ttf"
    target.write_bytes(build(read_charrom(sys.argv[1])))
    print(f"{target.name}: {target.stat().st_size} Bytes")
