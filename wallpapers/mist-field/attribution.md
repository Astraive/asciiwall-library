# Mist Field attribution

Mist Field is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game, screen capture or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (100 columns, 10 FPS, slower change) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (static mist, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`) at step 2400, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine at step 2400, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Composition

Mist Field is one built-in `noise-field` generator: feature scale 10, a slow evolution speed of 0.2 and a single muted blue-grey `#8790a3`. One colour on the backdrop bounds the contrast, and the continuous seeded noise changes smoothly from step to step, so the default motion has no hard cuts or flash-like transitions.

Flash safety comes from the generator, not from post-processing: the field is a continuous function of position and time, so consecutive frames differ only by a slow drift of the same shapes. A reviewer should still sample frames across the preview interval to confirm it.

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`noise-field`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Reduced motion

`presets/reduced-motion.json` sets the evolution speed to 0, so the field is a single static mist pattern at 1 FPS. The static fallback (`fallback.png`) is a single approved frame of the default scene and is the reduced-motion presentation hosts show.

## Optional feeds

No scene in this recipe has a reaction node and the manifest declares no optional capability: Mist Field needs no pointer, click, window or microphone observation, and the engine hands its generator no observation snapshots. It plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
