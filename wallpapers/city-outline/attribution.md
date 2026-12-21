# City Outline attribution

City Outline is an original still-image wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. Its source image `assets/city-outline.png` was generated in this repository by `scripts/generate-still-media.py` (generator `city-outline` version 1, seed 2309, 1200 x 1200 pixels) from the parameters committed in `media-source.json`. No photograph, scan, stock or search-engine image, map, tracing or other third-party work was used, sampled or referenced: anyone can regenerate the exact pixels with `python scripts/generate-still-media.py check city-outline`.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `assets/city-outline.png` | Original procedural image generated from `media-source.json` | AsciiWall contributors | CC0-1.0 | None |
| `media-source.json` | Original generator record: generator, seed, every parameter, encoder and output digests | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original settings preset (120 columns, density matcher, no edge pass, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original settings preset (the default still, transitions off, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Converted from `assets/city-outline.png` by the pinned engine (`engine-receipt.json`), 200 x 56 cells, cover crop | AsciiWall contributors | CC0-1.0 | Converted to ASCII by the pinned engine |
| `preview-portrait.png` | Converted from `assets/city-outline.png` by the pinned engine, 68 x 120 cells, cover crop | AsciiWall contributors | CC0-1.0 | Converted to ASCII by the pinned engine |
| `fallback.png` | Static fallback converted from `assets/city-outline.png` by the pinned engine, 200 x 56 cells, contain fit | AsciiWall contributors | CC0-1.0 | Converted to ASCII by the pinned engine |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Composition

City Outline is an invented night skyline: a back row of dim towers, a front row of outlined towers with seeded static window lights, three stepped landmark towers (the tallest carries a spire), a ribbed dome on a drum, sparse stars and a rippled harbour reflection below the quay line. It depicts no real city, building or skyline. Outlines are bright and fills dark so the silhouette stays legible at low column counts.

## Generation provenance

Procedural: an invented skyline of seeded back and front building rows with setbacks under a central height envelope, three stepped landmark towers (one with a spire), a ribbed dome, seeded static window lights, sparse stars and a rippled harbour reflection. It depicts no real city, building or skyline and uses no photograph, map or third-party image.

The generator uses a SplitMix64 pseudo-random sequence and only IEEE-754 addition, subtraction, multiplication, division and square root, so the pixels are identical on every conforming Python 3.12+ host. The encoded PNG is 8-bit grayscale with filter type 0 deflated at zlib level 9; `media-source.json` records the zlib version and both the pixel and file digests.

## Conversion settings

The default (quality) settings convert at 240 columns with the pinned engine's structural matcher (`conversion.matcher: structural`), bounded radius-one edge emphasis (`conversion.edge-strength: 0.5`), monochrome `#f2dfb8` on `#0a0a10` and the glyph set ` .,:;-=+*#/|_~ox` from the source-generated cell font. The low-power preset converts once at 120 columns with the density matcher and no edge pass; the reduced-motion preset is the same static image as the default with resume transitions off. A still image never animates: every preset presents at 1 FPS and converts exactly once.

## Crop anchors

Default settings use `grid.fit: cover` with `grid.anchor-x: 0.5` and `grid.anchor-y: 0.28`. The wide crop keeps the full width from just above the spire to just below the quay line, so the whole skyline identity (spire tower, flanking landmarks, dome) is in frame; the portrait crop keeps the full height of a central strip with the spire tower, its two flanking landmarks and their reflections. The dome and outer towers fall outside the portrait strip: that is the disclosed portrait tradeoff. `fallback.png` uses `contain` and shows the whole composition.

## Rendering provenance

The pinned engine has no image preview example, so previews come from the library still harness `scripts/engine-harness/still_preview.rs`, compiled against the reviewed engine commit: the engine's own PNG decoder (`ascii-media`), stage-cached conversion pipeline (`ascii-convert`) and static rasterizer (`ascii-render`) with a cell font generated from constants in `Astraive/asciiwall` (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The reviewed pinned packer packed the recipe and each preset twice byte-identically and validated them. The engine commit, harness digest, exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Optional feeds

City Outline declares no capability and consumes no pointer, click, window or microphone observation. It plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
