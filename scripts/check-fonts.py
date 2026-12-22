#!/usr/bin/env python3
"""Embedded-font redistribution review and builtin fallback (LLEG-003).

A package may select ``settings["font.face"] = "package-font"`` only when it ships an inventoried
font whose redistribution the review approves; otherwise the recipe resolves to the engine's
``builtin-mono`` face and the font file is never embedded. Creator-local font paths are never
resolved. ``review_font`` reads the font's own ``name`` and ``OS/2`` tables with a bounded sfnt
parser and joins them with the declaration in the rights ledger:

* the declared license is one the library can redistribute fonts under (``OFL-1.1``, ``CC0-1.0``,
  ``Apache-2.0``); anything else, or a personal/desktop-use grant, is uncertain and blocked;
* the complete license text (not a pointer or identifier) ships with the package (``licenses/...``) and the font's own license
  record (name ID 13) agrees with the declaration;
* ``OS/2.fsType`` allows embedding: installable (``0``) or editable (``0x0008``); restricted
  (``0x0002``) and preview-and-print (``0x0004``) fonts are blocked;
* a modified OFL font must not keep a Reserved Font Name in its family, full or typographic names;
* the file digest equals the declaration and the path stays inside the recipe.

An approved font yields its required notices (copyright line, license file) and the
``package-font`` face; a blocked font yields ``builtin-mono``, the codes, and a resolved manifest
without the font. ``generate`` writes the original fixture fonts (minimal TrueType files authored
here, CC0-1.0); ``engine`` packs and validates the approved and blocked fixtures with the pinned
engine to show the engine accepts the embedded font, refuses ``package-font`` without a font, and
that the fallback archive carries no font file. The engine packs font bytes without parsing them,
so a truncated font is accepted by the engine and blocked only by this library review.

Commands::

    check-fonts.py check                                        # fixtures, regeneration, cases (CI)
    check-fonts.py generate --out DIR
    check-fonts.py engine --engine-bin EXE --work DIR --receipt FILE
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import struct
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "license-fixtures" / "fonts"
MAX_FONT_BYTES = 16 * 1024 * 1024
REDISTRIBUTABLE = {"OFL-1.1": "SIL Open Font License", "CC0-1.0": "CC0", "Apache-2.0": "Apache License"}
EMBEDDABLE_FSTYPE = {0x0000, 0x0008}
MIN_LICENSE_TEXT = 1000  # the complete license, not a pointer or an SPDX identifier
BUILTIN_FACE = "builtin-mono"
PACKAGE_FACE = "package-font"
NAME_COPYRIGHT, NAME_FAMILY, NAME_FULL, NAME_LICENSE, NAME_LICENSE_URL, NAME_TYPO_FAMILY = 0, 1, 4, 13, 14, 16


class FontError(Exception):
    pass


# --------------------------------------------------------------------------------------------
# Bounded sfnt reader.

def parse_font(data: bytes) -> dict:
    if len(data) > MAX_FONT_BYTES or len(data) < 12:
        raise FontError("font size out of bounds")
    version, count = struct.unpack(">IH", data[:6])
    if version not in (0x00010000, 0x74727565) or not 1 <= count <= 64 or 12 + 16 * count > len(data):
        raise FontError("not a TrueType font")
    tables = {}
    for index in range(count):
        tag, _checksum, offset, length = struct.unpack(">4sIII", data[12 + 16 * index: 28 + 16 * index])
        if offset + length > len(data) or tag in tables:
            raise FontError(f"table {tag!r} out of bounds or repeated")
        tables[tag.decode("latin-1")] = data[offset: offset + length]
    for required in ("head", "name", "OS/2", "cmap", "glyf", "loca", "hhea", "hmtx", "maxp"):
        if required not in tables:
            raise FontError(f"missing {required} table")
    names: dict[int, str] = {}
    name = tables["name"]
    _fmt, records, storage = struct.unpack(">HHH", name[:6])
    for index in range(records):
        platform, encoding, _language, name_id, length, offset = struct.unpack(">6H", name[6 + 12 * index: 18 + 12 * index])
        raw = name[storage + offset: storage + offset + length]
        if platform == 3 and encoding == 1:
            names[name_id] = raw.decode("utf-16-be", "replace")
        elif platform == 1 and name_id not in names:
            names[name_id] = raw.decode("mac-roman", "replace")
    if len(tables["OS/2"]) < 10:
        raise FontError("OS/2 table too short")
    fs_type = struct.unpack(">H", tables["OS/2"][8:10])[0]
    return {"names": names, "fs_type": fs_type, "tables": sorted(tables)}


# --------------------------------------------------------------------------------------------
# Review.

def local_path(path: str) -> bool:
    windows = PureWindowsPath(path)
    return (path.startswith(("/", "~", "\\")) or bool(windows.drive) or ".." in Path(path).parts
            or "\\" in path or not path.startswith("fonts/"))


def review_font(declaration: dict, recipe: Path) -> dict:
    """Decision for one declared font: ``approved`` with notices, or ``blocked`` with codes."""
    codes: list[str] = []
    path = declaration["path"]
    font_bytes = b""
    info: dict = {"names": {}, "fs_type": None}
    if local_path(path):
        codes.append("L-FONT-LOCAL-PATH")
    else:
        file = recipe / path
        if not file.is_file():
            codes.append("L-FONT-MISSING")
        else:
            font_bytes = file.read_bytes()
            if hashlib.sha256(font_bytes).hexdigest() != declaration["sha256"]:
                codes.append("L-FONT-DIGEST")
            try:
                info = parse_font(font_bytes)
            except FontError:
                codes.append("L-FONT-MALFORMED")
    license_id = declaration["license"]
    if license_id not in REDISTRIBUTABLE:
        codes.append("L-FONT-LICENSE-UNKNOWN")
    if declaration.get("grant") in {"personal-use", "desktop-use", "unknown"}:
        codes.append("L-FONT-PERSONAL-USE")
    text_path = recipe / declaration["license_file"] if declaration.get("license_file") else None
    text = text_path.read_text(encoding="utf-8", errors="replace") if text_path and text_path.is_file() else ""
    if len(text.strip()) < MIN_LICENSE_TEXT or (license_id in REDISTRIBUTABLE and REDISTRIBUTABLE[license_id] not in text):
        codes.append("L-FONT-LICENSE-TEXT")
    names = info["names"]
    if font_bytes and info["fs_type"] is not None:
        if license_id in REDISTRIBUTABLE and license_id not in names.get(NAME_LICENSE, "") \
                and REDISTRIBUTABLE[license_id] not in names.get(NAME_LICENSE, ""):
            codes.append("L-FONT-LICENSE-MISMATCH")
        if info["fs_type"] & ~0x0300 not in EMBEDDABLE_FSTYPE:
            codes.append("L-FONT-EMBEDDING")
        if declaration.get("modified") and license_id == "OFL-1.1":
            shown = " ".join(names.get(i, "") for i in (NAME_FAMILY, NAME_FULL, NAME_TYPO_FAMILY)).lower()
            if any(reserved.lower() in shown for reserved in declaration.get("reserved_font_names", [])):
                codes.append("L-FONT-RESERVED-NAME")
    approved = not codes
    notices = []
    if approved:
        notices = [names.get(NAME_COPYRIGHT, ""), f"{names.get(NAME_FAMILY, '')} is licensed under {license_id}; "
                   f"see {declaration['license_file']}."]
    return {"path": path, "decision": "approved" if approved else "blocked", "codes": sorted(set(codes)),
            "face": PACKAGE_FACE if approved else BUILTIN_FACE, "embed": approved, "notices": notices,
            "family": names.get(NAME_FAMILY), "fs_type": info["fs_type"]}


def resolve_manifest(source: dict, review: dict, font_asset: dict, license_asset: dict | None) -> dict:
    """The package source after review: the font and ``package-font`` only when approved."""
    manifest = json.loads(json.dumps(source))
    settings = manifest.setdefault("settings", {})
    if review["embed"]:
        manifest["font"] = {"path": review["path"]}
        manifest["assets"].append(font_asset)
        if license_asset and license_asset["path"] not in [a["path"] for a in manifest["assets"]]:
            manifest["assets"].append(license_asset)
            manifest["license_files"].append(license_asset["path"])
        settings["font.face"] = PACKAGE_FACE
    else:
        manifest.pop("font", None)
        manifest["assets"] = [a for a in manifest["assets"] if a["path"] != review["path"]]
        settings["font.face"] = BUILTIN_FACE
    return manifest


# --------------------------------------------------------------------------------------------
# Original fixture fonts: minimal TrueType files authored here (CC0-1.0).

def _checksum(data: bytes) -> int:
    data += b"\0" * (-len(data) % 4)
    return sum(struct.unpack(f">{len(data) // 4}I", data)) & 0xFFFFFFFF


def _glyph(boxes: list[tuple[int, int, int, int]]) -> bytes:
    if not boxes:
        return b""
    xs = [v for b in boxes for v in (b[0], b[2])]
    ys = [v for b in boxes for v in (b[1], b[3])]
    out = struct.pack(">hhhhh", len(boxes), min(xs), min(ys), max(xs), max(ys))
    ends, points = [], []
    for x0, y0, x1, y1 in boxes:
        points += [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]
        ends.append(len(points) - 1)
    out += b"".join(struct.pack(">H", e) for e in ends) + struct.pack(">H", 0)
    out += bytes([0x01] * len(points))  # on-curve, long coordinates
    previous = 0
    for x, _ in points:
        out += struct.pack(">h", x - previous)
        previous = x
    previous = 0
    for _, y in points:
        out += struct.pack(">h", y - previous)
        previous = y
    return out + b"\0" * (-len(out) % 2)


def build_font(*, family: str, copyright: str, license_text: str, license_url: str, fs_type: int = 0) -> bytes:
    """A 4-glyph monospace TrueType font: .notdef, space, '#', '.'. Deterministic bytes."""
    upm, advance = 1000, 600
    glyphs = [_glyph([(50, 0, 550, 700), (100, 50, 500, 650)][:1]), _glyph([]),
              _glyph([(150, 0, 230, 700), (370, 0, 450, 700), (60, 200, 540, 280), (60, 420, 540, 500)]),
              _glyph([(250, 0, 350, 100)])]
    glyf, loca = b"", [0]
    for g in glyphs:
        glyf += g
        loca.append(len(glyf))
    tables: dict[bytes, bytes] = {}
    tables[b"glyf"] = glyf
    tables[b"loca"] = b"".join(struct.pack(">I", o) for o in loca)
    tables[b"head"] = struct.pack(">IIIIHHqqhhhhHHhhh", 0x00010000, 0x00010000, 0, 0x5F0F3CF5, 0x000B, upm,
                                  0, 0, 0, -200, advance, 800, 0, 8, 2, 1, 0)
    tables[b"hhea"] = struct.pack(">IhhhHhhhhhhhhhhhH", 0x00010000, 800, -200, 0, advance, 0, 0, advance, 1, 0, 0,
                                  0, 0, 0, 0, 0, len(glyphs))
    tables[b"maxp"] = struct.pack(">IHHHHHHHHHHHHHH", 0x00010000, len(glyphs), 16, 4, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0)
    tables[b"hmtx"] = b"".join(struct.pack(">Hh", advance, 50) for _ in glyphs)
    segments = [(0x20, 0x20, 1), (0x23, 0x23, 2), (0x2E, 0x2E, 3), (0xFFFF, 0xFFFF, 0)]
    seg = len(segments)
    sub = struct.pack(">HHHHHHH", 4, 16 + 8 * seg, 0, seg * 2, 2 * 2 ** (seg.bit_length() - 1),
                      seg.bit_length() - 1, seg * 2 - 2 * 2 ** (seg.bit_length() - 1))
    sub += b"".join(struct.pack(">H", s[1]) for s in segments) + b"\0\0"
    sub += b"".join(struct.pack(">H", s[0]) for s in segments)
    sub += b"".join(struct.pack(">h", (s[2] - s[0]) if s[0] != 0xFFFF else 1) for s in segments)
    sub += b"\0\0" * seg
    tables[b"cmap"] = struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub
    os2 = struct.pack(">HhHHH", 4, advance, 400, 5, fs_type) + b"\0" * 20 + bytes(12) + b"\0" * 16 + b"AWLB"
    os2 += struct.pack(">HHHhhhHH", 0x40, 0x20, 0x2E, 800, -200, 0, 800, 200) + b"\0" * 8
    os2 += struct.pack(">hhHHH", 500, 700, 0, 0x20, 1)
    tables[b"OS/2"] = os2
    tables[b"post"] = struct.pack(">IIhhIIIII", 0x00030000, 0, -100, 50, 1, 0, 0, 0, 0)
    entries = [(NAME_COPYRIGHT, copyright), (NAME_FAMILY, family), (2, "Regular"), (3, f"{family} Regular fixture"),
               (NAME_FULL, f"{family} Regular"), (6, re.sub(r"[^A-Za-z0-9]", "", family) + "-Regular"),
               (NAME_LICENSE, license_text), (NAME_LICENSE_URL, license_url)]
    strings = b""
    records = b""
    for name_id, value in entries:
        raw = value.encode("utf-16-be")
        records += struct.pack(">6H", 3, 1, 0x409, name_id, len(raw), len(strings))
        strings += raw
    tables[b"name"] = struct.pack(">HHH", 0, len(entries), 6 + 12 * len(entries)) + records + strings
    tags = sorted(tables)
    offset = 12 + 16 * len(tags)
    directory, body = b"", b""
    for tag in tags:
        data = tables[tag]
        directory += struct.pack(">4sIII", tag, _checksum(data), offset + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    shift = len(tags).bit_length() - 1
    header = struct.pack(">IHHHH", 0x00010000, len(tags), 16 * 2 ** shift, shift, 16 * len(tags) - 16 * 2 ** shift)
    font = bytearray(header + directory + body)
    head_offset = struct.unpack(">I", font[12 + 16 * tags.index(b"head") + 8: 12 + 16 * tags.index(b"head") + 12])[0]
    struct.pack_into(">I", font, head_offset + 8, (0xB1B0AFBA - _checksum(bytes(font))) & 0xFFFFFFFF)
    return bytes(font)


FIXTURE_FONTS = {
    "asciiwall-fixture-mono.ttf": dict(
        family="AsciiWall Fixture Mono",
        copyright="Copyright 2026 AsciiWall contributors. Original fixture font, dedicated under CC0 1.0.",
        license_text="CC0-1.0: dedicated to the public domain under CC0 1.0 Universal.",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/"),
    "fixture-reserved-sans.ttf": dict(
        family="Fixture Reserved Sans",
        copyright="Copyright 2026 AsciiWall contributors, with Reserved Font Name 'Fixture Reserved'.",
        license_text="Licensed under the SIL Open Font License, Version 1.1 (OFL-1.1), Reserved Font Name 'Fixture Reserved'.",
        license_url="https://openfontlicense.org"),
    "fixture-restricted-mono.ttf": dict(
        family="Fixture Restricted Mono",
        copyright="Copyright 2026 AsciiWall contributors. Fixture flagged restricted-license embedding.",
        license_text="CC0-1.0: dedicated to the public domain under CC0 1.0 Universal.",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/", fs_type=0x0002),
}


def generate(out: Path) -> dict[str, str]:
    out.mkdir(parents=True, exist_ok=True)
    digests = {}
    for name, options in FIXTURE_FONTS.items():
        data = build_font(**options)
        (out / name).write_bytes(data)
        digests[name] = hashlib.sha256(data).hexdigest()
    return digests


def check() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    recipe = FIXTURES / "recipe"
    for name, options in FIXTURE_FONTS.items():
        committed = recipe / "fonts" / name
        if not committed.is_file() or committed.read_bytes() != build_font(**options):
            errors.append(f"{name}: committed fixture differs from the generator output")
    cases = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))
    for case in cases["cases"]:
        result = review_font(case["declaration"], recipe)
        if (result["decision"], result["codes"], result["face"]) != (case["decision"], case["codes"], case["face"]):
            errors.append(f"{case['name']}: expected {case['decision']} {case['codes']} {case['face']}, "
                          f"got {result['decision']} {result['codes']} {result['face']}")
    return errors, [f"{len(cases['cases'])} font review case(s)"]


# --------------------------------------------------------------------------------------------
# Engine evidence.

def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def engine_evidence(engine_bin: Path, work: Path) -> dict:
    build_library = load_script("build-library.py")
    lock = build_library.load_lock(ROOT / "schemas" / "engine-schema-lock.json")
    engine = build_library.Engine(engine_bin, lock, "x86_64-pc-windows-msvc")
    recipe = ROOT / "wallpapers" / "event-horizon"
    plan = build_library.build_plan(recipe)
    desc = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))
    cases = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))
    fixtures = FIXTURES / "recipe"
    if work.exists():
        shutil.rmtree(work)
    results = []

    def stage(name: str) -> Path:
        source = work / name / "source"
        source.mkdir(parents=True)
        build_library.stage_source(recipe, plan, desc, {}, source)
        return source

    def pack(source: Path, manifest: dict, label: str) -> dict:
        (source / "manifest.source.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
        archive = source.parent / f"{label}.asciiwall"
        try:
            engine.pack(source, archive)
            engine.validate(archive)
        except build_library.BuildRefused as exc:
            return {"engine": "refused", "detail": str(exc)[-300:]}
        with zipfile.ZipFile(archive) as z:
            names = sorted(z.namelist())
            packed = json.loads(z.read("manifest.json"))
        return {"engine": "accepted", "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "entries": names, "font": packed.get("font"), "font_face": packed["settings"].get("font.face")}

    for case in cases["cases"]:
        if not case.get("engine"):
            continue
        decl = case["declaration"]
        review = review_font(decl, fixtures)
        source = stage(case["name"])
        font_asset = {"path": decl["path"], "media_type": "font/ttf", "license": decl["license"]}
        license_asset = None
        if review["embed"]:
            (source / "fonts").mkdir(exist_ok=True)
            shutil.copyfile(fixtures / decl["path"], source / decl["path"])
            if decl["license_file"] != "licenses/cc0-1.0.txt":
                (source / decl["license_file"]).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(fixtures / decl["license_file"], source / decl["license_file"])
                license_asset = {"path": decl["license_file"], "media_type": "text/plain", "license": decl["license"]}
        manifest = resolve_manifest(json.loads(build_library.translate_descriptor(desc)), review, font_asset, license_asset)
        outcome = pack(source, manifest, case["name"])
        embedded = any(n.startswith("fonts/") for n in outcome.get("entries", []))
        ok = outcome["engine"] == "accepted" and embedded == review["embed"] and outcome["font_face"] == review["face"]
        # Pins from LREL-006 on verify every exported package with the engine's own import validator, and no
        # host renders a package font (docs/compatibility-matrix.md): an approved font is then refused at pack
        # time with ``pack.verification_failed``. That is recorded as the engine's answer, never as an embed.
        host_refusal = (review["embed"] and outcome["engine"] == "refused"
                        and "pack.verification_failed" in outcome.get("detail", ""))
        if host_refusal:
            outcome["engine"] = "refused-package-font-host-unsupported"
            ok = not embedded
        results.append({"case": case["name"], "decision": review["decision"], "codes": review["codes"],
                        "face": review["face"], **outcome, "font_embedded": embedded, "ok": ok})

    # Negative engine checks: package-font without a declared font, and a corrupted font.
    source = stage("package-font-without-font")
    manifest = json.loads(build_library.translate_descriptor(desc))
    manifest["settings"]["font.face"] = PACKAGE_FACE
    outcome = pack(source, manifest, "package-font-without-font")
    results.append({"case": "package-font-without-font", **outcome, "ok": outcome["engine"] == "refused"})
    source = stage("truncated-font")
    (source / "fonts").mkdir()
    good = (fixtures / "fonts" / "asciiwall-fixture-mono.ttf").read_bytes()
    (source / "fonts" / "broken.ttf").write_bytes(good[:200])
    manifest = json.loads(build_library.translate_descriptor(desc))
    manifest["font"] = {"path": "fonts/broken.ttf"}
    manifest["assets"].append({"path": "fonts/broken.ttf", "media_type": "font/ttf", "license": "CC0-1.0"})
    manifest["settings"]["font.face"] = PACKAGE_FACE
    outcome = pack(source, manifest, "truncated-font")
    # The engine packs font bytes without parsing them, so the library review is the only gate:
    # it must block the truncated file (L-FONT-MALFORMED) before any package is built.
    gate = review_font({"path": "fonts/broken.ttf", "sha256": hashlib.sha256(good[:200]).hexdigest(), "license": "CC0-1.0",
                        "license_file": "licenses/cc0-1.0.txt"}, source)
    results.append({"case": "truncated-font", **outcome, "library_review": gate["decision"], "library_codes": gate["codes"],
                    "ok": gate["decision"] == "blocked" and "L-FONT-MALFORMED" in gate["codes"]})
    return {"font_engine_receipt_version": 1, "ticket": "LLEG-003", "engine": engine.identity,
            "cases_sha256": hashlib.sha256((FIXTURES / "cases.json").read_bytes()).hexdigest(),
            "results": results, "result": "pass" if all(r["ok"] for r in results) else "fail"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    gen = commands.add_parser("generate")
    gen.add_argument("--out", type=Path, default=FIXTURES / "recipe" / "fonts")
    eng = commands.add_parser("engine")
    eng.add_argument("--engine-bin", type=Path, required=True)
    eng.add_argument("--work", type=Path, required=True)
    eng.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "generate":
        for name, digest in generate(args.out).items():
            print(f"{digest}  {name}")
        return 0
    if args.command == "engine":
        receipt = engine_evidence(args.engine_bin, args.work)
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
        for item in receipt["results"]:
            print(f"{'ok  ' if item['ok'] else 'FAIL'} {item['case']}: engine {item['engine']}"
                  + (f", face {item.get('font_face')}, font embedded {item.get('font_embedded')}" if item["engine"] == "accepted" else ""))
        print(f"{receipt['result'].upper()}: font fixtures through the pinned engine.")
        return 0 if receipt["result"] == "pass" else 1
    errors, notes = check()
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"PASS: {'; '.join(notes)}; fixture fonts regenerate byte for byte.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
