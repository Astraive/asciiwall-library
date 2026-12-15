# Window Wake attribution

Window Wake is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/drift.json` | Original parameter set (coarser, slower field in a bluer tone, wider window margin, 15 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (100 columns, 10 FPS, slower field, no window observer) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (motionless field, no reaction node) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`), 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`noise-field`, `window-avoid`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Design

Window Wake uses a medium-scale `noise-field` in a muted sea-glass teal so moving windows read as a calm wake rather than a flash; it is deliberately cooler and coarser than Solar Haze.

## Reduced motion

The static fallback (`fallback.png`) is the reduced-motion presentation: a single approved frame of the default field rendered by the pinned engine at a later step than `preview.png`. `presets/reduced-motion.json` is itself motionless (noise speed 0, no reaction node).

## Optional feeds

The default and drift scenes have one reaction node (`window-avoid`) that consumes only the optional capability `window-rectangles`. Its purpose is to let the field part around open windows (the intended "wake"); it is the built-in avoidance node, not a separate wake node kind, and it never reads window titles, contents or input. Window rectangles are host-limited: Windows supplies them where the user grants the permission, and hosts that cannot (for example plain Wayland sessions without a compositor protocol) never deliver them. With the feed denied, unavailable or turned off by the global observation policy the node is an exact pass-through, so the field stays its intentional base noise. The low-power and reduced-motion presets have no reaction node and run observer-free. Previews are rendered with every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
