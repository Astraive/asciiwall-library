# Source-Kind and Package/Catalog Conformance (`LQA-004`)

`scripts/conformance-run.py run` proves, on the host it runs on, that library-built packages and catalogs agree with the pinned engine. It imports every built package through the reviewed `asciiwall` CLI. The run writes one JSON evidence record. The record for the reviewed pin on Windows is `reviews/gates/L3/conformance-windows.json`.

```sh
python scripts/conformance-run.py run --engine-bin <reviewed asciiwall.exe> --work <scratch dir> \
  --evidence reviews/gates/L3/conformance-windows.json
python scripts/conformance-run.py check reviews/gates/L3/conformance-windows.json
```

The run refuses a checkout with uncommitted changes, because evidence must name the exact library revision. `--allow-dirty` exists for local trials, and it marks the record as not evidence. `check-repository.py` applies `check` to the committed record.

## 1. What One Run Covers

| Area | How it is exercised | Pass condition |
| --- | --- | --- |
| Engine identity | `build-library.py` verifies the executable against the lock's reviewed digest before it starts. | Digest equals `schemas/engine-schema-lock.json`. |
| Source kinds | See section 2. | Every buildable kind imports cleanly. A blocked kind is recorded as blocked, never as a pass. |
| Deterministic pack | The full set is built twice into separate directories. Each build already packs every recipe twice. | Every package, preview, attribution file and receipt is byte-identical across both runs. |
| Clean-machine import | The curated packages become a v1 offline kit (`build-offline-kit.py`). The kit is verified, then every package is imported with `asciiwall --offline package import` into a data root that did not exist before. | `library list` shows every package at its built digest. Every installed file equals its archive entry. No package is applied as a wallpaper. |
| Declared fonts and assets | Each installed `manifest.json` is read back. | Every asset is present at its digest. The recorded `font.face` is the engine's built-in default, so no system font is needed. |
| Malformed packages | [`tests/catalog-fixtures/conformance/malformed-packages.json`](../tests/catalog-fixtures/conformance/malformed-packages.json): 22 cases derived from a freshly built package. | `package validate` and an offline `package import` into a fresh data root give the recorded result. A refused import installs nothing. |
| Signed catalog | A catalog is built from the curated receipts, signed with the committed nonproduction CAT-005 test key, verified over the exact bytes, and its release files are re-hashed. | Verification succeeds, and a one-byte change gives `signature_invalid`. |

## 2. Source Kinds on the Reviewed Pin

| Kind | Status | Evidence |
| --- | --- | --- |
| `scene` | pass | Every curated recipe in `wallpapers/`, plus a scene that references an image through `image-source` (features `scene-v1`, `image-v1`). |
| `image` | pass | `conformance-still`: an image-source fixture. Its pixels are the committed engine render `wallpapers/quiet-waves/fallback.png`, an original CC0 render. It is built with `--fixture`, so its receipt is marked non-publishable and it never enters a catalog. |
| `video` | blocked | Library builds refuse it with `E-SOURCE-BLOCKED`: decoding WebM needs the restricted FFmpeg worker, which library builds do not have. The run also asks the engine for a WebM. At the reviewed pin, `bake --format video` answers `cli.capability-unavailable` (no WebM encoder; only GIF and APNG). |
| `rendered-video` | blocked | Same reasons as `video`. |
| `ascii-clip` | pass | `conformance-clip`: the committed engine render `wallpapers/quiet-waves/fallback.png` baked by `bake --format ascii-clip` (80 columns, 5 fps, 1 s) with the engine's built-in `builtin-mono` face (original, MIT, no third-party font data). The run bakes it twice into different directories under different names and requires byte-identical clips, the font provenance in `result.font`, the engine's own validation to pass and `doctor` to report the writer `conformant`. The library inspects the clip independently (`inspect-media.py`: header, glyph table, frame index, region overlap, every CRC and glyph reference), packs it twice byte-identically, validates it and imports it offline into a fresh data root. Built with `--fixture`, so its receipt is non-publishable and it never enters a catalog. |

Library wallpapers must be original and engine-generated, so fabricated media never stands in for a blocked kind. `ascii-clip` became buildable through the reviewed re-pin to `dc4f5932`, whose `bake` has a built-in face; the lock marks `bake` conformant for that writer only (`LQA-002`). `video` and `rendered-video` become buildable only through a further reviewed re-pin that has a WebM encoder and a decoder available to library builds. FFmpeg is not installed and is not downloaded, so both stay blocked and `LQA-004` stays open.

One engine caveat applies to clip fixtures: `bake` refuses 1920x1080 sources with `cli.resource-limit`. The committed 1600x896 render is within the limit.

## 3. Malformed and Incompatible Packages

The Windows path cases are traversal, absolute and drive-prefixed paths, backslash separators, reserved device names (`con`, `aux`), trailing dots, alternate data streams, uppercase names and case-insensitive collisions. The structural cases are duplicate entries, undeclared entries, digest mismatches, truncated archives, a non-zip file and a missing manifest. Each must be refused with the engine code recorded in the corpus.

Incompatible states:

- A future `format_version` is refused at validation (`package.unsupported-format`).
- A `video` or `rendered-video` package with WebM media passes static validation, but import refuses it with `import.resources` / `codec-unavailable`. Nothing is installed.
- A package that requires an unknown engine feature, or a newer engine version, is installed with its compatibility recorded as **not evaluated** (`ASCIIWALL-RECEIPT.json`: `compatibility.evaluated: false`). The CLI importer does not decide activation. Activation-time feature, codec and version decisions are the engine's `evaluate_compatibility`, which the [compatibility matrix](compatibility-matrix.md) replays at each pin (`LIB-005`). The corpus records this as `ok-unevaluated`, so an engine change in either direction is caught.
- A deflate-compressed copy of a valid package is the positive control. The engine accepts it.

## 4. Platforms

Only Windows is exercised. macOS and Linux runs are deferred by user decision. The evidence record lists them as deferred, and `check` refuses any record that reports them as a pass. Compiling on a platform is not conformance.

## 5. What Keeps `LQA-004` Open

- The `video` and `rendered-video` source kinds (section 2).
- The macOS and Linux runs, which are deferred.
- Promotion of the draft-v1 format, which needs upstream `PKG-012` conformance and this matrix to agree on all five kinds.
