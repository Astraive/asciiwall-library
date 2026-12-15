# Rights Dispute Records (`LLEG-004`)

Each rights dispute is one closed JSON record, `rd-YYYY-NNNN.json`, validated by [`scripts/check-rights-disputes.py`](../../scripts/check-rights-disputes.py) against [`schemas/rights-dispute.schema.json`](../../schemas/rights-dispute.schema.json) and described in the [takedown process](../takedown-process.md). No real case has been recorded yet; the tabletop cases live in `tests/catalog-fixtures/rights-disputes/records/` and are never release data.

A record names exact package hashes, commits to private evidence by SHA-256 without storing it, carries a hash-chained audit trail and a privacy-safe public notice, and says `local_files: "untouched"`. Active cases (`under-investigation`, `upheld`) withhold their hashes from future catalog sequences (`check-moderation.py next-catalog`, `build-catalog.py build`). Records are append-only: a recorded case is never deleted or rewritten, and installed local artwork is never changed.
