# Wireframe Cube attribution

Wireframe Cube is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game, screen capture or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/compact.json` | Original parameter set (minimum reviewed scale 0.25) | AsciiWall contributors | CC0-1.0 | None |
| `presets/large.json` | Original parameter set (maximum reviewed scale 0.55) | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (120 columns, 10 FPS, slower rotation) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (static pose, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`) at step 2400, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine at step 2400, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Composition

Wireframe Cube is one built-in `cube-wireframe` generator: rotation speed 0.35 (0.35 sixteenths of a turn per second, a symmetric quarter turn about every 11.4 seconds), half-extent 0.45 of the shorter screen half-axis and a pale blue `#9fd8ff` line colour. Rotation is a pure function of the simulation step, so the same step always shows the same pose. Scale is the editable parameter: the `compact` (0.25) and `large` (0.55) presets are the minimum and maximum reviewed scales.

Scene 1.0 controls can bind only registered portable settings, not node parameters, so the cube's scale is edited by choosing a preset rather than by a free slider. The generator places the cube with the engine's responsive centred layout, sized from the shorter screen side. Sampling the pinned engine every 10 steps across a full symmetric period (1.5 degree pose steps over a quarter turn) shows every reviewed scale inside the frame in both preview layouts: at the large scale the closest approach is 2 cells from the top edge in wide (200 x 56) and 5 cells from the sides in portrait (68 x 120). Larger scales were rejected because their rotating corners reach the frame edge.

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`cube-wireframe`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Reduced motion

`presets/reduced-motion.json` sets the rotation speed to 0, so the cube holds one static pose at 1 FPS. The static fallback (`fallback.png`) is a single approved frame of the default scene and is the reduced-motion presentation hosts show.

## Optional feeds

No scene in this recipe has a reaction node and the manifest declares no optional capability: the cube needs no pointer, click, window or microphone observation, and the engine hands its generator no observation snapshots. It plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
