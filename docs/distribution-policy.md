# Static Distribution and Offline Kits (`LREL-002`)

This is the library's distribution contract. The release flow is in [release process](release-process.md), and the catalog bytes are described in [catalog format](catalog-format.md).

**Status: draft.** No release has been published yet. Everything below is tooling and policy. None of it is evidence that a release exists.

## 1. Hosting: Immutable Static Release Assets

- **Host:** versioned GitHub Release assets of `Astraive/asciiwall-library`. Every artifact URL has the form `https://github.com/Astraive/asciiwall-library/releases/download/<tag>/<file>`, where `<tag>` is `library-YYYY.MM.DD[-N]`. One tag holds one immutable artifact set. An asset is never replaced in place: a correction ships a new package version under a new tag, with a higher catalog `sequence`.
- **Approved origins:** `schemas/approved-origins.json` is the only list. `artifact_origins` covers packages, previews, attribution sidecars, `catalog.json`, `catalog.sig` and `SHA256SUMS`. `source_origins` covers the source media the `LIB-004` resolver may fetch. `redirect_origins` lists the GitHub storage hosts a client approves hop by hop. A catalog can never add an origin.
- **Size policy:** a package may be at most `1 GiB` (format ceiling), and curated review targets at most `256 MiB`. A preview is at most `8 MiB`, a catalog at most `16 MiB`, and a single release asset stays under GitHub's `2 GiB` per-asset limit (`limits` in the origins file).
- **No runtime service:** releases depend on no API, account, database, search server, telemetry or analytics endpoint. After a user explicitly allows a catalog refresh, search and filtering run on the downloaded static JSON (`scripts/search-catalog.py` is the reference). Packages and cached metadata keep working with the network blocked. Downloading previews needs the same network consent.

## 2. What a Client Shows Before Download

Each signed catalog entry carries everything a consent prompt needs, and none of it comes from author assertions. `scripts/build-catalog.py` derives it from ArtifactReceipts and from the manifest inside the verified archive:

| Shown to the user | Source in the signed entry |
| --- | --- |
| Exact package and preview byte size and SHA-256 | `package.size`, `package.sha256`, `preview.size`, `preview.sha256`, re-hashed from the final files |
| Origin | `package.url` / `preview.url`, always an approved immutable release URL |
| Author and license | `authors`, `license`; full credits are in the attribution sidecar `attribution/<slug>-<version>.txt` |
| Required engine features and capabilities | `engine_min_version`, `features_required`, `capabilities_required`, `capabilities_optional` |
| Trust state | the client's own verification of `catalog.sig` against keys it already holds, plus `sequence` and the `published_at`/`expires_at` freshness window |

A license shown here is the declared SPDX identifier. It is not legal approval.

## 3. Download Rules for App Integration

These rules are the library's half of the upstream `LIBAPP` download contract. The library verifies the same properties in its own tooling (`scripts/resolve-assets.py` and `scripts/build-catalog.py verify`):

- **TLS:** HTTPS only, with certificate validation that can never be turned off. A proxy or certificate failure is an error. It is never a reason to retry without TLS.
- **Redirects:** each hop must go to an approved origin (`artifact_origins` or `redirect_origins`). An unapproved hop either asks the user for consent or is rejected. Redirects stop after a small fixed limit.
- **Captive portals:** an HTML response, a non-`200` status or a wrong content type is never a package, whatever its size.
- **Bounded transfer:** the client streams into a temporary file in the destination directory and enforces the declared size. It aborts as soon as more bytes arrive than declared, and it has a wall-clock deadline. A failed or cancelled transfer deletes the temporary file.
- **Resume:** a partial file resumes only with `Range` plus `If-Range` and the `ETag` of the first response. A `200` answer to a ranged request restarts the download from zero. The full-file SHA-256 is computed over the final bytes, never trusted from a header.
- **Retry:** at most three attempts with backoff, each with the same limits.
- **Verify before use:** the full-file size and SHA-256 must match the signed entry before the archive is opened, extracted or imported. Only then is the temporary file renamed into place and handed to the ordinary validator (`asciiwall package import`). Nothing is applied automatically, and installed files are never mutated by a metadata refresh.
- **Failure states:** an unapproved commit, untrusted or leaked key, mismatched digest, partial upload, conflicting reuse of a version, expired or rolled-back metadata or a frozen offline catalog is reported as a failure or an unsupported state. It never silently weakens trust.

## 4. v1 Offline Kit

A v1 offline kit is a plain folder that needs no server: ordinary `.asciiwall` packages, their static previews and attribution sidecars, a `README.txt`, and `SHA256SUMS` covering every other file. It has no catalog, no URLs and no bundle index. The optional multi-package [offline collection bundle](offline-bundle.md) (`LREL-005`) is a separate, separately versioned format; the kit stays the supported v1 path.

```sh
python scripts/build-library.py build wallpapers/<slug> --engine-bin <reviewed asciiwall.exe> --out dist
python scripts/build-offline-kit.py build --release dist --out kit
python scripts/build-offline-kit.py verify kit
python scripts/build-offline-kit.py import kit --engine-bin <reviewed asciiwall.exe> --data-root <library data root>
```

- `build` takes only curated ArtifactReceipts. It re-hashes every package, preview and sidecar against its receipt, so a byte changed after the receipt fails the kit.
- `verify` checks that `SHA256SUMS` lists every other file exactly once, with portable relative paths (no `file:` URLs, drive letters or links) and matching digests. It requires one `README.txt` and at least one `packages/*.asciiwall` entry. Files under `previews/` must end in `.png`, and files under `attribution/` must end in `.txt`.
- `import` verifies first. It installs only packages from the verified checksum list through the digest-checked engine with `asciiwall --offline package import`, which validates the whole archive again. Every engine run is bounded in time, output and memory.
- **Remote catalogs never reference kit files:** local, relative, UNC, `http:` and private-network targets fail catalog validation (`tests/catalog-fixtures/distribution/cases.json`).
