# Catalog

This directory is reserved for the static catalog (`catalog.json`) and its detached Ed25519 signature envelope (`catalog.sig`). Both are **generated artifacts**: only the trusted release workflow produces them, from built package receipts (`CAT-003`, `CAT-005`, `LREL-001`). Contributors never write them by hand.

**Status: blocked.** `scripts/check-repository.py` admits only this README. Any catalog or signature file fails closed until the catalog tooling and signing custody exist. See [docs/repository-layout.md](../docs/repository-layout.md) and [docs/release-process.md](../docs/release-process.md).
