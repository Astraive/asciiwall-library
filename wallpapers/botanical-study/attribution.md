# Botanical Study attribution

Botanical Study is an original still-image wallpaper by AsciiWall contributors, dedicated to the public domain under CC0 1.0. Its source image `assets/botanical-study.png` was generated in this repository by `scripts/generate-still-media.py` (generator `botanical-study` version 1, seed 2207, 1200 x 1200 pixels) from the parameters committed in `media-source.json`. No photograph, scan, stock or search-engine image, map, tracing or other third-party work was used, sampled or referenced: anyone can regenerate the exact pixels with `python scripts/generate-still-media.py check botanical-study`.

## Inventory

| File | Origin | Author / rights holder | License | Modifications |
| --- | --- | --- | --- | --- |
| `assets/botanical-study.png` | Original procedural image generated from `media-source.json` | AsciiWall contributors | CC0-1.0 | None |
| `media-source.json` | Original generator record: generator, seed, every parameter, encoder and output digests | AsciiWall contributors | CC0-1.0 | None |
| `presets/low-power.json` | Original settings preset (120 columns, density matcher, no edge pass, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `presets/reduced-motion.json` | Original settings preset (the default still, transitions off, 1 FPS) | AsciiWall contributors | CC0-1.0 | None |
| `preview.png` | Converted from `assets/botanical-study.png` by the pinned engine (`engine-receipt.json`), 200 x 56 cells, cover crop | AsciiWall contributors | CC0-1.0 | Converted to ASCII by the pinned engine |
| `preview-portrait.png` | Converted from `assets/botanical-study.png` by the pinned engine, 68 x 120 cells, cover crop | AsciiWall contributors | CC0-1.0 | Converted to ASCII by the pinned engine |
| `fallback.png` | Static fallback converted from `assets/botanical-study.png` by the pinned engine, 200 x 56 cells, contain fit | AsciiWall contributors | CC0-1.0 | Converted to ASCII by the pinned engine |
| `manifest-source.json` | Original build-input descriptor | AsciiWall contributors | CC0-1.0 | None |
| `assets.lock.json` | Original; declares no fetched inputs | AsciiWall contributors | CC0-1.0 | None |
| `rights.json` | Original machine-readable rights ledger for every asset above | AsciiWall contributors | CC0-1.0 | None |
| `recipe.json` | Original preset, preview-parameter and resource-observation metadata | AsciiWall contributors | CC0-1.0 | None |
| `licenses/cc0-1.0.txt` | Creative Commons CC0 1.0 Universal legal code, verbatim | Creative Commons | Legal text, reproduced unmodified | None |

## Composition

Botanical Study is one ovate leaf with a finely serrated margin, drawn in a rotated leaf frame: a tapering midrib, eleven pairs of alternate secondary veins that arch toward the tip with seeded jitter, a reticulate tertiary net and a faint fractal tone texture over a dark vignette. The bright midrib, veins and margin are the structure the edge-aware structural matcher turns into fine line glyphs.

## Generation provenance

Procedural: one ovate leaf drawn in a rotated leaf frame, with a serrated margin, a tapering midrib, curved alternate secondary veins with seeded jitter, a reticulate tertiary vein net and a fractal tone texture over a dark vignette. Bright midrib, veins and margin give edge-aware conversion clear structure. No photograph, scan or third-party image is used.

The generator uses a SplitMix64 pseudo-random sequence and only IEEE-754 addition, subtraction, multiplication, division and square root, so the pixels are identical on every conforming Python 3.12+ host. The encoded PNG is 8-bit grayscale with filter type 0 deflated at zlib level 9; `media-source.json` records the zlib version and both the pixel and file digests.

## Conversion settings

The default (quality) settings convert at 240 columns with the pinned engine's structural matcher (`conversion.matcher: structural`), bounded radius-one edge emphasis (`conversion.edge-strength: 0.5`), monochrome `#cfe3c0` on `#090e0a` and the glyph set ` .,:;-=+*#/|_~ox` from the source-generated cell font. The low-power preset converts once at 120 columns with the density matcher and no edge pass; the reduced-motion preset is the same static image as the default with resume transitions off. A still image never animates: every preset presents at 1 FPS and converts exactly once.

## Crop anchors

Default settings use `grid.fit: cover` centred (`grid.anchor-x: 0.5`, `grid.anchor-y: 0.5`). The leaf lies almost horizontally across the square canvas, so a wide crop shows the whole blade from base to tip; a portrait crop shows a central cross-section of the blade (margin, veins and midrib), a deliberate detail study rather than the whole leaf: that is the disclosed portrait tradeoff. `fallback.png` uses `contain` and shows the whole leaf.

## Rendering provenance

The pinned engine has no image preview example, so previews come from the library still harness `scripts/engine-harness/still_preview.rs`, compiled against the reviewed engine commit: the engine's own PNG decoder (`ascii-media`), stage-cached conversion pipeline (`ascii-convert`) and static rasterizer (`ascii-render`) with a cell font generated from constants in `Astraive/asciiwall` (`crates/ascii-render/examples/support/cell_font.rs`); no system or third-party font is embedded, sampled or redistributed. The reviewed pinned packer packed the recipe and each preset twice byte-identically and validated them. The engine commit, harness digest, exact commands and the SHA-256 of every file are recorded in `engine-receipt.json`.

## Optional feeds

Botanical Study declares no capability and consumes no pointer, click, window or microphone observation. It plays identically with the network and every optional feed off.

## Obligations

None. CC0 1.0 waives copyright and related rights to the extent possible; credit to "AsciiWall contributors" is appreciated but not required.
