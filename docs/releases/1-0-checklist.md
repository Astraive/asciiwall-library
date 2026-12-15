# Library 1.0 Candidate Checklist (`LREL-004`)

This is the release-candidate audit for the compatible library 1.0. It is generated evidence plus decisions. Every row links to the record that substantiates it.

The machine-readable bill of materials is [`reviews/gates/L3/release-candidate-1.0.json`](../../reviews/gates/L3/release-candidate-1.0.json). `scripts/release-candidate.py` derives it from a build at library revision `6c57f934d2f8`, engine `01c4030c0530`. Its blockers are computed, never typed by hand.

**Status: candidate, not ready for release.** Five blockers are open (section 3). Each one needs its owner's decision. Nothing in this candidate is a published or downloadable wallpaper.

```sh
python scripts/build-library.py build wallpapers/* --engine-bin <reviewed asciiwall.exe> --out <scratch>/release
python scripts/release-candidate.py assemble --release <scratch>/release --commit "$(git rev-parse HEAD)" \
  --kit <scratch>/kit --out reviews/gates/L3/release-candidate-1.0.json --environment-status "<observed>"
python scripts/release-candidate.py check reviews/gates/L3/release-candidate-1.0.json --changelog docs/releases/1-0-changelog.md
```

## 1. Gate Evidence

| Requirement | State | Evidence |
| --- | --- | --- |
| Source-kind conformance (`LQA-004`) | Partial: `scene` and `image` pass on Windows. `video`, `rendered-video` and `ascii-clip` are blocked at the reviewed pin. | [`conformance-windows.json`](../../reviews/gates/L3/conformance-windows.json), [conformance matrix](../conformance-matrix.md) |
| Malformed packages, deterministic pack, clean-machine import, signed-catalog vectors | Pass: 22/22 corpus cases, byte-identical double build, 21 curated packages imported offline into a fresh data root, exact-byte signature verified. | Same record |
| Compatibility matrix (`LIB-005`) | Pass at the reviewed pin and the candidate pin | [`compatibility-matrix.json`](../../schemas/compatibility-matrix.json), [compatibility matrix](../compatibility-matrix.md) |
| Immutable artifact receipts and publishing (`LREL-001`) | Rehearsal pass: 14 cases (tamper, unprotected commit, interrupted upload, conflicting version, sequence reuse, rollback, test key for production) | [`release-rehearsal.json`](../../reviews/gates/L3/release-rehearsal.json), [release runbook](../release-runbook.md) |
| Signing and recovery (`LREL-003`) | Rehearsed with nonproduction keys. No production key exists. | [`key-drill-2026-12-15.json`](../../reviews/security/key-drill-2026-12-15.json), [key management runbook](../key-management-runbook.md) |
| Rights and native dependency sign-off (`LLEG-003`) | Fonts: every candidate uses the built-in face, so no font ships. FFmpeg: not shipped and not used by any candidate package. A video or rendered-video release stays blocked on the open build-specific disposition. | [dependency license review](../dependency-license-review.md) |
| Moderation and takedown (`LCOM-003`) | Tabletop recorded | [`tabletop-2026-12-15.json`](../../reviews/moderation/tabletop-2026-12-15.json) |
| Resource reports (`LQA-002`) | All 21 candidates are within the reviewed budgets and have measured observations | `wallpapers/<slug>/recipe.json`, [`recipe-budgets.json`](../../schemas/recipe-budgets.json) |
| Wide and portrait previews | Every candidate ships an engine-rendered 1600x896 wide and 544x1920 portrait preview, plus a fallback | Bill of materials, `previews` per package |
| Curator approvals | **None.** All 21 review records are pending. No collection has a featured member. | `reviews/<slug>/<version>.json`, [`collection-selection.json`](../../reviews/collection-selection.json) |
| v1 offline kit | Built and verified: 21 packages, 63 files plus `SHA256SUMS` (`c1017100c7721b76`) | Bill of materials, `offline_kit` |
| Changelog | [1.0 candidate release notes](1-0-changelog.md) | |

## 2. Candidate Packages

These are the 21 implemented starter recipes, all `scene` sources. They were built twice with byte identity by the reviewed engine and imported by the Windows conformance run at these exact digests. Previews are listed as wide, then portrait.

| Package | Version | SHA-256 (prefix) | Bytes | Previews | Review |
| --- | --- | --- | --- | --- | --- |
| `org.asciiwall.library.amber-terminal` | 1.0.0 | `a44d4e0a7268665c` | 76,049 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.blue-hour` | 1.0.0 | `50e980e41fb695c6` | 188,056 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.constellation-drift` | 1.0.0 | `bc67bfc285c0448b` | 69,050 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.deep-starfield` | 1.0.0 | `6b83d2f2874c83e2` | 172,313 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.desktop-ripples` | 1.0.0 | `03616c67ffc59294` | 255,244 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.event-horizon` | 2.0.1 | `9a234ff7fc2ee93b` | 363,197 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.forest-rain` | 1.0.0 | `ce15d577d67b58d1` | 201,047 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.magnetic-stars` | 1.0.0 | `3a1205107943bad8` | 175,366 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.matrix-rain` | 1.0.0 | `cb49d5228a1da37c` | 176,272 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.mist-field` | 1.0.0 | `bbe8a356793223e1` | 335,144 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.monochrome-orbit` | 1.0.0 | `2b0373cb78efd685` | 60,129 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.ocean-lines` | 1.0.0 | `8459ad65f139bb33` | 355,818 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.paper-cube` | 1.0.0 | `2e9d3329d58cd028` | 58,784 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.paper-waves` | 1.0.0 | `b2f9e8998733b886` | 312,223 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.quiet-waves` | 1.0.0 | `401296b9afe9e0db` | 247,001 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.rain-duet` | 1.0.0 | `44760cb632c8ee55` | 192,715 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.slow-tide` | 1.0.0 | `3e3a5e7c227a7abb` | 294,025 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.solar-haze` | 1.0.0 | `5a13344e4fae4f42` | 529,110 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.still-night` | 1.0.0 | `c3198d0e6b097f64` | 144,217 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.window-wake` | 1.0.0 | `fc7a0c039759bf44` | 501,104 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.wireframe-cube` | 1.0.0 | `85cf470e909898bf` | 56,565 | 1600x896, 544x1920 | pending |

The 21 candidates are the 20 procedural scene briefs (`matrix-rain` through `slow-tide`) plus the original Event Horizon recipe. The other 16 of the 36 briefs are not implemented and are not part of this candidate: the 8 rights-cleared media briefs and the 8 later-capability briefs.

## 3. Open Blockers and Their Owners

| Code | What blocks the release | Owner | Decision needed |
| --- | --- | --- | --- |
| `B-REVIEW` | No candidate has an approved human review. Production staging refuses unreviewed packages (`E-UNREVIEWED`). | Curator (`@NeerajCodz`) | Review each package to be featured, record `approved` with a named reviewer, and select the featured set in `reviews/collection-selection.json`. |
| `B-SOURCE-KINDS` | `video`, `rendered-video` and `ascii-clip` conformance is missing, so the draft format cannot be frozen. | Maintainers | A reviewed engine re-pin with a WebM encoder and decoder available to library builds, and an `ascii-clip` writer with a built-in font. Or an explicit decision to ship 1.0 for `scene` and `image` only and defer the freeze. |
| `B-PLATFORMS` | macOS and Linux runs are deferred. | User | Keep deferred (1.0 then claims Windows only) or schedule the runs. |
| `B-SIGNING-KEY` | No production catalog key or custodians exist. | User | Name the custodians and catalog signer, generate the key in the release environment, and commit `schemas/catalog-signing-keys.json` ([release runbook](../release-runbook.md#5-maintainer-decisions-before-the-first-production-release)). |
| `B-ENVIRONMENT` | The `library-release` environment does not exist (API 404 on 2026-12-15), so the workflow stops at preflight. | Maintainers | Create it with required reviewers and a protected-branches policy ([CI and trusted release](../ci-and-release.md#maintainer-setup-one-time-repository-admin)). |

Every blocker has `approval: null` in the bill of materials. A blocker is resolved only by new evidence, or by a recorded approval from its named owner (`approval: {"by": "@login", ...}`). The release workflow refuses on its own when there is no production key, no environment, or an unreviewed package.
