# day-night-field Clock Contract (AST-036)

This page defines how the `day-night-field` recipe must follow local time: which time zone it uses, what happens at a DST gap and a DST fold, at midnight, after a manual clock change, a time-zone change or a resume, and what it shows when the `local-clock` capability is denied. The fixed-instant fixtures in [`tests/catalog-fixtures/future-features/day-night-field-clock.json`](../tests/catalog-fixtures/future-features/day-night-field-clock.json) make every rule checkable, and [`scripts/check-day-night-clock.py`](../scripts/check-day-night-clock.py) checks them.

**The recipe stays blocked.** The [readiness matrix](future-recipe-capabilities.md) marks `time-of-day-program-input` and `packaged-timezone-dst-rules` unavailable at the reviewed pin: a scene program cannot read the time of day, and a package cannot carry a rule preset. This contract is the library's requirement for that missing upstream contract. It is not a recipe, it adds no node or script, and nothing under `wallpapers/` or `reviews/` exists for `day-night-field`. The only clock behaviour available today is the host one, and the fixtures are replayed through it.

## The engine clock capability this contract uses

The pinned engine (`reviewed-0.1.0-2f658274`) already defines civil-time semantics host-side, in `ascii_runtime::schedule` (matrix capability `host-local-schedule-rules`):

- `LocalTime { weekday, minute_of_day }` is the local civil time the user sees.
- `WallClock::local_now()` supplies it. The host adapter owns the time-zone database, and the crate never reads the OS clock.
- A `ScheduleRule` is a half-open civil interval `start, end)` and `start > end` means the interval crosses midnight. In a `Schedule`, the first matching rule wins and otherwise the default applies.
- `ScheduleEvaluator::evaluate` reports a transition only when the intended state differs from the one last applied. A jump therefore yields at most one net transition, and states it skipped are never replayed.

The day-night-field contract is stated in those terms, so that a future time-of-day input can bind to the same semantics instead of inventing new ones.

## Palette phases

The palette is a pure function of the civil minute of day. The weekday is not used. The candidate phase table below is a proposed starting point for artistic review, not a measured result:

| Phase | Civil interval | Minutes |
| --- | --- | --- |
| `night` | 21:00 to 05:00 (crosses midnight) | `1260, 300)` |
| `dawn` | 05:00 to 07:00 | `[300, 420)` |
| `day` | 07:00 to 17:00 | `[420, 1020)` |
| `dusk` | 17:00 to 21:00 | `[1020, 1260)` |

The intervals cover all 1440 minutes exactly once, so with the clock granted the `neutral` default never applies. The phase boundaries 05:00, 07:00, 17:00 and 21:00 are kept outside the 22:00 to 04:00 local window in which every fixture zone changes its offset.

## Rules

1. **Time-zone selection.** The time zone is the host's: the `WallClock` adapter converts the system clock with the zone the operating system (or the user, in host settings) selects. The package, its scene and its nodes never name, select or query a zone or the OS clock, and a package cannot carry a zone. A time-zone change is a host event (rule 6).
2. **Evaluation points.** The host evaluates the current civil time on its schedule tick (at most once a minute) and immediately after a system time change, a time-zone change and a resume. Every evaluation is independent of the previous ones except for the "last applied" state.
3. **DST gap (spring forward).** Skipped civil minutes never occur. The phase at the first civil time after the gap is the phase of that civil time. A phase boundary inside the gap is therefore already crossed at the first civil time after it, with one transition.
4. **DST fold (fall back).** The repeated civil minutes map to the same phase on both passes. When the repeated interval holds no phase boundary, the second pass produces no transition. When it does hold one, the phase follows the civil clock the user sees: it returns to the earlier phase at the fold and advances again at the boundary, one transition each. The fixtures prove both cases against the pinned engine. The engine's module documentation describes only the first case.
5. **Midnight.** The `night` phase crosses midnight. Passing 00:00, including a date or weekday change, a DST gap that swallows midnight and a fold that repeats midnight, never produces a transition on its own.
6. **Manual clock change, time-zone change and resume.** Whatever the size or direction of the jump, the next evaluation selects the phase for the new civil time and reports at most one transition (the net change). Phases skipped by the jump are not replayed. A backward jump into an earlier phase is one transition. A jump that lands in the same phase is none.
7. **Transitions are visual, never timed by the wall clock.** A transition starts a bounded palette cross-fade (candidate: 90 seconds at quality, 30 seconds at low power, none under reduced motion, which swaps palettes in one step). Its duration runs on the monotonic clock, so a wall-clock change during a cross-fade cannot stretch, shorten or reverse it. A new transition during a cross-fade starts from the palette currently shown, so a jump never flashes.
8. **Denied or unavailable clock.** `local-clock` stays optional. When it is denied, revoked or unsupported, the recipe shows the fixed `neutral` palette and never evaluates the clock. Denying it grants nothing else: no sensor, location, network or observer capability is requested or implied. A safe global policy (pause, battery, reduced motion) always wins over the phase.
9. **Export and previews.** Exports, golden frames and previews never read the clock. They use a declared fixed civil time, the export substitute (candidate: Wednesday 18:00, phase `dusk`), so the same inputs always render the same frames.

## The fixtures

[`day-night-field-clock.json`](../tests/catalog-fixtures/future-features/day-night-field-clock.json) holds:

- **Phase tables.** The `day-night` table above, plus a `boundary-probe` table whose boundaries (00:30, 01:30 and 02:30) fall inside real DST gaps and folds, so rules 3 and 4 are exercised at a boundary.
- **Zone offset tables** for the fixture period 2026-01-01 to 2027-03-01 UTC: `Europe/London`, `America/New_York`, `America/Havana` (midnight transitions), `America/Nuuk` (a 23:00 gap that swallows midnight and a 23:00 fold), `Australia/Sydney` (southern hemisphere), `Australia/Lord_Howe` (30-minute DST), plus `Pacific/Kiritimati`, `Pacific/Pago_Pago` and `Asia/Kolkata` for date-line and half-hour zone changes. The tables are copied from IANA tzdata `2026b`.
- **Scenarios** of fixed UTC clock readings. For each step they give the host event, the zone, and the expected civil date and time, weekday, minute of day, UTC offset, occurrence (2 on the second pass of a fold), phase and transition.

`python scripts/check-day-night-clock.py check` recomputes every expected value from the zone tables and the phase table, simulates the net-change evaluator, and verifies that each coverage claim (`dst-gap`, `dst-fold`, `boundary-in-gap`, `boundary-in-fold`, `gap-crosses-midnight`, `fold-repeats-midnight`, `half-hour-offset`, `southern-hemisphere`, `midnight`, `clock-set-back`, `clock-set-forward`, `zone-change`, `date-line`, `resume`, `denied`) is demonstrated by the steps that carry it. `check-repository.py` runs it. Two optional replays add evidence:

- `--tzdata` compares every zone table with the IANA database that Python's `zoneinfo` loads (`tzdata` package or system database). The version it reports must match the one the fixtures name.
- `--engine-checkout <Astraive/asciiwall checkout at the reviewed pin>` builds [`tests/day-night-clock`](../tests/day-night-clock/src/main.rs), a small Rust harness that feeds every step's `LocalTime` to the pinned `ascii_runtime::schedule::ScheduleEvaluator` through a fixture `WallClock`. It then requires the engine's phase and transition to equal the fixture's at every step. It builds offline in its own target directory and never modifies the checkout.

## What upstream must still deliver

A reviewed, versioned time-of-day input bound to `local-clock` (or a rule-preset contract) that states these rules, uses the export substitute for exports, and passes these fixtures. When it lands, the [promotion steps](future-recipe-capabilities.md#promoting-a-recipe) apply, and the recipe can then be authored with its quality, low-power and reduced-motion presets, engine-rendered previews, receipts, rights ledger, measurements and a pending review record.
