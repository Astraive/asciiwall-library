# Package Authoring Guide

The contributor and reviewer intake contract (local-only path, required evidence, rejection codes and routing) is the [authoring guide](authoring-guide.md). This guide defines how contributors author portable wallpaper recipes for AsciiWall and curated `Astraive/asciiwall-library` submissions once the pinned engine packer (`package pack`, `package validate`, `bake`) ships under `LIB-002` and `LIB-003`.

Normative upstream specifications live in `Astraive/asciiwall`:
- [Format specification](https://github.com/Astraive/asciiwall/blob/main/docs/package/format-specification.md)
- [Manifest JSON Schema](https://github.com/Astraive/asciiwall/blob/main/docs/package/manifest-schema.md)
- [Declarative scene schema](https://github.com/Astraive/asciiwall/blob/main/docs/package/scene-schema.md)
- [Export and reproducibility](https://github.com/Astraive/asciiwall/blob/main/docs/package/export-and-reproducibility.md)
- [Examples and test vectors](https://github.com/Astraive/asciiwall/blob/main/docs/package/examples-and-test-vectors.md)

## 1. Local Authoring vs. Curated Repository Submissions

- **Private local authoring works independently:** You do not need to submit a pull request to `Astraive/asciiwall-library` to pack, validate, import, or share personal `.asciiwall` packages locally.
- **Curated repository intake:** Submissions to `Astraive/asciiwall-library` undergo automated pinned-engine validation, rights/provenance checks, resource-budget inspection, and human curation review.

## 2. Wallpaper Directory Layout (`wallpapers/<slug>/`)

Directory slugs and documentation files must be **lowercase kebab-case** (`a-z`, `0-9`, `-`):

```text
wallpapers/<slug>/
  manifest-source.json    # Build-input descriptor (distinct from published manifest.json)
  scene.json              # Required when source.kind = "scene"
  assets.lock.json        # Digest-pinned origins, byte ceilings, and license refs for fetched inputs
  presets/                # Optional quality, low-power, and reduced-motion preset descriptors
  preview.png             # Static preview image (portrait and wide previews required for featured L2+ review)
  fallback.png            # Static reduced-motion / incompatible fallback image
  attribution.md          # Human-readable credits, origins, modifications, and license obligations
  rights.json             # Machine-readable per-asset rights ledger (LLEG-002)
  recipe.json             # Presets, preview parameters and resource observations (AST-037)
  engine-receipt.json     # Generated: pinned-engine validation and every file digest
  licenses/               # Full license text files referenced by license_files
```

### Build Inputs (`manifest-source.json`) vs. Strict Published `manifest.json`

- Authoring inputs (`manifest-source.json`) describe source metadata, compatible engine/features, portable settings, declared capabilities, and license files, and may omit final computed inventory SHA-256 digests and byte lengths prior to packing.
- **Never distribute `manifest-source.json` as a finished package.** Only the pinned upstream packer (`asciiwall package pack`) resolves all inventoried files and emits strict closed-world `manifest.json` (`format: "asciiwall"`, `format_version: "1.0"`) with actual SHA-256 digests and exact file sizes.
- Never embed the outer `.asciiwall` archive's own SHA-256 inside `manifest.json`; outer archive digests are external to the archive (`ArtifactReceipt` and `catalog.json`).

### Draft Recipe Maintenance (Receipts, Previews, Versions)

Until the pinned packer ships, committed recipes are verified by `scripts/check-recipe.py` against `engine-receipt.json` (see [quality requirements](quality-requirements.md#draft-recipe-intake-ast-039)). Maintainers keep them current as follows:

- **Any recipe file change** (scene, preset, manifest source, attribution, ledger, recipe metadata, license, preview) invalidates the receipt: run `python scripts/refresh-receipt.py wallpapers/<slug> --engine-checkout <asciiwall at the pinned commit>`, which re-runs the engine validator for the recipe and every preset, re-renders every preview, keeps a committed PNG only when its decoded pixels are identical (otherwise `--update-previews` writes the new render, losslessly re-deflated) and rewrites the receipt with every file digest. Bump `version` in `manifest-source.json` whenever the **packaged** bytes change (patch for metadata or preview-only fixes, minor for parameter or preset changes, major when the scene needs a newer scene version or engine feature); library-only curation files (`rights.json`, `recipe.json`, `attribution.md`) are not packaged and need only the refreshed receipt.
- **Engine scene changes** (a new generator descriptor version, changed goldens, or a changed cell font in `crates/ascii-render/examples/support/cell_font.rs`) require regenerating previews from the new commit even when the recipe text is unchanged, so previews always show what the pinned engine actually renders. Never hand-edit a preview or a receipt digest.
- **Still-image recipes** (`source.kind: image`, see the [recipe contract](recipe-contract.md#still-image-recipes-sourcekind-image)) refresh with `python scripts/refresh-receipt.py wallpapers/<slug> --engine-checkout <asciiwall at the pinned commit> --engine-bin <reviewed asciiwall.exe>`: previews come from the library still harness built against the pinned crates, and the reviewed packer packs the recipe and every preset twice (byte-identical) and validates them. Editing `media-source.json` means regenerating the source with `python scripts/generate-still-media.py write <slug>`, which changes the packaged image and so the version.
- **Later-capability scenes** such as `wallpapers/event-horizon/` (scene `1.2`, `event-horizon-v2`, `scene-event-horizon-v2` since `2.0.0`; scene `1.1` and `scene-event-horizon-v1` before) must keep the feature in `engine.features_required`; older hosts then report it as unsupported instead of activating.
- **Moving a recipe to a newer generator version** (for example Event Horizon v1 to v2, AST-040) is a major recipe version: rewrite `scene.json` and every preset for the new node kind and scene version, swap the feature in `manifest-source.json`, extend `scripts/check-recipe.py` with the new kind's bounds while keeping the old kind's checks, then regenerate all three PNGs and the receipt from one clean engine commit. Event Horizon previews come from `cargo run --release -p ascii-render --example event_horizon_preview -- --out <dir> --scene <scene> --layout wide|portrait --step 600` (the scene picks the v1 or v2 model); the receipt records each engine PNG's SHA-256 and size and the decoded `scanline_sha256`, and the committed PNG may only be that file with its IDAT stream losslessly re-deflated at zlib level 9.

## 3. Five Source Kinds and Representation Honesty

Per [Wallpaper modes and editing capabilities](https://github.com/Astraive/asciiwall/blob/main/docs/product/mode-comparison.md):

| `source.kind` | Contents | Editing & Control Honesty |
| --- | --- | --- |
| `scene` | `scene.json` built-in declarative node graph (`scene_version: "1.0"`) | Full character-grid, color, and declared `controls` bound to recognized portable settings |
| `image` | Local decoded raster (`assets/<name>.png`, etc.) converted live | Grid/charset/conversion/color adjustments supported |
| `video` | Local video source decoded in restricted worker | Live playback & conversion settings; codec/license audited |
| `ascii-clip` | Precomputed `.ascii-clip` character stream | Palette/rendering adjustments; **cannot recover lost source pixel detail** |
| `rendered-video` | Pre-baked pixels already showing ASCII graphics | Playback only; **must not advertise editable glyph/charset sliders that cannot change baked pixels** (e.g. `ink-loop`) |

## 4. Portable Path and Archive Safety Rules

Every path inside a recipe and packed `.asciiwall` ZIP must strictly obey:

- Lowercase ASCII only (`[a-z0-9][a-z0-9./-]*`), forward slashes `/`, `<= 240` characters, `<= 8` path components
- **Forbidden:** leading `/`, backslashes `\`, drive letters or colons (`C:`, `:stream`), `..` traversal, `.` components, trailing dots/spaces, duplicate/case-colliding names, Windows reserved device basenames (`con`, `prn`, `aux`, `nul`, `com1`–`com9`, `lpt1`–`lpt9`), symlinks, hard links, encrypted ZIP entries, or nested archives disguised as sources
- **Zero hidden code:** v1 packages cannot contain build scripts, shell commands, JavaScript, WebAssembly, native libraries, plugins, or arbitrary user shaders

## 5. Closed v1 Scene Graph and Portable Controls (`scene.json`)

- **Approved v1 built-in node kinds only:** generators (`solid`, `matrix-rain`, `starfield`, `waves`, `noise-field`, `cube-wireframe`, `image-source`, `video-source`), unary character/pixel effects, passive observers (`pointer-force`, `click-ripple`, `window-avoid`), and binary `composite` (`slot: 0` base, `slot: 1` overlay). Unknown node kinds (including later-capability ideas like `lorenz-attractor` or `ascii-fire`) fail closed in v1.
- **Graph topology:** unique node IDs, acyclic DAG (`<= 128` nodes, `<= 256` edges), strict slot arity (`0` inputs for generators, `1` for unary, `2` for `composite`), and every node must contribute to `output`.
- **Registry-backed controls (`controls[]`):** may bind **only** to the 80 recognized portable visual settings defined in the manifest schema (`grid.*`, `font.*`, `charset.*`, `conversion.*`, `color.*`, `playback.*`, `scene.*`, `effects.*`, `interaction.*`, `transition.*`). A package can **never** set privacy, network, autostart, output assignment, or permission keys.

## 6. Fonts, Locked Assets (`assets.lock.json`), and Private Paths

- **Fonts:** Use approved built-in engine fonts by default. Setting `settings.font.face` to `package-font` requires an inventoried redistributable font file (`<= 16 MiB`) and its full license file in `licenses/` (respecting OFL reserved font names if modified). Never reference creator-local paths or scan system fonts.
- **Fetched media (`assets.lock.json`, `LIB-004`):** original procedural recipes check their sources in and lock nothing (`{"lock_version": 1, "fetched": []}`). Large original media lives in immutable versioned release storage (one `sources-<slug>-<n>` release tag per reviewed source set under `https://github.com/Astraive/asciiwall-library/releases/download/`), never in Git history. Each fetched input is one closed record:

  ```json
  {"path": "assets/aurora.png", "url": "https://github.com/Astraive/asciiwall-library/releases/download/sources-aurora-1/aurora.png",
   "version": "sources-aurora-1", "sha256": "<64 hex>", "size": 123456, "max_bytes": 131072,
   "media_type": "image/png", "license_ref": "assets/aurora.png"}
  ```

  `scripts/resolve-assets.py` accepts only approved source origins (`schemas/approved-origins.json`), an immutable `version` that appears in the URL path, `size <= max_bytes <= 1 GiB`, at most `64` inputs and `256 MiB` in total (the reviewed source-size policy beneath the hard format ceilings), and a complete rights-ledger record whose digest equals the lock, checked **before** any byte is fetched. Mutable `latest` or branch URLs, query strings, `file:` and `http:` URLs, userinfo, IP literals, local host names and dependency-install or script keys are rejected. During a build it follows at most three redirects, each to an approved storage origin, aborts as soon as a declared or streamed length exceeds `max_bytes` or the deadline passes, deletes temporary files on any failure or cancellation, revalidates cache hits against the locked digest and size, and copies only verified bytes into the build staging directory, never into `wallpapers/`.

## 7. Required Metadata, Presets, Capabilities, and Acceptance Examples

### Recipe Metadata (`recipe.json`, `AST-037`)

`recipe.json` is the closed authoring contract for presets, preview parameters and resource evidence. It is library metadata, never part of the published manifest:

- `presets[]`: each preset has an `id`, a `role` (`quality` for the single default, `alternate`, `low-power` or `reduced-motion`, never a generic quality label), the `scene` it uses (`scene.json` or a committed `presets/*.json`), concrete portable `settings` (registered visual setting keys with scalar values; privacy, network, autostart, output and permission keys are refused), declared `capabilities` (a subset of the manifest's, never required), a static `fallback` PNG and `validated_by: engine-receipt.json`, which must hold a passing engine validation for that scene. The quality preset's settings equal the manifest defaults; the low-power preset uses `presets/low-power.json` at `playback.fps` `1..10`; the reduced-motion preset uses `presets/reduced-motion.json` with the manifest's static fallback.
- `previews[]`: the reproducible bake parameters of every receipt preview: layout, scene, columns, rows, step, simulation rate and seed, with network and optional feeds off. They must equal the receipt and the scene's seed.
- `featured_candidate`: featured candidates need wide and portrait previews and restrained defaults (`playback.fps <= 30`), and no preset may require a global observer capability.
- `resource_observations`: either `{"status": "unmeasured", "reason": ...}` or real measurements from a named reference machine (machine, OS build, CPU, GPU and driver, engine commit, preset, layout and grid, FPS, CPU, memory, GPU, idle redraw, time and procedure). Budgets are never recorded as observations.


Per `AST-037` and [Starter wallpaper catalog](https://github.com/Astraive/asciiwall/blob/main/docs/library/starter-wallpaper-catalog.md), every curated recipe requires:

- Name, short summary, real author declaration, SPDX license identifier, source provenance, tags, minimum engine version & required features, required/optional capabilities, quality preset, low-power preset, reduced-motion static fallback, portrait & wide static previews (`preview.png`, `fallback.png`), and measured resource observations from a named reference machine (once measurable with real engine builds — never fabricated badges).
- **Disjoint capabilities:** `capabilities.required` and `capabilities.optional` cannot overlap (`pointer-position`, `pointer-buttons`, `window-rectangles`, `window-state`, `local-clock`). Optional feeds must render cleanly as pass-throughs when denied or offline:
  - `desktop-ripples` must run cleanly as ordinary waves without `pointer-buttons`.
  - `window-wake` must disclose that plain Wayland compositors may not provide `window-rectangles`.
  - `ink-loop` (`rendered-video`) must not expose glyph controls that cannot affect baked pixels.
  - `still-night` must stop continuous redraw when unchanged.

## 8. Scenes written in TypeScript and CSS (scene 1.4, `SDK-013`)

Contributors can write a scene as readable TypeScript and CSS instead of hand-writing `scene.json`. The engine's `asciiwall build` compiles the sources to a scene 1.4 document of data only: style tables and bounded programs for the engine's sandboxed VM, which the engine verifies at import and again at activation. No TypeScript, CSS or other source text is ever packaged (SEC-007). The authoring language, its limits and its diagnostic codes are documented where they are implemented, in the engine repository:

- [Creator guide: authoring scenes in TypeScript and CSS](https://github.com/Astraive/asciiwall/blob/main/docs/engine/authoring-guide.md), with a starfield walkthrough from `asciiwall init` to an imported package. Every command and snippet in it is executed in the engine's CI.
- [Scene program review checklist](https://github.com/Astraive/asciiwall/blob/main/docs/security/scene-program-review-checklist.md): why verified programs are data, the evidence, and the reviewer steps.

### Directory layout

A TypeScript and CSS recipe keeps its sources next to the build descriptor. `scene.json` is a build output, not an input you edit:

```text
wallpapers/<slug>/
  asciiwall.scene.json    # engine project file: id, entry (src/scene.ts), stylesheet (src/style.css), out, package
  src/scene.ts            # the entry module: defineScene(...) from "@asciiwall/sdk"
  src/style.css           # the stylesheet (the CSS visual subset)
  manifest-source.json    # as for every recipe (see section 2)
  scene.json              # build output of `asciiwall build`; committed, and rebuilt by intake
  ...                     # preview.png, fallback.png, licenses/, rights.json, recipe.json and the rest as in section 2
```

Do not commit `scene.map.json` (the source map) or generated `sdk/` type declarations: neither is packaged, and `package pack` refuses TypeScript, CSS and source maps under any name.

### The reproducible rebuild gate

Reviewers read `src/`, not compiled operations. Intake therefore requires that a clean rebuild of the sources with the pinned engine reproduces the committed `scene.json` byte for byte, which is what `asciiwall build <project> --check --reproduce <archive>` checks against a packed archive and `asciiwall build <project> --check` against the committed output. A recipe whose `scene.json` does not match its sources is rejected, and so is any archive that carries a source file. The compiler is deterministic: the `authoring` block of `scene.json` records the compiler version and a hash of the inputs for provenance, and unchanged sources rebuild to identical bytes.

### Current status

This section describes the contract authors can prepare for. It is not yet an accepted intake path: the engine pin recorded in `schemas/engine-schema-lock.json` predates scene 1.4, its packer refuses scene 1.4 documents (`package.unsupported-scene-version`), and the [compatibility matrix](compatibility-matrix.md) reports scene 1.4 recipes as `blocked` on every reviewed-pin profile. TypeScript and CSS recipes become acceptable when the pin moves, in a reviewed maintenance change, to an engine build that includes `asciiwall build` and `scene-program-v1`, and the recipe gate (`scripts/check-recipe.py`) learns the `src/` layout and the rebuild check. Until then, local authoring works with any engine build that has them: `asciiwall init`, `build`, `scene test` and `package pack` need no network and no library submission.
