"""
Zero-dependency QR Code (Model 2, Byte mode, Error Correction Level M) encoder returning SVG.

Covers versions 1..6 (up to 106 UTF-8 bytes), more than enough for local network URLs
such as http://192.168.1.42:8765/?remote=1.
"""

from __future__ import annotations

from typing import List, Tuple

# (version, total_codewords, ec_codewords_per_block, num_blocks, alignment_centers)
# Error Correction Level M (15% recovery), ISO/IEC 18004 Table 9
_VERSIONS: List[Tuple[int, int, int, int, Tuple[int, ...]]] = [
    (1, 26, 10, 1, ()),
    (2, 44, 16, 1, (6, 18)),
    (3, 70, 26, 1, (6, 22)),
    (4, 100, 18, 2, (6, 26)),
    (5, 134, 24, 2, (6, 30)),
    (6, 172, 16, 4, (6, 34)),
]

# Precompute GF(256) exp/log tables for primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
_EXP = [0] * 512
_LOG = [0] * 256
_v = 1
for _i in range(255):
    _EXP[_i] = _v
    _LOG[_v] = _i
    _v <<= 1
    if _v & 0x100:
        _v ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    return 0 if (a == 0 or b == 0) else _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> List[int]:
    poly = [1]
    for i in range(degree):
        root = _EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, root)
        poly = nxt
    return poly


def _rs_encode(data: List[int], ec_len: int) -> List[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


def _format_bits(mask: int) -> int:
    # Level M = 00 -> 2-bit format indicator = 0b00
    data = (0b00 << 3) | (mask & 7)
    rem = data << 10
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


def _choose_version(payload_len: int) -> Tuple[int, int, int, int, Tuple[int, ...]]:
    for spec in _VERSIONS:
        ver, total_cw, ec_per, blocks, _ = spec
        data_cw = total_cw - ec_per * blocks
        # Byte mode header = 4 mode bits + 8 length bits = 12 bits; 4 terminator bits fit cleanly
        if payload_len + 2 <= data_cw:
            return spec
    raise ValueError("URL too long for QR code.")


def _encode_data(payload: bytes, data_cw: int) -> List[int]:
    bits: List[int] = []

    def push(val: int, nbits: int) -> None:
        for i in range(nbits - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)          # Byte mode
    push(len(payload), 8)    # Character count (versions 1..9)
    for b in payload:
        push(b, 8)
    # Terminator up to 4 zeros
    cap_bits = data_cw * 8
    for _ in range(min(4, cap_bits - len(bits))):
        bits.append(0)
    while len(bits) % 8:
        bits.append(0)
    out = [int("".join(str(b) for b in bits[i:i + 8]), 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    idx = 0
    while len(out) < data_cw:
        out.append(pad[idx & 1])
        idx += 1
    return out


def _interleave(data: List[int], ec_per: int, num_blocks: int) -> List[int]:
    base = len(data) // num_blocks
    extra = len(data) % num_blocks
    d_blocks: List[List[int]] = []
    e_blocks: List[List[int]] = []
    pos = 0
    for b in range(num_blocks):
        blen = base + (1 if b >= num_blocks - extra else 0)
        blk = data[pos:pos + blen]
        pos += blen
        d_blocks.append(blk)
        e_blocks.append(_rs_encode(blk, ec_per))
    out: List[int] = []
    max_d = max(len(b) for b in d_blocks)
    for i in range(max_d):
        for blk in d_blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_per):
        for blk in e_blocks:
            out.append(blk[i])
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


def _penalty(grid: List[List[int]]) -> int:
    n = len(grid)
    score = 0
    # Rule 1: runs of 5+ same-color modules in rows/cols
    for r in range(n):
        run = 1
        for c in range(1, n):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    # Rule 4: dark/light balance
    dark = sum(sum(row) for row in grid)
    pct = abs(dark * 100 // (n * n) - 50)
    score += (pct // 5) * 10
    return score


def encode_qr_matrix(text: str) -> List[List[int]]:
    """Encode `text` as a square 0/1 QR matrix (without quiet zone)."""
    payload = text.encode("utf-8")
    ver, total_cw, ec_per, blocks, aligns = _choose_version(len(payload))
    size = 17 + 4 * ver
    data_cw = total_cw - ec_per * blocks
    codewords = _interleave(_encode_data(payload, data_cw), ec_per, blocks)

    # -1 = free data module; 0/1 = fixed function pattern
    base = [[-1] * size for _ in range(size)]

    def put_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    base[r][c] = 1 if (in_outer and (on_border or in_core)) else 0

    put_finder(0, 0)
    put_finder(0, size - 7)
    put_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        base[6][i] = 1 - (i % 2)
        base[i][6] = 1 - (i % 2)

    # Alignment patterns (version >= 2)
    for r0 in aligns:
        for c0 in aligns:
            if base[r0][c0] != -1:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    base[r0 + dr][c0 + dc] = 1 if (max(abs(dr), abs(dc)) in (0, 2)) else 0

    # Reserve format info + dark module
    for i in range(9):
        if base[8][i] == -1:
            base[8][i] = 0
        if base[i][8] == -1:
            base[i][8] = 0
    for i in range(size - 8, size):
        base[8][i] = 0
        base[i][8] = 0
    base[size - 8][8] = 1

    # Bitstream
    bits = [(cw >> b) & 1 for cw in codewords for b in range(7, -1, -1)]
    is_data = [[base[r][c] == -1 for c in range(size)] for r in range(size)]

    # Place bits in standard right-to-left 2-column zigzag
    unmasked = [[max(0, base[r][c]) for c in range(size)] for r in range(size)]
    bi = 0
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if is_data[r][c]:
                    unmasked[r][c] = bits[bi] if bi < len(bits) else 0
                    bi += 1
        up = not up
        col -= 2

    def apply_mask(mask: int) -> List[List[int]]:
        g = [row[:] for row in unmasked]
        for r in range(size):
            for c in range(size):
                if is_data[r][c] and _mask_fn(mask, r, c):
                    g[r][c] ^= 1
        fmt = _format_bits(mask)
        # Format bits around top-left finder
        coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
                   (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
        # Format bits at bottom-left and top-right
        coords2 = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8), (size - 5, 8),
                   (size - 6, 8), (size - 7, 8), (8, size - 8), (8, size - 7), (8, size - 6),
                   (8, size - 5), (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
        for i in range(15):
            bit = (fmt >> (14 - i)) & 1
            r1, c1 = coords1[i]
            r2, c2 = coords2[i]
            g[r1][c1] = bit
            g[r2][c2] = bit
        return g

    best_grid = min((apply_mask(m) for m in range(8)), key=_penalty)
    return best_grid


def qr_svg(text: str, quiet: int = 4) -> str:
    """Render `text` as a crisp inline SVG QR code with white background for reliable scanning."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    vb = n + 2 * quiet
    rects = []
    for r, row in enumerate(mat):
        for c, val in enumerate(row):
            if val:
                rects.append(f"M{c + quiet},{r + quiet}h1v1h-1z")
    path_d = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb} {vb}" shape-rendering="crispEdges">'
        f'<rect width="{vb}" height="{vb}" fill="#ffffff"/>'
        f'<path d="{path_d}" fill="#111111"/>'
        f"</svg>"
    )
