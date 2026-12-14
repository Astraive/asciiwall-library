# License Policy

**This is engineering policy, not legal advice.** License identifiers are declarations, not legal determinations. A passing automated check is never legal sign-off or proof of ownership. Before any public release, qualified review covers the distributed binaries, source obligations, notices, jurisdictions and codec or patent considerations (see [Release review obligations](#release-review-obligations)).

The executable form of this policy is `scripts/check-license-policy.py`. Every case below has a fixture under `tests/license-fixtures/policy/`, and `python scripts/check-license-policy.py` checks that the code still makes the documented decision for each one.

## Rights Layers

Four layers stay separate. No layer's license transfers to another:

| Layer | License | Where it is declared |
| --- | --- | --- |
| Upstream AsciiWall engine code (`Astraive/asciiwall`) | Proposed `MIT OR Apache-2.0`, subject to that repository's dependency review | `Astraive/asciiwall` |
| Repository scripts, policies, documentation, templates (`Astraive/asciiwall-library`) | `MIT` | [LICENSE](../LICENSE) |
| Repository metadata: collection descriptors, catalog metadata, schema locks, test fixtures | `MIT` | [licenses/repository-metadata-license.txt](../licenses/repository-metadata-license.txt) |
| Every artwork, scene, preset, media, font, audio, preview, thumbnail and fallback asset | **Its own** SPDX license, declared per asset | The asset's `license` in `manifest-source.json`, `attribution.md` and the full text in `licenses/` |

**No repository-level license relicenses an asset.** An asset that declares `inherit`, `repository` or "same as the repository" as its license, or omits its license and points at `LICENSE`, is rejected (`L-SILENT-RELICENSE`).

### Metadata License vs. Asset License Example

A recipe's descriptor is repository metadata in shape, but every asset in it names its own license:

```json
{
  "license": "CC0-1.0",
  "license_files": ["licenses/cc0-1.0.txt"],
  "assets": [
    { "path": "scene.json", "media_type": "application/json", "license": "CC0-1.0" },
    { "path": "preview.png", "media_type": "image/png", "license": "CC0-1.0" }
  ]
}
```

The repository's `MIT` metadata license covers the shape of this JSON. It says nothing about `scene.json` or `preview.png`: they are `CC0-1.0` only because their author declared it and included the full text. A CC BY photo added beside them stays CC BY with its own credit line, even though the descriptor around it is MIT.

## Decision Table

Outcomes, from least to most blocking:

- `accept`: meets the compatible distribution policy and may go on to human curation.
- `review`: proceeds only with a recorded maintainer policy decision.
- `clarify`: uncertain or incomplete, so it cannot be published until the evidence is supplied.
- `reject`: cannot be published under this policy.

| Submission | Outcome | Reason code | Evidence required |
| --- | --- | --- | --- |
| Original work under `CC0-1.0`, `MIT` or `CC-BY-4.0` (preferred) | `accept` | `L-ORIGINAL` | Original-author declaration and the full license file in `licenses/` |
| Third-party `CC0-1.0` (preferred) | `accept` | `L-CC0` | Exact `https` origin URL and the full dedication text |
| Third-party `CC-BY-4.0` / `CC-BY-3.0` | `accept` with credit duties | `L-CC-BY` | Origin URL, rights holder, attribution text and the full license. Adaptations also need a modifications statement |
| `CC-BY-SA-4.0` / `CC-BY-SA-3.0` | `review` until approved, then `accept` with share-alike duties | `L-CC-BY-SA` | CC BY evidence, a completed share-alike review and a recorded maintainer approval. **Adaptations must carry the same share-alike license** (`L-SA-LICENSE-MISMATCH` otherwise) |
| Custom `LicenseRef-*` | `review` until approved, then `accept` | `L-LICENSE-REF` | Full custom license text that grants redistribution, origin and rights holder. Text that forbids redistribution is rejected (`L-NO-REDISTRIBUTION`) |
| NonCommercial or NoDerivatives (`CC-BY-NC-*`, `CC-BY-ND-*`, `CC-BY-NC-SA-*`, `CC-BY-NC-ND-*`) | `reject` by default | `L-NC-ND-EXCLUDED` | Excluded unless a maintainer intentionally approves it (`L-NC-ND-APPROVED`, never in the default collection). An adaptation of an ND work is always rejected (`L-ND-ADAPTATION`) |
| Font under any license (e.g. `OFL-1.1`) | `review` | `L-FONT-REVIEW` | Embedded font redistribution review (`LLEG-003`), reserved-font-name check and the full license |
| Any other SPDX license | `review` | `L-NOT-IN-POLICY` | Explicit maintainer policy decision |
| Unknown or `NOASSERTION` license, or unknown origin | `clarify` | `L-UNCERTAIN` | Origin, rights holder and license text |
| Required evidence missing in any class above | `clarify` | `L-MISSING-EVIDENCE` | The listed missing evidence |
| Identifiable person without recorded consent | `clarify` | `L-CONSENT-MISSING` | Subject consent, kept private and bound to the asset SHA-256 |
| Private permission proof committed publicly | `reject` | `L-PRIVATE-PROOF-EXPOSED` | Remove it from public files and keep it in the private maintainer record |
| "Found on Google" or any search-engine result as the origin | `reject` | `L-SEARCH-ENGINE` | None can cure it: a search result is not an origin or a license |
| Unattributed stock media | `reject` | `L-UNATTRIBUTED-STOCK` | None |
| Branded film, TV, game or franchise media without authorization | `reject` | `L-BRANDED-UNAUTHORIZED` | None |
| Branded media with a claimed authorization | `review` | `L-BRANDED-AUTHORIZED` | The authorization, verified by a maintainer to cover package redistribution |
| Asset that inherits the repository or metadata license | `reject` | `L-SILENT-RELICENSE` | Declare the asset's own license |
| Malformed declaration | `reject` | `L-MALFORMED` | A well-formed declaration |

### ASCII Conversion Does Not Extinguish Source Rights

Converting an image or video into glyphs is an adaptation. A converted, traced or sampled asset is evaluated **together with its source** (`L-CONVERSION-KEEPS-RIGHTS`), and the stricter outcome wins. An "original" ASCII render of a search-engine image is rejected. An ASCII render of a CC BY-SA photo must stay CC BY-SA. An ASCII render of an ND work is not allowed.

## Walkthrough of the Review Cases

| Case | Fixture | Outcome |
| --- | --- | --- |
| Permissive original procedural scene | `original-procedural-scene.json` | `accept` |
| CC BY photo with complete credit | `cc-by-photo.json` | `accept` |
| CC BY adaptation without a modifications statement | `cc-by-adaptation-without-modifications.json` | `clarify` |
| CC BY-SA adaptation before share-alike review | `cc-by-sa-adaptation-pending-review.json` | `clarify` |
| CC BY-SA with review, before maintainer approval | `cc-by-sa-reviewed-not-approved.json` | `review` |
| CC BY-SA adaptation relicensed as CC0 | `cc-by-sa-adaptation-relicensed.json` | `reject` |
| Found-on-Google image | `found-on-google.json` | `reject` |
| ASCII conversion of a search-engine image | `ascii-conversion-of-search-image.json` | `reject` |
| Branded film clip | `branded-video.json` | `reject` |
| NonCommercial source | `nc-source.json` | `reject` |
| NoDerivatives source converted to ASCII | `nd-adaptation.json` | `reject` |
| Asset claiming the repository MIT license | `metadata-license-silent-relicense.json` | `reject` |

Only cases that meet the explicit compatible policy proceed. Disputed or uncertain cases cannot be published until they are resolved.

## How Recipes Use the Policy

`scripts/check-recipe.py` evaluates every draft recipe's declared license as an original work. Anything other than `accept` fails the draft-recipe gate with `R-RIGHTS`. Draft recipes therefore stay on original `CC0-1.0`, `MIT` or `CC-BY-4.0` work with full license text until the per-asset ledger validator (`LLEG-002`) and fetched-input resolver (`LIB-004`) exist.

## Release Review Obligations

Before any public binary, package or catalog release, the legal-review caveat applies to the **actual** distributed artifacts:

- the exact engine binaries and every linked native library, including their notices and corresponding-source duties;
- codec builds such as FFmpeg: version, configure flags, GPL/LGPL components, static vs. dynamic linking and patent considerations (`LLEG-003`);
- every bundled font's redistribution terms and reserved names;
- the jurisdictions the release reaches;
- the attribution and notice files shipped with each package and catalog entry.

Scanner or checker output is not legal sign-off. Uncertain obligations block the affected release until qualified review resolves them.
