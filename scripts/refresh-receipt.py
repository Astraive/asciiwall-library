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
3. it renders every preview ``recipe.json`` describes (falling back to the previous receipt's
   records) with the engine example for the scene: ``event_horizon_preview`` for scenes with an
   ``event-horizon`` or ``event-horizon-v2`` node, otherwise ``scene_preview``, which executes the
   whole draft-v1 graph through the engine's compiler, executor and bundled generator sources
   with no optional feeds. A committed PNG is kept when its decoded scanlines equal the new
   render; otherwise the engine PNG is written with its IDAT stream losslessly re-deflated at zlib
   level 9 (``--update-previews`` is required to change pixels, and to write a new recipe's first
   previews). Renders are staged in a scratch copy first, so a new recipe validates with its
   previews in place, and ``rights.json`` preview digests follow the written renders;
4. it records the SHA-256 and size of every other recipe file and writes the receipt.

Image-source recipes (``source.kind: image``, AST-021..AST-023) take a different engine path,
because the pinned ``validate_recipe`` accepts scene recipes only and ``scene_preview`` binds
generator sources only:

* previews are rendered by the library still harness (``scripts/engine-harness/still_preview.rs``
  built against the pinned checkout by ``scripts/still-harness.py``): the pinned engine's PNG
  decoder, stage-cached conversion pipeline and static rasterizer, with each preview's preset
  settings mapped exactly onto the harness (``--update-previews`` rules as above);
* validation is the reviewed pinned packer itself (``--engine-bin``, verified against the lock's
  executable digest): the staged recipe is packed twice by ``asciiwall package pack`` (the archives
  must be byte-identical), validated by ``asciiwall package validate`` and inspected independently
  (``build-library.py``); each preset is packed and validated the same way with its settings as the
  manifest defaults. The receipt records the archive digest and the harness digest.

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
# Every other scene renders through the whole-graph example (draft-v1 nodes only).
GRAPH_PREVIEW = ("ascii-render", "scene_preview")
GENERATOR_KINDS = ("solid", "matrix-rain", "starfield", "waves", "noise-field", "cube-wireframe")
RUN_TIMEOUT = 3600
NOTE = ("Draft recipe evidence only: not a packed, signed or published package. Generated from the recorded "
        "engine commit; regenerate after any engine scene change.")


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


def preview_example(scene: Path) -> tuple[str, str]:
    """The engine example that renders ``scene``: a dedicated one for its model, else the graph."""
    document = json.loads(scene.read_text(encoding="utf-8"))
    kinds = {node.get("kind") for node in document.get("nodes", [])}
    for kind in sorted(kinds):
        if kind in PREVIEW_EXAMPLES:
            return PREVIEW_EXAMPLES[kind]
    unknown = kinds - _load("check-recipe.py").SCENE_1_0_KINDS
    if unknown:
        raise RefreshError(f"{scene}: no engine preview example renders node kinds {sorted(unknown)}")
    return GRAPH_PREVIEW


def render(checkout: Path, recipe: Path, preview: dict[str, object]) -> bytes:
    scene = recipe / str(preview["scene"])
    package, example = preview_example(scene)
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


def preview_records(recipe: Path, old: dict[str, object]) -> list[dict[str, object]]:
    """Bake parameters: ``recipe.json`` previews are authoritative; a recipe without them keeps
    the previous receipt's records."""
    meta_path = recipe / "recipe.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    records = meta.get("previews") if isinstance(meta, dict) else None
    if not records:
        records = old.get("previews", [])
    if not records:
        raise RefreshError(f"{recipe.name}: recipe.json describes no previews to render")
    keys = ("path", "scene", "layout", "columns", "rows", "step", "simulation_hz")
    return [{key: record[key] for key in keys} for record in records]


def engine_identity(recipe: Path, old: dict[str, object]) -> dict[str, object]:
    """Generator, scene version and feature recorded for the scene (kept from an older receipt)."""
    previous = old.get("engine", {}) if isinstance(old.get("engine"), dict) else {}
    scene = json.loads((recipe / "scene.json").read_text(encoding="utf-8"))
    manifest = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))
    kinds = sorted({node.get("kind") for node in scene.get("nodes", [])} & set(GENERATOR_KINDS))
    extensions = [f for f in manifest.get("engine", {}).get("features_required", []) if f != "scene-v1"]
    return {
        "generator": previous.get("generator") or "draft-v1 graph: " + ", ".join(f"builtin.{k}" for k in kinds),
        "scene_version": previous.get("scene_version") or scene.get("scene_version"),
        "feature": previous.get("feature") or (extensions[0] if extensions else "scene-v1"),
    }


def preview_command(example: str, scene_rel: str, record: dict[str, object]) -> str:
    return (f"cargo run --release -p ascii-render --example {example} -- --out <dir> --scene {scene_rel} "
            f"--layout {record['layout']} --step {record['step']}")


def rights_with_preview_digests(recipe: Path, writes: dict[str, bytes]) -> bytes | None:
    """``rights.json`` with the digests of newly rendered previews, or None when unchanged.

    A rendered preview's digest is generated evidence, not an author assertion, so only records
    whose path is a preview written by this run change; every other record stays as authored."""
    path = recipe / "rights.json"
    if not writes or not path.is_file():
        return None
    ledger = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for record in ledger.get("assets", []) if isinstance(ledger, dict) else []:
        if isinstance(record, dict) and record.get("path") in writes:
            digest = _sha256(writes[record["path"]])
            changed |= record.get("sha256") != digest
            record["sha256"] = digest
    return (json.dumps(ledger, indent=2) + "\n").encode("utf-8") if changed else None


def refresh(recipe: Path, checkout: Path, update_previews: bool) -> dict[str, object]:
    conformance = _load("app-conformance.py")
    try:
        commit = conformance.check_checkout(checkout)
    except conformance.ConformanceError as exc:
        raise RefreshError(str(exc)) from None
    receipt_path = recipe / "engine-receipt.json"
    old = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else {}
    relative = recipe.resolve().relative_to(ROOT).as_posix()
    # Render first: a new recipe's manifest names previews that only the engine can produce, so
    # validation runs on a scratch copy holding the renders. Nothing in the recipe changes until
    # every render and every validation passed.
    records = preview_records(recipe, old)
    renders: list[tuple[dict[str, object], bytes, tuple[int, int, str]]] = []
    writes: dict[str, bytes] = {}
    for record in records:
        engine_png = render(checkout, recipe, record)
        decoded = scanline_sha256(engine_png)
        target = recipe / str(record["path"])
        committed = target.read_bytes() if target.is_file() else b""
        if not (committed and scanline_sha256(committed)[2] == decoded[2]):
            if not update_previews:
                raise RefreshError(f"{record['path']}: the pinned engine renders different pixels; "
                                   "rerun with --update-previews to commit the new render")
            writes[str(record["path"])] = redeflate(engine_png)
        renders.append((record, engine_png, decoded))
    rights = rights_with_preview_digests(recipe, writes)
    with tempfile.TemporaryDirectory(prefix="asciiwall-refresh-") as tmp:
        staged = Path(tmp) / recipe.name
        shutil.copytree(recipe, staged, ignore=shutil.ignore_patterns("engine-receipt.json"))
        for name, data in writes.items():
            (staged / name).write_bytes(data)
        if rights is not None:
            (staged / "rights.json").write_bytes(rights)
        report = validate(checkout, staged)
        presets = {}
        for preset in sorted(p.relative_to(staged).as_posix() for p in (staged / "presets").glob("*.json")):
            presets[preset] = validate_preset(checkout, staged, preset)
    features_line = next((line for line in report if line.startswith("features ")), "")
    declared = features_line.split("declared=", 1)[1].split(" ", 1)[0].split(",") if "declared=" in features_line else []
    implied = features_line.split("implied=", 1)[1].split(",") if "implied=" in features_line else []
    for name, data in writes.items():
        (recipe / name).write_bytes(data)
    if rights is not None:
        (recipe / "rights.json").write_bytes(rights)
    previews = []
    for record, engine_png, (width, height, scanlines) in renders:
        scene_rel = f"{relative}/{record['scene']}"
        example = preview_example(recipe / str(record["scene"]))[1]
        previews.append({
            "path": record["path"], "scene": record["scene"], "layout": record["layout"],
            "columns": record["columns"], "rows": record["rows"], "step": record["step"],
            "simulation_hz": record["simulation_hz"], "width": width, "height": height,
            "engine_png_sha256": _sha256(engine_png), "engine_png_size": len(engine_png),
            "scanline_sha256": scanlines,
            "encoding": "engine PNG with its IDAT stream losslessly re-deflated at zlib level 9; scanline_sha256 covers the decoded filtered scanlines",
            "command": preview_command(example, scene_rel, record),
        })
    files = []
    for path in sorted(p.relative_to(recipe).as_posix() for p in recipe.rglob("*") if p.is_file()):
        if path == "engine-receipt.json":
            continue
        data = (recipe / path).read_bytes()
        files.append({"path": path, "sha256": _sha256(data), "size": len(data)})
    identity = engine_identity(recipe, old)
    return {
        "receipt_version": 1,
        "kind": "draft-recipe-engine-validation",
        "note": old.get("note") or NOTE,
        "engine": {
            "repository": "Astraive/asciiwall",
            "commit": commit,
            **identity,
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


IMAGE_NOTE = ("Draft recipe evidence only: not a published package. The pinned packer packed and validated this "
              "recipe and its presets; previews were rendered by the pinned engine crates through the library still "
              "harness. Regenerate after any engine pin, harness or recipe change.")


def _pack_and_validate(build_library, engine, recipe: Path, work: Path) -> dict[str, object]:
    """Two byte-identical ``package pack`` runs, ``package validate`` and the independent archive
    inspection of ``recipe`` (a staged scratch copy)."""
    plan = build_library.build_plan(recipe, {})
    desc = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))
    media = build_library.inspect_inputs(recipe, plan, desc, {})
    source = work / "source"
    build_library.stage_source(recipe, plan, desc, {}, source)
    first, second = work / "first.asciiwall", work / "second.asciiwall"
    packed = engine.pack(source, first)
    engine.pack(source, second)
    if first.read_bytes() != second.read_bytes():
        raise RefreshError(f"{recipe.name}: two pinned-engine packs differ")
    if packed.get("id") != desc["id"] or packed.get("version") != desc["version"]:
        raise RefreshError(f"{recipe.name}: the packer reported a different package identity")
    validation = engine.validate(first)
    if validation.get("valid") is not True or validation.get("network") is not False:
        raise RefreshError(f"{recipe.name}: pinned-engine package validate did not pass: {validation}")
    independent = build_library.inspect_archive(first, plan, desc, recipe)
    data = first.read_bytes()
    return {"id": desc["id"], "version": desc["version"], "sha256": _sha256(data), "size": len(data),
            "entries": validation.get("entries"), "assets": validation.get("assets"),
            "independent": independent, "media": media}


def refresh_image(recipe: Path, checkout: Path, engine_bin: Path | None, update_previews: bool) -> dict[str, object]:
    conformance = _load("app-conformance.py")
    try:
        commit = conformance.check_checkout(checkout)
    except conformance.ConformanceError as exc:
        raise RefreshError(str(exc)) from None
    if engine_bin is None:
        raise RefreshError("image recipes are validated by the reviewed pinned packer: pass --engine-bin")
    build_library = _load("build-library.py")
    harness = _load("still-harness.py")
    try:
        engine = build_library.open_engine(engine_bin.resolve(), build_library.LOCK_PATH)
    except build_library.BuildRefused as exc:
        raise RefreshError(f"engine refused: {exc}") from None
    receipt_path = recipe / "engine-receipt.json"
    old = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.is_file() else {}
    relative = recipe.resolve().relative_to(ROOT).as_posix()
    meta = json.loads((recipe / "recipe.json").read_text(encoding="utf-8"))
    manifest = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))
    image_rel = manifest["source"]["path"]
    settings = {preset["id"]: preset["settings"] for preset in meta["presets"]}
    try:
        exe = harness.build(checkout, commit)
        renders, writes = [], {}
        for record in meta["previews"]:
            args = harness.flags(settings[record["preset"]], record["fit"])
            engine_png, stdout = harness.render(exe, recipe / image_rel, record["layout"], args)
            decoded = scanline_sha256(engine_png)
            if [decoded[0], decoded[1]] != [record["columns"] * 8, record["rows"] * 16]:
                raise RefreshError(f"{record['path']}: the harness rendered {decoded[0]}x{decoded[1]} pixels")
            target = recipe / str(record["path"])
            committed = target.read_bytes() if target.is_file() else b""
            if not (committed and scanline_sha256(committed)[2] == decoded[2]):
                if not update_previews:
                    raise RefreshError(f"{record['path']}: the pinned engine renders different pixels; "
                                       "rerun with --update-previews to commit the new render")
                writes[str(record["path"])] = redeflate(engine_png)
            renders.append((record, engine_png, decoded, harness.frame_hash(stdout),
                            harness.command_text(f"{relative}/{image_rel}", record["layout"], args)))
    except harness.HarnessError as exc:
        raise RefreshError(str(exc)) from None
    rights = rights_with_preview_digests(recipe, writes)
    presets: dict[str, list[str]] = {}
    with tempfile.TemporaryDirectory(prefix="asciiwall-refresh-") as tmp:
        staged = Path(tmp) / recipe.name
        shutil.copytree(recipe, staged, ignore=shutil.ignore_patterns("engine-receipt.json"))
        for name, data in writes.items():
            (staged / name).write_bytes(data)
        if rights is not None:
            (staged / "rights.json").write_bytes(rights)
        try:
            package = _pack_and_validate(build_library, engine, staged, Path(tmp) / "default")
            for preset in meta["presets"]:
                if preset["preset"] == "manifest-source.json":
                    continue
                variant = Path(tmp) / f"preset-{preset['id']}" / recipe.name
                shutil.copytree(staged, variant)
                document = json.loads((staged / preset["preset"]).read_text(encoding="utf-8"))
                variant_manifest = dict(manifest, settings=document["settings"])
                (variant / "manifest-source.json").write_text(json.dumps(variant_manifest, indent=2) + "\n",
                                                              encoding="utf-8", newline="\n")
                result = _pack_and_validate(build_library, engine, variant, variant.parent)
                presets[preset["preset"]] = [
                    f"PASS {result['id']} {result['version']}",
                    f"settings {preset['preset']} packed twice byte-identically and validated",
                    f"package_sha256 {result['sha256']}",
                ]
        except build_library.BuildRefused as exc:
            raise RefreshError(f"pinned-engine validation refused the recipe: {exc}") from None
    for name, data in writes.items():
        (recipe / name).write_bytes(data)
    if rights is not None:
        (recipe / "rights.json").write_bytes(rights)
    previews = []
    for record, engine_png, (width, height, scanlines), frame, command in renders:
        previews.append({
            "path": record["path"], "preset": record["preset"], "layout": record["layout"], "fit": record["fit"],
            "columns": record["columns"], "rows": record["rows"], "width": width, "height": height,
            "frame_fnv64": frame, "engine_png_sha256": _sha256(engine_png), "engine_png_size": len(engine_png),
            "scanline_sha256": scanlines,
            "encoding": "engine PNG with its IDAT stream losslessly re-deflated at zlib level 9; scanline_sha256 covers the decoded filtered scanlines",
            "command": command,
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
        "note": old.get("note") or IMAGE_NOTE,
        "engine": {
            "repository": "Astraive/asciiwall",
            "commit": commit,
            "source_kind": "image",
            "feature": "image-v1",
            "generator": "pinned ascii-media decode_image, ascii-convert ConversionPipeline and ascii-render "
                         "rasterize_static with the source-generated v2 cell font",
            "harness": "scripts/engine-harness/still_preview.rs",
            "harness_sha256": harness.harness_sha256(),
            "packer": {"binary": engine.identity["binary"], "sha256": engine.identity["sha256"],
                       "identity": engine.identity_kind},
            "validator": f"asciiwall --json --no-color package pack {relative} (twice, byte-identical) "
                         "and package validate, with the independent archive inspection of build-library.py",
        },
        "validation": {
            "result": "pass",
            "report": [f"PASS {package['id']} {package['version']}",
                       f"package_sha256 {package['sha256']}", f"package_size {package['size']}",
                       "deterministic two byte-identical packs"],
            "features_declared": list(manifest["engine"]["features_required"]),
            "package": {key: package[key] for key in ("sha256", "size", "entries", "assets")},
            "presets": presets,
        },
        "previews": previews,
        "files": files,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--engine-checkout", type=Path, required=True)
    parser.add_argument("--engine-bin", type=Path,
                        help="the reviewed pinned asciiwall executable (required for image recipes)")
    parser.add_argument("--update-previews", action="store_true",
                        help="commit new engine renders when the pinned engine's pixels changed")
    args = parser.parse_args(argv)
    try:
        recipe = args.recipe.resolve()
        if _load("check-recipe.py").source_kind(recipe) == "image":
            receipt = refresh_image(recipe, args.engine_checkout.resolve(), args.engine_bin, args.update_previews)
        else:
            receipt = refresh(recipe, args.engine_checkout.resolve(), args.update_previews)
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
