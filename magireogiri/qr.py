"""QR コード（モデル 2・バイトモード・型番 1〜10）を標準ライブラリだけで作る。

参加用 URL（http://192.168.x.x:8780/ 程度の長さ）を載せるのに必要な範囲だけを実装している。
"""

from __future__ import annotations

ECC_LEVELS = {"L": 1, "M": 0, "Q": 3, "H": 2}  # 形式情報に入れる値
_ECC_INDEX = {"L": 0, "M": 1, "Q": 2, "H": 3}
MAX_VERSION = 10

# 型番ごとの「1 ブロックの誤り訂正コード語数」と「ブロック数」（添字 0 は使わない）
ECC_CODEWORDS_PER_BLOCK = (
    (-1, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18),  # L
    (-1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26),  # M
    (-1, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24),  # Q
    (-1, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28),  # H
)
NUM_ERROR_CORRECTION_BLOCKS = (
    (-1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4),
    (-1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5),
    (-1, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8),
    (-1, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8),
)


class QrError(ValueError):
    pass


def _raw_data_modules(version: int) -> int:
    result = (16 * version + 128) * version + 64
    if version >= 2:
        numalign = version // 7 + 2
        result -= (25 * numalign - 10) * numalign - 55
        if version >= 7:
            result -= 36
    return result


def _data_codewords(version: int, ecc: str) -> int:
    i = _ECC_INDEX[ecc]
    return _raw_data_modules(version) // 8 - ECC_CODEWORDS_PER_BLOCK[i][version] * NUM_ERROR_CORRECTION_BLOCKS[i][version]


def _alignment_positions(version: int) -> list[int]:
    if version == 1:
        return []
    numalign = version // 7 + 2
    step = (version * 8 + numalign * 3 + 5) // (numalign * 4 - 4) * 2
    size = version * 4 + 17
    result = [size - 7 - i * step for i in range(numalign - 1)] + [6]
    return list(reversed(result))


# ---------------------------------------------------------------------- Reed-Solomon


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


# ---------------------------------------------------------------------- 符号化


def _encode_data(data: bytes, version: int, ecc: str) -> list[int]:
    capacity = _data_codewords(version, ecc)
    bits: list[int] = []

    def put(value: int, length: int) -> None:
        bits.extend((value >> i) & 1 for i in reversed(range(length)))

    put(0b0100, 4)  # バイトモード
    put(len(data), 8 if version <= 9 else 16)
    for byte in data:
        put(byte, 8)
    capacity_bits = capacity * 8
    put(0, min(4, capacity_bits - len(bits)))
    put(0, (8 - len(bits) % 8) % 8)
    codewords = [int("".join(map(str, bits[i : i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(codewords) < capacity:
        codewords.append(pad)
        pad ^= 0xEC ^ 0x11
    return codewords


def _add_ecc_and_interleave(data: list[int], version: int, ecc: str) -> list[int]:
    i = _ECC_INDEX[ecc]
    numblocks = NUM_ERROR_CORRECTION_BLOCKS[i][version]
    blockecclen = ECC_CODEWORDS_PER_BLOCK[i][version]
    rawcodewords = _raw_data_modules(version) // 8
    numshortblocks = numblocks - rawcodewords % numblocks
    shortblocklen = rawcodewords // numblocks
    divisor = _rs_divisor(blockecclen)
    blocks = []
    k = 0
    for b in range(numblocks):
        length = shortblocklen - blockecclen + (0 if b < numshortblocks else 1)
        dat = data[k : k + length]
        k += length
        ecc_words = _rs_remainder(dat, divisor)
        if b < numshortblocks:
            dat = dat + [0]
        blocks.append(dat + ecc_words)
    result = []
    for col in range(len(blocks[0])):
        for b, block in enumerate(blocks):
            if col != shortblocklen - blockecclen or b >= numshortblocks:
                result.append(block[col])
    return result


class _Matrix:
    def __init__(self, version: int):
        self.version = version
        self.size = version * 4 + 17
        self.modules = [[False] * self.size for _ in range(self.size)]
        self.function = [[False] * self.size for _ in range(self.size)]

    def set_function(self, x: int, y: int, dark: bool) -> None:
        self.modules[y][x] = dark
        self.function[y][x] = True

    def draw_function_patterns(self) -> None:
        size = self.size
        for i in range(size):
            self.set_function(6, i, i % 2 == 0)
            self.set_function(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < size and 0 <= y < size:
                        self.set_function(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        positions = _alignment_positions(self.version)
        last = len(positions) - 1
        for i, ax in enumerate(positions):
            for j, ay in enumerate(positions):
                if (i == 0 and j == 0) or (i == 0 and j == last) or (i == last and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_function(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format_bits("M", 0)
        self.draw_version()

    def draw_format_bits(self, ecc: str, mask: int) -> None:
        data = ECC_LEVELS[ecc] << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        size = self.size

        def bit(i: int) -> bool:
            return (bits >> i) & 1 == 1

        for i in range(6):
            self.set_function(8, i, bit(i))
        self.set_function(8, 7, bit(6))
        self.set_function(8, 8, bit(7))
        self.set_function(7, 8, bit(8))
        for i in range(9, 15):
            self.set_function(14 - i, 8, bit(i))
        for i in range(8):
            self.set_function(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_function(8, size - 15 + i, bit(i))
        self.set_function(8, size - 8, True)

    def draw_version(self) -> None:
        if self.version < 7:
            return
        rem = self.version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = self.version << 12 | rem
        for i in range(18):
            dark = (bits >> i) & 1 == 1
            a = self.size - 11 + i % 3
            b = i // 3
            self.set_function(a, b, dark)
            self.set_function(b, a, dark)

    def draw_codewords(self, data: list[int]) -> None:
        size = self.size
        i = 0
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(size):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = size - 1 - vert if upward else vert
                    if not self.function[y][x] and i < len(data) * 8:
                        self.modules[y][x] = (data[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        test = _MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.function[y][x] and test(x, y):
                    self.modules[y][x] = not self.modules[y][x]

    def penalty(self) -> int:
        size = self.size
        m = self.modules
        score = 0
        lines = [m[y] for y in range(size)] + [[m[y][x] for y in range(size)] for x in range(size)]
        for line in lines:
            run = 1
            for i in range(1, size + 1):
                if i < size and line[i] == line[i - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run = 1
            text = "".join("1" if v else "0" for v in line)
            for pattern in ("10111010000", "00001011101"):
                start = text.find(pattern)
                while start != -1:
                    score += 40
                    start = text.find(pattern, start + 1)
        for y in range(size - 1):
            for x in range(size - 1):
                c = m[y][x]
                if c == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(sum(row) for row in m)
        total = size * size
        k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
        score += k * 10
        return score


_MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def encode(text: str, ecc: str = "M", *, version: int | None = None, mask: int | None = None) -> list[list[bool]]:
    """text を QR コードにして、行ごとの True（黒）/ False（白）の表を返す（余白なし）。"""
    if ecc not in ECC_LEVELS:
        raise QrError("誤り訂正レベルは L / M / Q / H のどれかです")
    data = text.encode("utf-8")
    if version is None:
        for v in range(1, MAX_VERSION + 1):
            header = 4 + (8 if v <= 9 else 16)
            if header + len(data) * 8 <= _data_codewords(v, ecc) * 8:
                version = v
                break
        else:
            raise QrError("QR コードにするには長すぎます")
    elif not 1 <= version <= MAX_VERSION:
        raise QrError("型番は 1〜10 です")
    elif 4 + (8 if version <= 9 else 16) + len(data) * 8 > _data_codewords(version, ecc) * 8:
        raise QrError("この型番には入りきりません")
    codewords = _add_ecc_and_interleave(_encode_data(data, version, ecc), version, ecc)
    base = _Matrix(version)
    base.draw_function_patterns()
    base.draw_codewords(codewords)
    masks = [mask] if mask is not None else range(8)
    best = None
    for candidate in masks:
        matrix = _Matrix(version)
        matrix.modules = [row[:] for row in base.modules]
        matrix.function = base.function
        matrix.apply_mask(candidate)
        matrix.draw_format_bits(ecc, candidate)
        score = matrix.penalty()
        if best is None or score < best[0]:
            best = (score, matrix)
    return best[1].modules


def to_svg(text: str, *, ecc: str = "M", border: int = 4, dark: str = "#111", light: str = "#fff") -> str:
    modules = encode(text, ecc)
    size = len(modules) + border * 2
    path = []
    for y, row in enumerate(modules):
        for x, value in enumerate(row):
            if value:
                path.append(f"M{x + border},{y + border}h1v1h-1z")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
        f'<rect width="{size}" height="{size}" fill="{light}"/>'
        f'<path fill="{dark}" d="{"".join(path)}"/></svg>'
    )
