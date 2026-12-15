# Quiet Waves attribution

Quiet Waves is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game, screen capture or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (100 columns, 10 FPS, slightly slower drift) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (motionless waves at phase zero, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`) at step 2400, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine at step 2400, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Composition

Quiet Waves is a single built-in `waves` field: amplitude 10 (the generator's full coverage range, so every trough falls to blank cells), two crests across the longer side of the screen and a drift of 0.125 cycles per second (one wavelength every eight seconds). The muted slate colour `#5d6775` keeps the crest bands low in contrast against the backdrop, and the composition is the same diagonal band structure at every moment: only its phase drifts.

The pinned engine's `waves` generator maps a sine centred on half coverage onto the glyph ramp, so its average glyph density is fixed by the engine rather than by the recipe. Quiet Waves keeps the screen quiet with full-range amplitude (wide blank troughs), few crests and a dim palette, not with a sparser field; a curator should judge whether this reads as low-density.

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`waves`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Reduced motion

`presets/reduced-motion.json` sets the wave speed to 0, so the field holds the phase-zero pose: the same diagonal bands, motionless, at 1 FPS. The static fallback (`fallback.png`) is a single approved frame of the default scene and is the reduced-motion presentation hosts show.

## Optional feeds

No scene in this recipe has a reaction node and the manifest declares no optional capability: Quiet Waves needs no pointer, click, window or microphone observation, and the engine hands its generator no observation snapshots. It plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
