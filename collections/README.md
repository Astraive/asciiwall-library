# Collections

This directory holds curated static collection descriptors: `minimal.json`, `reactive.json` and `low-power.json` (`CAT-004`). Collections are **author input** owned by maintainers. Each one lists exact wallpaper ids and versions and never embeds media.

`scripts/check-collections.py` (run by `scripts/check-repository.py`) requires every member to resolve to a receipt-verified recipe under `wallpapers/`, or with `--catalog` to an entry in a selected release catalog. It also refuses duplicate and conflicting members, featured slots beyond `featured_limit` or for recipes that are not featured candidates, near-duplicate featured slots, reactive members without a pointer or window capability, and low-power members without a low-power preset. See [catalog format](../docs/catalog-format.md#6-collections-and-offline-search-cat-004).
