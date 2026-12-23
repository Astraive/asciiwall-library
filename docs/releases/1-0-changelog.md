# Library 1.0 Candidate Release Notes (Draft, Not Released)

These are the draft notes for the compatible library 1.0 candidate. **No release has been published.** No wallpaper below can be downloaded from the library today: there is no release tag, no production-signed catalog and no approved human review. Status and blockers are in the [1.0 checklist](1-0-checklist.md).

## Downloadable wallpapers

None yet. A wallpaper appears here only after its exact version has an approved human review and it has been published in a signed release.

## Candidates Awaiting Review

These 21 recipes are implemented as original, engine-generated `scene` packages: the 20 procedural starter briefs and the Event Horizon recipe. Each was built twice with byte identity by the reviewed engine (`dc4f593276b8`), validated, and imported offline on Windows. They are candidates, not releases:

- `org.asciiwall.library.amber-terminal` 1.0.0 (Amber Terminal)
- `org.asciiwall.library.blue-hour` 1.0.0 (Blue Hour)
- `org.asciiwall.library.constellation-drift` 1.0.0 (Constellation Drift)
- `org.asciiwall.library.deep-starfield` 1.0.0 (Deep Starfield)
- `org.asciiwall.library.desktop-ripples` 1.0.0 (Desktop Ripples)
- `org.asciiwall.library.event-horizon` 2.0.1 (Event Horizon)
- `org.asciiwall.library.forest-rain` 1.0.0 (Forest Rain)
- `org.asciiwall.library.magnetic-stars` 1.0.0 (Magnetic Stars)
- `org.asciiwall.library.matrix-rain` 1.0.0 (Matrix Rain)
- `org.asciiwall.library.mist-field` 1.0.0 (Mist Field)
- `org.asciiwall.library.monochrome-orbit` 1.0.0 (Monochrome Orbit)
- `org.asciiwall.library.ocean-lines` 1.0.0 (Ocean Lines)
- `org.asciiwall.library.paper-cube` 1.0.0 (Paper Cube)
- `org.asciiwall.library.paper-waves` 1.0.0 (Paper Waves)
- `org.asciiwall.library.quiet-waves` 1.0.0 (Quiet Waves)
- `org.asciiwall.library.rain-duet` 1.0.0 (Rain Duet)
- `org.asciiwall.library.slow-tide` 1.0.0 (Slow Tide)
- `org.asciiwall.library.solar-haze` 1.0.0 (Solar Haze)
- `org.asciiwall.library.still-night` 1.0.0 (Still Night)
- `org.asciiwall.library.window-wake` 1.0.0 (Window Wake)
- `org.asciiwall.library.wireframe-cube` 1.0.0 (Wireframe Cube)

## Not in This Candidate

- The 8 rights-cleared media briefs (`mountain-study` through `ink-loop`). They need authorized source media and the blocked video and image-sequence paths. They are not implemented.
- The 8 later-capability briefs (`lorenz-attractor` through `day-night-field`). They need future engine generators and signals. They are not implemented.
- `video` and `rendered-video` packages. These source kinds are blocked at the reviewed engine pin ([conformance matrix](../conformance-matrix.md)).
- `ascii-clip` wallpapers. The source kind is buildable and conformant on Windows, but the only clip is a non-publishable conformance fixture.
- macOS and Linux. Conformance was exercised on Windows only. Other platforms are deferred.

## What 1.0 Will Guarantee

- Every published package version is immutable. A fix is a new version and a higher catalog sequence. Bytes behind an existing URL never change.
- The catalog is signed over its exact bytes and expires within 31 days. Installed packages keep working offline after it expires.
- Removing a wallpaper from the catalog never deletes an installed package.
