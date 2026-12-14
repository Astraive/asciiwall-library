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
  ``event-horizon-v2`` needs scene 1.2 and ``scene-event-horizon-v2``);
* static PNG previews are complete, CRC-valid, bounded PNG files whose decoded scanlines hash to
  the ``scanline_sha256`` the engine render produced (the committed file may be losslessly
  re-deflated, never re-rendered or edited);
* ``assets.lock.json`` declares no fetched inputs (the LIB-004 resolver does not exist yet);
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
}
PNG_FILES = {"preview.png", "preview-portrait.png", "fallback.png"}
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


def load_license_policy():
    if "check_license_policy" in sys.modules:
        return sys.modules["check_license_policy"]
    spec = importlib.util.spec_from_file_location(
        "check_license_policy", Path(__file__).resolve().with_name("check-license-policy.py")
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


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


def check_file_set(recipe: Path, files: list[str], errors: list[str]) -> None:
    for name in files:
        allowed = (
            name in FIXED_FILES
            or name in PNG_FILES
            or re.fullmatch(r"presets/[a-z0-9]+(?:-[a-z0-9]+)*\.json", name)
            or re.fullmatch(r"licenses/[a-z0-9][a-z0-9.-]*\.txt", name)
        )
        if not allowed:
            reject(errors, rel(recipe / name), classify_disallowed(recipe, name), "unexpected file")
        if not PORTABLE.fullmatch(name) or len(name) > 240 or "/." in name or ".." in name:
            reject(errors, rel(recipe / name), "R-PATH", "path is not portable")
    for name in sorted(FIXED_FILES | {"preview.png", "fallback.png"}):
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


def check_scene(path: Path, declared_features: set[str], errors: list[str]) -> None:
    scene = strict_json(path, errors)
    if not isinstance(scene, dict):
        if scene is not None:
            errors.append(f"{rel(path)}: scene must be a JSON object")
        return
    scan_strings(scene, rel(path), errors, remote=True)
    allowed = {"scene_version", "seed", "nodes", "edges", "output", "controls"}
    if set(scene) - allowed or {"scene_version", "seed", "nodes", "edges", "output"} - set(scene):
        errors.append(f"{rel(path)}: scene keys must be {sorted(allowed)}")
        return
    version = SUPPORTED_SCENE_VERSIONS.get(scene["scene_version"])
    if version is None:
        errors.append(f"{rel(path)}: unsupported scene_version {scene['scene_version']!r}")
        return
    seed = scene["seed"]
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 0xFFFF_FFFF:
        errors.append(f"{rel(path)}: seed must be a u32 integer")
    nodes = scene["nodes"]
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 128:
        errors.append(f"{rel(path)}: nodes must hold 1..128 entries")
        return
    ids = [node.get("id") for node in nodes if isinstance(node, dict)]
    if len(ids) != len(nodes) or len(set(ids)) != len(ids):
        errors.append(f"{rel(path)}: node ids must be present and unique")
    if scene["output"] not in ids:
        errors.append(f"{rel(path)}: output must name a node")
    if not isinstance(scene["edges"], list) or len(scene["edges"]) > 256:
        errors.append(f"{rel(path)}: edges must hold at most 256 entries")
    for node in nodes:
        if not isinstance(node, dict):
            continue
        kind = node.get("kind")
        if kind in SCENE_1_0_KINDS:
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
    if source != {"kind": "scene", "path": "scene.json"}:
        errors.append(f"{where}: draft recipes currently support only source scene.json")
    declared: set[str] = set()
    for asset in manifest["assets"]:
        if not isinstance(asset, dict):
            errors.append(f"{where}: asset entries must be objects")
            continue
        if "sha256" in asset or "size" in asset:
            errors.append(f"{where}: {asset.get('path')}: computed sha256/size belong to the packer, not the recipe")
        path = asset.get("path")
        if path not in files:
            errors.append(f"{where}: declared asset {path!r} does not exist")
        if asset.get("license") != manifest["license"]:
            errors.append(f"{where}: {path}: asset license must match the recipe license")
        declared.add(str(path))
    for path in files:
        if path in PNG_FILES or path.startswith("licenses/") or path == "scene.json":
            if path not in declared:
                errors.append(f"{where}: {path} must be declared as an asset")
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


def check_lock(recipe: Path, errors: list[str]) -> None:
    lock = strict_json(recipe / "assets.lock.json", errors)
    if lock != {"lock_version": 1, "fetched": []}:
        errors.append(
            f"{rel(recipe / 'assets.lock.json')}: must be {{\"lock_version\": 1, \"fetched\": []}}; "
            "fetched inputs need the LIB-004 resolver"
        )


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


def check_recipe(recipe: Path) -> list[str]:
    errors: list[str] = []
    if not SLUG.fullmatch(recipe.name):
        reject(errors, rel(recipe), "R-SLUG", f"slug {recipe.name!r}")
    files = recipe_files(recipe)
    check_file_set(recipe, files, errors)
    if errors:
        return errors
    features = check_manifest(recipe, files, errors)
    for name in files:
        if name == "scene.json" or name.startswith("presets/"):
            check_scene(recipe / name, features, errors)
    check_lock(recipe, errors)
    check_attribution(recipe, files, errors)
    check_receipt(recipe, files, errors)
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
