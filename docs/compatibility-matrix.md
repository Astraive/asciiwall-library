# Compatibility Matrix and Collection Migrations (`LIB-005`)

The library tracks compatibility in its own maintained metadata, [`schemas/compatibility-matrix.json`](../schemas/compatibility-matrix.json), and checks it with [`scripts/check-compatibility.py`](../scripts/check-compatibility.py). The algorithm is the engine's (`ascii_package::evaluate_compatibility` and `decide_fallback` in `Astraive/asciiwall`); `scripts/app-conformance.py --compatibility` replays every fixture case through the engine at each named pin and fails on any disagreement, so the library recheck never becomes a second runtime.

Normative upstream references: [Package compatibility and migrations](https://github.com/Astraive/asciiwall/blob/main/docs/package/compatibility-and-migrations.md) and [Engine compatibility](https://github.com/Astraive/asciiwall/blob/main/docs/library/repository-structure.md#engine-compatibility).

## 1. Independent Version Tracks

Each track is versioned on its own and compared only where the table says so:

| Track | Scheme | Compared with | Notes |
| --- | --- | --- | --- |
| `application` | SemVer 2.0.0 | `package-version` (`engine.min_version`) | Full precedence: `0.1.0-rc.1 < 0.1.0 < 0.1.1-alpha.1 < 0.1.1`; numeric prerelease identifiers sort below alphanumeric ones; build metadata is ignored. A malformed minimum is `engine-version-invalid`, never a pass. |
| `package-format` | `major.minor` | host parser generations | A newer format is kept as metadata only (`stored: metadata-only`) and is never parsed further or activated. |
| `scene` | `major.minor` | the pin's scene validator | The supported range is probed from the pinned validator itself, never typed by hand. |
| `clip-binary` | `major.minor` | the pin's clip parser | The draft defines no clip binary version on any recorded pin, so `ascii-clip` packages report `clip-version-unsupported` and the clip parser is never invoked. |
| `catalog-schema` | `major.minor` | never compared with packages | Recorded for diagnostics only. |
| `settings` | integer | never compared with packages | Recorded for diagnostics only. |
| `package-version` | SemVer 2.0.0 | `application` | Per-package; an `(id, version)` maps to exactly one archive digest forever. |

## 2. Named Engine Pins and Host Profiles

Every pin records the registry its engine reports about itself (package formats, probed scene versions, clip versions, every node kind with its scene version and required feature, the scene-program feature where it exists, the expanded-size ceiling and, where the engine defines one, the live desktop's own profile). `check-compatibility.py check` refuses a profile that claims a version or feature the pin's registry does not define, an asset budget above the engine's ceiling, or a `desktop-live` profile that differs from the engine's own.

| Pin | Status | Commit | Scene versions | Notes |
| --- | --- | --- | --- | --- |
| `reviewed-0.1.0-01c4030c` | superseded (the reviewed pin before `LREL-006`; retained so older packages and receipts stay evaluable) | `01c4030c0530` | `1.0`–`1.3` | Event Horizon v1 and v2 extensions and responsive layout (`1.3`); no scene programs. Reports `engine_host_profile` for the live desktop. |
| `candidate-0.1.0-ec3a265a` | candidate (pin-upgrade rehearsal target only; never trusted for builds) | `ec3a265a2463` | `1.0`–`1.4` | Adds scene programs (`1.4`, `scene-program-v1`) on top of the reviewed pin's responsive layout (`1.3`) and `ascii_scene::engine_host_profile`; 17 engine commits newer. |
| `reviewed-0.1.0-2f658274` | superseded (the reviewed pin before `LQA-004`; retained so older packages and receipts stay evaluable) | `2f6582748345` | `1.0`–`1.4` | Refreshed by the first maintenance cycle ([runbook](maintenance-runbook.md)): includes scene programs (`1.4`, `scene-program-v1`) and `SDK-010` program packaging; registry identical to the `ec3a265a` candidate; 116 engine commits newer than the previous reviewed pin; executable reproduced byte for byte by two independent builds. |
| `reviewed-0.1.0-dc4f5932` | reviewed (equals [`schemas/engine-schema-lock.json`](../schemas/engine-schema-lock.json)) | `dc4f593276b8` | `1.0`–`1.4` | Refreshed for `LQA-004` by `maintenance-cycle.py pin`: includes the built-in `builtin-mono` face for `bake` (`VID-014`, Astraive/asciiwall#675), which unblocks the `ascii-clip` source kind; registry identical to `2f658274`, no schema changed; 20 engine commits newer than the previous reviewed pin; executable reproduced byte for byte by two independent builds. |

Profiles on each pin:

- `conformance-full`: everything the commit defines (all five source-kind features, every extension feature, both decoders, package fonts, every observer supported). It separates syntactic and version validity from host build decisions.
- `windows-default`: the reviewed default Windows build. `video-ffmpeg` is an opt-in Cargo feature that the lock's reproducible build does not enable, so video decoding is disabled; no host path renders a package font; `builtin-mono` is the built-in face.
- `windows-observers-denied`: the default build after the user denied every observer feed.
- `limited-preview`: no pointer or window feeds, with the engine's preview-only mode for missing interaction.
- `desktop-live` (both pins): exactly `engine_host_profile(0.1.0, HostSupport::default())`: procedural scenes only, no codecs, no fonts, no feeds.

## 3. States: Importable, Activatable, Fallback-Only

Syntactic validity is not compatibility. For every package, pin and profile the matrix records three distinct states:

1. **Importable** (`stored`): `valid` when the package format is understood; `metadata-only` for a newer format (declared metadata is shown read-only).
2. **Activatable** (`activation`): `live` only when every check passes; `preview-only` when the only problem is missing interaction on a limited host (never Apply); otherwise `blocked`, with every reason in the algorithm's order: `engine-too-old` / `engine-version-invalid`, `feature-unknown`, `package-format-unsupported`, `scene-version-unsupported`, `clip-version-unsupported`, `codec-disabled`, `font-unavailable`, `budget-exceeded`, `capability-required-unavailable`.
3. **Fallback-only**: a validated static fallback of an importable package that is not live, offered only after explicit consent (`consent-required` until the user agrees, then `show-static` labelled as not live). An unvalidated fallback or a metadata-only package offers nothing.

Non-blocking notes are disclosed separately: `optional-effect-pass-through` (a denied or unavailable optional observer passes through and no observation is claimed) and `setting-capped` (a grid request above the host ceiling is capped; the stored request is unchanged).

The fixture corpus [`tests/catalog-fixtures/compatibility/cases.json`](../tests/catalog-fixtures/compatibility/cases.json) covers each state on each pin: an old engine (`engine-too-old`, prerelease and build-metadata precedence), a disabled codec (video and rendered video on the default build), an unknown required feature, a missing optional observer, denied and limited required observers, a newer scene on the older pin, a future scene everywhere, a newer package format, the clip version gap, package and built-in fonts, the asset budget and the grid cap.

## 4. Curated Recipes on Every Pin

Generated from `wallpapers/*/manifest-source.json` and their scenes; `check-compatibility.py check` fails when this table is stale.

<!-- compatibility-matrix:begin (generated by scripts/check-compatibility.py matrix --write) -->

| Recipe | Version | Engine pin | Host profile | Scene at pin | Importable | Activation | Fallback-only | Reasons | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `amber-terminal` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `blue-hour` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `botanical-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | n/a | yes | live | no | - | - |
| `botanical-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `city-outline` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | n/a | yes | live | no | - | - |
| `city-outline` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `constellation-drift` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `deep-starfield` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `desktop-ripples` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `event-horizon` | 2.0.1 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `forest-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `magnetic-stars` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `matrix-rain` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `mist-field` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `monochrome-orbit` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `mountain-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | n/a | yes | live | no | - | - |
| `mountain-study` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | n/a | yes | blocked | yes | `feature-unknown`, `codec-disabled` | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `ocean-lines` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `paper-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `quiet-waves` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `rain-duet` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `slow-tide` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `solar-haze` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `still-night` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `window-wake` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | `optional-effect-pass-through` |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `conformance-full` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-default` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `limited-preview` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-01c4030c` | `desktop-live` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `conformance-full` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-default` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `limited-preview` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `candidate-0.1.0-ec3a265a` | `desktop-live` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `conformance-full` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-default` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `limited-preview` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-2f658274` | `desktop-live` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `conformance-full` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-default` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `windows-observers-denied` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `limited-preview` | scene valid | yes | live | no | - | - |
| `wireframe-cube` | 1.0.0 | `reviewed-0.1.0-dc4f5932` | `desktop-live` | scene valid | yes | live | no | - | - |

<!-- compatibility-matrix:end -->

## 5. Pin Upgrades and Collection Migrations

A pin upgrade is a reviewed maintenance change, never contributor-selected. Before the lock moves:

1. Build the candidate engine reproducibly at a clean commit: `python scripts/build-engine.py --engine-checkout <candidate> --candidate`. Candidate builds are labelled unreviewed and cannot pass `--check`.
2. Record the candidate pin's registry and profiles in the matrix and replay the corpus: `python scripts/app-conformance.py --engine-checkout <candidate> --compatibility`.
3. Rehearse against every curated candidate: build the current release at the reviewed pin, migrate each recipe that the new engine changes to a **new version** (patch for preview or metadata-only changes, minor for parameters or presets, major for a newer scene version or engine feature), build it with the candidate under a rehearsal lock, then run `python scripts/check-compatibility.py rehearse --old <reviewed release> --new <candidate release> --receipt <file>`. The rehearsal fails when any prior archive no longer matches its receipt, a migrated package does not take a strictly newer SemVer version, or an identity conflicts.
4. Keep old immutable artifacts: earlier versions stay published and installable; new versions coexist with them.

The rehearsal from the reviewed pin `01c4030c` to the candidate `ec3a265a` is recorded in [`reviews/compatibility/pin-upgrade-rehearsal-ec3a265a.json`](../reviews/compatibility/pin-upgrade-rehearsal-ec3a265a.json): `event-horizon` 2.0.0 built at the reviewed pin kept its bytes; 2.0.1 and a scene `1.4` migration to 3.0.0 built with the candidate coexist with it; the reviewed engine refused to pack the scene `1.4` recipe (`package.unsupported-scene-version`) and the matrix reports 3.0.0 as `blocked` (`scene-version-unsupported`) on every reviewed-pin profile and `live` on the candidate; rebuilding the unchanged 2.0.0 recipe with the candidate reproduced the published archive byte for byte, so the identical triple deduplicates.

Migration rules:

- **Identities:** the same `(id, version, sha256)` deduplicates; different versions coexist; the same `id` and `version` with a different digest is an integrity conflict that blocks publication (`check-compatibility.py identities`).
- **Provenance:** a migrated recipe keeps its source hashes, rights ledger, license texts and attribution; any change to those is a reviewed change of its own. Preset overrides stay in their own preset files and are never folded into defaults.
- **No silent replacement:** downloading a newer version never replaces a running assignment; the user chooses when to switch.
- **Baked media stays baked:** migrating an `ascii-clip` or `rendered-video` package never claims to restore editable glyphs or source pixels.

## 6. Upgrade, Downgrade and Fallback Guidance for the App Team

The library does not implement the application's local index, catalog client, assignments or settings migrations (`LIBAPP`). It asks the app to honour these states:

- **Upgrading the application** can turn `blocked` packages `live` (for example scene `1.4` packages on the candidate pin). Re-evaluate installed packages after an update; never re-download or rewrite them.
- **Downgrading the application** can leave packages newer than the engine: keep them installed, show them as `metadata-only` or `blocked` with their reason codes, keep the last working assignment, and never delete them.
- **Fallback consent:** a static fallback is an explicit user choice, labelled as not live, and never inferred from a missing codec, feed or feature. Consent is per package and revocable; with consent withheld nothing is shown.
- **Optional observers:** denial, reduced motion and low power are normal modes; the base scene keeps running and the UI says no observation is active.
- **Preview-only:** a limited host may preview a package whose only missing requirement is interaction, and must not offer Apply.
