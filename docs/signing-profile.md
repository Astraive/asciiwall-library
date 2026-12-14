# Catalog Signing Profile (`CAT-005`)

This is the exact-byte detached signature profile for `catalog.json`. The library producer (`scripts/catalog-signature.py`) and the application verifier (`ascii_library::verify_catalog` in `Astraive/asciiwall`) implement the same profile, and a shared vector set holds them to the same answer for the same bytes.

**Status: draft.** No production key exists. The profile and vectors are frozen only when the `LQA-L1` gate is approved by a named reviewer.

## 1. Signed Message

```text
message = "asciiwall-catalog-v1" || 0x00 || <exact catalog.json bytes as published>
```

- The prefix is ASCII with no terminator other than the single zero byte.
- The catalog bytes are the published file, byte for byte. Verifiers never parse, normalize, reorder, re-indent or re-serialize JSON before checking. A one-byte change, one extra space, CRLF line endings or a compact re-serialization of the same document all fail.
- Signature verification runs **before** UTF-8 decoding and JSON parsing. Only bytes that verify reach the structural and semantic validator ([catalog format](catalog-format.md)).

## 2. Detached Envelope (`catalog.sig`)

`catalog.sig` is a closed JSON object of at most `1024` bytes:

| Field | Rule |
| --- | --- |
| `scheme` | Exactly `ed25519` (lowercase). Any other value is `unsupported_scheme`. |
| `key_id` | `1..64` bytes of `[a-z0-9._-]`. Anything else is `invalid_key_id`. |
| `signature` | Canonical padded standard Base64 (RFC 4648 section 4) of exactly `64` bytes. Bad characters, missing padding, the URL-safe alphabet or non-zero padding bits are `signature_encoding`; any other decoded length is `signature_length`. |

Unknown, duplicate, missing or non-string fields are `envelope_malformed`; more than `1024` bytes is `envelope_too_large`. The envelope itself is parsed JSON, so its whitespace and field order do not matter; only the catalog bytes are exact.

## 3. Strict Verification

Verification is strict Ed25519 (RFC 8032) as in `ed25519-dalek` `verify_strict`:

- canonical point encodings for the public key `A` and the commitment `R` (`y < p`);
- no small-order `A` or `R`;
- the scalar `S` below the group order `L` (a malleated `S + L` fails);
- the cofactorless equation `[S]B = R + [k]A` with `k = SHA-512(R || A || message) mod L`.

The stdlib implementation in `scripts/catalog-signature.py` is checked against the RFC 8032 section 7.1 test vectors and against `ed25519-dalek` through the shared vectors below.

## 4. Check Order and Error Codes

Both sides check in this order and return the first failure with the same stable code and JSON path:

1. catalog larger than `16 MiB`: `catalog_too_large` (before any signature work);
2. envelope bound, closed fields, scheme, key ID and signature text length;
3. Base64 decoding and the 64-byte length;
4. trusted key lookup: `unknown_key`;
5. strict signature over the domain-separated exact bytes: `signature_invalid`;
6. UTF-8, JSON, schema and semantics (`catalog_not_utf8`, `json_malformed`, `schema_violation`, `timestamp_order` and the rest);
7. rollback: a catalog whose `sequence` is lower than the highest sequence already accepted for its `catalog_id` is `rollback`. An equal sequence is accepted.

## 5. Trust, Rollback and Expiry

- **Trusted keys live outside the catalog.** They ship inside authenticated application releases or come from an explicit user trust action. A catalog can never name, add or replace the key that verifies it, and `key_id` is only a lookup name: a key that is not already trusted is `unknown_key`, and a trusted `key_id` with someone else's signature is `signature_invalid`.
- **Rollback is per catalog.** Clients remember the highest accepted `sequence` per trusted `catalog_id` and refuse lower ones.
- **Expiry blocks new remote installs, not local artwork.** At or after `expires_at` a verified catalog is `expired`: it stays browsable with a warning, but new remote installs are blocked until fresh metadata arrives. Before `published_at` it is `not-yet-published` and also blocks remote installs. Already-installed packages keep working offline in every case.
- **Signed metadata is not package proof.** A valid signature says the release job published these bytes. It does not prove a downloaded package matches its entry, that the package is safe or that its rights are cleared: clients verify every download's full size and SHA-256 before extraction and validate the package independently.

## 6. What This Profile Is Not

This profile is **not** full TUF. An offline client cannot prove the metadata it holds is the newest, and it cannot discover a key compromise or revocation by itself. Authenticated key rotation, revocation and recovery belong to the trusted release policy and the application's signed trust roots (`LREL-003`), never to key names asserted inside a catalog.

## 7. Keys in This Repository

- `tests/catalog-fixtures/signature/trusted-keys.json` holds one **nonproduction** test key. Its seed is derived from a public label and published on purpose, so it can never be mistaken for a custody key; no shipped client may trust it.
- `scripts/catalog-signature.py sign-test` refuses any key whose trust record is not `nonproduction` with a published seed. Production signing happens only in the trusted release job under `LREL-001` custody, and no production key material exists in Git, CI secrets or contributor workflows.

## 8. Conformance Vectors

`tests/catalog-fixtures/signature/vectors.json` (generated deterministically by `tests/_signature_vectors.py`) holds the exact catalog and envelope bytes for each case: the valid catalog, envelope whitespace and field order, expired and not-yet-published freshness, equal and lower accepted sequences, one-byte and whitespace edits, CRLF and re-serialized JSON, a wrong or missing domain separator, a signature from another key, unknown and malformed key IDs, a wrong scheme, malformed, unpadded, URL-safe and non-canonical Base64, 63- and 65-byte signatures, over-long signature text, a malleated `S`, a small-order `R`, unknown, duplicate, missing and non-string envelope fields, a non-JSON envelope, an oversized envelope, a validly signed but semantically invalid catalog and an oversized catalog.

- `python -m unittest tests.test_catalog_signature` (from `tests/`) checks the committed vectors match the generator and that the library verifier returns every expected result.
- `python scripts/app-conformance.py --engine-checkout <asciiwall at the pinned commit>` builds `tests/app-conformance` against the pinned `ascii-library` crate and replays the same vectors, plus the `CAT-001` and `CAT-002` corpora, through `ascii_library::verify_catalog`. Any disagreement fails the run.
