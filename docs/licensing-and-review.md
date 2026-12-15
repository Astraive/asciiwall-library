# Licensing, Attribution, Curation Review, and Moderation

**Engineering compliance notice:** This policy defines repository rights verification and moderation rules. It is **not legal advice**. Before public binary or package releases, review exact bundled binaries, codec configure flags, notices, and jurisdictional considerations with qualified advice where needed.

Normative upstream references:
- [Code, media, fonts, and attribution](https://github.com/Astraive/asciiwall/blob/main/docs/library/licensing-and-attribution.md)
- [Wallpaper contribution and review policy](https://github.com/Astraive/asciiwall/blob/main/docs/library/contribution-and-review.md)

## Separate Rights Layers (`LLEG-001`)

The normative decision table, evidence requirements and fixtures live in the [license policy](license-policy.md). This section summarizes it.

1. **Repository foundation (`LICENSE`):** scripts, policies, documentation, schemas, and templates in `Astraive/asciiwall-library` are licensed under the **MIT License**.
2. **Upstream AsciiWall engine:** proposed `MIT OR Apache-2.0` code license (subject to dependency audit in `Astraive/asciiwall`).
3. **Per-asset artwork, media, fonts, audio, and previews:** every wallpaper recipe, source photograph/video, font, audio clip, thumbnail, and fallback image keeps **its own explicit license and attribution record**. The repository's MIT license **never** automatically relicenses submitted third-party artwork or media.

## Allowed Licenses and Strict Exclusions

| Submission Class | Policy | Required Evidence |
| --- | --- | --- |
| Original procedural `scene.json` (`CC0-1.0` / `MIT` / `CC BY 4.0`) | **Preferred** for starter collection | Original-author declaration, SPDX ID, full license file in `licenses/` |
| `CC0-1.0` / Public Domain media | **Preferred** for media candidates | Exact origin URL or original-author proof, full text/dedication |
| `CC BY 4.0` media | **Allowed** with complete credit | Author/rights holder, origin URL, modifications notice, full license text |
| `CC BY-SA` media | **Restricted / explicit review** | Explicit adaptation & share-alike compatibility review before curation |
| Custom `LicenseRef-*` | **Explicit review** | Complete custom license text in `licenses/` confirming redistribution rights |
| NonCommercial (`NC`) / NoDerivatives (`ND`) | **Excluded by default** | Rejected from default curated collection unless explicit policy approval granted |
| "Found on Google" / unattributed stock / commercial movie or game clips | **Always rejected** | Converting copyrighted video or imagery into ASCII glyphs does **not** extinguish source rights |

## Per-Asset Provenance Ledger and Privacy (`LLEG-002`)

Every recipe carries `rights.json`, a machine-readable ledger with one record per asset that can reach a package, a static preview or a release: the scene, every preset, every source and derivative, fonts, previews, fallbacks and license texts. `scripts/check-attribution.py` validates it (and `scripts/check-recipe.py` runs it for every recipe):

```json
{"ledger_version": 1, "assets": [{
  "path": "assets/photo.png", "sha256": "<64 hex of the exact bytes>",
  "role": "source", "origin": "third-party", "author": "Example Photographer", "license": "CC-BY-4.0",
  "evidence": {"origin_url": "https://example.org/works/aurora", "rights_holder": "Example Photographer",
               "license_file": "licenses/cc-by-4.0.txt"},
  "modifications": "Converted to ASCII by the AsciiWall engine; cropped to 16:9",
  "redistribution": "Allowed with credit and license notice",
  "attribution_text": "\"Aurora\" by Example Photographer, CC BY 4.0",
  "adaptation": true,
  "private_evidence": [{"kind": "permission", "asset_sha256": "<same as sha256>",
                        "evidence_sha256": "<digest of the document held in custody>", "custody": "maintainers"}]
}]}
```

- **Coverage:** every `manifest-source.json` asset, every `license_files` entry, every `assets.lock.json` fetched input and every preset needs a record (`RL-MISSING-RECORD`); a record or recipe file outside that inventory is an undeclared dependency (`RL-UNDECLARED`).
- **Bytes:** `sha256` is the asset's actual bytes, or the locked digest for a fetched input (`RL-DIGEST`). Changing an asset forces a fresh rights review.
- **Licenses:** ledger, manifest and lock agree on each asset's license (`RL-LICENSE-MISMATCH`); `evidence.license_file` names a `license-text` record whose full text ships in `license_files`, and a `LicenseRef-*` needs its actual text (`RL-LICENSE-TEXT`). License texts themselves record their canonical HTTPS origin and rights holder and are reproduced without modification.
- **Policy:** each record runs through the [license policy](license-policy.md) decision table; anything other than `accept` blocks with the `L-...` reasons and missing evidence (`RL-POLICY`). An adaptation of a third-party asset carries the source through `derived_from` or `adaptation` and must state its modifications.
- **Credit survives packing:** for licenses that require credit (CC BY, CC BY-SA, approved NC/ND, `LicenseRef`, branded media, original non-CC0 work), the `attribution_text` must appear in the manifest asset's `attribution` (which the packer embeds in `manifest.json`) and in `attribution.md`, together with any modification notice (`RL-ATTRIBUTION`). `python scripts/check-attribution.py <recipe> --sidecar <file>` exports the public plain-text attribution sidecar that travels next to a release's preview PNG; no image watermark is assumed to satisfy a license.
- **Privacy:** public ledger text may not contain email addresses, phone numbers, creator-local paths or permission proof, and `private_proof_public` is refused (`RL-PRIVATE`). Private proof (model releases, written permissions, license grants) stays in maintainer custody outside Git and packages; a record references it only by `kind`, the proof's own `evidence_sha256` and the asset's `asset_sha256`, so the reference is bound to the exact reviewed bytes. An identifiable person needs a `subject-consent` reference and `evidence.subject_consent` (`RL-CONSENT`).

A passing ledger is complete and consistent declarations inside the written policy. It is not legal sign-off or proof of ownership: human curation still reviews every submission.

## Fonts and Native Codec Obligations (`LLEG-003`)

- **Fonts:** Personal use of a local font does **not** grant permission to embed or redistribute that font in `.asciiwall` packages. Embedded fonts require verified redistribution rights, complete license files, and adherence to SIL OFL reserved-font-name clauses if modified. Otherwise use approved built-in engine fonts.
- **Native media dependencies (FFmpeg):** Wrapper crate licenses (`MIT` / `Apache-2.0`) do **not** determine combined-work obligations of linked codecs. Any future library/release tooling consuming a pinned engine build must record exact FFmpeg versions, configure flags, GPL/LGPL components, static vs. dynamic linking, required notices, and corresponding-source instructions.

## Human Curation Review Checklist (`LCOM-002`)

Automated schema/hash checks do not prove visual quality or safety. Before curated inclusion, human reviewers verify and record (tied to exact package SHA-256 and pinned engine revision):

- Visual legibility, restrained default motion intensity, and absence of high-contrast flashing defaults
- Legitimate original origin and plausible provenance (escalate uncertain rights — never launder uncertain media under a permissive package license)
- Intentional playback across **both** narrow/portrait and wide layouts
- Low-power preset and reduced-motion/static fallback behavior (including static idle zero-redraw where claimed)
- **Graceful denial:** full functionality with network blocked and optional observers (`pointer-position`, `pointer-buttons`, `window-rectangles`) denied or unavailable
- Real `Apply` and `Stop` verification on supported hosts without input interception or excessive resource use
- Non-duplicate collection curation (prevent padding featured lists with near-identical palette clones)

## Moderation, Deprecation, and Advisory Separation (`LCOM-003`)

Every curated package records a responsible maintainer, package ID/version/SHA-256, author credits, and compatibility matrix:

- **Quality deprecation / engine incompatibility:** removes recommendation from future catalog sequences with an explicit reason; never flags merely unsupported or superseded art as malware.
- **Security advisory:** flags a specific compromised/malicious package SHA-256 via authenticated advisory/catalog channels.
- **Non-destructive user sovereignty:** historical immutable releases remain auditable; moderation **never** alters running wallpaper assignments silently and **never** remotely deletes users' installed local packages without consent. Offline devices cannot receive instant revocation notices until refreshed.

## Rights Disputes and Takedown Process

The operating procedure, record format and tooling (`LLEG-004`) are in [takedown-process.md](takedown-process.md).

1. **Report route:** Submit rights, copyright, font-license, or consent disputes privately by emailing maintainer `@NeerajCodz` at `neerajcodz@gmail.com` (or via [GitHub Private Vulnerability Reporting](https://github.com/Astraive/asciiwall-library/security/advisories/new) if confidential evidence must be shared before public notice). Include the claimed package ID, version, asset/package SHA-256, and basis of the claim without posting private PII in public issue threads.
2. **Immediate review & future catalog exclusion:** Maintainers retain an internal hash-bound audit trail (`LLEG-004`) while removing disputed entries from subsequent catalog sequences during investigation.
3. **Resolution & public notices:** Published takedown or reinstatement notices cite affected package IDs, versions, exact SHA-256 hashes, and resulting catalog sequence numbers while omitting private personal proofs.
4. **Offline limitation:** Removing a package from future catalogs stops new remote catalog distribution, **not** existing offline copies already saved on users' devices; documentation and advisories never claim retroactive deletion of local files.
