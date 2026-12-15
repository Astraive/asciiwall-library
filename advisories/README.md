# Hash-Specific Advisories (`LCOM-003`)

Each moderation decision about a curated package is one closed JSON record, `advisories/adv-YYYY-NNNN.json`, validated by [`scripts/check-moderation.py`](../scripts/check-moderation.py) and described in the [moderation policy](../docs/moderation-policy.md). No advisory has been issued yet; the tabletop records live in `tests/catalog-fixtures/moderation/advisories/` and are never release data.

An advisory names one exact `(id, version, sha256)`. Its classification fixes the action: `compromised` archives are withdrawn and announced as critical or high advisories through the authenticated release channel; `unsupported` versions (with engine reason codes) and `quality` concerns are de-recommended. Every action takes effect as a new catalog sequence (`check-moderation.py next-catalog`) and in later builds (`build-catalog.py build --advisories`). Historic release files, earlier catalogs and installed local artwork are never changed or deleted.
