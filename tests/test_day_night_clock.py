"""AST-036: day-night-field clock contract fixtures (timezone, DST gap and fold, midnight, clock changes)."""
from __future__ import annotations

import copy
import os
from pathlib import Path
import unittest

from _support import load_script

clock = load_script("check-day-night-clock.py")


def fixture() -> dict:
    return copy.deepcopy(clock.load())


def scenario(document: dict, name: str) -> dict:
    return next(item for item in document["scenarios"] if item["name"] == name)


def errors_for(document: dict) -> list[str]:
    return clock.check_document(document)[0]


def _has_tzdata() -> bool:
    try:
        import zoneinfo

        zoneinfo.ZoneInfo("Europe/London")
    except Exception:
        return False
    return clock._tzdata_version() is not None


class FixtureContractTests(unittest.TestCase):
    def test_committed_fixtures_pass(self) -> None:
        errors, summary = clock.check_document(fixture())
        self.assertEqual(errors, [])
        self.assertTrue(all(count for count in summary["coverage"].values()))
        self.assertEqual(set(summary["coverage"]), set(clock.COVERAGE))

    def test_repository_check_reports_the_fixtures(self) -> None:
        errors, notes = clock.check()
        self.assertEqual(errors, [])
        self.assertIn("fixed-instant step(s)", notes[0])

    def test_phase_tables_use_engine_rule_semantics(self) -> None:
        table = clock.Table("day-night", fixture()["tables"]["day-night"])
        self.assertEqual(table.phase(0), "night")  # the night rule crosses midnight
        self.assertEqual(table.phase(299), "night")
        self.assertEqual(table.phase(300), "dawn")  # half-open: start is inside
        self.assertEqual(table.phase(1019), "day")
        self.assertEqual(table.phase(1020), "dusk")  # end is outside
        self.assertEqual(table.phase(1259), "dusk")
        self.assertEqual(table.phase(1260), "night")

    def test_fold_occurrence_comes_from_the_zone_table(self) -> None:
        document = fixture()
        period = (clock.parse_utc(document["period"]["from_utc"], "p"), clock.parse_utc(document["period"]["until_utc"], "p"))
        london = clock.Zone("Europe/London", document["zones"]["Europe/London"], period)
        self.assertEqual(london.occurrence(clock.parse_utc("2026-10-25T00:30:00Z", "t")), 1)  # 01:30 BST
        self.assertEqual(london.occurrence(clock.parse_utc("2026-10-25T01:30:00Z", "t")), 2)  # 01:30 GMT again
        self.assertEqual(london.occurrence(clock.parse_utc("2026-10-25T02:00:00Z", "t")), 1)  # 02:00 GMT once
        self.assertEqual(london.occurrence(clock.parse_utc("2026-03-29T01:00:00Z", "t")), 1)  # after the gap

    def test_dst_boundary_instants_resolve_to_the_documented_civil_time(self) -> None:
        document = fixture()
        cases = {
            ("london-spring-gap", 2): ("2026-03-29T02:00", 60),  # 00:59 GMT is followed by 02:00 BST
            ("nuuk-gap-swallows-midnight", 2): ("2026-03-29T00:00", -60),  # Saturday 23:xx never occurs
            ("havana-autumn-fold-midnight-probe", 2): ("2026-11-01T00:00", -300),  # midnight repeats
            ("lord-howe-half-hour-gap-probe", 2): ("2026-10-04T02:30", 660),  # 30-minute gap
            ("date-line-zone-changes", 1): ("2026-06-30T18:31", -660),  # the civil date goes back a day
        }
        for (name, index), (local, offset) in cases.items():
            step = scenario(document, name)["steps"][index]
            self.assertEqual((step["local"], step["offset_minutes"]), (local, offset), name)


class ContractRuleTests(unittest.TestCase):
    """Each rule of docs/day-night-field-clock-contract.md, read back from the fixed-instant steps."""

    def transitions(self, name: str) -> list:
        return [step["transition"] for step in scenario(fixture(), name)["steps"]]

    def test_gap_reports_one_transition_at_the_first_civil_time_after_it(self) -> None:
        self.assertEqual(self.transitions("new-york-spring-gap-probe"), ["b", None, "c", None])
        self.assertEqual(self.transitions("london-spring-gap"), ["night", None, None, None])

    def test_fold_without_a_boundary_does_not_retrigger(self) -> None:
        self.assertEqual(self.transitions("london-autumn-fold"), ["night", None, None, None, None])
        self.assertEqual(self.transitions("lord-howe-half-hour-fold-probe"), ["b", None, None, None, None, "c"])

    def test_fold_with_a_boundary_follows_the_civil_clock_back_and_forward(self) -> None:
        self.assertEqual(self.transitions("london-autumn-fold-probe"), ["a", "b", "a", None, "b", None, "c"])
        self.assertEqual(self.transitions("havana-autumn-fold-midnight-probe"), ["c", "a", "c", None, "a", None])

    def test_midnight_never_transitions_on_its_own(self) -> None:
        for name in ("london-new-year-midnight", "nuuk-gap-swallows-midnight", "nuuk-autumn-fold-before-midnight"):
            self.assertEqual(self.transitions(name)[1:], [None] * (len(self.transitions(name)) - 1), name)

    def test_jumps_report_only_the_net_change(self) -> None:
        self.assertEqual(self.transitions("london-manual-clock-changes"), ["day", None, "night", None, "day", None, None])
        self.assertEqual(self.transitions("london-resume-after-suspend"), ["dusk", "dawn", None])
        self.assertEqual(self.transitions("date-line-zone-changes"), ["dusk", None, "day", None])

    def test_denied_clock_is_the_fixed_neutral_palette(self) -> None:
        steps = scenario(fixture(), "denied-clock-is-neutral")["steps"]
        self.assertEqual({step["phase"] for step in steps}, {"neutral"})
        self.assertEqual({step["transition"] for step in steps}, {None})


class MutationTests(unittest.TestCase):
    def assertRejected(self, document: dict, fragment: str) -> None:
        errors = errors_for(document)
        self.assertTrue(any(fragment in error for error in errors), errors)

    def test_wrong_offset_is_rejected(self) -> None:
        document = fixture()
        scenario(document, "london-spring-gap")["steps"][2]["offset_minutes"] = 0
        self.assertRejected(document, "offset_minutes is 0, the contract gives 60")

    def test_a_civil_time_inside_the_gap_is_rejected(self) -> None:
        document = fixture()
        step = scenario(document, "london-spring-gap")["steps"][2]
        step["local"], step["minute_of_day"] = "2026-03-29T01:00", 60
        self.assertRejected(document, "local is '2026-03-29T01:00', the contract gives '2026-03-29T02:00'")

    def test_suppressing_the_fold_regression_is_rejected(self) -> None:
        document = fixture()
        step = scenario(document, "london-autumn-fold-probe")["steps"][2]
        step["phase"], step["transition"] = "b", None
        self.assertRejected(document, "phase is 'b', the contract gives 'a'")

    def test_replaying_skipped_phases_is_rejected(self) -> None:
        document = fixture()
        scenario(document, "london-resume-after-suspend")["steps"][2]["transition"] = "dawn"
        self.assertRejected(document, "transition is 'dawn', the contract gives None")

    def test_wrong_fold_occurrence_is_rejected(self) -> None:
        document = fixture()
        scenario(document, "london-autumn-fold")["steps"][3]["occurrence"] = 1
        self.assertRejected(document, "occurrence is 1, the contract gives 2")

    def test_a_denied_clock_that_changes_palette_is_rejected(self) -> None:
        document = fixture()
        scenario(document, "denied-clock-is-neutral")["steps"][2]["phase"] = "day"
        self.assertRejected(document, "phase is 'day', the contract gives 'neutral'")

    def test_unproven_coverage_claim_is_rejected(self) -> None:
        document = fixture()
        scenario(document, "london-spring-gap")["covers"].append("boundary-in-gap")
        self.assertRejected(document, "claims 'boundary-in-gap' but no gap skips a phase boundary")

    def test_missing_coverage_is_rejected(self) -> None:
        document = fixture()
        document["scenarios"] = [item for item in document["scenarios"] if "date-line" not in item["covers"]]
        self.assertRejected(document, "no scenario demonstrates 'date-line'")

    def test_transition_without_a_scenario_is_rejected(self) -> None:
        document = fixture()
        document["scenarios"] = [item for item in document["scenarios"] if item["name"] != "new-york-spring-gap-probe"]
        self.assertRejected(document, "zones.America/New_York: no scenario evaluates across its 2026-03-08T07:00:00+00:00")

    def test_incomplete_phase_table_is_rejected(self) -> None:
        document = fixture()
        document["tables"]["day-night"]["rules"][1]["end"] = 410
        self.assertRejected(document, "must cover every minute exactly once (minute 410)")

    def test_unknown_keys_and_events_are_rejected(self) -> None:
        document = fixture()
        scenario(document, "london-spring-gap")["steps"][1]["os_clock"] = True
        self.assertRejected(document, "unknown key(s) ['os_clock']")
        document = fixture()
        scenario(document, "london-spring-gap")["steps"][1]["event"] = "zone-change"
        self.assertRejected(document, "zone-change must be the event exactly when the zone changes")

    def test_a_tick_cannot_hide_a_clock_change(self) -> None:
        document = fixture()
        scenario(document, "london-manual-clock-changes")["steps"][2]["event"] = "tick"
        self.assertRejected(document, "a tick moves the clock forward by at most")

    def test_export_substitute_must_match_its_phase(self) -> None:
        document = fixture()
        document["export_substitute"]["phase"] = "day"
        self.assertRejected(document, "export_substitute: minute 1080 is phase 'dusk'")

    def test_zone_tables_must_be_ordered_offset_changes(self) -> None:
        document = fixture()
        spans = document["zones"]["Europe/London"]
        spans[1], spans[2] = spans[2], spans[1]
        self.assertRejected(document, "spans must be ordered and change the offset")


class EngineComparisonTests(unittest.TestCase):
    """``compare_engine`` against a synthetic engine output (the real replay is gated below)."""

    def engine_output(self, document: dict) -> dict:
        results = [{"name": item["name"], "steps": [{"assignment": step["phase"], "transition": step["transition"]}
                                                    for step in item["steps"]]}
                   for item in document["scenarios"] if item["local_clock"] == "granted"]
        return {"engine_api": list(clock.ENGINE_API), "results": results}

    def test_matching_output_passes_and_denied_scenarios_are_not_replayed(self) -> None:
        document = fixture()
        errors, compared = clock.compare_engine(document, self.engine_output(document))
        self.assertEqual(errors, [])
        denied = sum(len(item["steps"]) for item in document["scenarios"] if item["local_clock"] == "denied")
        self.assertEqual(compared, sum(len(item["steps"]) for item in document["scenarios"]) - denied)
        self.assertNotIn("denied-clock-is-neutral", [item["name"] for item in clock.harness_input(document)["scenarios"]])

    def test_engine_disagreement_is_reported(self) -> None:
        document = fixture()
        output = self.engine_output(document)
        output["results"][0]["steps"][1]["transition"] = "night"
        errors, _ = clock.compare_engine(document, output)
        self.assertEqual(len(errors), 1)
        self.assertIn("evaluate_clock reports 'night'", errors[0])

    def test_harness_input_carries_civil_times_only(self) -> None:
        payload = clock.harness_input(fixture())
        probe = next(item for item in payload["scenarios"] if item["name"] == "havana-spring-gap-midnight-probe")
        self.assertEqual(probe["steps"], [["Sat", 1380], ["Sat", 1439], ["Sun", 60], ["Sun", 90]])
        self.assertEqual(payload["tables"]["boundary-probe"]["rules"][0], ["a", 30, 90])

    def test_checkout_must_be_the_reviewed_pin(self) -> None:
        with self.assertRaises(clock.ClockError) as raised:
            clock.check_checkout(clock.ROOT)  # the library itself is never the engine pin
        self.assertIn("E-PIN-MISMATCH", str(raised.exception))


@unittest.skipUnless(_has_tzdata(), "needs an IANA time-zone database (tzdata package or system zoneinfo)")
class TzdataTests(unittest.TestCase):
    def test_zone_tables_match_the_iana_database(self) -> None:
        errors, version = clock.check_tzdata(fixture())
        if version != fixture()["tzdata_version"]:
            self.skipTest(f"installed tzdata {version} is not the fixtures' {fixture()['tzdata_version']}")
        self.assertEqual(errors, [])

    def test_a_drifted_zone_table_is_detected(self) -> None:
        document = fixture()
        document["zones"]["Europe/London"][1]["from_utc"] = "2026-03-29T02:00:00Z"
        errors, _ = clock.check_tzdata(document)
        self.assertTrue(any("zones.Europe/London" in error for error in errors), errors)


@unittest.skipUnless(os.environ.get("LIBRARY_ENGINE_CHECKOUT"), "set LIBRARY_ENGINE_CHECKOUT to an Astraive/asciiwall checkout")
class PinnedEngineReplayTests(unittest.TestCase):
    def test_every_step_replays_through_the_pinned_schedule_evaluator(self) -> None:
        checkout = Path(os.environ["LIBRARY_ENGINE_CHECKOUT"])
        work = os.environ.get("LIBRARY_DAY_NIGHT_WORK")
        errors, note = clock.check_engine(fixture(), checkout, Path(work) if work else None)
        self.assertEqual(errors, [])
        self.assertIn("replayed through the pinned ScheduleEvaluator", note)


if __name__ == "__main__":
    unittest.main()
