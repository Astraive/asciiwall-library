#!/usr/bin/env python3
"""Regenerate a draft recipe's ``engine-receipt.json`` from a real pinned-engine run (maintainers only).

``scripts/check-recipe.py`` admits a recipe only when every file's bytes match a receipt recorded
from an ``Astraive/asciiwall`` engine run. This tool produces that receipt honestly instead of by
hand:

1. the engine checkout must be exactly the reviewed commit in ``schemas/engine-schema-lock.json``
   with no local changes to the crates it compiles;
2. it runs the engine's own validator (``cargo run --release --locked -p ascii-package --example
   validate_recipe``) on the recipe, and on a scratch copy of the recipe for each preset with that
   preset as its scene; any failure stops the run and writes nothing;
3. it renders every preview the receipt describes with the engine example for the scene's node kind
   (``event_horizon_preview`` for ``event-horizon`` and ``event-horizon-v2``) at the recorded
   layout and step. A committed PNG is kept when its decoded scanlines equal the new render;
   otherwise the engine PNG is written with its IDAT stream losslessly re-deflated at zlib level 9
   (``--update-previews`` is required to change pixels);
4. it records the SHA-256 and size of every other recipe file and writes the receipt.

Nothing here downloads anything; ``cargo`` runs ``--locked`` against the pinned checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
PREVIEW_EXAMPLES = {
    "event-horizon": ("ascii-render", "event_horizon_preview"),
    "event-horizon-v2": ("ascii-render", "event_horizon_preview"),
}
RUN_TIMEOUT = 3600


class RefreshError(Exception):
    pass


def _load(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _cargo(checkout: Path, args: list[str]) -> str:
    env = dict(os.environ)
    env.setdefault("CARGO_TARGET_DIR", str(checkout / "target"))
    env.setdefault("CARGO_BUILD_JOBS", "4")
    done = subprocess.run(["cargo", *args], cwd=checkout, env=env, capture_output=True, text=True, timeout=RUN_TIMEOUT)
    if done.returncode != 0:
        raise RefreshError(f"cargo {' '.join(args[:6])} failed:\n{done.stderr.strip()[-3000:]}")
    return done.stdout


def validate(checkout: Path, recipe: Path) -> list[str]:
    out = _cargo(checkout, ["run", "--quiet", "--release", "--locked", "-p", "ascii-package", "--example",
                            "validate_recipe", "--", str(recipe)])
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("PASS "):
        raise RefreshError(f"validate_recipe did not pass for {recipe}: {lines[:3]}")
    return lines[:4]


def validate_preset(checkout: Path, recipe: Path, preset: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="asciiwall-preset-") as tmp:
        copy = Path(tmp) / recipe.name
        shutil.copytree(recipe, copy)
        shutil.copyfile(recipe / preset, copy / "scene.json")
        return validate(checkout, copy)


def node_kind(scene: Path) -> str:
    document = json.loads(scene.read_text(encoding="utf-8"))
    kinds = {node.get("kind") for node in document.get("nodes", [])}
    for kind in sorted(kinds):
        if kind in PREVIEW_EXAMPLES:
            return kind
    raise RefreshError(f"{scene}: no engine preview example renders node kinds {sorted(kinds)}")


def render(checkout: Path, recipe: Path, preview: dict[str, object]) -> bytes:
    scene = recipe / str(preview["scene"])
    package, example = PREVIEW_EXAMPLES[node_kind(scene)]
    with tempfile.TemporaryDirectory(prefix="asciiwall-preview-") as tmp:
        _cargo(checkout, ["run", "--quiet", "--release", "--locked", "-p", package, "--example", example, "--",
                          "--out", tmp, "--scene", str(scene), "--layout", str(preview["layout"]),
                          "--step", str(preview["step"])])
        pngs = sorted(Path(tmp).glob("*.png"))
        if len(pngs) != 1:
            raise RefreshError(f"{example} produced {len(pngs)} PNG files for {preview['path']}")
        return pngs[0].read_bytes()


def png_chunks(raw: bytes) -> list[tuple[bytes, bytes]]:
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise RefreshError("not a PNG")
    pos, chunks = 8, []
    while pos + 12 <= len(raw):
        (length,) = struct.unpack(">I", raw[pos:pos + 4])
        kind, data = raw[pos + 4:pos + 8], raw[pos + 8:pos + 8 + length]
        if zlib.crc32(kind + data) != struct.unpack(">I", raw[pos + 8 + length:pos + 12 + length])[0]:
            raise RefreshError(f"corrupt PNG chunk {kind!r}")
        chunks.append((kind, data))
        pos += 12 + length
    return chunks


def redeflate(raw: bytes) -> bytes:
    """Same pixels, smaller file: concatenate IDAT, inflate, deflate at level 9 into one IDAT."""
    chunks = png_chunks(raw)
    idat = b"".join(data for kind, data in chunks if kind == b"IDAT")
    packed = zlib.compress(zlib.decompress(idat), 9)
    out, written = bytearray(raw[:8]), False
    for kind, data in chunks:
        if kind == b"IDAT":
            if written:
                continue
            kind, data, written = b"IDAT", packed, True
        out += struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return bytes(out)


def scanline_sha256(raw: bytes) -> tuple[int, int, str]:
    recipe_checker = _load("check-recipe.py")
    errors: list[str] = []
    width, height = struct.unpack(">II", raw[16:24])
    digest = recipe_checker.png_scanline_sha256(raw, ROOT / "preview.png", errors)
    if digest is None:
        raise RefreshError(f"engine PNG does not decode: {errors}")
    return width, height, digest


def refresh(recipe: Path, checkout: Path, update_previews: bool) -> dict[str, object]:
    conformance = _load("app-conformance.py")
    try:
        commit = conformance.check_checkout(checkout)
    except conformance.ConformanceError as exc:
        raise RefreshError(str(exc)) from None
    old = json.loads((recipe / "engine-receipt.json").read_text(encoding="utf-8"))
    relative = recipe.resolve().relative_to(ROOT).as_posix()
    report = validate(checkout, recipe)
    features_line = next((line for line in report if line.startswith("features ")), "")
    declared = features_line.split("declared=", 1)[1].split(" ", 1)[0].split(",") if "declared=" in features_line else []
    implied = features_line.split("implied=", 1)[1].split(",") if "implied=" in features_line else []
    presets = {}
    for preset in sorted(p.relative_to(recipe).as_posix() for p in (recipe / "presets").glob("*.json")):
        presets[preset] = validate_preset(checkout, recipe, preset)
    previews = []
    for record in old.get("previews", []):
        engine_png = render(checkout, recipe, record)
        width, height, scanlines = scanline_sha256(engine_png)
        target = recipe / str(record["path"])
        committed = target.read_bytes() if target.is_file() else b""
        keep = bool(committed) and scanline_sha256(committed)[2] == scanlines
        if not keep:
            if not update_previews:
                raise RefreshError(f"{record['path']}: the pinned engine renders different pixels; "
                                   "rerun with --update-previews to commit the new render")
            target.write_bytes(redeflate(engine_png))
        scene_rel = f"{relative}/{record['scene']}"
        previews.append({
            "path": record["path"], "scene": record["scene"], "layout": record["layout"],
            "columns": record["columns"], "rows": record["rows"], "step": record["step"],
            "simulation_hz": record["simulation_hz"], "width": width, "height": height,
            "engine_png_sha256": _sha256(engine_png), "engine_png_size": len(engine_png),
            "scanline_sha256": scanlines,
            "encoding": "engine PNG with its IDAT stream losslessly re-deflated at zlib level 9; scanline_sha256 covers the decoded filtered scanlines",
            "command": f"cargo run --release -p ascii-render --example event_horizon_preview -- --out <dir> --scene {scene_rel} --layout {record['layout']} --step {record['step']}",
        })
    files = []
    for path in sorted(p.relative_to(recipe).as_posix() for p in recipe.rglob("*") if p.is_file()):
        if path == "engine-receipt.json":
            continue
        data = (recipe / path).read_bytes()
        files.append({"path": path, "sha256": _sha256(data), "size": len(data)})
    return {
        "receipt_version": 1,
        "kind": "draft-recipe-engine-validation",
        "note": old.get("note"),
        "engine": {
            "repository": "Astraive/asciiwall",
            "commit": commit,
            "generator": old.get("engine", {}).get("generator"),
            "scene_version": old.get("engine", {}).get("scene_version"),
            "feature": old.get("engine", {}).get("feature"),
            "validator": f"cargo run -p ascii-package --example validate_recipe -- {relative}",
        },
        "validation": {
            "result": "pass",
            "report": report,
            "features_declared": declared,
            "features_implied": implied,
            "presets": presets,
        },
        "previews": previews,
        "files": files,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--engine-checkout", type=Path, required=True)
    parser.add_argument("--update-previews", action="store_true",
                        help="commit new engine renders when the pinned engine's pixels changed")
    args = parser.parse_args(argv)
    try:
        receipt = refresh(args.recipe.resolve(), args.engine_checkout.resolve(), args.update_previews)
    except (RefreshError, subprocess.TimeoutExpired, OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    (args.recipe / "engine-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
    errors = _load("check-recipe.py").check_recipe(args.recipe.resolve())
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print("FAIL: the refreshed recipe does not pass scripts/check-recipe.py", file=sys.stderr)
        return 1
    print(f"PASS: {args.recipe.name}: receipt regenerated at engine {receipt['engine']['commit'][:12]}; "
          f"{len(receipt['previews'])} preview(s), {len(receipt['files'])} file digests.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
