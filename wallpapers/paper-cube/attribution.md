# Paper Cube attribution

Paper Cube is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (100 columns, same still pose) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (the same still pose with background motion off) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`) at step 600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine at step 600, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`cube-wireframe`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Static execution

The cube has rotation speed 0 and the default settings stop the scene clock (`scene.time-scale` 0) at a 1 FPS presentation ceiling, so the pose never changes: after the first frame there is nothing to advance, and a host has no changed frame to present until the display itself changes. The cube is drawn in the engine's aspect-correct hosted layout, scaled to the shorter side of the grid, so it stays a recognisable cube in both wide and portrait previews. `preview.png` (step 600) and `fallback.png` (step 3600) are pixel-identical renders of the same pose.

## Reduced motion

The reduced-motion presentation is the identical static scene: `presets/reduced-motion.json` is the default pose with `scene.background-motion` off, and `fallback.png` is its static frame.

## Optional feeds

No scene or preset in this recipe has a reaction node, so it consumes no optional capability (no pointer, window or microphone observer) and plays identically with every optional feed and the network off. Previews are rendered with every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
