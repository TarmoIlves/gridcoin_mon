"""Pure Python stdlib QR Code encoder (ISO/IEC 18004, Byte mode, ECC Level L, Versions 1-6).

Zero third-party dependencies. Supports payloads up to 134 UTF-8 bytes (covering
standard Gridcoin addresses, `gridcoin:<addr>?amount=...` URIs, and longer future
Post-Quantum addresses). Provides both a boolean matrix (for Cairo GTK 4 rendering)
and compact half-block Unicode rendering (`▀`, `▄`, `█`, ` `) for Terminal TUI.
"""

# Version parameters for ECC Level L:
# (version, size, total_data_cw, ec_cw_per_block, num_blocks, align_coords)
_VERSION_SPECS = (
    (1, 21, 19, 7, 1, ()),
    (2, 25, 34, 10, 1, (6, 18)),
    (3, 29, 55, 15, 1, (6, 22)),
    (4, 33, 80, 20, 1, (6, 26)),
    (5, 37, 108, 26, 1, (6, 30)),
    (6, 41, 136, 18, 2, (6, 34)),
)

# GF(256) with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree):
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_encode(data_cw, ec_count):
    gen = _rs_generator_poly(ec_count)
    buf = list(data_cw) + [0] * ec_count
    for i in range(len(data_cw)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data_cw):]


def _select_version(payload_len):
    # Byte mode overhead: 4-bit mode + 8-bit length (versions 1..9) + 4-bit terminator -> 2 bytes
    needed_cw = payload_len + 2
    for spec in _VERSION_SPECS:
        if needed_cw <= spec[2]:
            return spec
    raise ValueError(f"QR payload too long ({payload_len} bytes; max 134 bytes for v1-v6).")


def _build_codewords(payload_bytes, spec):
    _ver, _size, total_data_cw, ec_per_blk, num_blocks, _align = spec
    bits = []

    def _push(val, width):
        for sh in range(width - 1, -1, -1):
            bits.append((val >> sh) & 1)

    # Byte mode indicator (0100) + 8-bit byte count (versions 1-9)
    _push(0b0100, 4)
    _push(len(payload_bytes), 8)
    for b in payload_bytes:
        _push(b, 8)

    cap_bits = total_data_cw * 8
    term_len = min(4, cap_bits - len(bits))
    _push(0, term_len)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i:i + 8]:
            val = (val << 1) | b
        data_cw.append(val)

    pad_bytes = (0xEC, 0x11)
    p_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[p_idx & 1])
        p_idx += 1

    # Split into equal blocks (v1-v6 Level L always divide evenly)
    blk_data_len = total_data_cw // num_blocks
    data_blocks = []
    ec_blocks = []
    for b_i in range(num_blocks):
        chunk = data_cw[b_i * blk_data_len:(b_i + 1) * blk_data_len]
        data_blocks.append(chunk)
        ec_blocks.append(_rs_encode(chunk, ec_per_blk))

    # Interleave data then EC codewords
    interleaved = []
    for i in range(blk_data_len):
        for blk in data_blocks:
            interleaved.append(blk[i])
    for i in range(ec_per_blk):
        for eblk in ec_blocks:
            interleaved.append(eblk[i])
    return interleaved


def _format_info_bits(mask_id):
    """Compute 15-bit format info for ECC Level L (01) and mask_id (0..7)."""
    data = (0b01 << 3) | (mask_id & 0b111)
    rem = data << 10
    gen = 0b10100110111
    for bit in range(14, 9, -1):
        if rem & (1 << bit):
            rem ^= gen << (bit - 10)
    return ((data << 10) | rem) ^ 0x5412


def _mask_cond(mask_id, r, c):
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _build_base_matrix(spec):
    ver, size, _tdc, _ec, _nb, align_coords = spec
    mat = [[False] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def _set_func(r, c, dark):
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = bool(dark)
            func[r][c] = True

    def _draw_finder(tr, tc):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = tr + dr, tc + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    _set_func(r, c, False)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    _set_func(r, c, True)
                else:
                    _set_func(r, c, False)

    _draw_finder(0, 0)
    _draw_finder(0, size - 7)
    _draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        dark = (i % 2 == 0)
        _set_func(6, i, dark)
        _set_func(i, 6, dark)

    # Alignment patterns
    for cy in align_coords:
        for cx in align_coords:
            if (cy <= 8 and cx <= 8) or (cy <= 8 and cx >= size - 9) or (cy >= size - 9 and cx <= 8):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    _set_func(cy + dr, cx + dc, dark)

    # Reserve format info strips & dark module
    for i in range(9):
        if i != 6:
            _set_func(8, i, False)
            _set_func(i, 8, False)
    for i in range(8):
        _set_func(8, size - 1 - i, False)
        _set_func(size - 1 - i, 8, False)
    _set_func(4 * ver + 9, 8, True)

    return mat, func


def _apply_format_info(mat, size, mask_id):
    bits = _format_info_bits(mask_id)
    # Copy 1: top-left around finder
    coords1 = (
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    )
    # Copy 2: bottom-left vertical + top-right horizontal
    coords2 = (
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    )
    for i in range(15):
        dark = bool((bits >> (14 - i)) & 1)
        r1, c1 = coords1[i]
        r2, c2 = coords2[i]
        mat[r1][c1] = dark
        mat[r2][c2] = dark


def _place_codewords(mat, func, size, codewords):
    stream = []
    for cw in codewords:
        for sh in range(7, -1, -1):
            stream.append(bool((cw >> sh) & 1))

    idx = 0
    n_bits = len(stream)
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    mat[r][c] = stream[idx] if idx < n_bits else False
                    idx += 1
        upward = not upward
        col -= 2


def _penalty_score(mat, size):
    score = 0
    # Rule 1: runs of >= 5 in rows and cols
    for r in range(size):
        run_c = mat[r][0]
        run_len = 1
        for c in range(1, size):
            if mat[r][c] == run_c:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_c = mat[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)
    for c in range(size):
        run_c = mat[0][c]
        run_len = 1
        for r in range(1, size):
            if mat[r][c] == run_c:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_c = mat[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = mat[r][c]
            if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                score += 3

    # Rule 4: dark/light balance
    dark = sum(1 for row in mat for cell in row if cell)
    pct = dark * 100 // (size * size)
    score += abs(pct - 50) // 5 * 10
    return score


def encode_qr(text):
    """Encode `text` into a 2D boolean QR matrix (`True` = dark module, `False` = light)."""
    payload = str(text or "").encode("utf-8")
    if not payload:
        raise ValueError("QR text cannot be empty.")
    spec = _select_version(len(payload))
    size = spec[1]
    codewords = _build_codewords(payload, spec)
    base_mat, func = _build_base_matrix(spec)
    _place_codewords(base_mat, func, size, codewords)

    best_mat = None
    best_score = None
    for mask_id in range(8):
        cand = [row[:] for row in base_mat]
        for r in range(size):
            for c in range(size):
                if not func[r][c] and _mask_cond(mask_id, r, c):
                    cand[r][c] = not cand[r][c]
        _apply_format_info(cand, size, mask_id)
        sc = _penalty_score(cand, size)
        if best_score is None or sc < best_score:
            best_score = sc
            best_mat = cand
    return best_mat


def render_qr_unicode(matrix, quiet=2, invert=True):
    """Render a QR matrix as compact Unicode half-blocks (`▀`, `▄`, `█`, ` `).

    When `invert=True` (default for dark terminals), light modules are rendered bright
    (filled blocks) and dark QR modules as dark terminal background so phone cameras
    scan standard black-on-white contrast cleanly on dark terminal themes.
    """
    if not matrix:
        return ""
    size = len(matrix)
    pad = max(1, int(quiet))
    full_w = size + 2 * pad
    grid = [[False] * full_w for _ in range(full_w)]
    for r in range(size):
        for c in range(size):
            grid[r + pad][c + pad] = bool(matrix[r][c])

    lines = []
    for r in range(0, full_w, 2):
        top_row = grid[r]
        bot_row = grid[r + 1] if (r + 1) < full_w else [False] * full_w
        chars = []
        for c in range(full_w):
            t = (not top_row[c]) if invert else top_row[c]
            b = (not bot_row[c]) if invert else bot_row[c]
            if t and b:
                chars.append("█")
            elif t and not b:
                chars.append("▀")
            elif not t and b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)
