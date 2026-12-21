#!/usr/bin/env python3
"""The pinned-engine still-image harness for ``source.kind: image`` recipes (AST-021..AST-023).

The pinned engine has no preview example for image packages (``scene_preview`` binds generator
sources only, and ``validate_recipe`` accepts scene recipes only). ``scripts/engine-harness/
still_preview.rs`` is a library-owned example that drives the pinned engine's own decoder,
stage-cached conversion pipeline and static rasterizer; this module builds it against a pinned
checkout and maps a recipe's registry-validated portable settings onto its flags.

* :func:`flags` is the single mapping from settings to harness flags. A setting the harness
  cannot honour exactly (for example ``conversion.edge-strength`` above the pinned engine's
  ``[0, 1]`` edge gain, a non-monochrome ``color.mode``, a translucent colour or a glyph outside
  the source-generated cell font) is refused with :class:`HarnessError`, never approximated.
  ``check-recipe.py`` uses it to reject such presets without building anything.
* :func:`build` copies the harness into a detached worktree of the pinned commit (kept under the
  checkout's ``target/library-harness/engine``, so the user's checkout is never modified) and runs
  ``cargo build --release --locked``; nothing is downloaded beyond what ``--locked`` resolves from
  an already populated Cargo cache.
* :func:`render` runs the built harness for one preview and returns the PNG bytes and its report.

``python scripts/still-harness.py flags <recipe> [<preset path>]`` prints the flags for a preset.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HARNESS_SOURCE = ROOT / "scripts" / "engine-harness" / "still_preview.rs"
EXAMPLE = "library_still_preview"
EXAMPLE_PATH = Path("crates") / "ascii-render" / "examples" / f"{EXAMPLE}.rs"
# ``CELL_FONT_V2_CHARACTERS`` in ``crates/ascii-render/examples/support/cell_font.rs`` at the pin.
CELL_FONT_V2_CHARACTERS = " .-=#/\\|+*'~:;,_\"ox"
FITS = {"contain", "cover", "stretch"}
MATCHERS = {"density", "structural"}
# Settings the harness maps; every other setting must be one it does not need to render a still.
MAPPED = {
    "grid.columns", "grid.fit", "grid.anchor-x", "grid.anchor-y", "conversion.matcher",
    "conversion.edge-strength", "conversion.contrast", "conversion.gamma", "color.mode",
    "color.foreground", "color.background", "charset.mode", "charset.custom",
}
# Settings with no effect on a single converted still (presentation cadence and transitions).
PRESENTATION_ONLY = {"playback.fps", "transition.on-resume"}
RUN_TIMEOUT = 3600


class HarnessError(Exception):
    pass


def harness_sha256() -> str:
    return hashlib.sha256(HARNESS_SOURCE.read_bytes()).hexdigest()


def _number(settings: dict, key: str, default: float, low: float, high: float) -> float:
    value = settings.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise HarnessError(f"{key} = {value!r} is outside the harness range [{low}, {high}]")
    return float(value)


def _colour(settings: dict, key: str, default: str) -> str:
    value = settings.get(key, default)
    if not isinstance(value, str) or len(value) != 9 or not value.startswith("#") or value[7:].lower() != "ff":
        raise HarnessError(f"{key} = {value!r} must be an opaque #rrggbbff colour")
    try:
        int(value[1:], 16)
    except ValueError:
        raise HarnessError(f"{key} = {value!r} is not hexadecimal") from None
    return "#" + value[1:7].lower()


def _text(value: float) -> str:
    return repr(float(value))


def flags(settings: object, fit: str | None = None) -> list[str]:
    """Harness flags for ``settings`` (``fit`` overrides ``grid.fit``, used by contain fallbacks)."""
    if not isinstance(settings, dict):
        raise HarnessError("settings must be an object")
    unknown = sorted(set(settings) - MAPPED - PRESENTATION_ONLY)
    if unknown:
        raise HarnessError(f"the still harness does not map {unknown}")
    chosen = fit if fit is not None else settings.get("grid.fit", "contain")
    if chosen not in FITS:
        raise HarnessError(f"grid.fit = {chosen!r} is not one of {sorted(FITS)}")
    matcher = settings.get("conversion.matcher", "density")
    if matcher not in MATCHERS:
        raise HarnessError(f"conversion.matcher = {matcher!r} is not one of {sorted(MATCHERS)}")
    if settings.get("color.mode", "monochrome") != "monochrome":
        raise HarnessError("the still harness converts monochrome only (color.mode = monochrome)")
    out = ["--fit", chosen,
           "--anchor-x", _text(_number(settings, "grid.anchor-x", 0.5, 0.0, 1.0)),
           "--anchor-y", _text(_number(settings, "grid.anchor-y", 0.5, 0.0, 1.0)),
           "--matcher", matcher,
           # The registry allows 0..2; the pinned engine's edge gain is bounded to [0, 1].
           "--edge", _text(_number(settings, "conversion.edge-strength", 0.0, 0.0, 1.0)),
           "--contrast", _text(_number(settings, "conversion.contrast", 1.0, 0.0, 4.0)),
           "--gamma", _text(_number(settings, "conversion.gamma", 1.0, 0.1, 4.0)),
           "--foreground", _colour(settings, "color.foreground", "#ffffffff"),
           "--background", _colour(settings, "color.background", "#000000ff")]
    if out[-3] == out[-1]:
        raise HarnessError("color.foreground and color.background must differ")
    mode = settings.get("charset.mode", "custom" if "charset.custom" in settings else None)
    if mode is not None:
        charset = settings.get("charset.custom")
        if mode != "custom" or not isinstance(charset, str):
            raise HarnessError("the still harness needs charset.mode = custom with charset.custom")
        if " " not in charset or len(set(charset)) != len(charset):
            raise HarnessError("charset.custom must hold unique glyphs including a space")
        missing = sorted(set(charset) - set(CELL_FONT_V2_CHARACTERS))
        if missing:
            raise HarnessError(f"charset.custom glyphs {missing} are not in the source-generated cell font")
        out += ["--charset", charset]
    return out


def command_text(image: str, layout: str, args: list[str]) -> str:
    """The reproducible command recorded in receipts (portable paths, shell-quoted glyph set)."""
    shown = [f"'{arg}'" if index and args[index - 1] == "--charset" else arg for index, arg in enumerate(args)]
    return (f"cargo run --release -p ascii-render --example {EXAMPLE} -- --out <dir> --image {image} "
            f"--layout {layout} " + " ".join(shown))


def _git(checkout: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, timeout=600)
    if done.returncode != 0:
        raise HarnessError(f"git {' '.join(args[:3])} failed: {done.stderr.strip()[-600:]}")
    return done.stdout


def _target_dir(checkout: Path) -> Path:
    return Path(os.environ.get("CARGO_TARGET_DIR") or checkout / "target")


def build(checkout: Path, commit: str) -> Path:
    """Builds the harness against ``commit`` and returns the executable."""
    worktree = checkout / "target" / "library-harness" / "engine"
    if worktree.is_dir() and (worktree / ".git").exists():
        if _git(worktree, "rev-parse", "HEAD").strip() != commit:
            _git(worktree, "checkout", "--quiet", "--detach", commit)
    else:
        if worktree.exists():
            shutil.rmtree(worktree)
        worktree.parent.mkdir(parents=True, exist_ok=True)
        _git(checkout, "worktree", "prune")
        _git(checkout, "worktree", "add", "--quiet", "--detach", str(worktree), commit)
    target = worktree / EXAMPLE_PATH
    if target.exists():
        target.unlink()
    dirty = _git(worktree, "status", "--porcelain").strip()
    if dirty:
        raise HarnessError(f"the harness worktree has local changes: {dirty[:300]}")
    shutil.copyfile(HARNESS_SOURCE, target)
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(_target_dir(checkout))
    env.setdefault("CARGO_BUILD_JOBS", "4")
    done = subprocess.run(["cargo", "build", "--quiet", "--release", "--locked", "-p", "ascii-render", "--example",
                           EXAMPLE], cwd=worktree, env=env, capture_output=True, text=True, timeout=RUN_TIMEOUT)
    if done.returncode != 0:
        raise HarnessError(f"cargo build of the still harness failed:\n{done.stderr.strip()[-3000:]}")
    suffix = ".exe" if sys.platform == "win32" else ""
    exe = _target_dir(checkout) / "release" / "examples" / f"{EXAMPLE}{suffix}"
    if not exe.is_file():
        raise HarnessError(f"{exe} was not built")
    return exe


def render(exe: Path, image: Path, layout: str, args: list[str], present: int = 0) -> tuple[bytes, str]:
    """(engine PNG, harness stdout) for one preview."""
    with tempfile.TemporaryDirectory(prefix="asciiwall-still-") as tmp:
        command = [str(exe), "--out", tmp, "--image", str(image), "--layout", layout, "--name", "still", *args]
        if present:
            command += ["--present", str(present)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=RUN_TIMEOUT)
        if done.returncode != 0:
            raise HarnessError(f"the still harness failed: {(done.stderr or done.stdout).strip()[-1500:]}")
        return (Path(tmp) / "still.png").read_bytes(), done.stdout


def frame_hash(stdout: str) -> str:
    for line in stdout.splitlines():
        if line.startswith("frame "):
            return line.split()[1]
    raise HarnessError("the still harness printed no frame line")


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3) or argv[0] != "flags":
        print("usage: still-harness.py flags <recipe> [<preset path>]", file=sys.stderr)
        return 2
    recipe = Path(argv[1])
    document = json.loads((recipe / (argv[2] if len(argv) == 3 else "manifest-source.json")).read_text(encoding="utf-8"))
    try:
        print(" ".join(flags(document["settings"])))
    except HarnessError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
