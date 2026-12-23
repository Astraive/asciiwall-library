"""Standard-library media codecs for test fixtures (LIB-003, LQA-001).

Image-source fixtures must show engine output, never third-party art: ``engine_still_rgb`` decodes
the committed engine render of Event Horizon (``wallpapers/event-horizon/fallback.png``) and
box-downsamples it, ``encode_png`` and ``encode_jpeg`` re-encode those pixels deterministically, and
the adversarial helpers derive malformed variants from the same bytes.

``encode_jpeg`` is a baseline (SOF0) JFIF encoder: 4:4:4 YCbCr, the ITU-T T.81 Annex K example
quantisation and Huffman tables scaled by the IJG quality rule, separable float DCT and optional
restart intervals. Output is a pure function of the pixels and parameters.
"""
from __future__ import annotations

import math
from pathlib import Path
import struct
import zlib

ROOT = Path(__file__).resolve().parents[1]
ENGINE_STILL = ROOT / "wallpapers" / "event-horizon" / "fallback.png"


# --------------------------------------------------------------------------------------------- PNG

def decode_png(data: bytes) -> tuple[int, int, int, bytes]:
    """Decodes a non-interlaced 8-bit RGB or RGBA PNG to ``(width, height, channels, pixels)``."""
    position, idat, header = 8, [], None
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        body = data[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat.append(body)
    width, height, depth, color, _, _, interlace = header
    if depth != 8 or color not in (2, 6) or interlace:
        raise ValueError("decode_png supports 8-bit non-interlaced RGB/RGBA only")
    channels = 3 if color == 2 else 4
    raw = zlib.decompress(b"".join(idat))
    stride = width * channels
    out = bytearray(height * stride)
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind = raw[start]
        line = bytearray(raw[start + 1:start + 1 + stride])
        if kind == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif kind == 2:
            line = bytearray((a + b) & 0xFF for a, b in zip(line, previous))
        elif kind == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = previous[i]
                c = previous[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        previous = line
    return width, height, channels, bytes(out)


def engine_still_rgb(width: int = 160, height: int = 90) -> tuple[int, int, bytes]:
    """Box-downsamples the committed engine render to ``width`` x ``height`` RGB."""
    src_w, src_h, channels, pixels = decode_png(ENGINE_STILL.read_bytes())
    out = bytearray(width * height * 3)
    for y in range(height):
        y0, y1 = y * src_h // height, max(y * src_h // height + 1, (y + 1) * src_h // height)
        for x in range(width):
            x0, x1 = x * src_w // width, max(x * src_w // width + 1, (x + 1) * src_w // width)
            totals = [0, 0, 0]
            for sy in range(y0, y1):
                row = sy * src_w * channels
                for sx in range(x0, x1):
                    at = row + sx * channels
                    totals[0] += pixels[at]
                    totals[1] += pixels[at + 1]
                    totals[2] += pixels[at + 2]
            count = (y1 - y0) * (x1 - x0)
            at = (y * width + x) * 3
            out[at:at + 3] = bytes((t + count // 2) // count for t in totals)
    return width, height, bytes(out)


def png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def encode_png(width: int, height: int, rgb: bytes, *, interlace: bool = False, extra_chunks: list[bytes] = (),
               ihdr: tuple[int, int] | None = None) -> bytes:
    """8-bit RGB PNG with filter type 0 (optionally Adam7). ``ihdr`` overrides the declared size."""
    rows = []
    if interlace:
        for x0, y0, dx, dy in ADAM7:
            for y in range(y0, height, dy):
                line = b"".join(rgb[(y * width + x) * 3:(y * width + x) * 3 + 3] for x in range(x0, width, dx))
                if line:
                    rows.append(b"\x00" + line)
    else:
        rows = [b"\x00" + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height)]
    declared = ihdr or (width, height)
    header = struct.pack(">IIBBBBB", declared[0], declared[1], 8, 2, 0, 0, 1 if interlace else 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + b"".join(extra_chunks)
            + png_chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + png_chunk(b"IEND", b""))


# -------------------------------------------------------------------------------------------- JPEG

ZIGZAG = (0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14,
          21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53,
          60, 61, 54, 47, 55, 62, 63)
LUMA_Q = (16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22,
          29, 51, 87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92, 49, 64, 78, 87, 103,
          121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99)
CHROMA_Q = (17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99, 24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99,
            99, 99, 99, 99, 99, *([99] * 32))
DC_LUMA = ((0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0), tuple(range(12)))
DC_CHROMA = ((0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0), tuple(range(12)))
AC_LUMA = ((0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D), bytes.fromhex(
    "01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738"
    "393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5"
    "a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa"))
AC_CHROMA = ((0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77), bytes.fromhex(
    "000102031104052131061241510761711322328108144291a1b1c109233352f0156272d10a162434e125f11718191a262728292a353637"
    "38393a434445464748494a535455565758595a636465666768696a737475767778797a82838485868788898a92939495969798999aa2a3"
    "a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9eaf2f3f4f5f6f7f8f9fa"))
COS = [[math.cos((2 * x + 1) * u * math.pi / 16) * (math.sqrt(0.5) if u == 0 else 1.0) / 2 for x in range(8)]
       for u in range(8)]


def huffman_codes(spec: tuple) -> dict[int, tuple[int, int]]:
    counts, symbols = spec
    codes, code, k = {}, 0, 0
    for length, count in enumerate(counts, 1):
        for _ in range(count):
            codes[symbols[k]] = (code, length)
            code += 1
            k += 1
        code <<= 1
    return codes


def scaled_table(table: tuple, quality: int) -> list[int]:
    scale = 5000 // quality if quality < 50 else 200 - quality * 2
    return [min(255, max(1, (q * scale + 50) // 100)) for q in table]


class BitWriter:
    def __init__(self) -> None:
        self.out = bytearray()
        self.acc = 0
        self.bits = 0

    def write(self, code: int, length: int) -> None:
        self.acc = (self.acc << length) | code
        self.bits += length
        while self.bits >= 8:
            self.bits -= 8
            byte = (self.acc >> self.bits) & 0xFF
            self.out.append(byte)
            if byte == 0xFF:
                self.out.append(0)
        self.acc &= (1 << self.bits) - 1

    def flush(self) -> None:
        if self.bits:
            self.write((1 << (8 - self.bits)) - 1, 8 - self.bits)


def magnitude(value: int) -> tuple[int, int]:
    size = abs(value).bit_length()
    return size, value if value >= 0 else value + (1 << size) - 1


def fdct(block: list[float]) -> list[float]:
    rows = [[sum(COS[u][x] * block[y * 8 + x] for x in range(8)) for u in range(8)] for y in range(8)]
    return [sum(COS[v][y] * rows[y][u] for y in range(8)) for v in range(8) for u in range(8)]


def encode_jpeg(width: int, height: int, rgb: bytes, *, quality: int = 90, restart_interval: int = 0) -> bytes:
    tables = (scaled_table(LUMA_Q, quality), scaled_table(CHROMA_Q, quality))
    dc_codes = (huffman_codes(DC_LUMA), huffman_codes(DC_CHROMA))
    ac_codes = (huffman_codes(AC_LUMA), huffman_codes(AC_CHROMA))
    planes = ([], [], [])
    for i in range(0, len(rgb), 3):
        r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
        planes[0].append(0.299 * r + 0.587 * g + 0.114 * b - 128)
        planes[1].append(-0.168736 * r - 0.331264 * g + 0.5 * b)
        planes[2].append(0.5 * r - 0.418688 * g - 0.081312 * b)
    writer = BitWriter()
    previous = [0, 0, 0]
    blocks_x, blocks_y = (width + 7) // 8, (height + 7) // 8
    mcu = 0
    for by in range(blocks_y):
        for bx in range(blocks_x):
            if restart_interval and mcu and mcu % restart_interval == 0:
                writer.flush()
                writer.out += bytes((0xFF, 0xD0 + (mcu // restart_interval - 1) % 8))
                previous = [0, 0, 0]
            mcu += 1
            for component in range(3):
                plane = planes[component]
                block = [plane[min(by * 8 + y, height - 1) * width + min(bx * 8 + x, width - 1)]
                         for y in range(8) for x in range(8)]
                coefficients = fdct(block)
                table = tables[0 if component == 0 else 1]
                quantised = [int(round(coefficients[ZIGZAG[k]] / table[k])) for k in range(64)]
                which = 0 if component == 0 else 1
                diff = quantised[0] - previous[component]
                previous[component] = quantised[0]
                size, bits = magnitude(diff)
                writer.write(*dc_codes[which][size])
                if size:
                    writer.write(bits, size)
                run = 0
                for k in range(1, 64):
                    value = quantised[k]
                    if value == 0:
                        run += 1
                        continue
                    while run > 15:
                        writer.write(*ac_codes[which][0xF0])
                        run -= 16
                    size, bits = magnitude(value)
                    writer.write(*ac_codes[which][(run << 4) | size])
                    writer.write(bits, size)
                    run = 0
                if run:
                    writer.write(*ac_codes[which][0x00])
    writer.flush()

    def segment(marker: int, body: bytes) -> bytes:
        return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body

    out = bytearray(b"\xff\xd8")
    out += segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    for index, table in enumerate(tables):
        out += segment(0xDB, bytes([index]) + bytes(table))
    out += segment(0xC0, struct.pack(">BHHB", 8, height, width, 3) + bytes((1, 0x11, 0, 2, 0x11, 1, 3, 0x11, 1)))
    for table_class, index, spec in ((0, 0, DC_LUMA), (1, 0, AC_LUMA), (0, 1, DC_CHROMA), (1, 1, AC_CHROMA)):
        out += segment(0xC4, bytes([(table_class << 4) | index]) + bytes(spec[0]) + bytes(spec[1]))
    if restart_interval:
        out += segment(0xDD, struct.pack(">H", restart_interval))
    out += segment(0xDA, bytes((3, 1, 0x00, 2, 0x11, 3, 0x11, 0, 63, 0)))
    out += writer.out + b"\xff\xd9"
    return bytes(out)


# ------------------------------------------------------------------------------------- ASCII clip

def encode_ascii_clip(columns: int, rows: int, glyphs: list[str], frames: list[list[int]], *,
                      frame_us: int = 200_000) -> bytes:
    """An independent writer for the draft-v1 raw ``ASCIICL1`` layout (docs/engine/ascii-clip-format.md in
    the engine): header, glyph table, frame index, then complete-frame payloads of 12-byte cells
    (``glyph_index:u32`` plus foreground and background RGBA). ``frames`` holds one glyph index per cell.
    Used only to derive well-formed and malformed negative fixtures; real fixtures come from ``bake``."""
    table = b"".join(struct.pack("<H", len(g.encode())) + g.encode() for g in glyphs)
    glyph_offset = 64
    index_offset = glyph_offset + len(table)
    payload_offset = index_offset + 40 * len(frames)
    index, payloads = b"", b""
    for number, cells in enumerate(frames):
        assert len(cells) == columns * rows
        payload = b"".join(struct.pack("<I", cell) + bytes((255, 255, 255, 255, 0, 0, 0, 255)) for cell in cells)
        index += struct.pack("<qQQIIBBHI", number * frame_us, frame_us, payload_offset + len(payloads), len(payload),
                             len(payload), 0, 0, 0, zlib.crc32(payload))
        payloads += payload
    header = struct.pack("<8sHHIIIIIIQQQI", b"ASCIICL1", 1, 0, 64, columns, rows, len(glyphs), 1, 1_000_000,
                         len(frames), glyph_offset, index_offset, 0)
    return header + table + index + payloads
