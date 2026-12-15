# Review Policy

Human curation is separate from automated validation. Scripts check that a recipe parses, stays inside its budgets, matches its engine receipt and declares complete rights (`scripts/check-recipe.py`, `scripts/check-budgets.py`, `scripts/check-attribution.py`, `scripts/check-duplicates.py`). A named reviewer then looks at the wallpaper and records what they saw. A passing script run never fills a review result, and a review never replaces a script.

## Review Records

Every draft recipe version has one record at `reviews/<slug>/<version>.json` (`LCOM-002`). The closed shape is [schemas/review-record.schema.json](../schemas/review-record.schema.json) and `scripts/check-reviews.py` enforces the rules below. Records are bound to the exact `engine-receipt.json` bytes, which pin the digest of every recipe file, and to the receipt's engine commit. Changing any recipe byte makes the record stale until it is rebound to the new receipt and reviewed again.

A new recipe starts with a pending record:

```sh
python scripts/check-reviews.py --init <slug> --case "<recipe-specific behavior to verify>"
python scripts/check-reviews.py --pending
```

## What a Reviewer Records

Each observation has a `result` of `pending`, `pass`, `fail`, `unsupported` or `not-applicable`, and `notes` describing what was seen. `fail` and `unsupported` always carry notes, so a missing environment, unavailable observer or failed thumbnail is never silently a pass.

| Section | Observations |
| --- | --- |
| `curation` | Visual quality, legibility, restrained default motion, attribution plausibility, original origin |
| `accessibility` | Reduced-motion or static behavior, low-power run, no flashing |
| `permissions` | Optional-permission explanation, playback with observers denied, playback with network off |
| `layouts` | Wide and narrow/portrait layouts |
| `playback` | Apply and Stop on an actually supported host |
| `variants` | Variant diversity against related recipes (featured candidates) |
| `rights` | `accepted`, `pending` or `escalated` with notes |
| `recipe_cases` | The recipe-specific cases named by its ticket, for example "Click feed denied still produces ordinary rain" |

The record also names the reviewer (`@login`, never a bot), the review date and the environment actually used: OS, hardware, host, app build and limitations. Unsupported hosts are recorded as `unsupported` with the reason, for example missing window rectangles on plain Wayland. They are never marked tested.

## Decisions

- `pending`: no reviewer, date or environment yet. This is the honest state for every recipe that no person has reviewed.
- `approved`: every observation is `pass` or `not-applicable` with notes, rights are `accepted`, Apply/Stop passed on a supported host and every recipe-specific case passed. Featured candidates also need wide and portrait layouts, a low-power run and a variant-diversity observation. Reactive candidates, which declare optional capabilities, need the permission explanation and observer-denied playback to pass. A failed Stop or missing or uncertain rights therefore blocks approval.
- `changes-requested` or `blocked`: names at least one `fail` or `unsupported` observation, or escalated rights.

Uncertain rights are escalated rather than accepted on the strength of a permissive top-level declaration. An escalated record cannot be approved until the uncertainty is resolved.

## Featured Placement

A collection member marked `featured` needs an approved review of that exact version (`RV-FEATURED`). The featured selection and its diversity rationale live in [reviews/collection-selection.json](../reviews/collection-selection.json) and are checked by `scripts/check-duplicates.py`.

## Limits

Approval is a curation judgment, not a guarantee of ownership or security. Moderation never deletes artwork that a user already installed locally.
