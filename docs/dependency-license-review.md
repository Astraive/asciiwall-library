# Dependency License Review: Fonts and Native Media (`LLEG-003`)

Declared licenses are evidence, never a legal determination. This page records what the library actually ships and what it does not, so a release cannot inherit obligations nobody reviewed. Policy background: [license policy](license-policy.md) and [licensing and review](licensing-and-review.md).

## 1. Embedded fonts

[`scripts/check-fonts.py`](../scripts/check-fonts.py) is the executable review. A package may select `settings["font.face"] = "package-font"` only when it ships an inventoried font that passes every check; anything else resolves to the engine's `builtin-mono` face and the font file is never embedded. Creator-local paths (absolute, `~`, drive letters, `..`, backslashes, anything outside `fonts/`) are never resolved. Personal local-font use grants no bundle rights.

| Check | Code when it fails |
| --- | --- |
| Path stays inside the recipe under `fonts/` | `L-FONT-LOCAL-PATH` |
| File exists, parses as bounded TrueType (`head`, `name`, `OS/2`, `cmap`, `glyf`, `loca`, `hhea`, `hmtx`, `maxp`) and matches the declared SHA-256 | `L-FONT-MISSING`, `L-FONT-MALFORMED`, `L-FONT-DIGEST` |
| Declared license is `OFL-1.1`, `CC0-1.0` or `Apache-2.0`, and the grant is not personal or desktop use | `L-FONT-LICENSE-UNKNOWN`, `L-FONT-PERSONAL-USE` |
| The complete license text ships with the package (not a pointer or identifier) and the font's own license record (name ID 13) agrees with the declaration | `L-FONT-LICENSE-TEXT`, `L-FONT-LICENSE-MISMATCH` |
| `OS/2.fsType` allows embedding (installable or editable; restricted and preview-and-print are blocked) | `L-FONT-EMBEDDING` |
| A modified OFL font does not keep a Reserved Font Name in its family, full or typographic names | `L-FONT-RESERVED-NAME` |

An approved font yields its required notices (copyright line and license file); a blocked font yields the codes, `builtin-mono` and a resolved manifest without the font.

Fixtures under [`tests/license-fixtures/fonts/`](../tests/license-fixtures/fonts/) are original minimal TrueType files authored by the generator in `check-fonts.py` (CC0-1.0): one approved font, plus blocked fixtures for a modified OFL font keeping its Reserved Font Name with only a license pointer, a restricted-embedding font, a creator-local system font, a digest changed after review, a license that disagrees with the font and a path escaping the recipe. `check-fonts.py check` regenerates the fonts byte for byte and replays every case; [`engine-receipt.json`](../tests/license-fixtures/fonts/engine-receipt.json) records the reviewed engine (`01c4030c`) packing the approved and blocked fixtures: the approved archive embeds the font, the blocked archives carry no font and select `builtin-mono`, and the engine refuses `package-font` without a declared font. The engine packs font bytes without parsing them, so a truncated font is accepted by the engine and stopped only by this review (`L-FONT-MALFORMED`); the receipt records that honestly.

No curated recipe currently embeds a font: both use the built-in face. `scripts/check-repository.py` runs the font review on every check.

## 2. Native media dependencies (FFmpeg)

The library never links or ships FFmpeg. The reviewed engine executable is built by `scripts/build-engine.py --check` with default Cargo features; `video-ffmpeg` (the `ffmpeg-sys-next` 9.1.1 wrapper, WTFPL) is an opt-in feature that the lock's reproducible build does not enable, so the reviewed executable contains no FFmpeg code and the compatibility matrix reports video decoding as disabled (`codec-disabled`). Library source-kind policy blocks `video` and `rendered-video` recipes (`E-SOURCE-BLOCKED`, see [CI and release](ci-and-release.md)).

For reference, the application repository's review records the profile it would use for an optional native helper (Windows x64): FFmpeg 9.1 from the signed upstream archive, unpatched, dynamic linking, LGPL-2.1-or-later only (no `--enable-gpl`, `--enable-version3`, `--enable-nonfree`), IVF demuxer and VP8/VP9 decoders only, with `COPYING.LGPLv2.1`, the third-party notice, a source offer and DLLs that stay replaceable. That is the application's distribution, not a library artifact. Wrapper-crate licenses and scanner output are evidence inputs only and do not decide the combined-work or codec-patent position.

| Toolchain | Shipped by the library | Build-specific record | Disposition |
| --- | --- | --- | --- |
| Pinned engine packer (`asciiwall.exe`, default features) | Used maintainer-side only; never redistributed in packages | `schemas/engine-schema-lock.json` (commit, toolchain, executable SHA-256) | No FFmpeg obligations; reviewed by reproducible build |
| FFmpeg 9.1 helper | No | Application repository `docs/delivery/license-review.md` and ledger | Not distributed. **Open**: any release that includes FFmpeg, a video recipe or a rendered-video preview is blocked until a named reviewer signs off a build-specific record and counsel clears the patent and jurisdiction review, which the application repository lists as pending |

FFmpeg is not installed on the review machine, so no library-side build record exists or is claimed. Producing one needs a person to build the exact pinned configuration, compare the shipped DLLs and notices with the obligations above and sign the disposition; that step is the remaining human item on `LLEG-003`.
