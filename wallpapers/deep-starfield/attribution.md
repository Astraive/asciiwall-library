# Deep Starfield attribution

Deep Starfield is an original procedural wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. It is not derived from any film, video, photograph, game, screen capture or other third-party work: no footage or image was converted, traced or sampled. Every visual element is produced by first-party AsciiWall engine generators from the parameters in this recipe.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `scene.json` | Original declarative scene written for this recipe | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original parameter set (120 columns, 10 FPS, 400 stars, slower drift) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original parameter set (motionless seed frame, no reaction node, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Rendered from `scene.json` by the pinned engine (`engine-receipt.json`) at step 2400, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `preview-portrait.png` | Rendered from `scene.json` by the pinned engine at step 2400, 68 x 120 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `fallback.png` | Static approved frame rendered from `scene.json` by the pinned engine at step 3600, 200 x 56 cells | AsciiWall contributors | CC0-1.0 | None after rendering |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Composition

Deep Starfield is a built-in `starfield` generator capped at 900 stars (low-power: 400) with depth 40 and a drift speed of 1.0, followed by one optional `pointer-force` reaction in `repel` mode (radius 8 cells, strength 1.5). The star count is part of the recipe, far beneath the library's 4000-particle budget.

The brief proposes `interaction.pointer.mode = parallax` with a maximum offset of 4 cells. At the pinned engine the parallax mode exists only as a host interaction setting, not as a draft-v1 graph node, so this recipe uses the graph's `pointer-force` node. The engine builds that node with its fixed 4-cell maximum offset (`max_offset_cells` 4), clamps every displacement to it whatever the pointer coordinates are, and only displaces stars within the 8-cell radius: the whole-frame framing never shifts, in wide or portrait.

## Rendering provenance

The scene is a draft-v1 graph of built-in nodes (`pointer-force`, `starfield`) from `Astraive/asciiwall` (scene version 1.0, engine feature `scene-v1`). Previews are executed through the engine's graph compiler, executor and bundled generator sources (`scene_preview` example) and rasterized with a cell font generated from constants in that repository (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The pinned engine commit, the exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Reduced motion

`presets/reduced-motion.json` sets the star speed to 0 and drops the reaction node, so it shows the seeded star positions as a motionless frame at 1 FPS. The engine also suppresses displacement reactions under reduced-motion policy. The static fallback (`fallback.png`) is a single approved frame of the default scene and is the reduced-motion presentation hosts show.

## Optional feeds

The default and low-power scenes have one reaction node (`pointer-force`) that consumes only the optional capability `pointer-position`; the reduced-motion preset has no reaction node and consumes nothing. Purpose of the permission: stars near the pointer are gently pushed aside, never more than 4 cells. With the feed denied, unavailable or turned off by the global observation policy, the node is an exact pass-through, so the wallpaper renders as its plain starfield (neutral, not frozen). The global safe policy always wins over the recipe. Previews are rendered with every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
