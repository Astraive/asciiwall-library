#!/usr/bin/env python3
"""Per-recipe change scope (docs/recipe-contract.md): one starter recipe change touches one slug.

A starter-recipe change (``AST-...``) may add or modify only:

* ``wallpapers/<slug>/**``: the recipe, its previews and its engine receipt;
* ``reviews/<slug>/**``: its pending human review record.

Its built outputs (``packages/<slug>-<version>.asciiwall``, ``receipts/<slug>-<version>.json``,
``previews/<slug>-<version>-*.png``) are release assets from ``scripts/build-library.py`` and never
enter Git. Shared files (collections, the featured selection, schemas, scripts, docs, other
recipes) change only in maintainer changes, so dozens of recipe changes merge without conflicts.

``--base REF`` compares ``REF...HEAD`` plus uncommitted changes; ``--slug`` names the expected
recipe (otherwise the single slug found). Reads git metadata only.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _git(args: list[str], root: Path) -> list[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=120, env=env)
    if done.returncode != 0:
        raise ValueError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]


def changed_paths(base: str, root: Path = ROOT) -> list[str]:
    paths = set(_git(["diff", "--name-only", f"{base}...HEAD"], root))
    paths |= set(_git(["diff", "--name-only", "HEAD"], root))
    paths |= set(_git(["ls-files", "--others", "--exclude-standard"], root))
    return sorted(paths)


def scope_errors(paths: list[str], slug: str | None = None) -> tuple[str | None, list[str]]:
    """(the recipe slug, errors) for a starter-recipe change touching ``paths``."""
    slugs = sorted({p.split("/")[1] for p in paths if p.startswith(("wallpapers/", "reviews/")) and p.count("/") >= 2
                    and p.split("/")[1] != "gates"})
    if slug is None:
        if len(slugs) != 1:
            return None, [f"a recipe change touches exactly one slug; found {slugs or 'none'}"]
        slug = slugs[0]
    if not SLUG.fullmatch(slug):
        return None, [f"{slug!r} is not a kebab-case recipe slug"]
    allowed = (f"wallpapers/{slug}/", f"reviews/{slug}/")
    errors = [f"{path}: outside the recipe scope {', '.join(a + '**' for a in allowed)}"
              for path in paths if not path.startswith(allowed)]
    return slug, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main", help="merge base ref (default: origin/main)")
    parser.add_argument("--slug", help="the recipe this change delivers")
    args = parser.parse_args(argv)
    try:
        paths = changed_paths(args.base)
    except (ValueError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    slug, errors = scope_errors(paths, args.slug)
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print("FAIL: a starter recipe change touches only wallpapers/<slug>/ and reviews/<slug>/ "
              "(docs/recipe-contract.md).", file=sys.stderr)
        return 1
    print(f"PASS: {len(paths)} changed path(s), all inside wallpapers/{slug}/ and reviews/{slug}/.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
