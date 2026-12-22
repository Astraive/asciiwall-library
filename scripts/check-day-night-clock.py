#!/usr/bin/env python3
"""Check the day-night-field clock contract fixtures (AST-036).

``tests/catalog-fixtures/future-features/day-night-field-clock.json`` holds fixed UTC clock
readings, each with the civil time, offset, fold occurrence, palette phase and transition that
the contract in ``docs/day-night-field-clock-contract.md`` requires. This module recomputes every
expected value from the fixture's own zone offset tables and phase tables (standard library only,
no time-zone database and no OS clock), simulates the engine's net-change evaluator
(``ascii_runtime::schedule::ScheduleEvaluator``) and proves each coverage claim from the steps.

Two optional replays add evidence:

* ``--tzdata`` compares every zone table with the IANA database that ``zoneinfo`` loads and
  requires its version to equal the fixture's ``tzdata_version``.
* ``--engine-checkout <Astraive/asciiwall checkout>`` builds ``tests/day-night-clock`` against the
  checkout at the reviewed pin (offline, in a separate target directory) and requires the pinned
  engine's ``Schedule::assignment_at`` and ``ScheduleEvaluator::evaluate_clock`` to reproduce the
  phase and transition of every step.

``python scripts/check-day-night-clock.py check [--tzdata] [--engine-checkout <path>]``
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "catalog-fixtures" / "future-features" / "day-night-field-clock.json"
HARNESS = ROOT / "tests" / "day-night-clock"
LOCK = ROOT / "schemas" / "engine-schema-lock.json"
MINUTES_PER_DAY = 1440
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
EVENTS = {"start", "tick", "time-change", "zone-change", "resume"}
MAX_TICK = timedelta(hours=1)
COVERAGE = (
    "dst-gap", "dst-fold", "boundary-in-gap", "boundary-in-fold", "gap-crosses-midnight",
    "fold-repeats-midnight", "half-hour-offset", "southern-hemisphere", "midnight", "clock-set-back",
    "clock-set-forward", "zone-change", "date-line", "resume", "denied",
)
ENGINE_API = (
    "ascii_runtime::schedule::LocalTime",
    "ascii_runtime::schedule::WallClock",
    "ascii_runtime::schedule::Schedule",
    "ascii_runtime::schedule::ScheduleEvaluator",
)
# Engine sources the harness compiles; they must match the reviewed pin exactly.
COMPILED_PATHS = ("crates/ascii-runtime", "crates/ascii-scene", "crates/ascii-convert", "crates/ascii-core",
                  "crates/ascii-program", "Cargo.lock", "rust-toolchain.toml")
TOP_KEYS = {"fixture_version", "ticket", "recipe", "description", "tzdata_version", "period", "engine_api",
            "denied_palette", "export_substitute", "tables", "zones", "scenarios"}
STEP_KEYS = {"event", "zone", "utc", "local", "weekday", "minute_of_day", "offset_minutes", "occurrence", "phase",
             "transition"}
SCENARIO_KEYS = {"name", "table", "local_clock", "covers", "summary", "steps"}
BUILD_TIMEOUT = 3600


class ClockError(Exception):
    pass


def parse_utc(text: object, where: str) -> datetime:
    if not isinstance(text, str) or not text.endswith("Z"):
        raise ClockError(f"{where}: {text!r} is not a UTC timestamp ending in Z")
    try:
        value = datetime.fromisoformat(text[:-1] + "+00:00")
    except ValueError:
        raise ClockError(f"{where}: {text!r} is not an ISO 8601 timestamp") from None
    if value.second or value.microsecond:
        raise ClockError(f"{where}: {text!r} must be a whole minute")
    return value


def _keys(value: object, allowed: set[str], where: str) -> dict:
    if not isinstance(value, dict):
        raise ClockError(f"{where}: must be an object")
    extra, missing = sorted(set(value) - allowed), sorted(allowed - set(value))
    if extra:
        raise ClockError(f"{where}: unknown key(s) {extra}")
    if missing:
        raise ClockError(f"{where}: missing key(s) {missing}")
    return value


def _int(value: object, low: int, high: int, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ClockError(f"{where}: {value!r} is not an integer in [{low}, {high}]")
    return value


class Table:
    """A phase table with the engine's rule semantics: half-open civil intervals, ``start > end``
    crosses midnight, first match wins, otherwise the default."""

    def __init__(self, name: str, document: object) -> None:
        document = _keys(document, {"default", "rules"}, f"tables.{name}")
        if not isinstance(document["default"], str) or not document["default"]:
            raise ClockError(f"tables.{name}.default must be a non-empty phase name")
        self.default: str = document["default"]
        rules = document["rules"]
        if not isinstance(rules, list) or not rules:
            raise ClockError(f"tables.{name}.rules must be a non-empty list")
        self.rules: list[tuple[str, int, int]] = []
        for index, rule in enumerate(rules):
            where = f"tables.{name}.rules[{index}]"
            rule = _keys(rule, {"phase", "start", "end"}, where)
            if not isinstance(rule["phase"], str) or not rule["phase"] or rule["phase"] == self.default:
                raise ClockError(f"{where}.phase must be a phase name other than the default")
            start = _int(rule["start"], 0, MINUTES_PER_DAY - 1, f"{where}.start")
            end = _int(rule["end"], 0, MINUTES_PER_DAY - 1, f"{where}.end")
            if start == end:
                raise ClockError(f"{where}: start == end is an empty rule")
            self.rules.append((rule["phase"], start, end))
        phases = [phase for phase, _, _ in self.rules]
        if len(set(phases)) != len(phases):
            raise ClockError(f"tables.{name}: every phase appears in exactly one rule")
        covered = [sum(1 for _, s, e in self.rules if _inside(minute, s, e)) for minute in range(MINUTES_PER_DAY)]
        if any(count != 1 for count in covered):
            gap = covered.index(0) if 0 in covered else next(m for m, c in enumerate(covered) if c > 1)
            raise ClockError(f"tables.{name}: the rules must cover every minute exactly once (minute {gap})")
        self.name = name
        self.boundaries = sorted({start for _, start, _ in self.rules})

    def phase(self, minute: int) -> str:
        for phase, start, end in self.rules:
            if _inside(minute, start, end):
                return phase
        return self.default


def _inside(minute: int, start: int, end: int) -> bool:
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


class Zone:
    """A zone as a list of offset spans (the fixture's copy of the IANA rules for its period)."""

    def __init__(self, name: str, spans: object, period: tuple[datetime, datetime]) -> None:
        if not isinstance(spans, list) or not spans:
            raise ClockError(f"zones.{name} must be a non-empty list of spans")
        self.name = name
        self.spans: list[tuple[datetime, int]] = []
        for index, span in enumerate(spans):
            where = f"zones.{name}[{index}]"
            span = _keys(span, {"from_utc", "offset_minutes"}, where)
            start = parse_utc(span["from_utc"], f"{where}.from_utc")
            offset = _int(span["offset_minutes"], -12 * 60, 14 * 60, f"{where}.offset_minutes")
            if self.spans and (start <= self.spans[-1][0] or offset == self.spans[-1][1]):
                raise ClockError(f"{where}: spans must be ordered and change the offset")
            self.spans.append((start, offset))
        if self.spans[0][0] != period[0]:
            raise ClockError(f"zones.{name}: the first span must start at the period start")
        if any(start >= period[1] for start, _ in self.spans):
            raise ClockError(f"zones.{name}: a span starts after the period end")

    def offset(self, instant: datetime) -> int:
        chosen = None
        for start, offset in self.spans:
            if start <= instant:
                chosen = offset
        if chosen is None:
            raise ClockError(f"{self.name}: {instant.isoformat()} is before the zone table")
        return chosen

    def transitions(self) -> list[tuple[datetime, int, int]]:
        return [(start, self.spans[i - 1][1], offset) for i, (start, offset) in enumerate(self.spans) if i]

    def occurrence(self, instant: datetime) -> int:
        """1, or 2 when this civil time already occurred earlier under another offset (a fold)."""
        local = instant + timedelta(minutes=self.offset(instant))
        earlier = 0
        bounds = [start for start, _ in self.spans[1:]] + [None]
        for (start, offset), end in zip(self.spans, bounds):
            candidate = local - timedelta(minutes=offset)
            if candidate < instant and start <= candidate and (end is None or candidate < end):
                earlier += 1
        return earlier + 1


def civil(instant: datetime, offset: int) -> datetime:
    return (instant + timedelta(minutes=offset)).replace(tzinfo=None)


def minute_of_day(local: datetime) -> int:
    return local.hour * 60 + local.minute


def load(path: Path = FIXTURE) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ClockError(f"{path.name}: {exc}") from None


def check_document(document: object) -> tuple[list[str], dict[str, Any]]:
    """Returns (errors, summary). Structural errors stop at the first one; semantic errors list all."""
    try:
        return _check(document)
    except ClockError as exc:
        return [str(exc)], {}


def _check(document: object) -> tuple[list[str], dict[str, Any]]:
    document = _keys(document, TOP_KEYS, "fixture")
    if document["fixture_version"] != 1 or document["ticket"] != "AST-036" or document["recipe"] != "day-night-field":
        raise ClockError("fixture: fixture_version 1, ticket AST-036 and recipe day-night-field are required")
    if not isinstance(document["tzdata_version"], str) or not document["tzdata_version"]:
        raise ClockError("fixture.tzdata_version must name the IANA release the zone tables copy")
    if document["engine_api"] != list(ENGINE_API):
        raise ClockError(f"fixture.engine_api must be {list(ENGINE_API)}")
    period_doc = _keys(document["period"], {"from_utc", "until_utc"}, "period")
    period = (parse_utc(period_doc["from_utc"], "period.from_utc"), parse_utc(period_doc["until_utc"], "period.until_utc"))
    if period[0] >= period[1]:
        raise ClockError("period: from_utc must precede until_utc")
    if not isinstance(document["tables"], dict) or not document["tables"]:
        raise ClockError("fixture.tables must be a non-empty object")
    tables = {name: Table(name, table) for name, table in document["tables"].items()}
    denied = document["denied_palette"]
    if not isinstance(denied, str) or any(denied != table.default for table in tables.values()):
        raise ClockError("fixture.denied_palette must equal every table's default palette")
    substitute = _keys(document["export_substitute"], {"table", "weekday", "minute_of_day", "phase"}, "export_substitute")
    if substitute["table"] not in tables or substitute["weekday"] not in WEEKDAYS:
        raise ClockError("export_substitute: unknown table or weekday")
    minute = _int(substitute["minute_of_day"], 0, MINUTES_PER_DAY - 1, "export_substitute.minute_of_day")
    errors: list[str] = []
    if tables[substitute["table"]].phase(minute) != substitute["phase"]:
        errors.append(f"export_substitute: minute {minute} is phase {tables[substitute['table']].phase(minute)!r}, "
                      f"not {substitute['phase']!r}")
    if not isinstance(document["zones"], dict) or not document["zones"]:
        raise ClockError("fixture.zones must be a non-empty object")
    zones = {name: Zone(name, spans, period) for name, spans in document["zones"].items()}
    scenarios = document["scenarios"]
    if not isinstance(scenarios, list) or not scenarios:
        raise ClockError("fixture.scenarios must be a non-empty list")
    names: set[str] = set()
    covered: dict[str, list[str]] = {tag: [] for tag in COVERAGE}
    used_zones: set[str] = set()
    steps_total = 0
    for index, scenario in enumerate(scenarios):
        where = f"scenarios[{index}]"
        scenario = _keys(scenario, SCENARIO_KEYS, where)
        name = scenario["name"]
        if not isinstance(name, str) or not name or name in names:
            raise ClockError(f"{where}.name must be unique and non-empty")
        names.add(name)
        where = f"scenario {name}"
        if scenario["table"] not in tables:
            raise ClockError(f"{where}: unknown table {scenario['table']!r}")
        if scenario["local_clock"] not in ("granted", "denied"):
            raise ClockError(f"{where}: local_clock must be granted or denied")
        if not isinstance(scenario["summary"], str) or not scenario["summary"].strip():
            raise ClockError(f"{where}: summary must describe the scenario")
        tags = scenario["covers"]
        if not isinstance(tags, list) or not tags or len(set(tags)) != len(tags) or not set(tags) <= set(COVERAGE):
            raise ClockError(f"{where}: covers must be a non-empty list of unique tags from {list(COVERAGE)}")
        steps = scenario["steps"]
        if not isinstance(steps, list) or len(steps) < 2:
            raise ClockError(f"{where}: at least two steps are required")
        computed = _replay(where, tables[scenario["table"]], zones, scenario["local_clock"], steps, period, errors)
        steps_total += len(computed)
        used_zones.update(step["zone"] for step in computed)
        for tag in tags:
            reason = _demonstrates(tag, scenario["local_clock"], tables[scenario["table"]], zones, computed)
            if reason is None:
                covered[tag].append(name)
            else:
                errors.append(f"{where}: claims {tag!r} but {reason}")
    for tag, by in covered.items():
        if not by:
            errors.append(f"coverage: no scenario demonstrates {tag!r}")
    unused = sorted(set(zones) - used_zones)
    if unused:
        errors.append(f"zones {unused} are used by no scenario")
    for zone in zones.values():
        for instant, before, after in zone.transitions():
            if not any(_straddles(scenario_steps, zone.name, instant) for scenario_steps in _all_steps(scenarios)):
                errors.append(f"zones.{zone.name}: no scenario evaluates across its {instant.isoformat()} transition "
                              f"({before:+d} -> {after:+d} minutes)")
    summary = {"scenarios": len(scenarios), "steps": steps_total, "zones": len(zones), "tables": len(tables),
               "coverage": {tag: len(by) for tag, by in covered.items()}}
    return errors, summary


def _all_steps(scenarios: list) -> list[list[tuple[str, datetime]]]:
    return [[(step["zone"], parse_utc(step["utc"], "step")) for step in scenario["steps"]] for scenario in scenarios]


def _straddles(steps: list[tuple[str, datetime]], zone: str, instant: datetime) -> bool:
    return any(a[0] == b[0] == zone and a[1] < instant <= b[1] for a, b in zip(steps, steps[1:]))


def _replay(where: str, table: Table, zones: dict[str, Zone], clock: str, steps: list, period: tuple[datetime, datetime],
            errors: list[str]) -> list[dict[str, Any]]:
    applied: str | None = None
    computed: list[dict[str, Any]] = []
    for index, step in enumerate(steps):
        at = f"{where} step {index}"
        step = _keys(step, STEP_KEYS, at)
        if step["zone"] not in zones:
            raise ClockError(f"{at}: unknown zone {step['zone']!r}")
        zone = zones[step["zone"]]
        instant = parse_utc(step["utc"], f"{at}.utc")
        if not period[0] <= instant < period[1]:
            raise ClockError(f"{at}: {step['utc']} is outside the fixture period")
        event = step["event"]
        if event not in EVENTS or (event == "start") != (index == 0):
            raise ClockError(f"{at}: event must be start on the first step only, one of {sorted(EVENTS)}")
        if index:
            previous = computed[-1]
            zone_changed = step["zone"] != previous["zone"]
            if (event == "zone-change") != zone_changed:
                raise ClockError(f"{at}: zone-change must be the event exactly when the zone changes")
            delta = instant - previous["instant"]
            if event == "tick" and not timedelta(0) < delta <= MAX_TICK:
                raise ClockError(f"{at}: a tick moves the clock forward by at most {MAX_TICK}")
            if event == "resume" and delta <= MAX_TICK:
                raise ClockError(f"{at}: a resume follows a suspend longer than {MAX_TICK}")
        offset = zone.offset(instant)
        local = civil(instant, offset)
        minute = minute_of_day(local)
        occurrence = zone.occurrence(instant)
        if clock == "granted":
            phase = table.phase(minute)
            transition = phase if phase != applied else None
            applied = phase
        else:
            phase, transition = table.default, None
        expected = {
            "local": local.strftime("%Y-%m-%dT%H:%M"),
            "weekday": WEEKDAYS[local.weekday()],
            "minute_of_day": minute,
            "offset_minutes": offset,
            "occurrence": occurrence,
            "phase": phase,
            "transition": transition,
        }
        for key, value in expected.items():
            if step[key] != value:
                errors.append(f"{at} ({step['utc']} in {zone.name}): {key} is {step[key]!r}, the contract gives {value!r}")
        computed.append({"zone": zone.name, "instant": instant, "event": event, "local": local, "offset": offset,
                         "occurrence": occurrence, "phase": phase, "transition": transition})
    return computed


def _demonstrates(tag: str, clock: str, table: Table, zones: dict[str, Zone], steps: list[dict[str, Any]]) -> str | None:
    """None when ``steps`` demonstrate ``tag``, else the reason they do not."""
    pairs = list(zip(steps, steps[1:]))
    gaps = [(a, b, t) for a, b in pairs if a["zone"] == b["zone"] and b["event"] == "tick"
            for t in zones[a["zone"]].transitions() if a["instant"] < t[0] <= b["instant"] and t[2] > t[1]]
    if tag == "denied":
        return None if clock == "denied" else "local_clock is granted"
    if clock == "denied":
        return "a denied scenario demonstrates only 'denied'"
    if tag == "dst-gap":
        return None if gaps else "no tick crosses a forward offset change"
    if tag == "dst-fold":
        return None if any(s["occurrence"] == 2 for s in steps) else "no step is a second civil occurrence"
    if tag == "boundary-in-gap":
        for a, b, (instant, before, after) in gaps:
            skipped = [civil(instant, before) + timedelta(minutes=m) for m in range(after - before)]
            if a["phase"] != b["phase"] and any(minute_of_day(t) in table.boundaries for t in skipped):
                return None
        return "no gap skips a phase boundary while the phase changes"
    if tag == "boundary-in-fold":
        return None if any(s["occurrence"] == 2 and s["transition"] for s in steps) else \
            "no second civil occurrence changes the phase"
    if tag == "gap-crosses-midnight":
        for _, _, (instant, before, after) in gaps:
            if (civil(instant, before) - timedelta(minutes=1)).date() != civil(instant, after).date():
                return None
        return "no gap changes the civil date"
    if tag == "fold-repeats-midnight":
        for s in steps:
            if s["occurrence"] == 2:
                zone = zones[s["zone"]]
                for instant, before, after in zone.transitions():
                    if after < before and civil(instant, after) <= s["local"] < civil(instant, before) and \
                            any(minute_of_day(civil(instant, after) + timedelta(minutes=m)) == 0
                                for m in range(before - after)):
                        return None
        return "no second occurrence lies in a repeated interval that holds midnight"
    if tag == "half-hour-offset":
        return None if any(s["offset"] % 60 for s in steps) else "no step has a non-whole-hour offset"
    if tag == "southern-hemisphere":
        for s in steps:
            zone = zones[s["zone"]]
            january = zone.offset(zone.spans[0][0])
            july = zone.offset(datetime(2026, 7, 15, tzinfo=timezone.utc))
            if january > july:
                return None
        return "no zone observes DST in January"
    if tag == "midnight":
        return None if any(b["event"] == "tick" and a["local"].date() != b["local"].date() for a, b in pairs) else \
            "no tick changes the civil date"
    if tag in ("clock-set-back", "clock-set-forward"):
        backward = tag == "clock-set-back"
        for a, b in pairs:
            if b["event"] == "time-change" and a["zone"] == b["zone"] and \
                    ((b["instant"] < a["instant"]) if backward else (b["instant"] > a["instant"])):
                return None
        return f"no time-change moves the clock {'back' if backward else 'forward'}"
    if tag == "zone-change":
        return None if any(b["event"] == "zone-change" for _, b in pairs) else "no zone-change step"
    if tag == "date-line":
        for a, b in pairs:
            if b["event"] == "zone-change" and b["local"].date() < a["local"].date():
                return None
        return "no zone change moves the civil date back"
    if tag == "resume":
        return None if any(b["event"] == "resume" for _, b in pairs) else "no resume step"
    return f"unknown tag {tag!r}"


def check_tzdata(document: dict) -> tuple[list[str], str]:
    """Compare the zone tables with the IANA database ``zoneinfo`` loads. Raises ClockError when no
    database is available."""
    try:
        import zoneinfo
    except ImportError:  # pragma: no cover - Python 3.9+ always has zoneinfo
        raise ClockError("zoneinfo is unavailable") from None
    version = _tzdata_version()
    if version is None:
        raise ClockError("no IANA database version is discoverable (install the tzdata package)")
    errors: list[str] = []
    if version != document["tzdata_version"]:
        errors.append(f"the fixtures copy tzdata {document['tzdata_version']}, this database is {version}")
    period = (parse_utc(document["period"]["from_utc"], "period"), parse_utc(document["period"]["until_utc"], "period"))
    for name, spans in document["zones"].items():
        try:
            tz = zoneinfo.ZoneInfo(name)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError):
            raise ClockError(f"the IANA database has no zone {name}") from None
        zone = Zone(name, spans, period)
        instant = period[0]
        expected_changes = {start for start, _ in zone.spans[1:]}
        previous = None
        while instant < period[1]:
            actual = int(instant.astimezone(tz).utcoffset().total_seconds() // 60)
            if actual != zone.offset(instant):
                errors.append(f"zones.{name}: {instant.isoformat()} is UTC{actual:+d} min in tzdata, "
                              f"UTC{zone.offset(instant):+d} in the fixture")
                break
            if previous is not None and actual != previous and instant not in expected_changes:
                errors.append(f"zones.{name}: tzdata changes offset at {instant.isoformat()}, the fixture does not")
                break
            previous = actual
            instant += timedelta(minutes=15)
    return errors, version


def _tzdata_version() -> str | None:
    try:
        import tzdata  # type: ignore[import-not-found]
        return str(tzdata.IANA_VERSION)
    except ImportError:
        pass
    for base in ("/usr/share/zoneinfo", "/usr/lib/zoneinfo"):
        candidate = Path(base) / "+VERSION"
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()
        tzdata_zi = Path(base) / "tzdata.zi"
        if tzdata_zi.is_file():
            first = tzdata_zi.read_text(encoding="utf-8").splitlines()[0]
            if first.startswith("# version "):
                return first.removeprefix("# version ").strip()
    return None


# --- pinned engine replay -------------------------------------------------------------------------

def _git(checkout: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, env=env, timeout=120)
    if done.returncode != 0:
        raise ClockError(f"git {' '.join(args)} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def check_checkout(checkout: Path) -> str:
    pinned = json.loads(LOCK.read_text(encoding="utf-8"))["engine"]["commit"]
    head = _git(checkout, "rev-parse", "HEAD").strip()
    if head != pinned:
        raise ClockError(f"E-PIN-MISMATCH: engine checkout is at {head[:12]}, the reviewed pin is {pinned[:12]}")
    dirty = _git(checkout, "status", "--porcelain", "--", *COMPILED_PATHS).strip()
    if dirty:
        raise ClockError(f"E-PIN-DIRTY: engine checkout has local changes in compiled paths: {dirty[:200]}")
    return head


def harness_input(document: dict) -> dict:
    """The harness input: every granted scenario's civil times, in the engine's own terms."""
    period = (parse_utc(document["period"]["from_utc"], "period"), parse_utc(document["period"]["until_utc"], "period"))
    zones = {name: Zone(name, spans, period) for name, spans in document["zones"].items()}
    tables = {name: {"default": table["default"], "rules": [[r["phase"], r["start"], r["end"]] for r in table["rules"]]}
              for name, table in document["tables"].items()}
    scenarios = []
    for scenario in document["scenarios"]:
        if scenario["local_clock"] != "granted":
            continue
        times = []
        for step in scenario["steps"]:
            instant = parse_utc(step["utc"], "step")
            local = civil(instant, zones[step["zone"]].offset(instant))
            times.append([WEEKDAYS[local.weekday()], minute_of_day(local)])
        scenarios.append({"name": scenario["name"], "table": scenario["table"], "steps": times})
    return {"tables": tables, "scenarios": scenarios}


def build_harness(checkout: Path, work: Path) -> Path:
    project = work / "project"
    if project.exists():
        shutil.rmtree(project)
    (project / "src").mkdir(parents=True)
    for source in sorted((HARNESS / "src").glob("*.rs")):
        shutil.copyfile(source, project / "src" / source.name)
    shutil.copyfile(checkout / "Cargo.lock", project / "Cargo.lock")
    if (checkout / "rust-toolchain.toml").is_file():
        shutil.copyfile(checkout / "rust-toolchain.toml", project / "rust-toolchain.toml")
    runtime = (checkout / "crates" / "ascii-runtime").resolve().as_posix()
    (project / "Cargo.toml").write_text(
        "[package]\n"
        'name = "asciiwall-library-day-night-clock"\n'
        'version = "0.0.0"\n'
        'edition = "2024"\n'
        "publish = false\n\n"
        "[dependencies]\n"
        f'ascii-runtime = {{ path = "{runtime}" }}\n'
        'serde_json = "=1.0.149"\n\n'
        "[workspace]\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(work / "target")
    env.setdefault("CARGO_BUILD_JOBS", "4")
    done = subprocess.run(["cargo", "build", "--release", "--offline", "--quiet"], cwd=project, env=env,
                          capture_output=True, text=True, timeout=BUILD_TIMEOUT)
    if done.returncode != 0:
        raise ClockError(f"E-HARNESS-BUILD: cargo build failed:\n{done.stderr.strip()[-3000:]}")
    exe = work / "target" / "release" / ("asciiwall-library-day-night-clock" + (".exe" if sys.platform == "win32" else ""))
    if not exe.is_file():
        raise ClockError(f"E-HARNESS-BUILD: {exe} was not built")
    return exe


def run_harness(exe: Path, payload: dict) -> dict:
    done = subprocess.run([str(exe)], input=json.dumps(payload), capture_output=True, text=True, timeout=600)
    if done.returncode != 0:
        raise ClockError(f"E-HARNESS-RUN: {(done.stderr or done.stdout).strip()[-1500:]}")
    try:
        return json.loads(done.stdout)
    except ValueError:
        raise ClockError("E-HARNESS-RUN: the harness printed no JSON") from None


def compare_engine(document: dict, output: dict) -> tuple[list[str], int]:
    errors: list[str] = []
    results = {item["name"]: item["steps"] for item in output.get("results", [])}
    compared = 0
    for scenario in document["scenarios"]:
        if scenario["local_clock"] != "granted":
            continue
        got = results.get(scenario["name"])
        if got is None or len(got) != len(scenario["steps"]):
            errors.append(f"engine: scenario {scenario['name']} is missing or has the wrong step count")
            continue
        for index, (step, engine) in enumerate(zip(scenario["steps"], got)):
            compared += 1
            if engine.get("assignment") != step["phase"]:
                errors.append(f"engine: {scenario['name']} step {index}: assignment_at gives {engine.get('assignment')!r}, "
                              f"the fixture {step['phase']!r}")
            if engine.get("transition") != step["transition"]:
                errors.append(f"engine: {scenario['name']} step {index}: evaluate_clock reports "
                              f"{engine.get('transition')!r}, the fixture {step['transition']!r}")
    return errors, compared


def check_engine(document: dict, checkout: Path, work: Path | None = None) -> tuple[list[str], str]:
    head = check_checkout(checkout)
    with tempfile.TemporaryDirectory(prefix="asciiwall-day-night-") as tmp:
        base = work or Path(tmp)
        base.mkdir(parents=True, exist_ok=True)
        exe = build_harness(checkout, base.resolve())
        output = run_harness(exe, harness_input(document))
    if output.get("engine_api") != list(ENGINE_API):
        return [f"engine: the harness reports API {output.get('engine_api')!r}"], head
    errors, compared = compare_engine(document, output)
    return errors, f"{head[:12]}: {compared} step(s) replayed through the pinned ScheduleEvaluator"


def check(path: Path = FIXTURE) -> tuple[list[str], list[str]]:
    """Errors and notes for ``check-repository.py`` (standard library only, no engine, no tzdata)."""
    errors, summary = check_document(load(path))
    if errors:
        return errors, []
    return [], [f"{summary['scenarios']} day-night-field clock scenario(s), {summary['steps']} fixed-instant step(s) "
                f"in {summary['zones']} zone(s)"]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("check", help="check the fixtures")
    run.add_argument("--fixture", type=Path, default=FIXTURE)
    run.add_argument("--tzdata", action="store_true", help="also compare the zone tables with the IANA database")
    run.add_argument("--engine-checkout", type=Path, help="also replay through the pinned engine")
    run.add_argument("--work", type=Path, help="keep the harness build here (default: a temporary directory)")
    args = parser.parse_args(argv)
    try:
        document = load(args.fixture)
        errors, summary = check_document(document)
        notes: list[str] = []
        if not errors:
            notes.append(f"{summary['scenarios']} scenario(s), {summary['steps']} step(s), {summary['zones']} zone(s), "
                         f"{summary['tables']} table(s); coverage " +
                         ", ".join(f"{tag} x{count}" for tag, count in summary["coverage"].items()))
            if args.tzdata:
                tz_errors, version = check_tzdata(document)
                errors += tz_errors
                notes.append(f"zone tables match IANA tzdata {version}")
            if args.engine_checkout:
                engine_errors, note = check_engine(document, args.engine_checkout, args.work)
                errors += engine_errors
                notes.append(note)
    except ClockError as exc:
        errors = [str(exc)]
        notes = []
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"FAIL: {len(errors)} day-night-field clock error(s)", file=sys.stderr)
        return 1
    print("PASS: " + "; ".join(notes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
