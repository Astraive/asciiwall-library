# Offline Collection Bundle (`LREL-005`)

An offline collection bundle is an **optional** way to carry several reviewed packages, their attribution and their rights and provenance facts to a machine without network access, and to import them as one all-or-nothing step. It is specified by this document, shaped by [`schemas/offline-bundle.schema.json`](../schemas/offline-bundle.schema.json) and implemented by [`scripts/build-offline-bundle.py`](../scripts/build-offline-bundle.py). The conformance corpus is [`tests/catalog-fixtures/offline-bundle/cases.json`](../tests/catalog-fixtures/offline-bundle/cases.json), exercised by `tests/test_offline_bundle.py`.

The supported v1 path does not change: ordinary `.asciiwall` files, one by one, through the normal offline importer, with or without the [v1 offline kit](distribution-policy.md#4-v1-offline-kit). Bundles are not a prerequisite for any library release, and nothing here is a ZIP or archive format: a bundle is a plain directory.

## 1. Separation From the Remote Catalog

| | Remote catalog | Offline bundle index |
| --- | --- | --- |
| File | `catalog.json` + `catalog.sig` (release assets) | `bundle-index.json` at the bundle root |
| Version field | `catalog_version` (`schemas/catalog.schema.json`) | `bundle_version` `"1.0"` (`schemas/offline-bundle.schema.json`) |
| Locations | Approved immutable `https://` release URLs only | Bounded relative paths inside the bundle only |
| Trust | Detached signature, monotonic `sequence`, expiry | Exact SHA-256 and size per file, bound to one catalog's bytes by `source.catalog_sha256` |

The remote catalog schema is untouched and stays HTTPS-only. A bundle index never holds a URL, a `file:` scheme, a drive letter, a UNC share, an absolute path or a parent segment, and a catalog never names a bundle path. The two documents are versioned independently, so a change to one never widens the other.

## 2. Layout

```text
BUNDLE/
  bundle-index.json
  packages/<slug>-<version>.asciiwall
  attribution/<slug>-<version>.txt
```

The bundle holds exactly the files its index names, plus the index. Any other file, directory link, symbolic link or junction makes the whole bundle invalid. Previews are not carried: the app renders its own previews from the installed package.

## 3. Index Format 1.0

The index is strict UTF-8 JSON without a byte order mark, with unique keys, at most 1 MiB and at most six levels deep. It is closed: an unknown field is an error, and an unset fact is omitted, never `null`. The builder writes it in one canonical form (fixed key order, two-space indent, members sorted by id and then SemVer precedence), so the same inputs always produce the same bytes.

| Field | Meaning |
| --- | --- |
| `bundle_version` | `"1.0"`. A reader refuses any other value. |
| `bundle_id` | Reverse-DNS identifier of this bundle, for example `org.asciiwall.library.offline-sample`. |
| `created_at` | UTC instant the bundle was assembled (the catalog's `published_at` unless given). |
| `source` | The catalog the members were selected from: `catalog_id`, `sequence`, `catalog_sha256` (SHA-256 of the exact catalog bytes), `published_at` and `expires_at`. |
| `limits` | Declared budgets: `max_members` (at most 256), `max_member_bytes` (at most 1 GiB) and `max_total_bytes` (at most 8 GiB, packages plus attribution). The verifier enforces both the declared values and these hard ceilings. |
| `members[]` | One reviewed package version each. |

Each member records:

- `id`, `version`, `source_kind`, `license` and `authors`, equal to the catalog entry and to the package manifest;
- `package`: `path` (`packages/` plus one lowercase portable file name ending in `.asciiwall`), `sha256` and `size`;
- `attribution`: `path` (`attribution/` plus one lowercase portable file name ending in `.txt`), `sha256` and `size` (at most 1 MiB). The text names the license and every author;
- `provenance`: `receipt_sha256` (the ArtifactReceipt the package came from), `source_revision` (the reviewed library commit) and `engine_commit` (the pinned engine).

Rights stay in separate layers: the member's declared license and authors, the attribution text that carries per-asset credit and obligations, and the provenance that links the bytes to their receipt. A license identifier is a declaration, not a legal determination.

### Safe relative paths

A member path matches `^packages/[a-z0-9][a-z0-9.-]{0,100}\.asciiwall$` or `^attribution/[a-z0-9][a-z0-9.-]{0,100}\.txt$`. This excludes `..`, `\`, `:` (drive letters and NTFS streams), `%` encoding, absolute and UNC forms, spaces, trailing dots and upper case (so two names cannot collide on a case-insensitive volume). Windows device names (`con`, `prn`, `aux`, `nul`, `com1`-`com9`, `lpt1`-`lpt9`) are refused on every platform, also with a further dot (`aux.notice.txt`). Two members never name the same path.

## 4. Building

```sh
python scripts/build-offline-bundle.py build --release <build-library.py release dir> --catalog <catalog.json> \
  --out <new bundle dir> --bundle-id org.asciiwall.library.<name> [--only <id>@<version> ...]
```

The builder reads the release's ArtifactReceipts, re-hashes every package and attribution file against its receipt, and keeps a receipt only when the catalog lists the same id, version and package SHA-256. Hashes that an advisory or an active [rights dispute](takedown-process.md) withholds are dropped even if the catalog still lists them (`--no-moderation` turns that off for tests only). The bundle is assembled in a scratch directory and moved into place only after its own verifier accepts it, so a failed build leaves the output directory empty. Two builds of the same inputs are byte-identical.

Bundles are built from protected reviewed commits by the same trusted release job that re-checks hashes and provenance ([release process](release-process.md)). This repository does not publish bundles yet.

## 5. Importer Handoff (App Integration Contract)

The importer is any client that installs a bundle: `build-offline-bundle.py import`, or the AsciiWall app following the same steps. It must:

1. **Verify before reading any member.** Bound and strictly parse the index, check it against the schema, then the rules above: paths, declared and hard budgets, duplicate and conflicting identities, canonical order, real UTC instants and `expires_at` after `published_at`.
2. **Check the inventory.** The bundle holds exactly the listed files and the index: no missing member, no unlisted file, no link.
3. **Check every byte.** Each file has exactly the listed size and SHA-256 (hashing stops one byte past the listed size), each attribution names the member's license and authors, and each package's `manifest.json` agrees with the index on id, version and license.
4. **Optionally bind and refresh.** With the catalog it was built from (`--catalog`, and `--signature` with `--trusted-keys` for the signed bytes), the catalog's SHA-256, id and sequence must match `source`, and every member must still be listed with the same digest, size, license, authors and source kind. With `--now`, an expired source catalog is refused rather than trusted. With `--moderation`, hashes withheld by advisories or active rights disputes are refused.
5. **Respect installed versions.** The installed list comes from the engine (`asciiwall --offline library list`) and from `--installed`. A member already installed with the same bytes is skipped. The same id and version with different bytes is a conflict: bytes under a version never change.
6. **Hand off to the normal import validator.** Each new member is copied into a private staging directory and hashed again, so bytes that change on removable media after step 3 are never imported. Every copy then goes through `asciiwall --offline package import` (full archive validation and an immutable install) into a throwaway data root. Only when all members pass are the same copies imported into the real data root.

A failure or cancel at any point before the commit phase leaves the data root byte-identical. Engine installs are individually atomic and idempotent, so a failure inside the commit phase is reported with the exact list of installed members, and running the same bundle again finishes it. The importer never applies a wallpaper, never replaces or deletes an installed package, and never contacts the network.

```sh
python scripts/build-offline-bundle.py verify <bundle> [--catalog catalog.json [--signature catalog.sig --trusted-keys keys.json]] \
  [--installed installed.json] [--now <UTC>] [--moderation]
python scripts/build-offline-bundle.py import <bundle> --engine-bin <reviewed asciiwall.exe> --data-root <library data root> [verify options]
```

`verify` prints the plan (members, `new` or `already-installed`, verified bytes, catalog binding and freshness) and installs nothing. `import` first opens the engine through the digest-checked [engine pin](../schemas/engine-schema-lock.json) and bounds every engine run in time, output and memory.

## 6. Failure Codes

| Code | Raised when |
| --- | --- |
| `E-INDEX` | The index is not strict UTF-8 JSON, has a BOM, a duplicate key, excessive nesting, an impossible date, an expiry before publication or a duplicate author |
| `E-SCHEMA` | The index breaks the closed schema (unknown field such as a URL, other `bundle_version`, missing provenance or license, a limit above the hard ceiling, no members) |
| `E-PATH` | A member path is not contained, normalized and portable (traversal, absolute, UNC, URL, backslash, stream, encoding, upper case, device name) |
| `E-BUDGET` | The index exceeds 1 MiB, or members, a member or the aggregate exceed the declared limits |
| `E-DUPLICATE-PATH`, `E-DUPLICATE-MEMBER`, `E-DUPLICATE-BYTES` | A path is named twice, a member is listed twice, or the same bytes are listed under two identities |
| `E-VERSION-CONFLICT` | One id and version with two byte sets, in the bundle or against an installed package |
| `E-ORDER` | Members are not in canonical order |
| `E-MISSING-MEMBER`, `E-INVENTORY`, `E-LINK` | A listed file is absent, an unlisted file is present, or a link or junction is present |
| `E-SIZE`, `E-DIGEST` | A file's size or SHA-256 differs from the index, before or after staging |
| `E-ATTRIBUTION`, `E-MANIFEST` | Attribution does not name the license and authors, or the package manifest disagrees with the index or is unreadable |
| `E-CATALOG`, `E-CATALOG-MISMATCH`, `E-NOT-IN-CATALOG` | The bound catalog is invalid or unsigned as required, is not the one the bundle was built from, or no longer lists a member |
| `E-EXPIRED`, `E-WITHHELD` | The source catalog has expired at `--now`, or a member's hash is withheld by moderation |
| `E-IMPORT`, `E-CANCELLED`, `E-COMMIT-PARTIAL` | The normal import validator refused a member (nothing installed), the import was cancelled before commit (nothing installed), or the commit phase stopped (installed members listed; rerun to finish) |

## 7. Conformance Evidence

- `tests/catalog-fixtures/offline-bundle/cases.json` starts from a byte-reproducible valid bundle and holds the malicious and malformed cases: traversal in several spellings, file and remote URLs, size mismatches, flipped bytes, missing and unlisted members, duplicate and conflicting identities, an oversized index, over-budget aggregates and members, closed-schema violations, incomplete attribution, manifest disagreement, catalog mismatch and expiry. Each case must be refused with its code before any byte reaches the import validator.
- `tests/test_offline_bundle.py` additionally proves the handoff: validator refusal, cancel and bytes changed after verification leave an existing data root untouched; an interrupted commit names what was installed; withheld hashes never enter a bundle; a member removed by a later catalog sequence is refused.
- `RealEngineBundleTests` runs when `LIBRARY_ENGINE_BIN` names the reviewed engine. It builds a release with that engine, bundles it, imports through `asciiwall --offline package import`, proves a second import is a no-op through `library list`, and proves that a changed archive under the same version, and an archive the engine itself refuses, leave the data root unchanged.

## 8. Limits

A bundle is only as fresh as the catalog it was selected from. Offline, a client cannot learn of a newer advisory, a rights dispute or a key rotation until it next refreshes, and `--now` can refuse only an expired source catalog. Withholding or withdrawing a package affects future catalogs and bundles only: packages already imported from a bundle keep working and are never removed by the library.
