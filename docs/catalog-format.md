# Static Catalog Format and Validation (`CAT-001`, `CAT-002`)

`catalog.json` is the static, backend-free index of one immutable library release. This document is the library's contract for its shape and meaning. The detached signature over its exact bytes is the [signing profile](signing-profile.md).

**Status: draft.** `schemas/catalog.schema.json` stays marked draft until the engine/library conformance gate (`LQA-L1`) is approved by a named reviewer. Passing it proves shape only: never trust, freshness, rights approval or a statement that any downloaded package matches its entry.

## 1. Validation Layers

`scripts/validate-catalog.py` runs separate phases and stops at the first failing phase, so each diagnostic has one stable code and an exact JSON path:

| Phase | Checks | Codes |
| --- | --- | --- |
| Bounds | More than `16,777,216` bytes is refused before decoding or parsing; the reader never loads more than the limit plus one byte. | `catalog_too_large` |
| Signature (optional) | `--signature` and `--trusted-keys` verify the [detached envelope](signing-profile.md) over the exact bytes before parsing. | `envelope_*`, `signature_*`, `unknown_key`, `invalid_key_id`, `unsupported_scheme` |
| Strict JSON | Strict UTF-8 without a byte order mark, nesting depth at most `8`, no duplicate keys, no `NaN`/`Infinity`, integers stay integers. | `catalog_not_utf8`, `json_malformed`, `json_too_deep` |
| Structure | The closed draft-2020-12 schema in `schemas/catalog.schema.json`, interpreted by a fail-closed subset evaluator that refuses schema keywords it would otherwise ignore. | `schema_violation`, `too_many_entries` |
| Semantics | Real UTC instants, ordering, SemVer, identity and syntax rules, URL form. | `invalid_timestamp`, `timestamp_order`, `duplicate_entry`, `source_feature_mismatch`, `invalid_url`, `schema_violation` |
| Curated policy | Library publication rules for the built-in curated catalog (default `--policy curated`). | `unapproved_origin`, `private_address`, `placeholder_artifact`, `unknown_capability`, `entry_order` |
| Trust state | `--accepted-sequence` detects rollback; `--now` reports freshness. | `rollback` |

The bounds, signature, strict JSON, structure and semantic phases give the same answer as `ascii_library::verify_catalog` in `Astraive/asciiwall` for the same bytes (see [application conformance](#4-application-conformance)). The curated policy is the library's stricter publication rule set; the application leaves origin approval to its downloader, which approves every redirect hop on its own.

## 2. Structure (Closed Schema)

- **Root:** exactly `catalog_version` (`"1.0"`), `catalog_id` (`1..120` characters), `sequence` (integer `>= 1`), `published_at`, `expires_at` and `entries` (`0..10,000`). Unknown root fields reject.
- **Entry:** exactly `id`, `version`, `name`, `summary`, `source_kind`, `license`, `authors`, `tags`, `engine_min_version`, `features_required`, `capabilities_required`, `capabilities_optional` and `package`, plus an optional `preview`. Unknown entry fields reject.
- **Limits:** `id`, `name` and `license` at most `120` characters; `version` and `engine_min_version` at most `80`; `summary` at most `300`; `authors` `1..16` items of `1..120`; `tags` `0..16` of `1..40`; `features_required` `0..32` of `1..80`; each capability array `0..16` of `1..80`.
- **`source_kind`:** one of `scene`, `image`, `video`, `ascii-clip`, `rendered-video`.
- **Artifact descriptor (`package`, `preview`):** exactly `url` (HTTPS, at most `2048` characters), `sha256` (64 lowercase hex) and `size` (integer `1..1,073,741,824`). Unknown artifact fields reject.

## 3. Semantics

- `published_at` and `expires_at` are real UTC instants written `YYYY-MM-DDTHH:MM:SS[.fraction]Z`: no offsets, no leap seconds, no impossible dates. `expires_at` must be after `published_at`.
- `version` and `engine_min_version` are full SemVer 2.0.0. `(id, version)` pairs are unique, ignoring build metadata.
- Package IDs are lowercase dotted or hyphenated names with at least two labels; tags are lowercase kebab-case; features and capabilities use `[a-z0-9][a-z0-9./-]*`. Array items are unique, and a capability cannot be both required and optional.
- `scene-v1` is required exactly when `source_kind` is `scene`.
- URLs are HTTPS with a host and no userinfo, whitespace, control characters, backslashes or non-ASCII characters. No text field may hold control characters.
- **Curated policy:** every package and preview URL sits under an approved static origin and path prefix in `schemas/approved-origins.json`, with no query string, fragment, dot segment or encoded slash. IP literals, loopback, private, link-local, CGNAT, multicast and unique-local targets and local-only host names are refused. Documentation placeholders (`.invalid` hosts, repeated-character digests) never enter a curated catalog. Capabilities must be ones the engine knows (`pointer-position`, `pointer-buttons`, `window-rectangles`, `window-state`, `local-clock`). Entries are sorted by `id`, then by SemVer precedence, so one release has exactly one canonical byte order.
- **Redirects:** an approved artifact URL may redirect (GitHub Releases answer with a storage host). A catalog never approves the redirect target: the client approves each hop on its own and still verifies the full size and SHA-256 against the signed entry.

## 4. Application Conformance

The fixture corpora are executable and shared with the application:

- `tests/catalog-fixtures/schema/cases.json` (`CAT-001`): every required field removed, every unknown field added, each allowed source kind, and each string, array and size limit at its maximum and maximum plus one, each with the exact expected `(code, path)` list.
- `tests/catalog-fixtures/semantic/cases.json` (`CAT-002`): the 16 MiB boundary, invalid UTF-8, byte order mark, depth, malformed and backwards dates, duplicate pairs, SemVer, tags, source/feature mismatch and the URL rejection matrix (file, credentialed, loopback, private, link-local metadata, unapproved hosts and paths).
- `tests/catalog-fixtures/signature/vectors.json` (`CAT-005`): see the [signing profile](signing-profile.md#8-conformance-vectors).

Every case records both the library diagnostics (`expect`) and the application result (`app`). `python scripts/app-conformance.py --engine-checkout <asciiwall at the pinned commit>` replays all of them through `ascii_library::verify_catalog` and fails on any disagreement. The illustrative `example.invalid` catalog from the upstream specification lives only in `tests/catalog-fixtures/schema/illustrative-example-invalid.json`: it is schema-valid but always refused by the curated policy, because its repeated digests are not release receipts.

## 5. Running the Validator

```sh
python scripts/validate-catalog.py catalog.json
python scripts/validate-catalog.py catalog.json --signature catalog.sig --trusted-keys trusted-keys.json --accepted-sequence 6 --now 2026-12-01T00:00:00Z
python scripts/validate-catalog.py catalog.json --policy structural --json
```

The validator performs no network access and executes nothing. A pass is not trust: clients verify the signature against keys they already hold and revalidate every downloaded package.

## 6. Collections and Offline Search (`CAT-004`)

- **Collections:** `collections/<id>.json` holds exactly `collection_version` (`1`), `id` (matching the file name), `kind` (`minimal`, `reactive` or `low-power`), `name`, `summary`, `featured_limit` (`0..12`) and `members`. Each member is exactly `{id, version, featured}`. `scripts/check-collections.py` resolves every member to an exact `(id, version)`, in the selected release catalog (`--catalog`) or in a receipt-verified recipe. It reports duplicate (`C-DUPLICATE`), conflicting (`C-CONFLICT`) and missing (`C-MISSING`) members, featured slots beyond the limit or for recipes that are not featured candidates (`C-FEATURED`), near-duplicate featured slots (same source kind and the same normalized name, or a tag Jaccard similarity of `0.8` or more: `C-NEAR-DUPLICATE`), and kind violations (`C-KIND`: reactive members need a pointer or window capability, low-power members a low-power preset).
- **Offline search:** `scripts/search-catalog.py` validates (and optionally authenticates) a downloaded catalog, then filters it locally by text, tag, license, source kind, author, collection, required feature, absence of required capabilities and host engine version. Results are sorted by id and SemVer precedence. It makes no server query, account, analytics or network call, and it never fetches previews. A license filter selects declared SPDX ids. It is not legal approval.
- **Fixtures:** `tests/catalog-fixtures/search/` is a frozen catalog of fictional entries on a `.invalid` host (structural policy only, never a release), with three collections and `queries.json` listing documented filter combinations and their exact expected ids. `tests/test_collections_search.py` runs them with sockets disabled.
- **Generation:** release catalogs are never hand-written. They are built from ArtifactReceipts by `scripts/build-catalog.py` (see [release process](release-process.md#3-immutable-release-pipeline-lrel-001-planned-l1l3)).
