"""Loads the repository's kebab-case scripts as modules for the stdlib unittest suite."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def recipe_version(slug: str) -> str:
    """The committed ``manifest-source.json`` version of ``wallpapers/<slug>``, so tests that build the real
    recipe follow its version bumps instead of hard-coding one."""
    manifest = ROOT / "wallpapers" / slug / "manifest-source.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]


EVENT_HORIZON_VERSION = recipe_version("event-horizon")


def load_script(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
