#!/usr/bin/env python3
"""Preview, aggregate resource and measured budgets for draft recipes (LQA-002).

The reviewed budgets live in ``schemas/recipe-budgets.json``; every budget must sit strictly
beneath the engine's hard ceiling it refines (archive 1 GiB, expansion 2 GiB, 4096 entries,
manifest 1 MiB, scene 4 MiB, font 16 MiB, static preview 8 MiB, decoded image 64M pixels /
256 MiB, JSON nesting 32). Checks (stable codes):

* ``B-POLICY``    the budget file is closed, complete and beneath every upstream ceiling;
* ``B-SOURCE``    recipe bytes, entry count, manifest, scene/preset size and JSON nesting;
* ``B-PREVIEW``   each static preview decodes, fits the byte, pixel and decoded-byte budgets, and its
  actual dimensions equal the declared bake (``columns`` x 8 by ``rows`` x 16 pixels) and the
  receipt; a wrong dimension, failed decode or oversized file is rejected;
* ``B-GRAPH``     aggregate graph resources per scene and preset: nodes, edges, generators, reaction
  nodes and starfield particles;
* ``B-PRESET``    per preset grid cells (``grid.columns`` on a 16:9 output of 8 x 16 pixel cells) and
  cell updates per second; low-power presets run at most ``low_power_max_fps`` and cost no more
  than the quality preset; reduced-motion presets run at most ``reduced_motion_max_fps``;
* ``B-MEASURED``  measured observations name a reference machine from the budget file, the engine
  commit of the recipe's receipt, a known preset with its own grid and FPS, and stay inside the
  measured CPU and memory budgets; an unchanged static scene must show an unchanged frame;
* ``B-ARCHIVE``   with ``--release DIR``, built packages fit the archive byte and entry budgets.

Stdlib only; reads repository files (and release outputs) and executes nothing. Measurements are
taken by ``scripts/measure-recipe.py`` against the pinned engine.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
from pathlib import Path
import sys
from typing import Any
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BUDGETS = ROOT / "schemas" / "recipe-budgets.json"
PNG_FILES = ("preview.png", "preview-portrait.png", "fallback.png")
GENERATORS = {"solid", "matrix-rain", "starfield", "waves", "noise-field", "cube-wireframe", "image-source",
              "video-source", "event-horizon", "event-horizon-v2"}
REACTIONS = {"pointer-force", "click-ripple", "window-avoid"}
# Budget key -> upstream ceiling key it refines.
REFINES = {
    "manifest_bytes": "manifest_bytes", "scene_bytes": "scene_bytes", "json_nesting": "json_nesting",
    "static_preview_bytes": "static_preview_bytes", "decoded_image_pixels": "decoded_image_pixels",
    "decoded_image_bytes": "decoded_image_bytes", "archive_bytes": "archive_bytes",
    "archive_entries": "archive_entries", "source_bytes": "expanded_bytes", "source_entries": "archive_entries",
}
CEILING_KEYS = {"archive_bytes", "expanded_bytes", "archive_entries", "manifest_bytes", "scene_bytes", "font_bytes",
                "static_preview_bytes", "decoded_image_pixels", "decoded_image_bytes", "json_nesting"}
STATIC_KEYS = set(REFINES) | {"cell_width_px", "cell_height_px", "graph_nodes", "graph_edges", "graph_generators",
                              "graph_reactions", "starfield_particles", "preset_cells",
                              "preset_cell_updates_per_second", "low_power_max_fps", "reduced_motion_max_fps"}
MEASURED_KEYS = {"quality_cpu_percent", "alternate_cpu_percent", "low_power_cpu_percent",
                 "reduced_motion_cpu_percent", "memory_mib"}
MACHINE_KEYS = {"name", "os", "cpu", "gpu", "memory_gib", "notes"}


def _load(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None


def nesting(value: object) -> int:
    if isinstance(value, dict):
        return 1 + max((nesting(v) for v in value.values()), default=0)
    if isinstance(value, list):
        return 1 + max((nesting(v) for v in value), default=0)
    return 0


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_budgets(path: Path = BUDGETS) -> tuple[dict[str, Any] | None, list[str]]:
    doc = _json(path)
    where = "schemas/recipe-budgets.json"
    if not isinstance(doc, dict) or set(doc) != {"budgets_version", "comment", "upstream_ceilings", "static",
                                                 "measured", "reference_machines"} or doc["budgets_version"] != 1:
        return None, [f"B-POLICY {where}: must hold budgets_version 1, comment, upstream_ceilings, static, "
                      "measured and reference_machines"]
    errors = []
    ceilings, static, measured = doc["upstream_ceilings"], doc["static"], doc["measured"]
    for name, block, keys in (("upstream_ceilings", ceilings, CEILING_KEYS), ("static", static, STATIC_KEYS),
                              ("measured", measured, MEASURED_KEYS)):
        if not isinstance(block, dict) or set(block) != keys or not all(_number(v) and v > 0 for v in block.values()):
            errors.append(f"B-POLICY {where}: {name} must hold exactly {sorted(keys)} as positive numbers")
    if errors:
        return None, errors
    for key, ceiling in REFINES.items():
        if not static[key] < ceilings[ceiling]:
            errors.append(f"B-POLICY {where}: static.{key} {static[key]} must be beneath the upstream {ceiling} {ceilings[ceiling]}")
    machines = doc["reference_machines"]
    if not isinstance(machines, list) or not machines or not all(
            isinstance(m, dict) and set(m) == MACHINE_KEYS and all(str(m[k]).strip() for k in MACHINE_KEYS) for m in machines):
        errors.append(f"B-POLICY {where}: reference_machines must name each machine with {sorted(MACHINE_KEYS)}")
    return (None if errors else doc), errors


def preset_rows(columns: int, budgets: dict[str, Any]) -> int:
    """Rows of a 16:9 output split into cells of the budgeted pixel size at ``columns``."""
    static = budgets["static"]
    return math.ceil(columns * 9 * static["cell_width_px"] / (16 * static["cell_height_px"]))


def graph_findings(where: str, scene: dict[str, Any], static: dict[str, Any]) -> list[str]:
    nodes = scene.get("nodes") if isinstance(scene.get("nodes"), list) else []
    edges = scene.get("edges") if isinstance(scene.get("edges"), list) else []
    kinds = [node.get("kind") for node in nodes if isinstance(node, dict)]
    particles = sum(int(node.get("params", {}).get("count", 0)) for node in nodes
                    if isinstance(node, dict) and node.get("kind") == "starfield" and isinstance(node.get("params"), dict))
    errors = []
    for label, value, limit in (("nodes", len(nodes), static["graph_nodes"]), ("edges", len(edges), static["graph_edges"]),
                                ("generators", sum(k in GENERATORS for k in kinds), static["graph_generators"]),
                                ("reaction nodes", sum(k in REACTIONS for k in kinds), static["graph_reactions"]),
                                ("starfield particles", particles, static["starfield_particles"])):
        if value > limit:
            errors.append(f"B-GRAPH {where}: {value} {label} exceed the budget of {limit}; ship a cheaper preset")
    return errors


def recipe_findings(recipe: Path, budgets: dict[str, Any]) -> list[str]:
    static, measured = budgets["static"], budgets["measured"]
    base = f"wallpapers/{recipe.name}"
    errors: list[str] = []
    files = sorted(p for p in recipe.rglob("*") if p.is_file())
    total = sum(p.stat().st_size for p in files)
    if total > static["source_bytes"] or len(files) > static["source_entries"]:
        errors.append(f"B-SOURCE {base}: {len(files)} files / {total} bytes exceed {static['source_entries']} files / "
                      f"{static['source_bytes']} bytes")
    for path in files:
        rel = path.relative_to(recipe).as_posix()
        if path.suffix == ".json":
            doc = _json(path)
            if doc is not None and nesting(doc) > static["json_nesting"]:
                errors.append(f"B-SOURCE {base}/{rel}: JSON nesting {nesting(doc)} exceeds {static['json_nesting']}")
        if rel == "manifest-source.json" and path.stat().st_size > static["manifest_bytes"]:
            errors.append(f"B-SOURCE {base}/{rel}: {path.stat().st_size} bytes exceed {static['manifest_bytes']}")
        if (rel == "scene.json" or rel.startswith("presets/")) and path.stat().st_size > static["scene_bytes"]:
            errors.append(f"B-SOURCE {base}/{rel}: {path.stat().st_size} bytes exceed {static['scene_bytes']}")
    meta = _json(recipe / "recipe.json")
    receipt = _json(recipe / "engine-receipt.json")
    if not isinstance(meta, dict) or not isinstance(receipt, dict):
        return errors + [f"B-SOURCE {base}: recipe.json and engine-receipt.json must be readable"]

    decode = _load("check-duplicates.py").decode_png
    receipt_previews = {p.get("path"): p for p in receipt.get("previews", []) if isinstance(p, dict)}
    for preview in meta.get("previews", []):
        if not isinstance(preview, dict) or preview.get("path") not in PNG_FILES:
            continue
        name = preview["path"]
        path = recipe / name
        where = f"{base}/{name}"
        if not path.is_file():
            errors.append(f"B-PREVIEW {where}: missing")
            continue
        size = path.stat().st_size
        if size > static["static_preview_bytes"]:
            errors.append(f"B-PREVIEW {where}: {size} bytes exceed {static['static_preview_bytes']}")
            continue
        try:
            width, height, channels, _ = decode(path.read_bytes())
        except Exception as exc:  # noqa: BLE001 - any decode failure is a rejected preview
            errors.append(f"B-PREVIEW {where}: does not decode ({exc})")
            continue
        if width * height > static["decoded_image_pixels"] or width * height * channels > static["decoded_image_bytes"]:
            errors.append(f"B-PREVIEW {where}: {width}x{height} decodes beyond the pixel or byte budget")
        expected = (preview.get("columns", 0) * static["cell_width_px"], preview.get("rows", 0) * static["cell_height_px"])
        if (width, height) != expected:
            errors.append(f"B-PREVIEW {where}: {width}x{height} is not the declared {preview.get('columns')}x"
                          f"{preview.get('rows')} cell bake ({expected[0]}x{expected[1]})")
        record = receipt_previews.get(name, {})
        if (record.get("width"), record.get("height")) != (width, height):
            errors.append(f"B-PREVIEW {where}: dimensions differ from the engine receipt")

    presets = [p for p in meta.get("presets", []) if isinstance(p, dict)]
    costs: dict[str, tuple[int, int]] = {}
    for preset in presets:
        scene_name = str(preset.get("scene"))
        scene = _json(recipe / scene_name)
        where = f"{base}/{scene_name}"
        if isinstance(scene, dict):
            errors.extend(graph_findings(where, scene, static))
        settings = preset.get("settings") if isinstance(preset.get("settings"), dict) else {}
        columns, fps = settings.get("grid.columns"), settings.get("playback.fps")
        if not (isinstance(columns, int) and isinstance(fps, int) and columns > 0 and fps > 0):
            errors.append(f"B-PRESET {base} preset {preset.get('id')}: grid.columns and playback.fps must be positive integers")
            continue
        cells = columns * preset_rows(columns, budgets)
        rate = cells * fps
        if preset.get("role") in {"quality", "low-power"}:
            costs[str(preset["role"])] = (cells, rate)
        if cells > static["preset_cells"] or rate > static["preset_cell_updates_per_second"]:
            errors.append(f"B-PRESET {base} preset {preset.get('id')}: {cells} cells x {fps} FPS = {rate} cell updates/s "
                          f"exceed {static['preset_cells']} cells / {static['preset_cell_updates_per_second']} per second")
        if preset.get("role") == "low-power" and fps > static["low_power_max_fps"]:
            errors.append(f"B-PRESET {base} preset {preset.get('id')}: low-power runs at most {static['low_power_max_fps']} FPS")
        if preset.get("role") == "reduced-motion" and fps > static["reduced_motion_max_fps"]:
            errors.append(f"B-PRESET {base} preset {preset.get('id')}: reduced-motion runs at most "
                          f"{static['reduced_motion_max_fps']} FPS")
    if "low-power" in costs and "quality" in costs and costs["low-power"][1] > costs["quality"][1]:
        errors.append(f"B-PRESET {base}: the low-power preset costs more cell updates than the quality preset")
    errors.extend(measured_findings(recipe, meta, receipt, presets, budgets))
    return errors


def measured_findings(recipe: Path, meta: dict[str, Any], receipt: dict[str, Any], presets: list[dict[str, Any]],
                      budgets: dict[str, Any]) -> list[str]:
    observations = meta.get("resource_observations")
    base = f"wallpapers/{recipe.name}/recipe.json"
    if not isinstance(observations, dict) or observations.get("status") != "measured":
        return []
    errors = []
    machines = {m["name"]: m for m in budgets["reference_machines"]}
    commit = (receipt.get("engine") or {}).get("commit")
    by_id = {str(p.get("id")): p for p in presets}
    measured = budgets["measured"]
    limits = {"quality": measured["quality_cpu_percent"], "alternate": measured["alternate_cpu_percent"],
              "low-power": measured["low_power_cpu_percent"], "reduced-motion": measured["reduced_motion_cpu_percent"]}
    for index, record in enumerate(observations.get("measurements", [])):
        at = f"B-MEASURED {base} measurements[{index}]"
        if not isinstance(record, dict):
            continue
        if record.get("machine") not in machines:
            errors.append(f"{at}: machine must be a reference machine in schemas/recipe-budgets.json")
        if record.get("engine_commit") != commit:
            errors.append(f"{at}: engine_commit must be the receipt's {commit}; measure again after an engine change")
        preset = by_id.get(str(record.get("preset")))
        if preset is None:
            continue
        settings = preset.get("settings", {})
        columns = settings.get("grid.columns")
        if record.get("columns") != columns or record.get("fps") != settings.get("playback.fps") or \
                not isinstance(columns, int) or record.get("rows") != preset_rows(columns, budgets):
            errors.append(f"{at}: grid and FPS must be the preset's own ({columns} columns, "
                          f"{settings.get('playback.fps')} FPS)")
        cpu, memory = record.get("cpu_percent"), record.get("memory_mib")
        limit = limits.get(str(preset.get("role")))
        if not _number(cpu) or limit is None or cpu > limit:
            errors.append(f"{at}: cpu_percent {cpu} exceeds the {preset.get('role')} budget of {limit}")
        if not _number(memory) or memory > measured["memory_mib"]:
            errors.append(f"{at}: memory_mib {memory} exceeds the budget of {measured['memory_mib']}")
        if preset.get("role") == "reduced-motion" and not str(record.get("idle_redraw", "")).startswith("frame unchanged"):
            errors.append(f"{at}: a reduced-motion preset must show an unchanged frame over time (idle_redraw)")
    recorded = {str(r.get("preset")) for r in observations.get("measurements", []) if isinstance(r, dict)}
    for preset_id in sorted(set(by_id) - recorded):
        errors.append(f"B-MEASURED {base}: preset {preset_id!r} has no measurement; measure every preset")
    return errors


def archive_findings(release: Path, budgets: dict[str, Any]) -> list[str]:
    static = budgets["static"]
    errors = []
    for path in sorted((release / "packages").glob("*.asciiwall")):
        size = path.stat().st_size
        if size > static["archive_bytes"]:
            errors.append(f"B-ARCHIVE packages/{path.name}: {size} bytes exceed {static['archive_bytes']}")
        try:
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
        except (OSError, zipfile.BadZipFile) as exc:
            errors.append(f"B-ARCHIVE packages/{path.name}: not a readable archive ({exc})")
            continue
        expanded = sum(info.file_size for info in infos)
        if len(infos) > static["archive_entries"] or expanded > static["source_bytes"]:
            errors.append(f"B-ARCHIVE packages/{path.name}: {len(infos)} entries / {expanded} expanded bytes exceed "
                          f"{static['archive_entries']} / {static['source_bytes']}")
    return errors


def budget_findings(root: Path = ROOT, release: Path | None = None) -> tuple[int, list[str]]:
    budgets, errors = load_budgets(root / "schemas" / "recipe-budgets.json")
    if budgets is None:
        return 0, errors
    recipes = sorted(p for p in (root / "wallpapers").iterdir() if p.is_dir()) if (root / "wallpapers").is_dir() else []
    for recipe in recipes:
        errors.extend(recipe_findings(recipe, budgets))
    if release is not None:
        errors.extend(archive_findings(release, budgets))
    return len(recipes), errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--release", type=Path, help="release directory with packages/ from build-library.py")
    args = parser.parse_args(argv)
    count, errors = budget_findings(ROOT, args.release)
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"FAIL: {len(errors)} budget finding(s).", file=sys.stderr)
        return 1
    print(f"PASS: {count} recipe(s) within the reviewed preview, source, graph, preset and measured budgets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
