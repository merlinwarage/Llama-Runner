"""Generate assets/app.ico (+ app.png) for LlamaRunner. Stdlib only.

Run:  py assets\\make_icon.py
Design: rounded blue tile, white llama head in profile, green "run" badge.
Shapes are defined in unit coordinates (0..1, y down) and rendered with
supersampling; the .ico holds 32-bit BMP frames plus a PNG 256 frame.
"""
import math, os, struct, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

TOP, BOTTOM = (0x38, 0x8b, 0xfd), (0x12, 0x3d, 0x9c)   # tile gradient (theme accent family)
WHITE = (0xf5, 0xf8, 0xfc)
EYE = (0x12, 0x3d, 0x9c)
GREEN, GREEN_RING = (0x3f, 0xb9, 0x50), (0x0d, 0x11, 0x17)


def rrect(x, y, x0, y0, x1, y1, r):
    cx, cy = min(max(x, x0 + r), x1 - r), min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r and x0 <= x <= x1 and y0 <= y <= y1


def ellipse(x, y, cx, cy, rx, ry, rot=0.0):
    dx, dy = x - cx, y - cy
    if rot:
        c, s = math.cos(rot), math.sin(rot)
        dx, dy = dx * c + dy * s, -dx * s + dy * c
    return (dx / rx) ** 2 + (dy / ry) ** 2 <= 1.0


def circle(x, y, cx, cy, r):
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def triangle(x, y, a, b, c):
    def side(p, q):
        return (q[0] - p[0]) * (y - p[1]) - (q[1] - p[1]) * (x - p[0])
    s1, s2, s3 = side(a, b), side(b, c), side(c, a)
    return (s1 >= 0 and s2 >= 0 and s3 >= 0) or (s1 <= 0 and s2 <= 0 and s3 <= 0)


# badge geometry
BX, BY, BR = 0.735, 0.735, 0.215


def llama(x, y):
    return (rrect(x, y, 0.22, 0.42, 0.46, 1.2, 0.08)           # neck (runs off the tile bottom)
            or ellipse(x, y, 0.38, 0.36, 0.17, 0.135)          # skull
            or ellipse(x, y, 0.55, 0.42, 0.14, 0.085, 0.25)    # snout
            or ellipse(x, y, 0.295, 0.215, 0.05, 0.095, -0.35)  # back ear
            or ellipse(x, y, 0.39, 0.20, 0.05, 0.095, 0.05))  # front ear


def sample(x, y, small):
    pad = 0.0 if small else 0.03
    if not rrect(x, y, pad, pad, 1 - pad, 1 - pad, 0.2):
        return None
    t = min(max((x + y) / 2, 0.0), 1.0)
    col = tuple(TOP[i] + (BOTTOM[i] - TOP[i]) * t for i in range(3))
    if llama(x, y):
        col = EYE if (not small and circle(x, y, 0.445, 0.335, 0.026)) else WHITE
    if circle(x, y, BX, BY, BR + 0.04):
        col = GREEN_RING
    if circle(x, y, BX, BY, BR):
        col = GREEN
        k = BR * 0.52
        if triangle(x, y, (BX - k * 0.7, BY - k), (BX - k * 0.7, BY + k), (BX + k, BY)):
            col = WHITE
    return col


def render(n):
    ss = 4 if n <= 64 else 3
    small = n <= 24
    rows = []  # RGBA rows, top-down
    for py in range(n):
        row = bytearray()
        for px in range(n):
            r = g = b = a = 0.0
            for sy in range(ss):
                for sx in range(ss):
                    c = sample((px + (sx + 0.5) / ss) / n, (py + (sy + 0.5) / ss) / n, small)
                    if c:
                        r += c[0]; g += c[1]; b += c[2]; a += 1
            if a:
                row += bytes((round(r / a), round(g / a), round(b / a), round(255 * a / (ss * ss))))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return rows


def png(n, rows):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\0" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def dib(n, rows):
    """Classic ICO frame: BITMAPINFOHEADER + 32-bit BGRA bottom-up + 1-bit AND mask."""
    head = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    xor, mask = bytearray(), bytearray()
    stride = ((n + 31) // 32) * 4
    for r in reversed(rows):
        bits = bytearray(stride)
        for x in range(n):
            R, G, B, A = r[x * 4:x * 4 + 4]
            xor += bytes((B, G, R, A))
            if A == 0:
                bits[x // 8] |= 0x80 >> (x % 8)
        mask += bits
    return head + bytes(xor) + bytes(mask)


def ico(frames):
    head = struct.pack("<HHH", 0, 1, len(frames))
    off, dirs, blobs = 6 + 16 * len(frames), b"", b""
    for n, data in frames:
        dirs += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), off)
        blobs += data
        off += len(data)
    return head + dirs + blobs


def main():
    rendered = {n: render(n) for n in SIZES}
    # PNG only for 256 (as Windows' own icons do); BMP frames for the rest keep Tk/older readers happy
    frames = [(n, png(n, rows) if n >= 256 else dib(n, rows)) for n, rows in rendered.items()]
    with open(os.path.join(HERE, "app.ico"), "wb") as f:
        f.write(ico(frames))
    with open(os.path.join(HERE, "app.png"), "wb") as f:
        f.write(png(256, rendered[256]))
    print("wrote app.ico (%s) and app.png" % ", ".join(map(str, SIZES)))


if __name__ == "__main__":
    main()
