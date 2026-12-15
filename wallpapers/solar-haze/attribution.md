# Solar Haze attribution

Solar Haze is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/dusk.json` | Original parameter set (broader, slower haze in a deeper copper, longer trails, 15 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (100 columns, 10 FPS, slower haze, no trails) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (motionless haze) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`), 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`noise-field`, `trails`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Design

Palette: one muted amber (`#e8a25a`) and, in the dusk preset, a deeper copper (`#c9744a`), both below full saturation and brightness so the haze stays a background. Compared with mist-field (a cool grey-blue `#8790a3` noise field at scale 10 in the same Abstract collection) Solar Haze is warm, uses a different noise scale (1.6, and 1.0 in dusk), and adds a `trails` node so density changes cross-fade instead of stepping; compared with window-wake it is warm rather than sea-glass teal and has no window reaction. There is no strobing and nothing flashes.

## Reduced motion

The static fallback (`fallback.png`) is the reduced-motion presentation: a single approved frame of the warm haze rendered by the pinned engine at a later step than `preview.png`. `presets/reduced-motion.json` is itself motionless (noise speed 0, no trails).

## Optional feeds

No preset has a reaction node: Solar Haze requires and declares no pointer, window or microphone observer and plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
