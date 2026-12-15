# Magnetic Stars attribution

Magnetic Stars is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe: the starfield generator in warm ember with an attract-mode pointer-force reaction node.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/gentle.json` | Original parameter set (600 stars, slower drift, smaller and weaker attraction) | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (120 columns, 10 FPS, 500 stars and no pointer-force node (force disabled)) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (static starfield (speed 0), no reaction node) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`), 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`pointer-force`, `starfield`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Reduced motion

The static fallback (`fallback.png`) is the reduced-motion presentation: a single approved frame of the default scene, rendered by the pinned engine at a later step than `preview.png`. The engine suppresses animated generators under reduced-motion policy, and `presets/reduced-motion.json` is itself motionless (static starfield (speed 0), no reaction node).

## Optional feeds

The default and alternate scenes end in one reaction node (`pointer-force`, attract mode, bounded radius and strength) that consumes only the optional capability `pointer-position`. The low-power preset disables the force (no reaction node) and the reduced-motion preset has no reaction node, so neither consumes any feed. With the feed denied, stale, unavailable or turned off by the global observation policy, the node is an exact pass-through, so the wallpaper renders as its neutral base starfield over the transparent backdrop. The node only reads the approved pointer position; it never intercepts desktop input or enables a sensor. Previews are rendered with every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
