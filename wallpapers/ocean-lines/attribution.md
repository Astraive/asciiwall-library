# Ocean Lines attribution

Ocean Lines is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/tide.json` | Original parameter set (broader, slower layers in darker blue, 15 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (120 columns, 10 FPS, two simpler lower-frequency layers) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (both layers motionless, same composite) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`), 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`composite`, `waves`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Design

Every preset is exactly two `waves` generators feeding one binary `composite` (`over`): the fine `current` on slot 0 and the broad `swell` on slot 1, one incoming edge per slot, so every node contributes to the output. Swell opacity 0.6 keeps the swell glyphs where the swell is visible while the deep current shows through the swell troughs as thin lines. The graph stays within the reviewed budget of 4 generators and 16 nodes, and each preset's grid within the preset cell budget. Two full-grid wave layers cost about twice one layer, so the quality preset runs at 200 columns and 20 FPS rather than the brief's proposed 240 columns and 30 FPS: the 240 x 68 / 30 FPS candidate measured above the reviewed 5% CPU quality budget on the reference machine.

## Reduced motion

The static fallback (`fallback.png`) is the reduced-motion presentation: a single approved frame of the composited layers rendered by the pinned engine at a later step than `preview.png`. `presets/reduced-motion.json` keeps the same two-layer composite with both wave speeds 0.

## Optional feeds

No preset has a reaction node: Ocean Lines requires and declares no pointer, window or microphone observer and plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
