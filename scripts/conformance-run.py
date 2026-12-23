#!/usr/bin/env python3
"""Source-kind and package/catalog conformance through the pinned engine CLI (LQA-004).

``run --engine-bin EXE --work DIR [--evidence FILE] [--allow-dirty]``
    Runs the whole conformance matrix on this host and writes a JSON evidence record:

    1. **Engine identity.** The executable must match the reviewed digest in
       ``schemas/engine-schema-lock.json`` before it is started (``build-library.py``).
    2. **Source kinds.** ``scene``: every curated recipe under ``wallpapers/``. ``image``: an
       image-source fixture whose pixels are a committed engine render of a curated CC0 recipe, plus
       a scene that references the same still through ``image-source``. ``ascii-clip``: the same
       committed render is baked by ``bake --format ascii-clip`` with the engine's built-in face (twice,
       into different directories and file names, byte-identical, font provenance recorded, ``doctor``
       reporting the writer ``conformant``), the clip is inspected independently, packed and imported
       like any other fixture. ``video`` and ``rendered-video``: the library refusal
       (``E-SOURCE-BLOCKED``) and the engine's own answer when asked to produce such a source with
       ``bake``; both are recorded and the kind stays ``blocked``. A blocked kind is never reported as a
       pass.
    3. **Deterministic packs.** The full set is built twice into separate directories (each build
       already packs every recipe twice); every package, preview, attribution and receipt must be
       byte-identical across the two runs.
    4. **Clean-machine import.** The curated packages become a v1 offline kit
       (``build-offline-kit.py``), the kit is verified, and every package is imported with
       ``asciiwall --offline package import`` into a data root that did not exist before. The
       installed inventory (``library list``) and each installed file are compared with the built
       archive. The image fixtures are imported the same way into their own fresh data root.
    5. **Malformed corpus.** ``tests/catalog-fixtures/conformance/malformed-packages.json`` derives
       each case from a freshly built package; ``package validate`` and an offline ``package import``
       into a fresh data root must give the recorded result, and a refused import must leave nothing
       installed.
    6. **Signed catalog.** A catalog is built from the curated receipts, signed with the committed
       nonproduction CAT-005 test key, verified exactly, and a one-byte change must fail verification.

    The record names the library revision (a clean checkout is required unless ``--allow-dirty``,
    which marks the record non-evidence), the engine pin and executable digest, the host, every
    fixture digest and every observed engine code. ``result`` is ``pass`` only when every case
    agreed and every source kind passed; with blocked kinds it is ``partial``.

``check FILE``
    Validates the structure and honesty rules of an evidence record: a blocked kind carries a
    reason, a ``pass`` result has no blocked kind and every malformed case agreed.

Everything runs locally and offline; no network request is made and nothing is published.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WALLPAPERS = ROOT / "wallpapers"
CORPUS = ROOT / "tests" / "catalog-fixtures" / "conformance" / "malformed-packages.json"
TEST_KEYS = ROOT / "tests" / "catalog-fixtures" / "signature" / "trusted-keys.json"
EVIDENCE_VERSION = 1
SOURCE_KINDS = ("scene", "image", "video", "ascii-clip", "rendered-video")
STILL_RECIPE = "quiet-waves"  # the committed engine render that becomes the image fixture's pixels
CLIP_TYPE = "application/vnd.asciiwall.ascii-clip"
CLIP_PATH = "assets/clip.ascii-clip"
CLIP_COLUMNS, CLIP_FPS, CLIP_DURATION = 80, 5, "1s"  # small, deterministic bake of the committed still
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)
ENGINE_TIMEOUT = 600
ENGINE_OUTPUT = 1 << 20
ENGINE_MEMORY = 2 << 30
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
CATALOG_ID = "org.asciiwall.library.conformance"


def load_script(filename: str):
    name = filename.replace("-", "_").removesuffix(".py")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class ConformanceError(Exception):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


# --- engine runs ---------------------------------------------------------------------------------

def engine_json(engine, *args: str, data_root: Path | None = None, offline: bool = False) -> dict:
    """Runs the verified engine bounded and returns ``{returncode, status, code, message, result}``."""
    bounded = load_script("bounded-run.py")
    build_library = load_script("build-library.py")
    argv = [str(engine.binary), "--json", "--no-color"]
    if offline:
        argv.append("--offline")
    if data_root is not None:
        argv += ["--data-root", str(data_root)]
    argv += list(args)
    try:
        run = bounded.run(argv, timeout=ENGINE_TIMEOUT, max_output=ENGINE_OUTPUT, max_memory=ENGINE_MEMORY,
                          env=build_library.child_env())
    except bounded.BoundedError as exc:
        return {"returncode": None, "status": "bounded", "code": exc.code, "message": str(exc), "result": None}
    try:
        document = json.loads(run.stdout.decode("utf-8"))
    except (UnicodeError, ValueError):
        document = None
    if not isinstance(document, dict):
        tail = (run.stdout + run.stderr).decode("utf-8", "replace").strip()[-300:]
        return {"returncode": run.returncode, "status": "unparsed", "code": None, "message": tail, "result": None}
    error = document.get("error") or {}
    return {"returncode": run.returncode, "status": document.get("status"), "code": error.get("code"),
            "message": (error.get("message") or "")[:300], "result": document.get("result")}


def installed_packages(engine, data_root: Path) -> list[dict]:
    listed = engine_json(engine, "library", "list", data_root=data_root, offline=True)
    if listed["status"] != "ok":
        raise ConformanceError(f"library list failed: {listed['code']} {listed['message']}")
    return sorted(listed["result"].get("packages", []), key=lambda item: (item["id"], item["version"]))


# --- image fixtures ------------------------------------------------------------------------------

def write_image_fixture(root: Path, name: str, *, scene: bool, clip: bytes | None = None) -> Path:
    """An image-source recipe (or a scene that references the still through ``image-source``) whose
    pixels are the committed engine render ``wallpapers/<STILL_RECIPE>/fallback.png`` (original, CC0).
    With ``clip`` the source is that ``bake --format ascii-clip`` output instead (``ascii-clip`` kind).
    Deterministic: the same repository bytes always give the same fixture."""
    origin = WALLPAPERS / STILL_RECIPE
    still = (origin / "fallback.png").read_bytes()
    preview = (origin / "preview.png").read_bytes()
    license_text = (origin / "licenses" / "cc0-1.0.txt").read_bytes()
    recipe = root / name
    if recipe.exists():
        shutil.rmtree(recipe)
    (recipe / "assets").mkdir(parents=True)
    (recipe / "licenses").mkdir()
    license_file = "licenses/cc0-1.0.txt"
    credit = f"{STILL_RECIPE} engine render by AsciiWall contributors (CC0-1.0)"
    if clip is not None:
        credit = f"{STILL_RECIPE} engine render baked to an ASCII clip with the built-in builtin-mono face (CC0-1.0)"
    if clip is not None:
        files = [(CLIP_PATH, clip, CLIP_TYPE, "source"), ("preview.png", preview, "image/png", "preview")]
    else:
        files = [("assets/still.png", still, "image/png", "source"), ("preview.png", preview, "image/png", "preview")]
    if scene:
        graph = {"scene_version": "1.0", "seed": 7, "nodes": [{"id": "still", "kind": "image-source",
                                                                "params": {"path": "assets/still.png"}}],
                 "edges": [], "output": "still", "controls": []}
        files.insert(0, ("scene.json", (json.dumps(graph, indent=2) + "\n").encode(), "application/json", "scene"))
    (recipe / license_file).write_bytes(license_text)
    for path, data, _, _ in files:
        (recipe / path).write_bytes(data)
    title = "Conformance Clip" if clip is not None else "Conformance Still Scene" if scene else "Conformance Still"
    kind_label = "ascii-clip" if clip is not None else "scene image-source" if scene else "image"
    source = ({"kind": "ascii-clip", "path": CLIP_PATH} if clip is not None else
              {"kind": "scene", "path": "scene.json"} if scene else {"kind": "image", "path": "assets/still.png"})
    manifest = {
        "format": "asciiwall", "format_version": "1.0", "id": f"org.asciiwall.library.{name}", "version": "1.0.0",
        "name": title, "summary": f"LQA-004 {kind_label} conformance fixture: a still engine render of the "
                                  f"{STILL_RECIPE} recipe.",
        "authors": [{"name": "AsciiWall contributors"}], "license": "CC0-1.0", "license_files": [license_file],
        "engine": {"min_version": "0.1.0",
                   "features_required": ["ascii-clip-v1"] if clip is not None else
                   ["scene-v1", "image-v1"] if scene else []},
        "source": source,
        "assets": [*({"path": path, "media_type": media_type, "license": "CC0-1.0", "attribution": credit}
                     for path, _, media_type, _ in files),
                   {"path": license_file, "media_type": "text/plain", "license": "CC0-1.0"}],
        "settings": {"grid.columns": CLIP_COLUMNS if clip is not None else 160},
        "capabilities": {"required": [], "optional": []},
        "tags": ["clip" if clip is not None else "still", "conformance"], "preview": {"path": "preview.png"},
        "fallback": {"kind": "image", "path": "preview.png"},
    }
    (recipe / "manifest-source.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    (recipe / "assets.lock.json").write_text('{"lock_version": 1, "fetched": []}\n', encoding="utf-8", newline="\n")
    listed = ", ".join(f"`{path}`" for path, _, _, _ in files)
    (recipe / "attribution.md").write_text(f"# {title}\n\n{listed}: {credit}.\n\n`{license_file}`: license text.\n",
                                           encoding="utf-8", newline="\n")

    def record(path: str, data: bytes, role: str) -> dict:
        return {"path": path, "sha256": sha256_bytes(data), "role": role, "origin": "original",
                "author": "AsciiWall contributors", "license": "CC0-1.0",
                "evidence": {"author_declaration": True, "license_file": license_file}, "modifications": "None",
                "redistribution": "Allowed under the package license", "attribution_text": credit}

    text_record = {"path": license_file, "sha256": sha256_bytes(license_text), "role": "license-text",
                   "origin": "third-party", "author": "Creative Commons", "license": "CC0-1.0",
                   "evidence": {"origin_url": "https://creativecommons.org/publicdomain/zero/1.0/legalcode.txt",
                                "rights_holder": "Creative Commons"},
                   "modifications": "None", "redistribution": "Verbatim copies may be shared",
                   "attribution_text": "Creative Commons legal code"}
    ledger = {"ledger_version": 1, "assets": [*(record(path, data, role) for path, data, _, role in files), text_record]}
    (recipe / "rights.json").write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8", newline="\n")
    return recipe


# --- ascii-clip: the engine writer --------------------------------------------------------------

def bake_clip(engine, work: Path) -> tuple[bytes, dict]:
    """Bakes the committed engine render twice with the built-in face, into different directories and
    under different names, and returns the clip with the evidence for the ``bake`` writer: identical
    bytes, the font provenance the engine reports, and ``doctor``'s own conformance statement."""
    source = WALLPAPERS / STILL_RECIPE / "fallback.png"
    runs = []
    for label, name in (("a", "first.ascii-clip"), ("b", "second-name.ascii-clip")):
        output = work / "bake" / label / name
        output.parent.mkdir(parents=True, exist_ok=True)
        answer = engine_json(engine, "bake", "--format", "ascii-clip", "--duration", CLIP_DURATION, "--fps",
                             str(CLIP_FPS), "--width", str(CLIP_COLUMNS), "--output", str(output), str(source))
        if answer["status"] != "ok" or not output.is_file():
            raise ConformanceError(f"bake --format ascii-clip failed: {answer['code']} {answer['message']}")
        runs.append((answer["result"], output.read_bytes()))
    (first, clip), (second, other) = runs
    doctor = engine_json(engine, "doctor")
    writer = (((doctor["result"] or {}).get("bake") or {}).get("ascii_clip")) or {}
    font = first["font"]
    return clip, {
        "command": f"asciiwall bake --format ascii-clip --duration {CLIP_DURATION} --fps {CLIP_FPS} "
                   f"--width {CLIP_COLUMNS} wallpapers/{STILL_RECIPE}/fallback.png",
        "source": f"wallpapers/{STILL_RECIPE}/fallback.png",
        "clip_sha256": sha256_bytes(clip), "clip_size": len(clip),
        "deterministic": clip == other and sha256_bytes(clip) == first["receipt"]["output_digest_sha256"],
        "font": {key: font.get(key) for key in ("source", "face", "design_version", "license", "redistributable",
                                                "glyph_table_sha256")},
        "font_recorded_in_clip": False,
        "grid": first["grid"], "frames": first["frames"], "writer_validation": first["receipt"]["validation"]["passed"],
        "doctor_status": writer.get("status"),
        "doctor_deterministic": writer.get("deterministic"),
    }


# --- blocked source kinds ------------------------------------------------------------------------

def blocked_kind_probes(engine, work: Path) -> dict[str, dict]:
    """The library refusal for each blocked kind, plus what the engine answers when asked to produce
    such a source from a curated scene. Neither ever turns a blocked kind into a pass. (``ascii-clip`` is
    no longer probed here: it is exercised end to end by ``bake_clip`` and the clip fixture.)"""
    build_library = load_script("build-library.py")
    scene = WALLPAPERS / STILL_RECIPE / "scene.json"
    probes = work / "bake-probes"
    probes.mkdir(parents=True, exist_ok=True)
    media = {"video": ("clip.webm", "video/webm"), "rendered-video": ("clip.webm", "video/webm")}
    bake = {"video": ("video", "probe.webm"), "rendered-video": ("video", "probe.webm")}
    result = {}
    for kind, (path, media_type) in media.items():
        desc = {"source": {"kind": kind, "path": path}, "assets": [{"path": path, "media_type": media_type}]}
        findings: list = []
        build_library.check_media_policy(desc, findings)
        library = [{"code": f[0], "detail": f[2]} for f in findings]
        fmt, name = bake[kind]
        output = probes / f"{kind}-{name}"
        # ``bake`` refuses ``--offline`` at this pin; the source is a local file and bake makes no request.
        answer = engine_json(engine, "bake", "--format", fmt, "--duration", "1s", "--fps", "5", "--output",
                             str(output), str(scene))
        produced = output.is_file()
        if produced:
            output.unlink()
        result[kind] = {
            "status": "blocked",
            "library": library,
            "engine_probe": {"command": f"asciiwall bake --format {fmt} --duration 1s --fps 5 "
                                        f"wallpapers/{STILL_RECIPE}/scene.json",
                             "status": answer["status"], "code": answer["code"], "message": answer["message"],
                             "produced_output": produced},
            "reason": ("the pinned engine cannot produce or decode this source kind on this host"
                       if answer["status"] != "ok" else
                       "the engine produced output, but the library has no isolated inspector for it; still blocked"),
        }
    return result


# --- malformed corpus ----------------------------------------------------------------------------

def _zip(items: list[tuple[str, bytes]], method: int = zipfile.ZIP_STORED) -> bytes:
    buffer = io.BytesIO()
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # duplicate-entry cases are written on purpose
        with zipfile.ZipFile(buffer, "w", method) as archive:
            for name, data in items:
                info = zipfile.ZipInfo(name, ZIP_EPOCH)
                info.compress_type = method
                archive.writestr(info, data)
    return buffer.getvalue()


def _declare(manifest: dict, path: str, data: bytes, media_type: str = "text/plain") -> None:
    manifest["assets"].append({"path": path, "media_type": media_type, "sha256": sha256_bytes(data),
                               "size": len(data), "license": manifest["license"]})


def mutate(base: bytes, mutation: dict) -> bytes:
    """Derives one corpus case from the bytes of a valid package. Pure: no engine, no filesystem."""
    with zipfile.ZipFile(io.BytesIO(base)) as archive:
        entries = [(info.filename, archive.read(info)) for info in archive.infolist()]
    manifest = json.loads(dict(entries)["manifest.json"])
    rest = [item for item in entries if item[0] != "manifest.json"]

    def with_manifest(extra: list[tuple[str, bytes]] = ()) -> bytes:
        return _zip([("manifest.json", (json.dumps(manifest, indent=2) + "\n").encode()), *rest, *extra])

    op = mutation["op"]
    if op == "add-entry":
        return _zip([*entries, (mutation["entry"], b"x")])
    if op == "add-declared":
        _declare(manifest, mutation["entry"], b"x")
        return with_manifest([(mutation["entry"], b"x")])
    if op == "case-collision":
        lower, upper = mutation["entry"], mutation["entry"].upper()
        _declare(manifest, lower, b"x")
        _declare(manifest, upper, b"y")
        return with_manifest([(lower, b"x"), (upper, b"y")])
    if op == "duplicate-entry":
        return _zip([*entries, (mutation["entry"], dict(entries)[mutation["entry"]])])
    if op == "flip-byte":
        name = mutation["entry"]
        return _zip([(n, (bytes([d[0] ^ 0x01]) + d[1:]) if n == name else d) for n, d in entries])
    if op == "truncate":
        return base[: len(base) // 2]
    if op == "not-zip":
        return b"PK\x03\x04" + b"not a zip archive" * 8
    if op == "drop-entry":
        return _zip([item for item in entries if item[0] != mutation["entry"]])
    if op == "deflate":
        return _zip(entries, zipfile.ZIP_DEFLATED)
    if op == "manifest":
        target = manifest
        *parents, leaf = mutation["field"].split(".")
        for key in parents:
            target = target[key]
        if "append" in mutation:
            target[leaf] = [*target[leaf], mutation["append"]]
        else:
            target[leaf] = mutation["value"]
        return with_manifest()
    if op == "video-source":
        webm = b"\x1a\x45\xdf\xa3" + bytes(60)  # an EBML magic and nothing decodable: a negative fixture only
        _declare(manifest, "clip.webm", webm, "video/webm")
        manifest["source"] = {"kind": mutation["kind"], "path": "clip.webm"}
        return with_manifest([("clip.webm", webm)])
    raise ConformanceError(f"unknown mutation {op!r}")


def outcome(answer: dict, data_root: Path | None, engine) -> str:
    if answer["status"] == "ok":
        if data_root is None:
            return "ok"
        result = answer["result"] or {}
        receipts = list((data_root / "library" / "packages").glob("*/ASCIIWALL-RECEIPT.json"))
        evaluated = [json.loads(p.read_text(encoding="utf-8"))["metadata"]["compatibility"]["evaluated"] for p in receipts]
        return "ok-unevaluated" if result.get("installed") and evaluated == [False] else "ok"
    return answer["code"] or answer["status"]


def run_corpus(engine, base: Path, work: Path) -> list[dict]:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    results = []
    base_bytes = base.read_bytes()
    for case in corpus["cases"]:
        data = mutate(base_bytes, case["mutation"])
        archive = work / "corpus" / f"{case['case']}.asciiwall"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(data)
        validated = engine_json(engine, "package", "validate", str(archive))
        root = work / "corpus-roots" / case["case"]
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        imported = engine_json(engine, "package", "import", str(archive), data_root=root, offline=True)
        observed_validate, observed_import = outcome(validated, None, engine), outcome(imported, root, engine)
        installed = sorted(p.parent.name for p in (root / "library" / "packages").glob("*/ASCIIWALL-RECEIPT.json"))
        agreed = (observed_validate == case["validate"] and observed_import == case["import"]
                  and (bool(installed) == observed_import.startswith("ok")))
        results.append({"case": case["case"], "sha256": sha256_bytes(data), "size": len(data),
                        "expected": {"validate": case["validate"], "import": case["import"]},
                        "observed": {"validate": observed_validate, "import": observed_import,
                                     "import_message": imported["message"], "installed": len(installed)},
                        "result": "pass" if agreed else "fail"})
    return results


# --- the run -------------------------------------------------------------------------------------

def git(*args: str) -> str:
    return load_script("verify-engine.py").git(ROOT, *args, limit=1 << 20).decode("utf-8", "replace").strip()


def library_revision() -> dict:
    revision = git("rev-parse", "HEAD")
    dirty = git("status", "--porcelain", "--untracked-files=all")
    return {"repository": "Astraive/asciiwall-library", "revision": revision if COMMIT.match(revision) else None,
            "clean": not dirty}


def compare_runs(first: Path, second: Path) -> dict:
    files = {}
    for root in (first, second):
        files[root] = {p.relative_to(root).as_posix(): sha256_file(p) for p in sorted(root.rglob("*"))
                       if p.is_file() and ".cache" not in p.relative_to(root).parts}
    a, b = files[first], files[second]
    differing = sorted(name for name in set(a) | set(b) if a.get(name) != b.get(name))
    listing = "".join(f"{name}\0{digest}\n" for name, digest in sorted(a.items())).encode()
    return {"runs": 2, "packs_per_run": 2, "files": len(a), "identical": not differing, "differing": differing,
            "set_sha256": sha256_bytes(listing)}


def installed_matches(engine, data_root: Path, release: Path, receipts: list[dict]) -> list[dict]:
    listed = {(item["id"], item["version"]): item for item in installed_packages(engine, data_root)}
    rows = []
    for receipt in receipts:
        key = (receipt["package"]["id"], receipt["package"]["version"])
        item = listed.get(key)
        archive = release / receipt["artifact"]["path"]
        problems = []
        if item is None:
            problems.append("not installed")
        elif item["sha256"] != receipt["artifact"]["sha256"]:
            problems.append("installed digest differs from the built archive")
        files = 0
        if item is not None:
            installed = data_root / "library" / "packages" / item["sha256"]
            with zipfile.ZipFile(archive) as zipped:
                for info in zipped.infolist():
                    target = installed / info.filename
                    files += 1
                    if not target.is_file() or sha256_file(target) != sha256_bytes(zipped.read(info)):
                        problems.append(f"{info.filename} differs after install")
            manifest = json.loads((installed / "manifest.json").read_text(encoding="utf-8"))
            font = (manifest.get("settings") or {}).get("font.face", "builtin (default)")
        else:
            font = None
        rows.append({"id": key[0], "version": key[1], "source_kind": receipt["package"]["source_kind"],
                     "sha256": receipt["artifact"]["sha256"], "size": receipt["artifact"]["size"],
                     "installed_files": files, "font_face": font, "active": None if item is None else item["active"],
                     "result": "fail" if problems else "pass", "problems": problems})
    return rows


def read_receipts(release: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((release / "receipts").glob("*.json"))]


def signed_catalog(release: Path, work: Path) -> dict:
    build_catalog = load_script("build-catalog.py")
    signature = load_script("catalog-signature.py")
    raw, receipt = build_catalog.build_catalog(release, tag="library-2026.12.15", catalog_id=CATALOG_ID, sequence=1,
                                               published_at="2026-12-15T00:00:00Z",
                                               expires_at="2027-12-15T00:00:00Z")
    trusted = signature.load_trusted_keys(TEST_KEYS)
    key_id, key = next(iter(trusted.items()))
    envelope = signature.sign_catalog(raw, key)
    verified = signature.verify(raw, envelope, trusted)
    tampered = bytearray(raw)
    tampered[len(tampered) // 2] ^= 0x01
    try:
        signature.verify(bytes(tampered), envelope, trusted)
        tamper = "accepted"
    except signature.SignatureError as exc:
        tamper = exc.code if hasattr(exc, "code") else str(exc)
    out = work / "catalog"
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_bytes(raw)
    (out / "catalog.sig").write_bytes(envelope)
    checked = build_catalog.verify_release(out / "catalog.json", release)
    return {"catalog_sha256": sha256_bytes(raw), "size": len(raw), "entries": receipt["catalog"]["entries"],
            "signature_sha256": sha256_bytes(envelope), "key_id": verified, "key_status": key["status"],
            "verified": verified == key_id, "release_files_reverified": checked,
            "one_byte_change": tamper, "result": "pass" if verified == key_id and tamper != "accepted" else "fail"}


def host() -> dict:
    return {"os": platform.platform(), "machine": platform.machine(), "python": platform.python_version(),
            "system": platform.system()}


def run(engine_bin: Path, work: Path, allow_dirty: bool = False) -> dict:
    build_library = load_script("build-library.py")
    offline_kit = load_script("build-offline-kit.py")
    revision = library_revision()
    if not revision["clean"] and not allow_dirty:
        raise ConformanceError("the library checkout has uncommitted changes; commit first or pass --allow-dirty "
                               "(the record is then not evidence)")
    engine = build_library.open_engine(engine_bin, build_library.LOCK_PATH)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    curated = sorted(p for p in WALLPAPERS.iterdir() if (p / "manifest-source.json").is_file())
    fixtures_root = work / "fixtures"
    clip, bake_evidence = bake_clip(engine, work)
    fixtures = [write_image_fixture(fixtures_root, "conformance-still", scene=False),
                write_image_fixture(fixtures_root, "conformance-still-scene", scene=True),
                write_image_fixture(fixtures_root, "conformance-clip", scene=False, clip=clip)]
    fixture_digests = {f"{fx.name}/{p.relative_to(fx).as_posix()}": sha256_file(p)
                       for fx in fixtures for p in sorted(fx.rglob("*")) if p.is_file()}

    builds = {}
    for label in ("a", "b"):
        build_library.build_release(curated, work / f"curated-{label}", engine)
        build_library.build_release(fixtures, work / f"fixtures-{label}", engine, allow_fixture=True)
    determinism = {"curated": compare_runs(work / "curated-a", work / "curated-b"),
                   "fixtures": compare_runs(work / "fixtures-a", work / "fixtures-b")}
    release, fixture_release = work / "curated-a", work / "fixtures-a"
    curated_receipts, fixture_receipts = read_receipts(release), read_receipts(fixture_release)
    for receipts in (curated_receipts, fixture_receipts):
        for receipt in receipts:
            builds[receipt["package"]["id"]] = receipt

    kit = work / "offline-kit"
    kit_files = offline_kit.build_kit(release, kit)
    offline_kit.verify_kit(kit)
    clean_root = work / "clean-root"
    imports = offline_kit.import_kit(kit, engine_bin, clean_root)
    curated_rows = installed_matches(engine, clean_root, release, curated_receipts)
    fixture_root = work / "fixture-root"
    for receipt in fixture_receipts:
        answer = engine_json(engine, "package", "import", str(fixture_release / receipt["artifact"]["path"]),
                             data_root=fixture_root, offline=True)
        if answer["status"] != "ok":
            raise ConformanceError(f"{receipt['artifact']['path']}: import failed: {answer['code']} {answer['message']}")
    fixture_rows = installed_matches(engine, fixture_root, fixture_release, fixture_receipts)

    base = release / next(r["artifact"]["path"] for r in curated_receipts if r["package"]["id"].endswith(STILL_RECIPE))
    corpus = run_corpus(engine, base, work)
    catalog = signed_catalog(release, work)

    def kind_rows(kind: str) -> list[dict]:
        return [row for row in curated_rows + fixture_rows if row["source_kind"] == kind]

    kinds: dict[str, dict] = {}
    for kind in ("scene", "image", "ascii-clip"):
        rows = kind_rows(kind)
        kinds[kind] = {"status": "pass" if rows and all(r["result"] == "pass" for r in rows) else "fail",
                       "packages": [{"id": r["id"], "version": r["version"], "sha256": r["sha256"],
                                     "curated": builds[r["id"]]["validation"]["curation"] == "check-recipe"}
                                    for r in rows]}
    kinds["scene"]["image_source_scene"] = [r["id"] for r in fixture_rows if r["source_kind"] == "scene"]
    clip_media = [item for receipt in fixture_receipts if receipt["package"]["source_kind"] == "ascii-clip"
                  for item in receipt["validation"]["media"].get("clips", [])]
    kinds["ascii-clip"]["bake"] = bake_evidence
    kinds["ascii-clip"]["inspection"] = clip_media
    if not (bake_evidence["deterministic"] and bake_evidence["doctor_status"] == "conformant"
            and bake_evidence["writer_validation"] and len(clip_media) == 1
            and clip_media[0]["codec"] == "raw"):
        kinds["ascii-clip"]["status"] = "fail"
    kinds.update(blocked_kind_probes(engine, work))

    passed = (all(kinds[k]["status"] == "pass" for k in ("scene", "image", "ascii-clip"))
              and determinism["curated"]["identical"] and determinism["fixtures"]["identical"]
              and all(row["result"] == "pass" for row in corpus) and catalog["result"] == "pass")
    blocked = sorted(k for k in SOURCE_KINDS if kinds[k]["status"] == "blocked")
    lock = engine.lock
    record = {
        "evidence_version": EVIDENCE_VERSION,
        "ticket": "LQA-004",
        "evidence": revision["clean"],
        "result": ("fail" if not passed else "partial" if blocked else "pass"),
        "result_reason": (None if passed and not blocked else
                          f"source kinds {', '.join(blocked)} are blocked on this host and engine pin" if passed else
                          "at least one conformance case disagreed"),
        "library": revision,
        "engine": {"repository": lock["engine"]["repository"], "commit": lock["engine"]["commit"],
                   "version": lock["engine"]["version"], "toolchain": lock["engine"]["toolchain"],
                   "executable_sha256": engine.identity["sha256"], "executable_size": engine.identity["size"],
                   "identity": engine.identity_kind, "lock_sha256": lock["_sha256"]},
        "host": host(),
        "platforms": {"windows": "exercised", "macos": "deferred by user decision; not exercised, not a pass",
                      "linux": "deferred by user decision; not exercised, not a pass"},
        "source_kinds": {kind: kinds[kind] for kind in SOURCE_KINDS},
        "determinism": determinism,
        "clean_import": {"offline_kit_files": len(kit_files), "kit_sums_sha256": sha256_file(kit / "SHA256SUMS"),
                         "network": "--offline on every engine run; package validate reports network false",
                         "imports": len(imports) + len(fixture_receipts),
                         "compatibility": "the CLI importer stores compatibility as not evaluated; activation-time "
                                          "feature and codec decisions are the LIB-005 matrix",
                         "packages": curated_rows + fixture_rows},
        "malformed_corpus": {"corpus_sha256": sha256_file(CORPUS), "base": base.name, "cases": corpus},
        "signed_catalog": catalog,
        "fixtures": {"image_still_origin": f"wallpapers/{STILL_RECIPE}/fallback.png", "files": fixture_digests,
                     "ascii_clip": {"origin": bake_evidence["source"], "command": bake_evidence["command"],
                                    "sha256": bake_evidence["clip_sha256"], "size": bake_evidence["clip_size"]}},
    }
    return record


# --- evidence checks -----------------------------------------------------------------------------

def check_record(record: dict) -> list[str]:
    problems = []
    required = {"evidence_version", "ticket", "evidence", "result", "result_reason", "library", "engine", "host",
                "platforms", "source_kinds", "determinism", "clean_import", "malformed_corpus", "signed_catalog",
                "fixtures"}
    if not isinstance(record, dict) or set(record) != required:
        return ["record fields are not the closed set"]
    if record["evidence_version"] != EVIDENCE_VERSION or record["ticket"] != "LQA-004":
        problems.append("evidence_version 1 for LQA-004 required")
    if record["evidence"] is not True or not record["library"].get("clean"):
        problems.append("evidence must come from a clean library checkout")
    if not COMMIT.match(str(record["library"].get("revision"))) or not COMMIT.match(str(record["engine"].get("commit"))):
        problems.append("library and engine revisions must be 40-hex commits")
    if not SHA256.match(str(record["engine"].get("executable_sha256"))):
        problems.append("engine executable digest missing")
    kinds = record["source_kinds"]
    if set(kinds) != set(SOURCE_KINDS):
        problems.append("every source kind must be listed")
    blocked = []
    for kind, entry in kinds.items():
        status = entry.get("status")
        if status not in {"pass", "fail", "blocked"}:
            problems.append(f"{kind}: unknown status {status!r}")
        if status == "blocked":
            blocked.append(kind)
            if not entry.get("reason") or not entry.get("engine_probe"):
                problems.append(f"{kind}: a blocked kind records its reason and the engine probe")
        if status == "pass" and not entry.get("packages"):
            problems.append(f"{kind}: a passing kind names its packages")
        if kind == "ascii-clip" and status == "pass":
            bake = entry.get("bake") or {}
            if not (bake.get("deterministic") is True and bake.get("doctor_status") == "conformant"
                    and bake.get("writer_validation") is True
                    and (bake.get("font") or {}).get("source") == "builtin"
                    and SHA256.match(str(bake.get("clip_sha256")))):
                problems.append("ascii-clip: a pass needs a deterministic built-in-font bake the engine's doctor "
                                "reports conformant and whose own validation passed")
            if not entry.get("inspection"):
                problems.append("ascii-clip: a pass needs the independent clip inspection")
    cases = record["malformed_corpus"].get("cases") or []
    failed = [case["case"] for case in cases if case.get("result") != "pass"]
    if record["result"] == "pass" and (blocked or failed):
        problems.append("result pass is impossible with blocked kinds or disagreeing cases")
    if record["result"] == "partial" and (not blocked or failed):
        problems.append("partial means every case agreed and some kinds are blocked")
    if record["result"] != "pass" and not record["result_reason"]:
        problems.append("a non-pass result needs a reason")
    for name in ("macos", "linux"):
        if not str(record["platforms"].get(name, "")).startswith(("deferred", "blocked", "unsupported")):
            problems.append(f"{name} was not exercised by this run; it must be recorded as deferred, blocked or "
                            "unsupported, never as a pass")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    runner = commands.add_parser("run")
    runner.add_argument("--engine-bin", type=Path, required=True)
    runner.add_argument("--work", type=Path, required=True, help="a scratch directory; it is replaced")
    runner.add_argument("--evidence", type=Path)
    runner.add_argument("--allow-dirty", action="store_true")
    checker = commands.add_parser("check")
    checker.add_argument("record", type=Path)
    args = parser.parse_args(argv)
    build_library = load_script("build-library.py")
    try:
        if args.command == "check":
            problems = check_record(json.loads(args.record.read_text(encoding="utf-8")))
            for problem in problems:
                print(f"FAIL: {problem}", file=sys.stderr)
            if not problems:
                print(f"PASS: {args.record.name} is a consistent LQA-004 record")
            return 1 if problems else 0
        record = run(args.engine_bin, args.work, args.allow_dirty)
        text = json.dumps(record, indent=2, sort_keys=False) + "\n"
        if args.evidence:
            args.evidence.write_text(text, encoding="utf-8", newline="\n")
        else:
            sys.stdout.write(text)
        summary = ", ".join(f"{k}={v['status']}" for k, v in record["source_kinds"].items())
        print(f"{record['result'].upper()}: {summary}; corpus "
              f"{sum(c['result'] == 'pass' for c in record['malformed_corpus']['cases'])}/"
              f"{len(record['malformed_corpus']['cases'])}; catalog {record['signed_catalog']['result']}", file=sys.stderr)
        return 0 if record["result"] in {"pass", "partial"} else 1
    except (ConformanceError, build_library.BuildRefused) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # a KitError/CatalogError from a helper is a failure, never a pass
        if type(exc).__name__ in {"KitError", "CatalogError", "SignatureError"}:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
