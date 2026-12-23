# Maintenance Runbook: Pin Refresh, Rechecks and Cycle Records (`LREL-006`)

A maintenance cycle keeps a published or publishable library honest as the engine, the upstream assets and the metadata age. One cycle is one offline pass over every recipe, run by [`scripts/maintenance-cycle.py`](../scripts/maintenance-cycle.py), and it ends in one reviewable record, `reviews/maintenance/cycle-YYYY-MM-DD.json` (a second cycle on the same date, such as a pin refresh after an earlier cycle that day, is `cycle-YYYY-MM-DD-2.json`, then `-3`, and `run --sequence N` writes it), checked in CI by `python scripts/maintenance-cycle.py check` (also part of `scripts/check-repository.py`).

The rule behind every step: **a check that could not run, a digest that changed or a build that differs is a blocked entry with an action and a role. It is never reported as healthy.** The cycle contacts no origin, downloads nothing, evicts nothing from a cache and never accepts changed pixels.

## 1. Cadence, Roles and Policy

[`schemas/maintenance-policy.json`](../schemas/maintenance-policy.json) holds the cadence (a cycle at least every 30 days, a 30-day expiry warning window), the accountable roles and the dated records a cycle must keep current.

| Role | Accountable for |
| --- | --- |
| `pin-steward` | The engine and schema pin, the reproducible executable build, compatibility regressions. |
| `curator` | Visual decisions when pixels change, review records bound to a changed receipt. |
| `rights-reviewer` | Locked origins, changed upstream bytes, rights ledgers, takedown follow-up. |
| `security-contact` | Key custody, compromised-hash handling, authenticated recovery. |
| `release-manager` | The next catalog sequence, new immutable versions, advisory and deprecation wording, the offline-limitation notice. |

Roles are job functions. A cycle record lists every role with `"person": null` and a `TODO`; **only the maintainer sets a person** (an `@login`), and a record can be `complete` only when every role has one and nothing is blocked. The tool never assigns, guesses or copies a name.

## 2. The Cycle, Step by Step

0. **Readiness matrix.** A pin refresh changes `schemas/future-recipe-readiness.json` in the same change: `check-future-features.py check` fails when the matrix pin differs from the lock or when the new engine names one of the eight later recipes as a node kind, and `--engine-checkout` re-verifies every cited test, symbol and bound at the new commit ([future recipe capabilities](future-recipe-capabilities.md)).
1. **Pin comparison** (`maintenance-cycle.py pin`). Against a clean checkout of `Astraive/asciiwall` at the candidate commit, with two or more executables built independently (separate `--target-dir`, `build-engine.py --candidate`):
   - commits ahead of the reviewed pin and whether the reviewed pin is an ancestor;
   - schema bytes added, changed or removed (a changed or removed schema, or a regressed interface status, is `E-PIN-REGRESSION`: schema versions are immutable);
   - every build must have the same SHA-256 or the pin is refused (`E-ENGINE-NOT-REPRODUCIBLE`).

   `--write` rewrites `schemas/engine-schema-lock.json` for that commit. A person then records the compatibility results in the lock's review block, adds the commit as a pin to [`schemas/compatibility-matrix.json`](../schemas/compatibility-matrix.json) (the previous reviewed pin becomes `superseded`, never deleted), and replays the corpus with `scripts/app-conformance.py --compatibility`.
2. **Recheck and rebuild** (`maintenance-cycle.py run`). For every recipe:
   - the full draft-recipe gate (`check-recipe.py`) and the rights ledger (`check-attribution.py`);
   - the committed license texts and approved license hosts. License URLs are **not** fetched; the committed text is the evidence and the record says so (`license_link_liveness`);
   - generated still sources are regenerated from their records (`generate-still-media.py`);
   - locked fetched inputs are looked up in `--asset-cache` only (section 4);
   - the recipe is **built twice from locked inputs** in separate scratch directories (`build-library.py`: pack twice, validate, independent inspection) and every preview is **rendered twice** by the pinned engine; different bytes are `E-NONDETERMINISTIC`;
   - rendered pixels are compared with the committed receipt (section 3).
   - **Resource measurements are a separate maintainer step.** A pin change makes every `resource_observations` measurement stale (`check-budgets.py` requires the receipt's engine commit), and a measurement changes `recipe.json`, which stales the receipt gate. The cycle does not measure. Before `run`, on the named reference machine, for every recipe: `measure-recipe.py wallpapers/<slug> --engine-checkout <engine> --machine <reference machine>`, then `refresh-receipt.py` (pixel changes are refused without `--update-previews`) and rebind the pending review record. The cycle then verifies the result by rendering twice and comparing pixels with the committed receipt (`receipt-unchanged`). When only the pin moved and no recipe bytes changed, `run --refresh-receipts` does the receipt refresh and rebind itself (`receipt-refreshed`, only for unchanged pixels). The first cycle (`cycle-2026-12-22`) measured on `astraive-ref-win-01`. The `LQA-004` pin refresh to `dc4f5932` (`cycle-2026-12-22-2`) ran without `--refresh-receipts`: it proved every recipe builds twice identically and renders unchanged pixels under the new pin, but it left each committed `engine-receipt.json` and `resource_observations` at `2f658274`, because refreshing a receipt makes its measurements stale and measuring needs the reference machine. Receipts and measurements move to the new pin in the maintainer's next measurement pass.
3. **Metadata** from the policy is evaluated as of the cycle date. An expired record is renewed only when the cycle itself produced the evidence (`renewal: cycle`, for example the pin phase passed); every other expired record is `E-METADATA-EXPIRED`, routed to its role with the exact action (rerun the key drill, replay the tabletop). Records within the warning window are listed as `due_soon`.
4. **Catalog decision.** `--previous-catalog` names the newest retained signed catalog. The next sequence is always `previous + 1`, and `publish-next` is chosen when anything is blocked or the retained catalog is expired or near expiry. With no catalog published the record says so (`none-published`, next sequence 1, `hold` while work is open).
5. **Record.** The record is validated by the same rules CI applies (`record_errors`): healthy dispositions need two deterministic builds, unchanged pixels, a passing gate and verified inputs; `status` is `blocked` while any entry is open or any role has no person.

## 3. Pixel Changes Are a Human Decision

A new pin can change what the same recipe renders. For each preview the cycle compares the decoded scanline digest of two fresh renders with the committed `engine-receipt.json`:

| Result | Disposition |
| --- | --- |
| both renders equal and equal to the receipt | `receipt-unchanged`; with `--refresh-receipts` the receipt is regenerated at the new commit by the standard `refresh-receipt.py` (without `--update-previews`, so a pixel change cannot slip in) and a still-pending review record is re-bound to it |
| both renders equal but different from the receipt | `needs-visual-decision` (`E-VISUAL-DECISION`, role `curator`) |
| the two renders differ | `blocked` (`E-NONDETERMINISTIC`) |

For `needs-visual-decision` the curator compares the new render with the committed preview and decides one of: keep the previous pin for that recipe's version, publish a **new recipe version** with the new render (new immutable version, new review record, then a higher catalog sequence), or reject the change. Nothing in the cycle rewrites a preview. An approved or rejected review record whose receipt changed is `E-REVIEW-REBIND`: the reviewer re-reviews, the tool does not edit a decision.

## 4. Unavailable or Changed Origins

Locked fetched inputs (`assets.lock.json`) are looked up in the content-addressed `--asset-cache` (the layout `resolve-assets.py` uses). The cycle never fetches:

| State | Code | Action |
| --- | --- | --- |
| lock invalid, origin not approved, rights not covering the input | `E-ASSET-LOCK` | fix the lock through review |
| bytes not in the cache | `E-ORIGIN-UNVERIFIED` | run `resolve-assets.py` on a networked maintainer machine, or restore the origin; nothing was downloaded or replaced |
| cached bytes differ from the locked digest | `E-ASSET-DIGEST-CHANGED` | treat as changed upstream; do not relock without a new rights review and a new recipe version; the cached file is left untouched |

A recipe with a blocked input is not built, so a missing origin can never produce a healthy-looking rebuild. The shipped recipes lock no fetched input (procedural scenes and locally generated stills), so a real cycle records `locked_inputs: 0` for them.

## 5. Repairs Are New Immutable Versions

- Never edit a published package or catalog. A fix is a new recipe version (new package version, new hash) and a catalog with a strictly higher sequence; `build-catalog.py` refuses sequence reuse.
- A deprecation, removal or advisory states its reason ([takedown process](takedown-process.md), [moderation policy](moderation-policy.md)) and says plainly that offline copies keep working until the client refreshes. User overrides and installed local packages are never erased.
- **Rollback is a forward recovery.** Clients refuse a lower sequence, so returning to a retained signed catalog or artifact set means publishing a *new higher-sequence catalog* that lists the retained artifacts, signed under the [authenticated recovery policy](key-management-runbook.md) (a compromised catalog key is replaced through a new trust-root version, not by reusing an old sequence).
- A reported compromised hash goes to the `security-contact` role first ([SECURITY.md](../SECURITY.md)), becomes a hash-specific advisory, and is excluded by `check-moderation.py next-catalog`.

## 6. Running a Cycle

```text
python scripts/build-engine.py --engine-checkout <asciiwall at the candidate commit> --candidate --target-dir <dir-1>
python scripts/build-engine.py --engine-checkout <asciiwall at the candidate commit> --candidate --target-dir <dir-2>
git show origin/main:schemas/engine-schema-lock.json > previous-lock.json
python scripts/maintenance-cycle.py pin --engine-checkout <checkout> --engine-bin <dir-1>/release/asciiwall.exe --engine-bin <dir-2>/release/asciiwall.exe --write
python scripts/app-conformance.py --engine-checkout <checkout> --compatibility
python scripts/maintenance-cycle.py run --engine-checkout <checkout> --engine-bin <exe-1> --engine-bin <exe-2> --previous-lock previous-lock.json --date YYYY-MM-DD --out reviews/maintenance/cycle-YYYY-MM-DD.json --refresh-receipts
python scripts/check-repository.py
```

`run` requires the checkout and every executable to equal the lock, so the pin refresh lands first (the same pull request) and the cycle that proves it follows. The [rehearsal](../tests/test_maintenance_cycle.py) covers each failure the cycle must catch: a changed schema pin, a removed asset origin, expired metadata, nondeterministic builds and changed pixels.

## 7. What Keeps a Cycle Open

- A role without a named person (always true until the maintainer sets one).
- Any `needs-visual-decision` recipe.
- Any expired metadata record that needs a person (key drill, tabletop).
- The first production release, which still needs the maintainer decisions in [the release runbook](release-runbook.md).

The ticket stays open while any of these hold. The record lists them; the cycle never closes them.
