# Amber Terminal attribution

Amber Terminal is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game, screen capture or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (100 columns, 10 FPS, shorter 7-cell trails, no trails node) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (motionless, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`) at step 2400, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine at step 2400, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Composition

Amber Terminal is the built-in `matrix-rain` generator tuned as a distinct, sparse amber identity: stream density 0.22, fall speed 2.2, 12-cell trails in amber `#ffb547`, softened by a `trails` node (decay 0.45).

Difference from `matrix-rain` (org.asciiwall.library.matrix-rain): that recipe is dense green rain (density 0.5, speed 4.0, 18-cell trails, `#3ddc84`, 240 columns at 30 FPS) with an optional click ripple. Amber Terminal uses less than half the stream density, a slower fall, shorter trails, a single warm amber palette, 200 columns at 20 FPS and no reaction node at all. It shares the engine generator, not a release identity, scene bytes or previews. The name describes a look: nothing in the recipe runs, emulates or connects to a terminal, shell or command.

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`matrix-rain`, `trails`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Reduced motion

`presets/reduced-motion.json` sets the fall speed to 0 and drops the trails node. At speed 0 the generator holds every stream at its seeded starting offset above the grid, so playing that preset directly shows an almost empty grid; hosts show the static fallback frame (`fallback.png`), a single approved frame of the default amber streams, as the reduced-motion presentation.

## Optional feeds

No scene in this recipe has a reaction node and the manifest declares no optional capability: Amber Terminal needs no pointer, click, window or microphone observation, and the engine hands its generator no observation snapshots. It plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
