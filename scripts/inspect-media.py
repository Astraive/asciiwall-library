#!/usr/bin/env python3
"""Bounded, independent inspection of package media (LIB-003, LQA-001).

The pinned engine's ``package pack`` and ``package validate`` check manifests, inventories and path
extensions; they do not decode media. Library builds therefore inspect every media file themselves
before the engine is started, using only the standard library and hard budgets, so a malformed,
oversized, animated or mislabelled file fails the release set instead of being packed unverified.

``python scripts/inspect-media.py FILE --media-type TYPE``
    Prints the inspection report as JSON, or the refusal on stderr with exit status 1.

``python -I -S scripts/inspect-media.py --batch`` (request JSON on stdin)
    The isolated decoder worker ``build-library.py`` starts through ``bounded-run.py`` (wall-clock,
    memory and output ceilings, killed with its whole process tree), so a decoder hang or blow-up
    ends the worker instead of the build controller. The request is
    ``{"files": [{"name": REL, "media_type": TYPE, "path": FILE}]}``; stdout is
    ``{"results": [{"name", "sha256", "size", "report"} | {"name", "error": {"code", "message"}}]}``
    in request order. ``sha256``/``size`` are of the exact bytes inspected, so the caller can prove
    they are the bytes it planned.

What is checked (mirroring the engine's restricted decoders in ``ascii-media`` at the pinned commit):

* **Every asset:** the leading-magic sniff agrees with the declared media type and the path
  extension; executables and nested archives are refused whatever they are labelled.
* **PNG** (``image/png``): signature, every chunk's length and CRC, ``IHDR`` first with a legal
  bit-depth/colour-type pair, ``PLTE`` placement, unknown critical chunks, animation chunks
  (``acTL``/``fcTL``/``fdAT``: animated images are not image sources), consecutive ``IDAT``,
  ``IEND`` last with nothing after it, then the complete zlib stream inflated incrementally under an
  output cap: it must yield exactly the scanline bytes the header implies (Adam7 included) with a
  legal filter byte on every row.
* **JPEG** (``image/jpeg``): marker structure from ``SOI`` to a final ``EOI`` with nothing after it
  (appended images, as in MPO, are refused), exactly one ``SOF0`` (baseline) or ``SOF2``
  (progressive) frame with 8-bit precision and one or three components (what the engine decodes),
  quantisation and Huffman tables before the first scan, scan headers that name frame components,
  and the entropy-coded data framed by valid restart markers.
* **Budgets:** at most 64,000,000 pixels and a 256 MiB decoded RGBA canvas per image (the engine's
  ``MAX_DECODED_IMAGE_PIXELS``/``MAX_DECODED_IMAGE_BYTES``), bounded chunk, segment and scan counts.

``video/webm`` and ``application/vnd.asciiwall.ascii-clip`` are refused as **uninspectable**: the
restricted FFmpeg video worker and a conformant ``bake`` are not available to library builds, and a
file that cannot be inspected is never packed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import zlib

MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_IMAGE_PIXELS = 64_000_000
MAX_DECODED_BYTES = 256 * 1024 * 1024
MAX_PNG_CHUNKS = 65_536
MAX_JPEG_SEGMENTS = 4_096
MAX_JPEG_SCANS = 256
INFLATE_STEP = 1024 * 1024

MEDIA_EXTENSIONS = {
    "application/json": ("json",),
    "text/plain": ("txt",),
    "image/png": ("png",),
    "image/jpeg": ("jpg", "jpeg"),
    "video/webm": ("webm",),
    "font/ttf": ("ttf",),
    "application/vnd.asciiwall.ascii-clip": ("ascii-clip",),
}
IMAGE_TYPES = ("image/png", "image/jpeg")
UNINSPECTABLE = {
    "video/webm": "video/webm needs the restricted FFmpeg video worker, which library builds do not have "
                  "(the pinned engine also refuses to validate WebM without it)",
    "application/vnd.asciiwall.ascii-clip": "ascii-clip media must come from a conformant engine 'bake', "
                                            "and the pinned engine has no conformant ascii-clip writer",
}


class MediaError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


def sniff(head: bytes) -> str:
    """The engine's ``sniff_content`` classification of leading bytes."""
    if head.startswith((b"MZ", b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"#!", b"\0asm")):
        return "executable"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x1f\x8b", b"BZh",
                        b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd")):
        return "archive"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if head.startswith((b"\x00\x01\x00\x00", b"true")):
        return "ttf"
    if head.startswith(b"ASCIICL1"):
        return "ascii-clip"
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.reason == "unexpected end of data" and exc.start > 0:
            return sniff(head[:exc.start])
        return "unknown"
    if text and all(not (ord(c) < 32 or 127 <= ord(c) < 160) or c in "\n\r\t" for c in text):
        return "json" if text.lstrip()[:1] in ("{", "[") else "text"
    return "unknown"


SNIFF_MATCHES = {
    "image/png": {"png"}, "image/jpeg": {"jpeg"}, "video/webm": {"webm"}, "font/ttf": {"ttf"},
    "application/vnd.asciiwall.ascii-clip": {"ascii-clip"}, "application/json": {"json"}, "text/plain": {"text", "json"},
}


def check_declared(path: str, media_type: str, head: bytes) -> None:
    """Extension and magic agree with the declared type; executables and archives never pass."""
    extensions = MEDIA_EXTENSIONS.get(media_type)
    if extensions is None:
        raise MediaError("E-MEDIA-TYPE", f"media type {media_type!r} is not permitted by package policy")
    if path.rsplit(".", 1)[-1] not in extensions:
        raise MediaError("E-MEDIA-TYPE", f"extension does not match {media_type}")
    kind = sniff(head[:4096])
    if kind in ("executable", "archive"):
        raise MediaError("E-MEDIA-FORBIDDEN", f"content is {'an executable' if kind == 'executable' else 'a nested archive'}")
    if kind not in SNIFF_MATCHES[media_type]:
        raise MediaError("E-MEDIA-TYPE", f"content sniffs as {kind}, declared {media_type}")


def check_budget(width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise MediaError("E-MEDIA-MALFORMED", "image has empty dimensions")
    if width * height > MAX_IMAGE_PIXELS:
        raise MediaError("E-MEDIA-BUDGET", f"{width}x{height} exceeds {MAX_IMAGE_PIXELS} pixels")
    if width * height * 4 > MAX_DECODED_BYTES:
        raise MediaError("E-MEDIA-BUDGET", f"{width}x{height} exceeds the {MAX_DECODED_BYTES} byte decoded canvas")


# --------------------------------------------------------------------------------------------- PNG

PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_ANIMATION = (b"acTL", b"fcTL", b"fdAT")
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def png_passes(width: int, height: int, depth: int, color: int, interlaced: bool) -> list[tuple[int, int]]:
    """``(rows, bytes per row including the filter byte)`` for each pass."""
    bits = depth * PNG_CHANNELS[color]

    def row_bytes(columns: int) -> int:
        return 1 + (columns * bits + 7) // 8

    if not interlaced:
        return [(height, row_bytes(width))]
    passes = []
    for x0, y0, dx, dy in ADAM7:
        columns = (width - x0 + dx - 1) // dx if width > x0 else 0
        rows = (height - y0 + dy - 1) // dy if height > y0 else 0
        if columns and rows:
            passes.append((rows, row_bytes(columns)))
    return passes


def inflate_scanlines(idat: list[bytes], passes: list[tuple[int, int]]) -> int:
    """Inflates incrementally, never holding more than one step of output, and checks that the stream
    yields exactly the expected scanline bytes with a filter byte in 0..4 at every row start."""
    expected = sum(rows * stride for rows, stride in passes)
    if expected > MAX_DECODED_BYTES + 64 * 1024 * 1024:
        raise MediaError("E-MEDIA-BUDGET", "scanline data exceeds the decoded budget")
    starts: list[tuple[int, int, int]] = []  # (first offset, stride, rows)
    offset = 0
    for rows, stride in passes:
        starts.append((offset, stride, rows))
        offset += rows * stride
    inflater = zlib.decompressobj()
    produced = 0

    def check(chunk: bytes, base: int) -> None:
        end = base + len(chunk)
        for first, stride, rows in starts:
            last = first + (rows - 1) * stride
            if last < base or first >= end:
                continue
            k = max(0, (base - first + stride - 1) // stride)
            position = first + k * stride
            while position < end and position <= last:
                if chunk[position - base] > 4:
                    raise MediaError("E-MEDIA-MALFORMED", "PNG scanline has an invalid filter type")
                position += stride

    def take(data: bytes) -> None:
        nonlocal produced
        pending = data
        while True:
            out = inflater.decompress(pending, INFLATE_STEP)
            pending = inflater.unconsumed_tail
            if out:
                if produced + len(out) > expected:
                    raise MediaError("E-MEDIA-MALFORMED", "PNG image data is longer than its header implies")
                check(out, produced)
                produced += len(out)
            if inflater.eof or (not pending and len(out) < INFLATE_STEP):
                return

    try:
        for index, data in enumerate(idat):
            if inflater.eof:
                raise MediaError("E-MEDIA-MALFORMED", "IDAT data follows the end of the PNG zlib stream")
            take(data)
    except zlib.error as exc:
        raise MediaError("E-MEDIA-MALFORMED", f"PNG zlib stream is corrupt ({exc})") from exc
    if not inflater.eof:
        raise MediaError("E-MEDIA-MALFORMED", "PNG zlib stream is truncated")
    if inflater.unused_data:
        raise MediaError("E-MEDIA-MALFORMED", "data follows the end of the PNG zlib stream")
    if produced != expected:
        raise MediaError("E-MEDIA-MALFORMED", f"PNG image data holds {produced} bytes, the header implies {expected}")
    return produced


def inspect_png(data: bytes) -> dict:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise MediaError("E-MEDIA-MALFORMED", "missing PNG signature")
    position, chunks = 8, 0
    header: tuple[int, int, int, int, int] | None = None
    seen_plte = seen_iend = False
    idat: list[bytes] = []
    idat_closed = False
    while position < len(data):
        chunks += 1
        if chunks > MAX_PNG_CHUNKS:
            raise MediaError("E-MEDIA-BUDGET", "too many PNG chunks")
        if seen_iend:
            raise MediaError("E-MEDIA-MALFORMED", "data follows IEND")
        if position + 12 > len(data):
            raise MediaError("E-MEDIA-MALFORMED", "truncated PNG chunk header")
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        if length > 0x7FFFFFFF or position + 12 + length > len(data):
            raise MediaError("E-MEDIA-MALFORMED", "PNG chunk runs past the end of the file")
        if not all(65 <= b <= 90 or 97 <= b <= 122 for b in kind):
            raise MediaError("E-MEDIA-MALFORMED", "invalid PNG chunk type")
        body = data[position + 8:position + 8 + length]
        crc = struct.unpack(">I", data[position + 8 + length:position + 12 + length])[0]
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise MediaError("E-MEDIA-MALFORMED", f"PNG chunk {kind.decode()} has a bad CRC")
        position += 12 + length
        if header is None and kind != b"IHDR":
            raise MediaError("E-MEDIA-MALFORMED", "IHDR must be the first PNG chunk")
        if kind == b"IHDR":
            if header is not None or length != 13:
                raise MediaError("E-MEDIA-MALFORMED", "PNG must have exactly one 13-byte IHDR")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", body)
            if color not in PNG_DEPTHS or depth not in PNG_DEPTHS[color]:
                raise MediaError("E-MEDIA-MALFORMED", f"illegal PNG bit depth {depth} for colour type {color}")
            if compression != 0 or filtering != 0 or interlace not in (0, 1):
                raise MediaError("E-MEDIA-MALFORMED", "unknown PNG compression, filter or interlace method")
            if width > 0x7FFFFFFF or height > 0x7FFFFFFF:
                raise MediaError("E-MEDIA-MALFORMED", "PNG dimensions out of range")
            check_budget(width, height)
            header = (width, height, depth, color, interlace)
        elif kind in PNG_ANIMATION:
            raise MediaError("E-MEDIA-ANIMATED", "animated PNG (APNG) is not a still image source")
        elif kind == b"PLTE":
            if seen_plte or idat or header[3] in (0, 4) or length == 0 or length % 3 or length > 768:
                raise MediaError("E-MEDIA-MALFORMED", "misplaced or invalid PLTE chunk")
            seen_plte = True
        elif kind == b"IDAT":
            if idat_closed:
                raise MediaError("E-MEDIA-MALFORMED", "IDAT chunks must be consecutive")
            idat.append(body)
        elif kind == b"IEND":
            if length != 0:
                raise MediaError("E-MEDIA-MALFORMED", "IEND must be empty")
            seen_iend = True
        elif not kind[0] & 0x20:
            raise MediaError("E-MEDIA-MALFORMED", f"unknown critical PNG chunk {kind.decode()}")
        if idat and kind != b"IDAT":
            idat_closed = True
    if header is None or not seen_iend:
        raise MediaError("E-MEDIA-MALFORMED", "PNG is truncated (no IEND)")
    if not idat:
        raise MediaError("E-MEDIA-MALFORMED", "PNG has no image data")
    width, height, depth, color, interlace = header
    if color == 3 and not seen_plte:
        raise MediaError("E-MEDIA-MALFORMED", "palette PNG without PLTE")
    scanline_bytes = inflate_scanlines(idat, png_passes(width, height, depth, color, bool(interlace)))
    return {"format": "png", "width": width, "height": height, "bit_depth": depth, "color_type": color,
            "interlaced": bool(interlace), "frames": 1, "scanline_bytes": scanline_bytes}


# -------------------------------------------------------------------------------------------- JPEG

JPEG_STANDALONE = {0x01, *range(0xD0, 0xD8)}
JPEG_SUPPORTED_SOF = {0xC0: False, 0xC2: True}  # marker -> progressive
JPEG_OTHER_SOF = {0xC1, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
JPEG_TABLES = {0xC4, 0xCC, 0xDB, 0xDD, 0xFE, *range(0xE0, 0xF0)}


def inspect_jpeg(data: bytes) -> dict:
    if not data.startswith(b"\xff\xd8"):
        raise MediaError("E-MEDIA-MALFORMED", "missing JPEG SOI marker")
    position, segments, scans = 2, 0, 0
    frame: dict | None = None
    have_dqt = have_dht = False
    restart_interval = 0
    while True:
        segments += 1
        if segments > MAX_JPEG_SEGMENTS:
            raise MediaError("E-MEDIA-BUDGET", "too many JPEG segments")
        if position >= len(data) or data[position] != 0xFF:
            raise MediaError("E-MEDIA-MALFORMED", "JPEG marker expected")
        while position < len(data) and data[position] == 0xFF:
            position += 1  # fill bytes
        if position >= len(data):
            raise MediaError("E-MEDIA-MALFORMED", "JPEG is truncated (no EOI)")
        marker = data[position]
        position += 1
        if marker == 0xD9:
            if scans == 0:
                raise MediaError("E-MEDIA-MALFORMED", "JPEG ends before any scan")
            if position != len(data):
                raise MediaError("E-MEDIA-MALFORMED", "data follows the JPEG EOI marker (appended images are refused)")
            break
        if marker == 0xD8 or marker == 0x00 or marker in JPEG_STANDALONE:
            raise MediaError("E-MEDIA-MALFORMED", f"unexpected JPEG marker 0x{marker:02X}")
        if position + 2 > len(data):
            raise MediaError("E-MEDIA-MALFORMED", "truncated JPEG segment length")
        length = struct.unpack(">H", data[position:position + 2])[0]
        if length < 2 or position + length > len(data):
            raise MediaError("E-MEDIA-MALFORMED", "JPEG segment runs past the end of the file")
        body = data[position + 2:position + length]
        position += length
        if marker in JPEG_SUPPORTED_SOF:
            if frame is not None:
                raise MediaError("E-MEDIA-MALFORMED", "JPEG must contain exactly one frame")
            if len(body) < 6:
                raise MediaError("E-MEDIA-MALFORMED", "short JPEG frame header")
            precision, height, width, count = struct.unpack(">BHHB", body[:6])
            if len(body) != 6 + 3 * count or count == 0:
                raise MediaError("E-MEDIA-MALFORMED", "JPEG frame header length disagrees with its components")
            if precision != 8:
                raise MediaError("E-MEDIA-UNSUPPORTED", f"{precision}-bit JPEG precision is not decoded by the engine")
            if count not in (1, 3):
                raise MediaError("E-MEDIA-UNSUPPORTED", f"{count}-component JPEG is not decoded by the engine")
            if height == 0:
                raise MediaError("E-MEDIA-UNSUPPORTED", "JPEG height defined by DNL is not supported")
            check_budget(width, height)
            ids = set()
            for index in range(count):
                cid, sampling, table = body[6 + 3 * index:9 + 3 * index]
                if cid in ids or not (1 <= sampling >> 4 <= 4 and 1 <= sampling & 15 <= 4) or table > 3:
                    raise MediaError("E-MEDIA-MALFORMED", "invalid JPEG component specification")
                ids.add(cid)
            frame = {"width": width, "height": height, "components": count, "ids": ids,
                     "progressive": JPEG_SUPPORTED_SOF[marker]}
        elif marker in JPEG_OTHER_SOF:
            raise MediaError("E-MEDIA-UNSUPPORTED", f"JPEG frame type SOF{marker - 0xC0} is not decoded by the engine")
        elif marker == 0xDA:
            if frame is None or not have_dqt or not have_dht:
                raise MediaError("E-MEDIA-MALFORMED", "JPEG scan before its frame and tables")
            scans += 1
            if scans > MAX_JPEG_SCANS:
                raise MediaError("E-MEDIA-BUDGET", "too many JPEG scans")
            if not body or len(body) != 4 + 2 * body[0] or not 1 <= body[0] <= 4:
                raise MediaError("E-MEDIA-MALFORMED", "invalid JPEG scan header")
            if any(body[1 + 2 * i] not in frame["ids"] for i in range(body[0])):
                raise MediaError("E-MEDIA-MALFORMED", "JPEG scan names a component the frame lacks")
            position = skip_entropy(data, position, restart_interval)
        elif marker in JPEG_TABLES:
            have_dqt |= marker == 0xDB
            have_dht |= marker == 0xC4
            if marker == 0xDD:
                if len(body) != 2:
                    raise MediaError("E-MEDIA-MALFORMED", "invalid JPEG restart interval")
                restart_interval = struct.unpack(">H", body)[0]
        else:
            raise MediaError("E-MEDIA-UNSUPPORTED", f"JPEG marker 0x{marker:02X} is not supported")
    if frame is None:
        raise MediaError("E-MEDIA-MALFORMED", "JPEG has no frame header")
    return {"format": "jpeg", "width": frame["width"], "height": frame["height"], "components": frame["components"],
            "progressive": frame["progressive"], "scans": scans, "frames": 1}


def skip_entropy(data: bytes, position: int, restart_interval: int) -> int:
    """Walks entropy-coded data to the next real marker; restart markers must cycle RST0..RST7."""
    expected_rst = 0
    while True:
        index = data.find(b"\xff", position)
        if index < 0 or index + 1 >= len(data):
            raise MediaError("E-MEDIA-MALFORMED", "JPEG entropy-coded data is truncated")
        follower = data[index + 1]
        if follower == 0x00:
            position = index + 2
        elif 0xD0 <= follower <= 0xD7:
            if not restart_interval or follower != 0xD0 + expected_rst:
                raise MediaError("E-MEDIA-MALFORMED", "unexpected JPEG restart marker")
            expected_rst = (expected_rst + 1) % 8
            position = index + 2
        elif follower == 0xFF:
            position = index + 1
        else:
            return index


# ------------------------------------------------------------------------------------------- entry

def inspect(path: str, media_type: str, data: bytes) -> dict | None:
    """Checks one asset. Returns the image report for image media, ``None`` for other permitted types,
    and raises :class:`MediaError` on any refusal."""
    if len(data) > MAX_INPUT_BYTES:
        raise MediaError("E-MEDIA-BUDGET", f"{len(data)} bytes exceeds {MAX_INPUT_BYTES}")
    if media_type in UNINSPECTABLE:
        raise MediaError("E-MEDIA-BLOCKED", UNINSPECTABLE[media_type])
    check_declared(path, media_type, data)
    if media_type == "image/png":
        return inspect_png(data)
    if media_type == "image/jpeg":
        return inspect_jpeg(data)
    return None


MAX_BATCH_FILES = 4096
MAX_REQUEST_BYTES = 4 * 1024 * 1024


def read_input(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise MediaError("E-MEDIA-PATH", "must be a regular file")
    with path.open("rb") as handle:
        data = handle.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise MediaError("E-MEDIA-BUDGET", f"file exceeds {MAX_INPUT_BYTES} bytes")
    return data


def batch(request: object) -> dict:
    """Inspects every requested file independently; one refusal never hides another."""
    files = request.get("files") if isinstance(request, dict) else None
    if not isinstance(files, list) or len(files) > MAX_BATCH_FILES:
        raise ValueError(f"request must hold a files list of at most {MAX_BATCH_FILES} entries")
    results = []
    for item in files:
        if not (isinstance(item, dict) and all(isinstance(item.get(key), str) for key in ("name", "media_type", "path"))):
            raise ValueError("every request entry needs string name, media_type and path")
        name, media_type = item["name"], item["media_type"]
        try:
            if media_type not in MEDIA_EXTENSIONS:
                raise MediaError("E-MEDIA-TYPE", f"media type {media_type!r} is not permitted by package policy")
            data = read_input(Path(item["path"]))
            report = inspect(name.lower(), media_type, data)
            results.append({"name": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                            "report": report})
        except MediaError as exc:
            results.append({"name": name, "error": {"code": exc.code, "message": exc.message}})
    return {"results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("file", type=Path, nargs="?")
    parser.add_argument("--media-type", choices=sorted(MEDIA_EXTENSIONS))
    parser.add_argument("--batch", action="store_true", help="inspect the files of a JSON request read from stdin")
    args = parser.parse_args(argv)
    if args.batch:
        if args.file is not None or args.media_type is not None:
            parser.error("--batch takes its files from stdin")
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        try:
            if len(raw) > MAX_REQUEST_BYTES:
                raise ValueError(f"request exceeds {MAX_REQUEST_BYTES} bytes")
            print(json.dumps(batch(json.loads(raw.decode("utf-8"))), sort_keys=True))
        except (UnicodeError, ValueError) as exc:
            print(f"[E-MEDIA-REQUEST] {exc}", file=sys.stderr)
            return 2
        return 0
    if args.file is None or args.media_type is None:
        parser.error("FILE and --media-type are required without --batch")
    try:
        report = inspect(args.file.name.lower(), args.media_type, read_input(args.file))
    except MediaError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps(report or {"media_type": args.media_type, "checked": "magic and extension"}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
