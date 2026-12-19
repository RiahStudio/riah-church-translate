"""Pure-Python QR Code SVG generator (ISO/IEC 18004, byte mode, EC level M, versions 1–10).

Zero external dependencies so Mac, Windows, and source installs all generate razor-sharp vector
QR codes for church Wi-Fi phone listening (/listen) and projector badges.
"""
from __future__ import annotations

from functools import lru_cache

# Version 1..10 tables for Error Correction Level M:
# (total_codewords, ec_per_block, group1_blocks, group1_data_cw, group2_blocks, group2_data_cw, alignment_centers)
_VER_M = {
    1:  (26,  10, 1, 16, 0, 0,  ()),
    2:  (44,  16, 1, 28, 0, 0,  (6, 18)),
    3:  (70,  26, 1, 44, 0, 0,  (6, 22)),
    4:  (100, 18, 2, 32, 0, 0,  (6, 26)),
    5:  (134, 24, 2, 43, 0, 0,  (6, 30)),
    6:  (172, 16, 4, 27, 0, 0,  (6, 34)),
    7:  (196, 18, 4, 31, 0, 0,  (6, 22, 38)),
    8:  (242, 22, 2, 38, 2, 39, (6, 24, 42)),
    9:  (292, 22, 3, 36, 2, 37, (6, 26, 46)),
    10: (346, 26, 4, 43, 1, 44, (6, 28, 50)),
}

# Precomputed 15-bit format strings for EC level M (00) + masks 0..7 (with BCH + XOR 0x5412).
_FORMAT_M = (
    0x5412, 0x5125, 0x5E7C, 0x5B4B, 0x45F9, 0x40CE, 0x4F97, 0x4AA0,
)

# Precomputed 18-bit version info strings for versions 7..10.
_VERSION_BITS = {
    7:  0x07C94,
    8:  0x085BC,
    9:  0x09A99,
    10: 0x0A4D3,
}

# GF(256) exp/log tables with primitive polynomial 0x11D.
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    return 0 if (a == 0 or b == 0) else _EXP[_LOG[a] + _LOG[b]]


@lru_cache(maxsize=16)
def _rs_gen(degree: int) -> tuple[int, ...]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        root = _EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return tuple(poly)


def _rs_ec(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


def _pick_version(nbytes: int) -> int:
    for v, (_, _, g1b, g1d, g2b, g2d, _) in _VER_M.items():
        data_cw = g1b * g1d + g2b * g2d
        # Byte mode header: 4 bits mode (0100) + 8 bits len (v1-9) or 16 bits len (v10)
        hdr_bits = 4 + (8 if v <= 9 else 16)
        if hdr_bits + nbytes * 8 <= data_cw * 8:
            return v
    raise ValueError("URL too long for QR code")


def _encode_codewords(payload: bytes, ver: int) -> list[int]:
    _, ec_len, g1b, g1d, g2b, g2d, _ = _VER_M[ver]
    data_cw = g1b * g1d + g2b * g2d
    bits: list[int] = []

    def push(val: int, width: int):
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)                                    # Byte mode
    push(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        push(b, 8)
    # Terminator (up to 4 zero bits) + pad to byte boundary.
    cap = data_cw * 8
    push(0, min(4, cap - len(bits)))
    if len(bits) % 8:
        push(0, 8 - (len(bits) % 8))
    cw = [int("".join(str(b) for b in bits[i:i + 8]), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    idx = 0
    while len(cw) < data_cw:
        cw.append(pad[idx & 1])
        idx += 1

    # Split into blocks and interleave data + RS error-correction codewords.
    blocks, ecs = [], []
    pos = 0
    for count, size in ((g1b, g1d), (g2b, g2d)):
        for _ in range(count):
            blk = cw[pos:pos + size]
            pos += size
            blocks.append(blk)
            ecs.append(_rs_ec(blk, ec_len))

    out: list[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for blk in blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_len):
        for ec in ecs:
            out.append(ec[i])
    return out


def _mask_fn(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty(grid: list[list[int]]) -> int:
    n = len(grid)
    score = 0
    # Rule 1: 5+ same-color modules in a row or column.
    for line in grid:
        run, prev = 1, line[0]
        for v in line[1:]:
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run, prev = 1, v
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(n):
        run, prev = 1, grid[0][c]
        for r in range(1, n):
            v = grid[r][c]
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run, prev = 1, v
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2: 2x2 blocks of same color.
    for r in range(n - 1):
        row, nxt = grid[r], grid[r + 1]
        for c in range(n - 1):
            v = row[c]
            if v == row[c + 1] == nxt[c] == nxt[c + 1]:
                score += 3
    # Rule 3: finder-like patterns in rows/cols.
    p1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    p2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(n):
        row = grid[r]
        for c in range(n - 10):
            seg = row[c:c + 11]
            if seg == p1 or seg == p2:
                score += 40
    for c in range(n):
        col = [grid[r][c] for r in range(n)]
        for r in range(n - 10):
            seg = col[r:r + 11]
            if seg == p1 or seg == p2:
                score += 40
    # Rule 4: dark/light balance.
    dark = sum(sum(row) for row in grid)
    pct = (dark * 100) / (n * n)
    score += int(abs(pct - 50) // 5) * 10
    return score


def _write_format(grid: list[list[int]], mask: int) -> None:
    n = len(grid)
    bits = _FORMAT_M[mask]
    # Bit 14 (MSB) down to 0 (LSB).
    b = [(bits >> i) & 1 for i in range(14, -1, -1)]
    # Around top-left finder.
    coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
               (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for (r, c), v in zip(coords1, b):
        grid[r][c] = v
    # Bottom-left + top-right.
    coords2 = [(n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8), (n - 5, 8), (n - 6, 8), (n - 7, 8),
               (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5), (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1)]
    for (r, c), v in zip(coords2, b):
        grid[r][c] = v


def _write_version(grid: list[list[int]], ver: int) -> None:
    if ver < 7:
        return
    n = len(grid)
    bits = _VERSION_BITS[ver]
    for i in range(18):
        v = (bits >> i) & 1
        a = n - 11 + (i % 3)
        b = i // 3
        grid[b][a] = v
        grid[a][b] = v


def matrix(text: str) -> list[list[int]]:
    """Return the QR matrix (list of rows of 0/1) for `text`."""
    payload = text.encode("utf-8")
    ver = _pick_version(len(payload))
    n = 17 + 4 * ver
    grid = [[0] * n for _ in range(n)]
    func = [[False] * n for _ in range(n)]

    def put(r: int, c: int, v: int):
        if 0 <= r < n and 0 <= c < n:
            grid[r][c] = v
            func[r][c] = True

    # Finder patterns + separators.
    for fr, fc in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < n and 0 <= c < n:
                    inside = 0 <= dr <= 6 and 0 <= dc <= 6
                    border = dr in (0, 6) or dc in (0, 6)
                    center = 2 <= dr <= 4 and 2 <= dc <= 4
                    put(r, c, 1 if (inside and (border or center)) else 0)

    # Alignment patterns.
    centers = _VER_M[ver][6]
    for ar in centers:
        for ac in centers:
            if func[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (max(abs(dr), abs(dc)) in (0, 2)) else 0
                    put(ar + dr, ac + dc, val)

    # Timing patterns.
    for i in range(8, n - 8):
        if not func[6][i]:
            put(6, i, 1 - (i % 2))
        if not func[i][6]:
            put(i, 6, 1 - (i % 2))

    # Dark module + reserve format info areas.
    put(4 * ver + 9, 8, 1)
    for i in range(9):
        if not func[8][i]:
            put(8, i, 0)
        if not func[i][8]:
            put(i, 8, 0)
    for i in range(8):
        if not func[8][n - 1 - i]:
            put(8, n - 1 - i, 0)
        if not func[n - 1 - i][8]:
            put(n - 1 - i, 8, 0)
    if ver >= 7:
        for i in range(6):
            for j in range(3):
                put(i, n - 11 + j, 0)
                put(n - 11 + j, i, 0)
        _write_version(grid, ver)

    # Place data bits in zigzag order.
    cw = _encode_codewords(payload, ver)
    data_bits = [(b >> s) & 1 for b in cw for s in range(7, -1, -1)]
    bi = 0
    up = True
    c = n - 1
    while c > 0:
        if c == 6:
            c -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        for r in rows:
            for dc in (0, -1):
                cc = c + dc
                if not func[r][cc]:
                    grid[r][cc] = data_bits[bi] if bi < len(data_bits) else 0
                    bi += 1
        up = not up
        c -= 2

    # Choose the mask with the lowest penalty score.
    best_grid = None
    best_score = None
    for mask in range(8):
        cand = [row[:] for row in grid]
        for r in range(n):
            for col in range(n):
                if not func[r][col] and _mask_fn(mask, r, col):
                    cand[r][col] ^= 1
        _write_format(cand, mask)
        sc = _penalty(cand)
        if best_score is None or sc < best_score:
            best_score, best_grid = sc, cand
    return best_grid


@lru_cache(maxsize=32)
def to_svg(text: str, border: int = 4) -> str:
    """Render `text` as a crisp, self-contained SVG QR code (safe under strict CSP)."""
    grid = matrix(text)
    n = len(grid)
    size = n + 2 * border
    rects = []
    for r, row in enumerate(grid):
        c = 0
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                rects.append(f"M{start + border},{r + border}h{c - start}v1h-{c - start}z")
            else:
                c += 1
    path = "".join(rects)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
            f'shape-rendering="crispEdges" role="img" aria-label="QR code">'
            f'<rect width="{size}" height="{size}" fill="#ffffff"/>'
            f'<path d="{path}" fill="#000000"/></svg>')
