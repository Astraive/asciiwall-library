# Library 1.0 Candidate Checklist (`LREL-004`)

This is the release-candidate audit for the compatible library 1.0. It is generated evidence plus decisions. Every row links to the record that substantiates it.

The machine-readable bill of materials is [`reviews/gates/L3/release-candidate-1.0.json`](../../reviews/gates/L3/release-candidate-1.0.json). `scripts/release-candidate.py` derives it from a build at library revision `39ab928676da`, engine `2f6582748345` (refreshed by the `LREL-006` maintenance cycle; every package digest changed because the pinned packer now deflates entries). Its blockers are computed, never typed by hand.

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
| Malformed packages, deterministic pack, clean-machine import, signed-catalog vectors | Pass: 22/22 corpus cases, byte-identical double build, 24 curated packages imported offline into a fresh data root, exact-byte signature verified. | Same record |
| Compatibility matrix (`LIB-005`) | Pass on every recorded pin (the superseded `01c4030c`, the `ec3a265a` rehearsal candidate and the reviewed `2f658274`) | [`compatibility-matrix.json`](../../schemas/compatibility-matrix.json), [compatibility matrix](../compatibility-matrix.md) |
| Immutable artifact receipts and publishing (`LREL-001`) | Rehearsal pass: 14 cases (tamper, unprotected commit, interrupted upload, conflicting version, sequence reuse, rollback, test key for production) | [`release-rehearsal.json`](../../reviews/gates/L3/release-rehearsal.json), [release runbook](../release-runbook.md) |
| Signing and recovery (`LREL-003`) | Rehearsed with nonproduction keys. No production key exists. | [`key-drill-2026-12-15.json`](../../reviews/security/key-drill-2026-12-15.json), [key management runbook](../key-management-runbook.md) |
| Rights and native dependency sign-off (`LLEG-003`) | Fonts: every candidate uses the built-in face, so no font ships. FFmpeg: not shipped and not used by any candidate package. A video or rendered-video release stays blocked on the open build-specific disposition. | [dependency license review](../dependency-license-review.md) |
| Moderation and takedown (`LCOM-003`) | Tabletop recorded | [`tabletop-2026-12-15.json`](../../reviews/moderation/tabletop-2026-12-15.json) |
| Resource reports (`LQA-002`) | All 24 candidates are within the reviewed budgets and have measured observations | `wallpapers/<slug>/recipe.json`, [`recipe-budgets.json`](../../schemas/recipe-budgets.json) |
| Wide and portrait previews | Every candidate ships an engine-rendered 1600x896 wide and 544x1920 portrait preview, plus a fallback | Bill of materials, `previews` per package |
| Curator approvals | **None.** All 24 review records are pending. No collection has a featured member. | `reviews/<slug>/<version>.json`, [`collection-selection.json`](../../reviews/collection-selection.json) |
| v1 offline kit | Built and verified: 24 packages, 72 files plus `SHA256SUMS` (`7ddcd888e9932824`) | Bill of materials, `offline_kit` |
| Changelog | [1.0 candidate release notes](1-0-changelog.md) | |

## 2. Candidate Packages

These are the 24 implemented starter recipes: 21 `scene` sources and 3 original `image` sources (`mountain-study`, `botanical-study`, `city-outline`). They were built twice with byte identity by the reviewed engine and imported by the Windows conformance run at these exact digests. Previews are listed as wide, then portrait.

| Package | Version | SHA-256 (prefix) | Bytes | Previews | Review |
| --- | --- | --- | --- | --- | --- |
| `org.asciiwall.library.amber-terminal` | 1.0.0 | `8015c846750fe1d5` | 50,040 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.blue-hour` | 1.0.0 | `c398302d73e49709` | 138,100 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.botanical-study` | 1.0.0 | `14728732c609a449` | 167,594 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.city-outline` | 1.0.0 | `4f9f9573d7ebcfbd` | 73,984 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.constellation-drift` | 1.0.0 | `86f1f2413db748db` | 43,683 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.deep-starfield` | 1.0.0 | `c5b33c5a2aaff9a6` | 139,608 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.desktop-ripples` | 1.0.0 | `967f7dda02cb7396` | 134,141 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.event-horizon` | 2.0.1 | `d106c202b8356d85` | 334,122 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.forest-rain` | 1.0.0 | `c57dac7f26394c62` | 169,516 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.magnetic-stars` | 1.0.0 | `e868ebf213811ea8` | 142,290 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.matrix-rain` | 1.0.0 | `f73940e5bc7a21ed` | 145,295 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.mist-field` | 1.0.0 | `e98dbbbd050e93d7` | 283,806 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.monochrome-orbit` | 1.0.0 | `3254378a572bc0da` | 27,049 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.mountain-study` | 1.0.0 | `3f2c09c57314d924` | 97,684 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.ocean-lines` | 1.0.0 | `babe963b78cd445b` | 201,204 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.paper-cube` | 1.0.0 | `c948aadcba396a55` | 24,025 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.paper-waves` | 1.0.0 | `63d90e804a2cd558` | 160,821 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.quiet-waves` | 1.0.0 | `340f6f862bd79795` | 124,246 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.rain-duet` | 1.0.0 | `bec5760794e27195` | 164,492 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.slow-tide` | 1.0.0 | `4cc58c23c2a73c08` | 160,665 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.solar-haze` | 1.0.0 | `a4e4260cc1f2f7b3` | 485,855 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.still-night` | 1.0.0 | `f74cdb2eb7987d93` | 117,319 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.window-wake` | 1.0.0 | `bbfa5bad1086bb26` | 455,109 | 1600x896, 544x1920 | pending |
| `org.asciiwall.library.wireframe-cube` | 1.0.0 | `5439610dacc67180` | 24,506 | 1600x896, 544x1920 | pending |

The 24 candidates are the 20 procedural scene briefs (`matrix-rain` through `slow-tide`), the original Event Horizon recipe and the 3 original still-image recipes. The other 13 of the 36 briefs are not implemented and are not part of this candidate: the 5 remaining rights-cleared media briefs and the 8 later-capability briefs. Nothing here is a published or downloadable wallpaper.

## 3. Open Blockers and Their Owners

| Code | What blocks the release | Owner | Decision needed |
| --- | --- | --- | --- |
| `B-REVIEW` | No candidate has an approved human review. Production staging refuses unreviewed packages (`E-UNREVIEWED`). | Curator (`@NeerajCodz`) | Review each package to be featured, record `approved` with a named reviewer, and select the featured set in `reviews/collection-selection.json`. |
| `B-SOURCE-KINDS` | `video`, `rendered-video` and `ascii-clip` conformance is missing, so the draft format cannot be frozen. | Maintainers | A reviewed engine re-pin with a WebM encoder and decoder available to library builds, and an `ascii-clip` writer with a built-in font. Or an explicit decision to ship 1.0 for `scene` and `image` only and defer the freeze. |
| `B-PLATFORMS` | macOS and Linux runs are deferred. | User | Keep deferred (1.0 then claims Windows only) or schedule the runs. |
| `B-SIGNING-KEY` | No production catalog key or custodians exist. | User | Name the custodians and catalog signer, generate the key in the release environment, and commit `schemas/catalog-signing-keys.json` ([release runbook](../release-runbook.md#5-maintainer-decisions-before-the-first-production-release)). |
| `B-ENVIRONMENT` | The `library-release` environment does not exist (API 404 on 2026-12-15), so the workflow stops at preflight. | Maintainers | Create it with required reviewers and a protected-branches policy ([CI and trusted release](../ci-and-release.md#maintainer-setup-one-time-repository-admin)). |

Every blocker has `approval: null` in the bill of materials. A blocker is resolved only by new evidence, or by a recorded approval from its named owner (`approval: {"by": "@login", ...}`). The release workflow refuses on its own when there is no production key, no environment, or an unreviewed package.
