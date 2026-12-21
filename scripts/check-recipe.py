#!/usr/bin/env python3
"""Read-only standard-library checks for draft wallpaper recipes under ``wallpapers/<slug>/``.

A draft recipe is authoring input, not a package: it is never packed, signed, published or
listed in a catalog by this repository yet. This script verifies what can be verified without
the unshipped pinned packer (LIB-002 / LIB-003 / PKG-010):

* the closed recipe file set and portable lowercase paths;
* strict duplicate-key-free JSON for every descriptor;
* ``manifest-source.json`` shape (computed ``sha256`` / ``size`` omitted, every file declared);
* scene documents and presets use known node kinds at the scene version and engine feature
  they require (``event-horizon`` needs scene 1.1 and ``scene-event-horizon-v1``;
  ``event-horizon-v2`` needs scene 1.2 and ``scene-event-horizon-v2``), every node carries
  exactly its registry parameters within the engine's bounds (AST-001..AST-020), and the graph
  is a well-formed v1 DAG: known endpoints, exact slot arity (0 for sources, slot 0 for unary
  effects, slots 0 and 1 for ``composite``), no cycle, and every node contributing to ``output``;
* reaction nodes (``pointer-force``, ``click-ripple``, ``window-avoid``) consume only optional
  capabilities the manifest and the preset declare, and no capability is declared unused;
* the reduced-motion preset is motionless: every generator in it has zero speed and it has no
  reaction node;
* static PNG previews are complete, CRC-valid, bounded PNG files whose decoded scanlines hash to
  the ``scanline_sha256`` the engine render produced (the committed file may be losslessly
  re-deflated, never re-rendered or edited);
* ``assets.lock.json`` declares no fetched inputs (the LIB-004 resolver does not exist yet);
* image-source recipes (``source.kind: image``, AST-021..AST-023) replace ``scene.json`` with one
  generated ``assets/<slug>.png`` whose ``media-source.json`` record (``generate-still-media.py``)
  matches its bytes; their presets are settings documents every one of which the pinned-engine
  still harness maps exactly (``still-harness.py``), and their receipt binds the harness digest;
* ``attribution.md`` names every inventoried file;
* ``engine-receipt.json`` records the pinned engine commit that validated the recipe and
  rendered its previews, and the SHA-256 and size of every other recipe file match it exactly;
* intake safety (LCOM-001): hidden scripts, binaries, plugins, shaders, nested archives, font
  files, creator-local paths, remote loaders, permission-granting settings and licenses outside
  the compatible policy (LLEG-001) are rejected with a stable ``[R-...]`` reason code that names
  the remediation. The codes are documented in ``docs/authoring-guide.md``.

The engine validation itself runs in ``Astraive/asciiwall`` at the receipt's commit; this
script proves the committed bytes are the bytes that run covered. It executes nothing.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
WALLPAPERS = ROOT / "wallpapers"
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PORTABLE = re.compile(r"^[a-z0-9][a-z0-9./-]*$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
COLOR = re.compile(r"^#[0-9a-f]{8}$")
NODE_ID = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PREVIEW_BYTES = 8 * 1024 * 1024
MAX_PREVIEW_PIXELS = 64_000_000
MAX_JSON_BYTES = 4 * 1024 * 1024
FIXED_FILES = {
    "manifest-source.json",
    "scene.json",
    "assets.lock.json",
    "attribution.md",
    "engine-receipt.json",
    "rights.json",
    "recipe.json",
}
PNG_FILES = {"preview.png", "preview-portrait.png", "fallback.png"}
# Image-source recipes: the generated still and its generator record replace scene.json.
IMAGE_FIXED_FILES = (FIXED_FILES - {"scene.json"}) | {"media-source.json"}
IMAGE_FEATURE = "image-v1"
REQUIRED_PRESETS = {"low-power", "reduced-motion"}
MANIFEST_KEYS = {
    "format", "format_version", "id", "version", "name", "summary", "authors", "license",
    "license_files", "engine", "source", "assets", "settings", "capabilities", "tags",
    "preview", "fallback", "font", "provenance",
}
MANIFEST_REQUIRED = MANIFEST_KEYS - {"preview", "fallback", "font", "provenance"}
SCENE_1_0_KINDS = {
    "solid", "matrix-rain", "starfield", "waves", "noise-field", "cube-wireframe",
    "image-source", "video-source", "glyph-color", "pointer-force", "click-ripple",
    "window-avoid", "trails", "composite",
}
# Later reviewed extensions: kind -> (minimum scene version, required engine feature).
SCENE_EXTENSIONS = {
    "event-horizon": ((1, 1), "scene-event-horizon-v1"),
    "event-horizon-v2": ((1, 2), "scene-event-horizon-v2"),
}
SUPPORTED_SCENE_VERSIONS = {"1.0": (1, 0), "1.1": (1, 1), "1.2": (1, 2)}
EVENT_HORIZON_BOUNDS = {
    "speed": (0.0, 10.0),
    "inclination": (1.0, 30.0),
    "roll": (-20.0, 20.0),
    "horizon": (0.05, 0.4),
    "disk_extent": (1.5, 12.0),
    "brightness": (0.1, 2.0),
    "stars": (0.0, 1.0),
    "twinkle": (0.0, 1.0),
}
EVENT_HORIZON_V2_BOUNDS = {
    "speed": (0.0, 10.0),
    "inclination": (1.0, 30.0),
    "roll": (-20.0, 20.0),
    "horizon": (0.05, 0.4),
    "disk_inner": (6.0, 20.0),
    "disk_outer": (10.0, 60.0),
    "temperature": (1500.0, 30000.0),
    "beaming": (0.0, 1.0),
    "exposure": (0.1, 4.0),
    "stars": (0.0, 1.0),
    "twinkle": (0.0, 1.0),
}
EVENT_HORIZON_V2_ENUMS = {
    "spin": {"counterclockwise", "clockwise"},
    "quality": {"low", "standard", "high"},
}
# Draft-v1 registry parameters (``crates/ascii-package/schemas/scene-1.0.json`` at the pinned
# engine): kind -> {param: ("number"|"integer", minimum, maximum) | ("color",) | ("enum", {...}) |
# ("path",)}. Every node must carry exactly these keys within these bounds.
V1_NODE_PARAMS: dict[str, dict[str, tuple]] = {
    "solid": {"color": ("color",)},
    "matrix-rain": {"density": ("number", 0.0, 1.0), "speed": ("number", 0.0, 10.0),
                    "trail_cells": ("integer", 1, 200), "color": ("color",)},
    "starfield": {"count": ("integer", 1, 20000), "speed": ("number", 0.0, 10.0),
                  "depth": ("number", 0.1, 100.0), "color": ("color",)},
    "waves": {"amplitude": ("number", 0.0, 10.0), "frequency": ("number", 0.0, 20.0),
              "speed": ("number", 0.0, 10.0), "color": ("color",)},
    "noise-field": {"scale": ("number", 0.01, 100.0), "speed": ("number", 0.0, 10.0), "color": ("color",)},
    "cube-wireframe": {"speed": ("number", 0.0, 10.0), "scale": ("number", 0.05, 1.0), "color": ("color",)},
    "image-source": {"path": ("path",)},
    "video-source": {"path": ("path",)},
    "glyph-color": {"color": ("color",), "strength": ("number", 0.0, 1.0)},
    "pointer-force": {"mode": ("enum", {"attract", "repel"}), "radius_cells": ("number", 0.5, 100.0),
                      "strength": ("number", 0.0, 5.0)},
    "click-ripple": {"radius_cells": ("number", 1.0, 100.0), "duration_ms": ("integer", 50, 5000),
                     "strength": ("number", 0.0, 3.0)},
    "window-avoid": {"margin_cells": ("number", 0.0, 32.0), "strength": ("number", 0.0, 5.0)},
    "trails": {"decay": ("number", 0.0, 0.99)},
    "composite": {"mode": ("enum", {"over", "add", "multiply"}), "opacity": ("number", 0.0, 1.0)},
}
SOURCE_KINDS = {
    "solid", "matrix-rain", "starfield", "waves", "noise-field", "cube-wireframe", "image-source",
    "video-source", "event-horizon", "event-horizon-v2",
}
BINARY_KINDS = {"composite"}
# Optional feeds each reaction node consumes (scene-schema "Behavior without optional feeds").
REACTION_CAPABILITIES = {
    "pointer-force": {"pointer-position"},
    "click-ripple": {"pointer-buttons", "pointer-position"},
    "window-avoid": {"window-rectangles"},
}
# Parameters that must be zero for a generator to be motionless (reduced-motion presets).
MOTION_PARAMS = {
    "matrix-rain": ("speed",), "starfield": ("speed",), "waves": ("speed",), "noise-field": ("speed",),
    "cube-wireframe": ("speed",), "event-horizon": ("speed", "twinkle"),
    "event-horizon-v2": ("speed", "twinkle"),
}


# Stable intake rejection codes (LCOM-001). Each names what is wrong and the only remediation;
# none of them has a workaround such as renaming, encoding or relocating the offending input.
REJECTIONS = {
    "R-SLUG": "recipe slug must be lowercase kebab-case; rename the directory",
    "R-LAYOUT": "file is not part of the closed draft recipe layout; remove it",
    "R-PATH": "path is not portable (lowercase ASCII, '/', no dot segments, <= 240 chars); rename it",
    "R-EXECUTABLE": (
        "hidden scripts, binaries, plugins, shaders, WebAssembly and nested archives are never "
        "wallpaper data; remove the file (there is no supported way to ship code in a recipe)"
    ),
    "R-FONT": (
        "draft recipes use built-in engine fonts only; font files and non-built-in font.face values "
        "are rejected until an embedded font passes the reviewed redistribution path (LLEG-003)"
    ),
    "R-PRIVATE-PATH": (
        "creator-local or absolute paths leak private data and cannot resolve on other machines; "
        "use recipe-relative inventoried paths only"
    ),
    "R-REMOTE": (
        "remote URLs, loaders and plugins are not allowed in scene or preset data; fetched inputs "
        "need the digest-pinned LIB-004 resolver"
    ),
    "R-CODE-KEY": (
        "metadata cannot declare scripts, commands, install steps, plugins or shaders; remove the key"
    ),
    "R-PERMISSION": (
        "packages can never grant permissions or set privacy, network, autostart or output settings; "
        "only registered portable visual settings are allowed"
    ),
    "R-CAPABILITY": "draft recipes must not require platform capabilities; make them optional with a fallback",
    "R-RIGHTS": "the declared license is outside the compatible distribution policy (docs/license-policy.md)",
}
EXECUTABLE_SUFFIXES = {
    ".sh", ".bash", ".zsh", ".fish", ".ps1", ".psm1", ".psd1", ".bat", ".cmd", ".com", ".exe",
    ".scr", ".msi", ".dll", ".so", ".dylib", ".node", ".js", ".mjs", ".cjs", ".ts", ".py", ".pyc",
    ".rb", ".pl", ".lua", ".php", ".vbs", ".jar", ".class", ".wasm", ".wat", ".wgsl", ".glsl",
    ".hlsl", ".frag", ".vert", ".comp", ".spv", ".metal", ".zip", ".7z", ".rar", ".tar", ".gz",
    ".asciiwall", ".ascii-clip",
}
FONT_SUFFIXES = {".ttf", ".otf", ".ttc", ".woff", ".woff2", ".fon", ".fnt", ".pfb", ".bdf", ".pcf"}
EXECUTABLE_MAGIC = (b"#!", b"MZ", b"\x7fELF", b"\x00asm", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"PK\x03\x04")
FONT_MAGIC = (b"\x00\x01\x00\x00", b"OTTO", b"ttcf", b"wOFF", b"wOF2")
PRIVATE_PATH = re.compile(
    r"(?:^|[\s\"'(=])(?:[A-Za-z]:[\\/]|\\\\|file:/|~[\\/]|/home/|/Users/|/root/|/tmp/|/var/|/etc/|"
    r"%[A-Za-z_]+%|\$HOME\b|\$\{?USERPROFILE)",
    re.IGNORECASE,
)
REMOTE = re.compile(r"[a-z][a-z0-9+.-]*://", re.IGNORECASE)
CODE_KEYS = {
    "script", "scripts", "command", "commands", "exec", "execute", "shell", "run", "install",
    "preinstall", "postinstall", "dependencies", "plugin", "plugins", "shader", "shaders", "wasm",
    "import", "imports", "require", "eval", "hook", "hooks", "build",
}
PORTABLE_SETTING_PREFIXES = (
    "grid.", "font.", "charset.", "conversion.", "color.", "playback.", "scene.", "effects.",
    "interaction.", "transition.",
)


def reject(errors: list[str], where: str, code: str, detail: str) -> None:
    errors.append(f"{where}: [{code}] {detail}: {REJECTIONS[code]}")


def strict_json(path: Path, errors: list[str]) -> object | None:
    def no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    raw = path.read_bytes()
    if len(raw) > MAX_JSON_BYTES:
        errors.append(f"{rel(path)}: exceeds {MAX_JSON_BYTES} bytes")
        return None
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicates)
    except (UnicodeError, ValueError) as exc:
        errors.append(f"{rel(path)}: invalid strict UTF-8 JSON ({exc})")
        return None


def rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_license_policy():
    return load_script("check-license-policy.py")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def recipe_files(recipe: Path) -> list[str]:
    return sorted(
        path.relative_to(recipe).as_posix() for path in recipe.rglob("*") if path.is_file()
    )


def classify_disallowed(recipe: Path, name: str) -> str:
    suffix = Path(name).suffix.lower()
    try:
        with (recipe / name).open("rb") as handle:
            head = handle.read(8)
    except OSError:
        head = b""
    if suffix in EXECUTABLE_SUFFIXES or head.startswith(EXECUTABLE_MAGIC):
        return "R-EXECUTABLE"
    if suffix in FONT_SUFFIXES or head.startswith(FONT_MAGIC):
        return "R-FONT"
    return "R-LAYOUT"


def source_kind(recipe: Path) -> str:
    """``image`` when ``manifest-source.json`` declares an image source, otherwise ``scene``."""
    path = recipe / "manifest-source.json"
    manifest = strict_json(path, []) if path.is_file() else None
    source = manifest.get("source") if isinstance(manifest, dict) else None
    return "image" if isinstance(source, dict) and source.get("kind") == "image" else "scene"


def check_file_set(recipe: Path, files: list[str], errors: list[str], kind: str = "scene") -> None:
    fixed = IMAGE_FIXED_FILES if kind == "image" else FIXED_FILES
    for name in files:
        allowed = (
            name in fixed
            or (kind == "image" and name == f"assets/{recipe.name}.png")
            or name in PNG_FILES
            or re.fullmatch(r"presets/[a-z0-9]+(?:-[a-z0-9]+)*\.json", name)
            or re.fullmatch(r"licenses/[a-z0-9][a-z0-9.-]*\.txt", name)
        )
        if not allowed:
            reject(errors, rel(recipe / name), classify_disallowed(recipe, name), "unexpected file")
        if not PORTABLE.fullmatch(name) or len(name) > 240 or "/." in name or ".." in name:
            reject(errors, rel(recipe / name), "R-PATH", "path is not portable")
    for name in sorted(fixed | {"preview.png", "fallback.png"} | ({f"assets/{recipe.name}.png"} if kind == "image" else set())):
        if name not in files:
            errors.append(f"{rel(recipe)}: missing required {name}")
    presets = {name[len("presets/"):-len(".json")] for name in files if name.startswith("presets/")}
    for preset in sorted(REQUIRED_PRESETS - presets):
        errors.append(f"{rel(recipe)}: missing required presets/{preset}.json")


def scan_strings(value: object, where: str, errors: list[str], *, remote: bool, trail: str = "$") -> None:
    """Rejects creator-local paths, remote loaders and code-bearing keys anywhere in a document."""
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in CODE_KEYS:
                reject(errors, where, "R-CODE-KEY", f"{trail}.{key}")
            scan_strings(item, where, errors, remote=remote, trail=f"{trail}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            scan_strings(item, where, errors, remote=remote, trail=f"{trail}[{index}]")
    elif isinstance(value, str):
        if PRIVATE_PATH.search(value) or "\\" in value:
            reject(errors, where, "R-PRIVATE-PATH", f"{trail} = {value[:80]!r}")
        elif remote and REMOTE.search(value):
            reject(errors, where, "R-REMOTE", f"{trail} = {value[:80]!r}")


def check_scene(path: Path, declared_features: set[str], errors: list[str]) -> set[str]:
    """Checks one scene document; returns the optional capabilities its reaction nodes consume."""
    scene = strict_json(path, errors)
    if not isinstance(scene, dict):
        if scene is not None:
            errors.append(f"{rel(path)}: scene must be a JSON object")
        return set()
    scan_strings(scene, rel(path), errors, remote=True)
    allowed = {"scene_version", "seed", "nodes", "edges", "output", "controls"}
    if set(scene) - allowed or {"scene_version", "seed", "nodes", "edges", "output"} - set(scene):
        errors.append(f"{rel(path)}: scene keys must be {sorted(allowed)}")
        return set()
    version = SUPPORTED_SCENE_VERSIONS.get(scene["scene_version"])
    if version is None:
        errors.append(f"{rel(path)}: unsupported scene_version {scene['scene_version']!r}")
        return set()
    seed = scene["seed"]
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 0xFFFF_FFFF:
        errors.append(f"{rel(path)}: seed must be a u32 integer")
    nodes = scene["nodes"]
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 128:
        errors.append(f"{rel(path)}: nodes must hold 1..128 entries")
        return set()
    ids = [node.get("id") for node in nodes if isinstance(node, dict)]
    if len(ids) != len(nodes) or len(set(ids)) != len(ids):
        errors.append(f"{rel(path)}: node ids must be present and unique")
    for node_id in ids:
        if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
            errors.append(f"{rel(path)}: node id {node_id!r} must match ^[a-z][a-z0-9-]{{0,63}}$")
    if scene["output"] not in ids:
        errors.append(f"{rel(path)}: output must name a node")
    if not isinstance(scene["edges"], list) or len(scene["edges"]) > 256:
        errors.append(f"{rel(path)}: edges must hold at most 256 entries")
    elif len(ids) == len(nodes) and len(set(ids)) == len(ids):
        check_graph(path, nodes, scene["edges"], scene["output"], errors)
    consumed: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        kind = node.get("kind")
        if kind in SCENE_1_0_KINDS:
            check_v1_node(path, node, errors)
            consumed |= REACTION_CAPABILITIES.get(kind, set())
            continue
        if kind not in SCENE_EXTENSIONS:
            errors.append(f"{rel(path)}: unknown node kind {kind!r} fails closed")
            continue
        minimum, feature = SCENE_EXTENSIONS[kind]
        if version < minimum:
            errors.append(f"{rel(path)}: {kind} requires scene_version {minimum[0]}.{minimum[1]}")
        if feature not in declared_features:
            errors.append(f"{rel(path)}: {kind} requires engine feature {feature} in manifest-source.json")
        if kind == "event-horizon":
            check_event_horizon(path, node, errors)
        elif kind == "event-horizon-v2":
            check_event_horizon_v2(path, node, errors)
    return consumed


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def check_v1_node(path: Path, node: dict[str, object], errors: list[str]) -> None:
    """Exact registry parameters within the engine's bounds for one draft-v1 node."""
    kind = str(node.get("kind"))
    spec = V1_NODE_PARAMS[kind]
    params = node.get("params")
    if set(node) != {"id", "kind", "params"} or not isinstance(params, dict) or set(params) != set(spec):
        errors.append(f"{rel(path)}: {kind} node {node.get('id')!r} must carry exactly params {sorted(spec)}")
        return
    for name, rule in spec.items():
        value = params[name]
        where = f"{rel(path)}: {node.get('id')}.{name}"
        if rule[0] == "color":
            if not isinstance(value, str) or not COLOR.fullmatch(value):
                errors.append(f"{where} must be a lowercase #rrggbbaa color")
        elif rule[0] == "enum":
            if value not in rule[1]:
                errors.append(f"{where} must be one of {sorted(rule[1])}")
        elif rule[0] == "path":
            if not isinstance(value, str) or not PORTABLE.fullmatch(value) or ".." in value:
                errors.append(f"{where} must be a portable recipe-relative path")
        elif rule[0] == "integer":
            if not isinstance(value, int) or isinstance(value, bool) or not rule[1] <= value <= rule[2]:
                errors.append(f"{where} must be an integer in {rule[1]}..{rule[2]}")
        elif not _number(value) or not rule[1] <= value <= rule[2]:
            errors.append(f"{where} must be a number in {rule[1]}..{rule[2]}")


def check_graph(path: Path, nodes: list[object], edges: list[object], output: object, errors: list[str]) -> None:
    """v1 topology: known endpoints, exact slot arity, acyclic, every node reaching ``output``."""
    kinds = {node["id"]: node.get("kind") for node in nodes if isinstance(node, dict)}
    inputs: dict[str, dict[int, str]] = {node_id: {} for node_id in kinds}
    consumers: dict[str, set[str]] = {node_id: set() for node_id in kinds}
    for index, edge in enumerate(edges):
        at = f"{rel(path)}: edges[{index}]"
        if not isinstance(edge, dict) or set(edge) != {"from", "to", "slot"}:
            errors.append(f"{at} must hold exactly from, to and slot")
            continue
        source, target, slot = edge["from"], edge["to"], edge["slot"]
        if source not in kinds or target not in kinds:
            errors.append(f"{at} references an unknown node")
            continue
        if not isinstance(slot, int) or isinstance(slot, bool) or slot not in (0, 1):
            errors.append(f"{at} slot must be 0 or 1")
            continue
        if slot in inputs[target]:
            errors.append(f"{at} fills slot {slot} of {target} twice")
            continue
        inputs[target][slot] = source
        consumers[source].add(target)
    for node_id, kind in kinds.items():
        expected = set() if kind in SOURCE_KINDS else {0, 1} if kind in BINARY_KINDS else {0}
        if set(inputs[node_id]) != expected:
            errors.append(f"{rel(path)}: {kind} node {node_id!r} needs input slots {sorted(expected)}, "
                          f"has {sorted(inputs[node_id])}")
    # Kahn's algorithm: any node left over sits on a cycle.
    remaining = {node_id: len(slots) for node_id, slots in inputs.items()}
    ready = [node_id for node_id, count in remaining.items() if count == 0]
    ordered = 0
    while ready:
        current = ready.pop()
        ordered += 1
        for target in consumers[current]:
            remaining[target] -= sum(1 for source in inputs[target].values() if source == current)
            if remaining[target] == 0:
                ready.append(target)
    if ordered != len(kinds):
        errors.append(f"{rel(path)}: the scene graph has a cycle")
        return
    reaching = {output} if output in kinds else set()
    frontier = list(reaching)
    while frontier:
        for source in inputs[frontier.pop()].values():
            if source not in reaching:
                reaching.add(source)
                frontier.append(source)
    for node_id in sorted(set(kinds) - reaching):
        errors.append(f"{rel(path)}: node {node_id!r} does not contribute to output")


def motion_errors(path: Path) -> list[str]:
    """Generators that still move in a scene that must be motionless (reduced-motion presets)."""
    scene = strict_json(path, [])
    found = []
    for node in scene.get("nodes", []) if isinstance(scene, dict) else []:
        if not isinstance(node, dict) or not isinstance(node.get("params"), dict):
            continue
        if node.get("kind") in REACTION_CAPABILITIES:
            found.append(f"{rel(path)}: reduced-motion presets are motionless; reaction node {node.get('id')!r} "
                         f"({node.get('kind')}) animates content and must be removed")
        for name in MOTION_PARAMS.get(str(node.get("kind")), ()):
            if node["params"].get(name) != 0:
                found.append(f"{rel(path)}: reduced-motion presets are motionless; {node.get('id')}.{name} must be 0")
    return found


def check_event_horizon(path: Path, node: dict[str, object], errors: list[str]) -> None:
    params = node.get("params")
    expected = set(EVENT_HORIZON_BOUNDS) | {"core_color", "rim_color"}
    if set(node) != {"id", "kind", "params"} or not isinstance(params, dict) or set(params) != expected:
        errors.append(f"{rel(path)}: event-horizon node must carry exactly {sorted(expected)}")
        return
    for name, (minimum, maximum) in EVENT_HORIZON_BOUNDS.items():
        value = params[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
            errors.append(f"{rel(path)}: {name} must be a number in {minimum}..{maximum}")
    for name in ("core_color", "rim_color"):
        if not isinstance(params[name], str) or not COLOR.fullmatch(params[name]):
            errors.append(f"{rel(path)}: {name} must be #rrggbbaa")


def check_event_horizon_v2(path: Path, node: dict[str, object], errors: list[str]) -> None:
    params = node.get("params")
    expected = set(EVENT_HORIZON_V2_BOUNDS) | set(EVENT_HORIZON_V2_ENUMS)
    if set(node) != {"id", "kind", "params"} or not isinstance(params, dict) or set(params) != expected:
        errors.append(f"{rel(path)}: event-horizon-v2 node must carry exactly {sorted(expected)}")
        return
    numbers_ok = True
    for name, (minimum, maximum) in EVENT_HORIZON_V2_BOUNDS.items():
        value = params[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
            errors.append(f"{rel(path)}: {name} must be a number in {minimum}..{maximum}")
            numbers_ok = False
    for name, allowed in EVENT_HORIZON_V2_ENUMS.items():
        if params[name] not in allowed:
            errors.append(f"{rel(path)}: {name} must be one of {sorted(allowed)}")
    # Cross-field rule the engine also enforces: the disk spans at least 4 gravitational radii.
    if numbers_ok and params["disk_outer"] < params["disk_inner"] + 4:
        errors.append(f"{rel(path)}: disk_outer must be at least disk_inner + 4")


def png_scanline_sha256(raw: bytes, path: Path, errors: list[str]) -> str | None:
    """Walks CRC-checked chunks and hashes the decoded (still filtered) IDAT scanlines."""
    pos, idat = 8, bytearray()
    width, height = struct.unpack(">II", raw[16:24])
    bit_depth, color_type = raw[24], raw[25]
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
    if bit_depth != 8 or channels is None or raw[28] != 0:
        errors.append(f"{rel(path)}: previews must be non-interlaced 8-bit grey/RGB/RGBA PNG")
        return None
    while pos + 12 <= len(raw):
        (length,) = struct.unpack(">I", raw[pos:pos + 4])
        kind, data = raw[pos + 4:pos + 8], raw[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", raw[pos + 8 + length:pos + 12 + length])
        if len(data) != length or zlib.crc32(kind + data) != crc:
            errors.append(f"{rel(path)}: corrupt PNG chunk {kind!r}")
            return None
        if kind == b"IDAT":
            idat += data
        pos += 12 + length
    expected = height * (1 + width * channels)
    try:
        decoder = zlib.decompressobj()
        scanlines = decoder.decompress(bytes(idat), expected + 1)
    except zlib.error as exc:
        errors.append(f"{rel(path)}: PNG image data does not inflate ({exc})")
        return None
    if len(scanlines) != expected or decoder.unconsumed_tail:
        errors.append(f"{rel(path)}: PNG image data is not exactly {width}x{height}")
        return None
    return hashlib.sha256(scanlines).hexdigest()


def check_png(path: Path, errors: list[str]) -> tuple[int, int, str | None] | None:
    raw = path.read_bytes()
    if len(raw) > MAX_PREVIEW_BYTES:
        errors.append(f"{rel(path)}: preview exceeds {MAX_PREVIEW_BYTES} bytes")
    if raw[:8] != PNG_SIGNATURE or raw[12:16] != b"IHDR" or not raw.endswith(b"IEND\xaeB`\x82"):
        errors.append(f"{rel(path)}: not a complete PNG file")
        return None
    width, height = struct.unpack(">II", raw[16:24])
    if not width or not height or width * height > MAX_PREVIEW_PIXELS:
        errors.append(f"{rel(path)}: preview dimensions {width}x{height} out of bounds")
        return None
    return width, height, png_scanline_sha256(raw, path, errors)


def check_manifest(recipe: Path, files: list[str], errors: list[str]) -> set[str]:
    manifest = strict_json(recipe / "manifest-source.json", errors)
    where = rel(recipe / "manifest-source.json")
    if not isinstance(manifest, dict):
        return set()
    scan_strings(manifest, where, errors, remote=False)
    unknown = set(manifest) - MANIFEST_KEYS
    missing = MANIFEST_REQUIRED - set(manifest)
    if unknown or missing:
        errors.append(f"{where}: unknown keys {sorted(unknown)}, missing keys {sorted(missing)}")
        return set()
    if manifest["format"] != "asciiwall" or manifest["format_version"] != "1.0":
        errors.append(f"{where}: format must be asciiwall 1.0")
    if not str(manifest["id"]).endswith("." + recipe.name):
        errors.append(f"{where}: id must end with the recipe slug")
    features = set(manifest.get("engine", {}).get("features_required", []))
    source = manifest["source"]
    image = isinstance(source, dict) and source.get("kind") == "image"
    if image:
        if source != {"kind": "image", "path": f"assets/{recipe.name}.png"}:
            errors.append(f"{where}: an image recipe's source is assets/{recipe.name}.png")
        if features != {IMAGE_FEATURE}:
            errors.append(f"{where}: an image recipe requires exactly engine feature {IMAGE_FEATURE}")
    elif source != {"kind": "scene", "path": "scene.json"}:
        errors.append(f"{where}: draft recipes support source scene.json or an image source")
    declared: set[str] = set()
    for asset in manifest["assets"]:
        if not isinstance(asset, dict):
            errors.append(f"{where}: asset entries must be objects")
            continue
        if "sha256" in asset or "size" in asset:
            errors.append(f"{where}: {asset.get('path')}: computed sha256/size belong to the packer, not the recipe")
        path = asset.get("path")
        if path not in files and path not in locked_paths(recipe):
            errors.append(f"{where}: declared asset {path!r} does not exist and is not a locked fetched input")
        if asset.get("license") != manifest["license"]:
            errors.append(f"{where}: {path}: asset license must match the recipe license")
        declared.add(str(path))
    for path in files:
        if path in PNG_FILES or path.startswith(("licenses/", "assets/")) or path == "scene.json":
            if path not in declared:
                errors.append(f"{where}: {path} must be declared as an asset")
    if image:
        types = {asset.get("path"): asset.get("media_type") for asset in manifest["assets"] if isinstance(asset, dict)}
        if types.get(source.get("path")) != "image/png":
            errors.append(f"{where}: the image source must be a declared image/png asset")
    for path in manifest["license_files"]:
        if path not in declared:
            errors.append(f"{where}: license file {path} must be declared as an asset")
    for key in ("preview", "fallback"):
        if key in manifest and manifest[key].get("path") not in declared:
            errors.append(f"{where}: {key} path must be a declared asset")
    capabilities = manifest["capabilities"]
    if not isinstance(capabilities, dict) or capabilities.get("required"):
        reject(errors, where, "R-CAPABILITY", "capabilities.required is not empty")
    settings = manifest["settings"]
    if not isinstance(settings, dict):
        errors.append(f"{where}: settings must be an object")
    else:
        for key, value in settings.items():
            if not str(key).startswith(PORTABLE_SETTING_PREFIXES):
                reject(errors, where, "R-PERMISSION", f"setting {key!r}")
            elif key == "font.face" and not (isinstance(value, str) and value.startswith("builtin-")):
                reject(errors, where, "R-FONT", f"font.face = {value!r}")
    if "font" in manifest:
        reject(errors, where, "R-FONT", "manifest declares a package font")
    outcome = load_license_policy().evaluate(
        {
            "asset": "manifest-source.json",
            "origin": "original",
            "license": manifest["license"],
            "evidence": {
                "author_declaration": bool(manifest["authors"]),
                "license_file": (manifest["license_files"] or [None])[0],
            },
        }
    )
    if outcome.outcome != "accept":
        reject(errors, where, "R-RIGHTS", f"license {manifest['license']!r} -> {outcome.outcome} {outcome.reasons}")
    return features


def check_lock(recipe: Path, errors: list[str]) -> set[str]:
    """LIB-004 lock checks without network access; returns the locked (fetched) asset paths."""
    resolver = load_script("resolve-assets.py")
    try:
        records = resolver.parse_lock(recipe, resolver.load_policy())
        resolver.check_rights(recipe, records)
    except resolver.ResolveError as exc:
        errors.append(f"{rel(recipe / 'assets.lock.json')}: {exc}")
        return set()
    return {record.path for record in records}


def locked_paths(recipe: Path) -> set[str]:
    lock = strict_json(recipe / "assets.lock.json", [])
    if not isinstance(lock, dict) or not isinstance(lock.get("fetched"), list):
        return set()
    return {item.get("path") for item in lock["fetched"] if isinstance(item, dict) and isinstance(item.get("path"), str)}


def check_attribution(recipe: Path, files: list[str], errors: list[str]) -> None:
    text = (recipe / "attribution.md").read_text(encoding="utf-8")
    for line_no, line in enumerate(text.splitlines(), 1):
        if PRIVATE_PATH.search(line):
            reject(errors, f"{rel(recipe / 'attribution.md')}:{line_no}", "R-PRIVATE-PATH", "local path in attribution")
    for path in files:
        if path not in {"attribution.md", "engine-receipt.json"} and f"`{path}`" not in text:
            errors.append(f"{rel(recipe / 'attribution.md')}: does not name `{path}`")


def check_receipt(recipe: Path, files: list[str], errors: list[str]) -> None:
    where = rel(recipe / "engine-receipt.json")
    receipt = strict_json(recipe / "engine-receipt.json", errors)
    if not isinstance(receipt, dict):
        return
    if receipt.get("receipt_version") != 1 or receipt.get("kind") != "draft-recipe-engine-validation":
        errors.append(f"{where}: unsupported receipt kind or version")
        return
    engine = receipt.get("engine", {})
    if engine.get("repository") != "Astraive/asciiwall" or not COMMIT.fullmatch(str(engine.get("commit"))):
        errors.append(f"{where}: engine must pin an Astraive/asciiwall 40-hex commit")
    if receipt.get("validation", {}).get("result") != "pass":
        errors.append(f"{where}: engine validation result must be pass")
    recorded = {entry.get("path"): entry for entry in receipt.get("files", []) if isinstance(entry, dict)}
    expected = [path for path in files if path != "engine-receipt.json"]
    if sorted(recorded) != expected:
        errors.append(
            f"{where}: receipt covers {sorted(map(str, recorded))} but the recipe holds {expected}"
        )
    for path in expected:
        entry = recorded.get(path)
        if entry is None:
            continue
        target = recipe / path
        if entry.get("sha256") != sha256(target) or entry.get("size") != target.stat().st_size:
            errors.append(f"{where}: {path} bytes differ from the engine-validated bytes")
    for preview in receipt.get("previews", []):
        path = preview.get("path")
        if path not in PNG_FILES or path not in files:
            errors.append(f"{where}: preview record names unknown file {path!r}")
            continue
        decoded = check_png(recipe / path, errors)
        if decoded is None:
            continue
        width, height, scanlines = decoded
        if [preview.get("width"), preview.get("height")] != [width, height]:
            errors.append(f"{where}: {path} dimensions differ from the receipt")
        if scanlines is None or preview.get("scanline_sha256") != scanlines:
            errors.append(f"{where}: {path} pixels differ from the engine-rendered image")
    if {p.get("path") for p in receipt.get("previews", [])} != {f for f in files if f in PNG_FILES}:
        errors.append(f"{where}: every PNG must have a preview record")


PRESET_ROLES = {"quality", "alternate", "low-power", "reduced-motion"}
PRESET_KEYS = {"id", "role", "scene", "settings", "capabilities", "fallback", "validated_by"}
PREVIEW_KEYS = {"path", "layout", "scene", "columns", "rows", "step", "simulation_hz", "seed", "network", "optional_feeds"}
MEASUREMENT_KEYS = {
    "machine", "os_build", "cpu", "gpu", "gpu_driver", "engine_commit", "preset", "layout", "columns", "rows",
    "fps", "cpu_percent", "memory_mib", "gpu_percent", "idle_redraw", "measured_at", "procedure",
}
LOW_POWER_MAX_FPS = 10
FEATURED_MAX_FPS = 30
CAPABILITY_NAMES = {"pointer-position", "pointer-buttons", "window-rectangles", "window-state", "local-clock"}


def _setting_errors(settings: object, where: str, errors: list[str]) -> None:
    if not isinstance(settings, dict) or not settings:
        errors.append(f"{where}: settings must be a non-empty object of concrete portable settings")
        return
    for key, value in settings.items():
        if not str(key).startswith(PORTABLE_SETTING_PREFIXES):
            reject(errors, where, "R-PERMISSION", f"setting {key!r}")
        elif not isinstance(value, (int, float, str, bool)) or isinstance(value, float) and value != value:
            errors.append(f"{where}: setting {key!r} must be a concrete scalar value")
        elif key == "font.face" and not (isinstance(value, str) and value.startswith("builtin-")):
            reject(errors, where, "R-FONT", f"font.face = {value!r}")


def check_recipe_metadata(recipe: Path, files: list[str], errors: list[str]) -> None:
    """AST-037: presets with concrete portable settings, fallbacks, capabilities and evidence; reproducible
    preview parameters; measured (never invented) resource observations."""
    where = rel(recipe / "recipe.json")
    meta = strict_json(recipe / "recipe.json", errors)
    manifest = strict_json(recipe / "manifest-source.json", [])
    receipt = strict_json(recipe / "engine-receipt.json", [])
    if not isinstance(meta, dict) or not isinstance(manifest, dict) or not isinstance(receipt, dict):
        if not isinstance(meta, dict):
            errors.append(f"{where}: must be a JSON object")
        return
    scan_strings(meta, where, errors, remote=False)
    expected = {"recipe_version", "featured_candidate", "presets", "previews", "resource_observations"}
    if set(meta) != expected or meta["recipe_version"] != 1 or not isinstance(meta["featured_candidate"], bool):
        errors.append(f"{where}: must hold exactly {sorted(expected)} with recipe_version 1")
        return
    featured = meta["featured_candidate"]
    declared_caps = manifest.get("capabilities", {})
    allowed_caps = set(declared_caps.get("required", [])) | set(declared_caps.get("optional", []))
    validated = receipt.get("validation", {})
    validated_presets = validated.get("presets", {}) if isinstance(validated.get("presets"), dict) else {}
    presets = meta["presets"]
    if not isinstance(presets, list) or not presets:
        errors.append(f"{where}: presets must be a non-empty list")
        return
    scenes_described: set[str] = set()
    roles: dict[str, list[str]] = {}
    ids: set[str] = set()
    for index, preset in enumerate(presets):
        at = f"{where} presets[{index}]"
        if not isinstance(preset, dict) or set(preset) != PRESET_KEYS:
            errors.append(f"{at}: must hold exactly {sorted(PRESET_KEYS)}")
            continue
        if not isinstance(preset["id"], str) or not SLUG.fullmatch(preset["id"]) or preset["id"] in ids:
            errors.append(f"{at}: id must be a unique kebab-case name")
        ids.add(str(preset["id"]))
        if preset["role"] not in PRESET_ROLES:
            errors.append(f"{at}: role must be one of {sorted(PRESET_ROLES)}, not a generic quality label")
            continue
        roles.setdefault(preset["role"], []).append(str(preset["id"]))
        scene = preset["scene"]
        if scene not in files or not (scene == "scene.json" or str(scene).startswith("presets/")):
            errors.append(f"{at}: scene {scene!r} must be scene.json or a committed presets/*.json")
        scenes_described.add(str(scene))
        _setting_errors(preset["settings"], at, errors)
        settings = preset["settings"] if isinstance(preset["settings"], dict) else {}
        caps = preset["capabilities"]
        if not isinstance(caps, dict) or set(caps) != {"required", "optional"} or \
                not all(isinstance(caps[k], list) and set(caps[k]) <= CAPABILITY_NAMES for k in caps):
            errors.append(f"{at}: capabilities must be {{required: [...], optional: [...]}} of known capability names")
        else:
            if set(caps["required"]) & set(caps["optional"]):
                errors.append(f"{at}: a capability cannot be both required and optional")
            if not set(caps["required"]) | set(caps["optional"]) <= allowed_caps:
                errors.append(f"{at}: capabilities must be declared by manifest-source.json")
            if caps["required"]:
                reject(errors, at, "R-CAPABILITY", "a preset requires a platform capability")
        fallback = preset["fallback"]
        if fallback not in files or fallback not in PNG_FILES:
            errors.append(f"{at}: fallback must be a committed static PNG ({sorted(PNG_FILES)})")
        evidence = preset["validated_by"]
        if evidence != "engine-receipt.json":
            errors.append(f"{at}: validated_by must be engine-receipt.json")
        elif scene == "scene.json":
            if validated.get("result") != "pass":
                errors.append(f"{at}: the receipt has no passing validation for scene.json")
        elif not any(str(line).startswith("PASS ") for line in validated_presets.get(scene, [])):
            errors.append(f"{at}: the receipt has no passing engine validation for {scene}")
        fps = settings.get("playback.fps")
        if preset["role"] == "low-power" and not (isinstance(fps, int) and 1 <= fps <= LOW_POWER_MAX_FPS):
            errors.append(f"{at}: low-power presets set playback.fps to 1..{LOW_POWER_MAX_FPS}")
        if preset["role"] == "reduced-motion":
            fallback_decl = manifest.get("fallback", {})
            if not isinstance(fallback_decl, dict) or fallback_decl.get("path") != fallback:
                errors.append(f"{at}: the reduced-motion fallback must be the manifest's static fallback")
        if featured and isinstance(fps, int) and fps > FEATURED_MAX_FPS:
            errors.append(f"{at}: featured candidates keep restrained defaults (playback.fps <= {FEATURED_MAX_FPS})")
    for role in ("quality", "low-power", "reduced-motion"):
        if role not in roles:
            errors.append(f"{where}: needs a {role} preset")
    if len(roles.get("quality", [])) > 1:
        errors.append(f"{where}: exactly one quality (default) preset")
    for name in files:
        if (name == "scene.json" or name.startswith("presets/")) and name not in scenes_described:
            errors.append(f"{where}: {name} has no preset description")
    for role, scene_name in (("low-power", "presets/low-power.json"), ("reduced-motion", "presets/reduced-motion.json")):
        if not any(p.get("role") == role and p.get("scene") == scene_name for p in presets if isinstance(p, dict)):
            errors.append(f"{where}: the {role} preset must use {scene_name}")
    quality = [p for p in presets if isinstance(p, dict) and p.get("role") == "quality"]
    if quality and quality[0].get("scene") != "scene.json":
        errors.append(f"{where}: the quality preset is the default scene.json")
    if quality and isinstance(manifest.get("settings"), dict) and quality[0].get("settings") != manifest["settings"]:
        errors.append(f"{where}: the quality preset settings must equal the manifest's default settings")

    previews = meta["previews"]
    receipt_previews = {p.get("path"): p for p in receipt.get("previews", []) if isinstance(p, dict)}
    if not isinstance(previews, list):
        errors.append(f"{where}: previews must be a list")
        previews = []
    described = set()
    for index, preview in enumerate(previews):
        at = f"{where} previews[{index}]"
        if not isinstance(preview, dict) or set(preview) != PREVIEW_KEYS:
            errors.append(f"{at}: must hold exactly {sorted(PREVIEW_KEYS)}")
            continue
        described.add(preview["path"])
        record = receipt_previews.get(preview["path"])
        if record is None:
            errors.append(f"{at}: {preview['path']!r} has no engine receipt preview record")
            continue
        for key in ("layout", "scene", "columns", "rows", "step", "simulation_hz"):
            if preview[key] != record.get(key) and not (key == "scene" and str(record.get(key, "")).endswith(str(preview[key]))):
                errors.append(f"{at}: {key} {preview[key]!r} differs from the receipt ({record.get(key)!r})")
        scene_doc = strict_json(recipe / str(preview["scene"]), []) if preview["scene"] in files else None
        if not isinstance(scene_doc, dict) or scene_doc.get("seed") != preview["seed"]:
            errors.append(f"{at}: seed must equal the rendered scene's seed")
        if preview["network"] is not False or preview["optional_feeds"] is not False:
            errors.append(f"{at}: static previews bake with network and optional feeds off")
        if preview["layout"] not in {"wide", "portrait"}:
            errors.append(f"{at}: layout must be wide or portrait")
    if described != set(receipt_previews):
        errors.append(f"{where}: previews must describe every receipt preview ({sorted(receipt_previews)})")
    layouts = {p.get("layout") for p in previews if isinstance(p, dict) and p.get("path") != "fallback.png"}
    if featured and not {"wide", "portrait"} <= layouts:
        errors.append(f"{where}: featured candidates need wide and portrait previews")

    check_observations(meta, ids, where, errors)


def check_observations(meta: dict, ids: set[str], where: str, errors: list[str]) -> None:
    """Measured resource observations are real records for known presets, never invented numbers."""
    observations = meta["resource_observations"]
    if not isinstance(observations, dict) or observations.get("status") not in {"unmeasured", "measured"}:
        errors.append(f"{where}: resource_observations.status must be unmeasured or measured")
    elif observations["status"] == "unmeasured":
        if set(observations) != {"status", "reason"} or not str(observations.get("reason", "")).strip():
            errors.append(f"{where}: unmeasured observations carry only a reason (never invented numbers)")
    else:
        records = observations.get("measurements")
        if set(observations) != {"status", "measurements"} or not isinstance(records, list) or not records:
            errors.append(f"{where}: measured observations list real measurements")
        else:
            for index, record in enumerate(records):
                if not isinstance(record, dict) or set(record) != MEASUREMENT_KEYS:
                    errors.append(f"{where}: measurements[{index}] must hold exactly {sorted(MEASUREMENT_KEYS)}")
                elif not COMMIT.fullmatch(str(record["engine_commit"])) or record["preset"] not in ids:
                    errors.append(f"{where}: measurements[{index}] needs a 40-hex engine commit and a known preset")


IMAGE_PRESET_KEYS = {"id", "role", "preset", "settings", "capabilities", "fallback", "validated_by"}
IMAGE_PREVIEW_KEYS = {"path", "layout", "preset", "fit", "columns", "rows", "network", "optional_feeds"}
IMAGE_PRESET_DOCUMENT_KEYS = {"preset_version", "source", "settings"}
IMAGE_PRESET_FILES = {"low-power": "presets/low-power.json", "reduced-motion": "presets/reduced-motion.json"}
PREVIEW_GRIDS = {"wide": (200, 56), "portrait": (68, 120)}


def check_media_source(recipe: Path, files: list[str], errors: list[str]) -> None:
    """The generated still matches its ``media-source.json`` generator record (AST-021..AST-023).

    Regenerating the pixels is ``generate-still-media.py check`` (run by the repository gate and
    the unit suite); here the record's shape and recorded output digest must name the committed
    bytes, so a hand-edited or swapped image is rejected without executing the generator."""
    where = rel(recipe / "media-source.json")
    media = load_script("generate-still-media.py")
    try:
        record = media.load_record(recipe)
    except media.MediaError as exc:
        errors.append(f"{where}: {exc}")
        return
    scan_strings(record, where, errors, remote=True)
    asset = recipe / record["asset"]
    output = record["output"] if isinstance(record["output"], dict) else {}
    if set(output) != {"pixels_sha256", "sha256", "size"}:
        errors.append(f"{where}: output must record pixels_sha256, sha256 and size")
    elif record["asset"] not in files or output["sha256"] != sha256(asset) or output["size"] != asset.stat().st_size:
        errors.append(f"{where}: {record['asset']} bytes differ from the generator record")
    if not isinstance(record["encoder"], dict) or set(record["encoder"]) != {"format", "zlib", "level"}:
        errors.append(f"{where}: encoder must record format, zlib and level")
    if not isinstance(record["method"], str) or len(record["method"].strip()) < 40:
        errors.append(f"{where}: method must describe how the original image is generated")
    decoded = check_png(asset, errors) if asset.is_file() else None
    if decoded is not None and decoded[:2] != (record["width"], record["height"]):
        errors.append(f"{where}: {record['asset']} is not {record['width']}x{record['height']}")


def _image_preset_settings(recipe: Path, path: str, errors: list[str]) -> object:
    """Settings of a preset document (``presets/*.json``) for an image recipe."""
    where = rel(recipe / path)
    document = strict_json(recipe / path, errors)
    if not isinstance(document, dict) or set(document) != IMAGE_PRESET_DOCUMENT_KEYS or document.get("preset_version") != 1:
        errors.append(f"{where}: an image preset holds exactly {sorted(IMAGE_PRESET_DOCUMENT_KEYS)} with preset_version 1")
        return None
    scan_strings(document, where, errors, remote=True)
    if document["source"] != f"assets/{recipe.name}.png":
        errors.append(f"{where}: source must be the recipe's image assets/{recipe.name}.png")
    return document["settings"]


def check_image_metadata(recipe: Path, files: list[str], errors: list[str]) -> None:
    """``recipe.json`` for an image recipe: settings presets the still harness maps exactly, previews
    bound to the receipt and the harness digest, and measured (never invented) observations."""
    where = rel(recipe / "recipe.json")
    meta = strict_json(recipe / "recipe.json", errors)
    manifest = strict_json(recipe / "manifest-source.json", [])
    receipt = strict_json(recipe / "engine-receipt.json", [])
    if not isinstance(meta, dict) or not isinstance(manifest, dict) or not isinstance(receipt, dict):
        if not isinstance(meta, dict):
            errors.append(f"{where}: must be a JSON object")
        return
    scan_strings(meta, where, errors, remote=False)
    expected = {"recipe_version", "featured_candidate", "presets", "previews", "resource_observations"}
    if set(meta) != expected or meta["recipe_version"] != 1 or not isinstance(meta["featured_candidate"], bool):
        errors.append(f"{where}: must hold exactly {sorted(expected)} with recipe_version 1")
        return
    harness = load_script("still-harness.py")
    engine = receipt.get("engine", {}) if isinstance(receipt.get("engine"), dict) else {}
    if engine.get("harness_sha256") != harness.harness_sha256():
        errors.append(f"{rel(recipe / 'engine-receipt.json')}: harness_sha256 is not the committed "
                      "scripts/engine-harness/still_preview.rs; regenerate the receipt")
    validation = receipt.get("validation", {}) if isinstance(receipt.get("validation"), dict) else {}
    validated_presets = validation.get("presets", {}) if isinstance(validation.get("presets"), dict) else {}
    presets = meta["presets"]
    if not isinstance(presets, list) or not presets:
        errors.append(f"{where}: presets must be a non-empty list")
        return
    ids: set[str] = set()
    roles: dict[str, list[dict]] = {}
    settings_by_preset: dict[str, dict] = {}
    for index, preset in enumerate(presets):
        at = f"{where} presets[{index}]"
        if not isinstance(preset, dict) or set(preset) != IMAGE_PRESET_KEYS:
            errors.append(f"{at}: must hold exactly {sorted(IMAGE_PRESET_KEYS)}")
            continue
        if not isinstance(preset["id"], str) or not SLUG.fullmatch(preset["id"]) or preset["id"] in ids:
            errors.append(f"{at}: id must be a unique kebab-case name")
        ids.add(str(preset["id"]))
        role = preset["role"]
        if role not in PRESET_ROLES - {"alternate"}:
            errors.append(f"{at}: role must be quality, low-power or reduced-motion")
            continue
        roles.setdefault(role, []).append(preset)
        _setting_errors(preset["settings"], at, errors)
        settings = preset["settings"] if isinstance(preset["settings"], dict) else {}
        settings_by_preset[str(preset["id"])] = settings
        path = preset["preset"]
        if role == "quality":
            if path != "manifest-source.json" or settings != manifest.get("settings"):
                errors.append(f"{at}: the quality preset is manifest-source.json with the manifest's default settings")
        elif path != IMAGE_PRESET_FILES[role] or path not in files:
            errors.append(f"{at}: the {role} preset is {IMAGE_PRESET_FILES[role]}")
        elif _image_preset_settings(recipe, path, errors) != settings:
            errors.append(f"{at}: settings must equal {path}")
        try:
            harness.flags(settings)
        except harness.HarnessError as exc:
            errors.append(f"{at}: the pinned-engine still harness cannot render it exactly: {exc}")
        if preset["capabilities"] != {"required": [], "optional": []}:
            errors.append(f"{at}: a still image consumes no capability")
        if preset["fallback"] != "fallback.png" or (manifest.get("fallback") or {}).get("path") != "fallback.png":
            errors.append(f"{at}: fallback must be the manifest's static fallback.png")
        if preset["validated_by"] != "engine-receipt.json":
            errors.append(f"{at}: validated_by must be engine-receipt.json")
        elif path == "manifest-source.json":
            if validation.get("result") != "pass":
                errors.append(f"{at}: the receipt has no passing pinned-engine validation for the recipe")
        elif not any(str(line).startswith("PASS ") for line in validated_presets.get(path, [])):
            errors.append(f"{at}: the receipt has no passing pinned-engine validation for {path}")
        fps = settings.get("playback.fps")
        if role == "low-power" and not (isinstance(fps, int) and 1 <= fps <= LOW_POWER_MAX_FPS):
            errors.append(f"{at}: low-power presets set playback.fps to 1..{LOW_POWER_MAX_FPS}")
        if role == "reduced-motion" and fps != 1:
            errors.append(f"{at}: a reduced-motion still presents at playback.fps 1")
    for role in ("quality", "low-power", "reduced-motion"):
        if len(roles.get(role, [])) != 1:
            errors.append(f"{where}: needs exactly one {role} preset")
    for name in files:
        if name.startswith("presets/") and name not in IMAGE_PRESET_FILES.values():
            errors.append(f"{where}: {name} has no preset description")

    previews = meta["previews"] if isinstance(meta["previews"], list) else []
    receipt_previews = {p.get("path"): p for p in receipt.get("previews", []) if isinstance(p, dict)}
    described = set()
    for index, preview in enumerate(previews):
        at = f"{where} previews[{index}]"
        if not isinstance(preview, dict) or set(preview) != IMAGE_PREVIEW_KEYS:
            errors.append(f"{at}: must hold exactly {sorted(IMAGE_PREVIEW_KEYS)}")
            continue
        described.add(preview["path"])
        if PREVIEW_GRIDS.get(preview["layout"]) != (preview["columns"], preview["rows"]):
            errors.append(f"{at}: layout must be wide (200x56) or portrait (68x120)")
        if preview["preset"] not in settings_by_preset:
            errors.append(f"{at}: preset {preview['preset']!r} is not a recipe preset")
        if preview["fit"] not in {"contain", "cover", "stretch"}:
            errors.append(f"{at}: fit must be contain, cover or stretch")
        if preview["network"] is not False or preview["optional_feeds"] is not False:
            errors.append(f"{at}: static previews render with network and optional feeds off")
        record = receipt_previews.get(preview["path"])
        if record is None:
            errors.append(f"{at}: {preview['path']!r} has no engine receipt preview record")
            continue
        for key in ("layout", "preset", "fit", "columns", "rows"):
            if preview[key] != record.get(key):
                errors.append(f"{at}: {key} {preview[key]!r} differs from the receipt ({record.get(key)!r})")
        settings = settings_by_preset.get(str(preview["preset"]))
        if settings is not None:
            try:
                expected_command = harness.command_text(f"wallpapers/{recipe.name}/assets/{recipe.name}.png",
                                                        preview["layout"], harness.flags(settings, preview["fit"]))
            except harness.HarnessError:
                expected_command = None
            if expected_command is not None and record.get("command") != expected_command:
                errors.append(f"{at}: the receipt command does not render these settings; regenerate the receipt")
    if described != set(receipt_previews) or described != {f for f in files if f in PNG_FILES}:
        errors.append(f"{where}: previews must describe every receipt preview and committed PNG")
    layouts = {p.get("layout") for p in previews if isinstance(p, dict) and p.get("path") != "fallback.png"}
    if not {"wide", "portrait"} <= layouts:
        errors.append(f"{where}: an image recipe ships wide and portrait previews")
    check_observations(meta, ids, where, errors)


def check_capabilities(recipe: Path, consumed: dict[str, set[str]], errors: list[str]) -> None:
    """Reaction feeds are optional, declared, and never declared without a consumer."""
    manifest = strict_json(recipe / "manifest-source.json", [])
    meta = strict_json(recipe / "recipe.json", [])
    if not isinstance(manifest, dict) or not isinstance(manifest.get("capabilities"), dict):
        return
    where = rel(recipe / "manifest-source.json")
    optional = set(manifest["capabilities"].get("optional", []))
    used = set().union(*consumed.values()) if consumed else set()
    for capability in sorted(used - optional):
        errors.append(f"{where}: a reaction node consumes {capability}; declare it in capabilities.optional")
    for capability in sorted(optional - used):
        errors.append(f"{where}: capabilities.optional declares {capability} but no scene consumes it")
    for index, preset in enumerate(meta.get("presets", []) if isinstance(meta, dict) else []):
        if not isinstance(preset, dict) or not isinstance(preset.get("capabilities"), dict):
            continue
        needs = consumed.get(str(preset.get("scene")), set())
        declared = set(preset["capabilities"].get("optional", []))
        if needs != declared:
            errors.append(f"{rel(recipe / 'recipe.json')} presets[{index}]: optional capabilities "
                          f"{sorted(declared)} must equal what {preset.get('scene')} consumes ({sorted(needs)})")


def check_recipe(recipe: Path) -> list[str]:
    errors: list[str] = []
    if not SLUG.fullmatch(recipe.name):
        reject(errors, rel(recipe), "R-SLUG", f"slug {recipe.name!r}")
    files = recipe_files(recipe)
    kind = source_kind(recipe)
    check_file_set(recipe, files, errors, kind)
    if errors:
        return errors
    features = check_manifest(recipe, files, errors)
    if kind == "image":
        check_media_source(recipe, files, errors)
        check_lock(recipe, errors)
        check_attribution(recipe, files, errors)
        check_receipt(recipe, files, errors)
        check_image_metadata(recipe, files, errors)
        for finding in load_script("check-attribution.py").ledger_findings(recipe):
            errors.append(f"{rel(recipe)}: rights ledger {finding!r}")
        return errors
    consumed: dict[str, set[str]] = {}
    for name in files:
        if name == "scene.json" or name.startswith("presets/"):
            consumed[name] = check_scene(recipe / name, features, errors)
    check_capabilities(recipe, consumed, errors)
    if "presets/reduced-motion.json" in files:
        errors.extend(motion_errors(recipe / "presets/reduced-motion.json"))
    check_lock(recipe, errors)
    check_attribution(recipe, files, errors)
    check_receipt(recipe, files, errors)
    check_recipe_metadata(recipe, files, errors)
    for finding in load_script("check-attribution.py").ledger_findings(recipe):
        errors.append(f"{rel(recipe)}: rights ledger {finding!r}")
    return errors


def recipe_errors() -> tuple[list[str], list[str]]:
    """Returns (validated recipe directories, errors) for every ``wallpapers/`` entry."""
    if not WALLPAPERS.is_dir():
        return [], []
    recipes: list[str] = []
    errors: list[str] = []
    for entry in sorted(WALLPAPERS.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            errors.append(f"{rel(entry)}: wallpapers/ may only contain recipe directories")
            continue
        found = check_recipe(entry)
        errors.extend(found)
        if not found:
            recipes.append(rel(entry))
    return recipes, errors


def main() -> int:
    recipes, errors = recipe_errors()
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"FAIL: draft recipe checks found {len(errors)} error(s).", file=sys.stderr)
        return 1
    print(f"PASS: {len(recipes)} draft recipe(s) match their engine receipts: {', '.join(recipes) or 'none'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
