# Rain Duet attribution

Rain Duet is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/calm.json` | Original parameter set (sparser, slower layers, 24 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (120 columns, 10 FPS, sparse layers, short trails, no trails effect) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (both layers motionless, no trails effect) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`) at step 2400, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine at step 2400, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`composite`, `matrix-rain` (two nodes, `rain-far` and `rain-near`), `trails`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Layers and budget

The two rain layers are separate `matrix-rain` nodes. The engine derives each node's random stream from the scene seed and the node id (`derive_node_seed`: FNV-1a-64 over a versioned domain, the u32 scene seed and the id, then a SplitMix64 finalizer), so `rain-far` and `rain-near` are reproducible for seed 1717 and distinct from each other. The `composite` node lays the near layer over the far layer on one grid: the output is still one frame of the host's cells. The engine's aggregate particle estimate sums every `matrix-rain` node (`ceil(cells x density)` each), so the two layers together count as density 0.5 in the default scene, the same as one single-layer rain, and two layers cannot bypass the particle or cell limits.

## Reduced motion

The static fallback (`fallback.png`) is the reduced-motion presentation: a single approved frame of the default duet, rendered by the pinned engine at a later step than `preview.png`. `presets/reduced-motion.json` is itself motionless (both layers at speed 0, no trails effect, no reaction node) and turns `scene.background-motion` off. At speed 0 each layer holds its streams at their seeded starting offsets above the grid, so playing that preset directly shows an almost empty grid; hosts show the static fallback frame instead.

## Optional feeds

No scene or preset in this recipe has a reaction node, so it consumes no optional capability (no pointer, window or microphone observer) and plays identically with every optional feed and the network off. Previews are rendered with every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
