"""Driver checks for scripts/app-conformance.py (the cargo run itself is maintainer-side evidence)."""
from __future__ import annotations

import unittest

from _support import ROOT, load_script

conformance = load_script("app-conformance.py")


class AppConformanceDriverTests(unittest.TestCase):
    def test_every_fixture_case_reaches_the_harness_with_an_expectation(self) -> None:
        harness_input, expected = conformance.collect_cases()
        cases = harness_input["cases"]
        self.assertEqual(len(cases), len(expected))
        groups = {case["name"].split("/", 1)[0] for case in cases}
        self.assertEqual(groups, {"signature", "schema", "semantic"})
        self.assertEqual(len({case["name"] for case in cases}), len(cases), "case names are unique")
        self.assertTrue(all(isinstance(want["result"], str) for want in expected))
        self.assertTrue(harness_input["keys"] and all(len(key["seed_hex"]) == 64 for key in harness_input["keys"]))
        padded = [case for case in cases if "pad_to" in case]
        self.assertTrue(padded and all(case["pad_to"] > len(case["catalog_hex"]) // 2 for case in padded))

    def test_a_checkout_off_the_reviewed_pin_is_refused(self) -> None:
        with self.assertRaises(conformance.ConformanceError) as caught:
            conformance.check_checkout(ROOT)  # the library itself is never at the engine commit
        self.assertEqual(caught.exception.code, "E-PIN-MISMATCH")

    def test_comparison_reports_each_disagreement(self) -> None:
        cases = [{"name": "a"}, {"name": "b"}]
        expected = [{"result": "accept"}, {"result": "rollback", "location": "$.sequence"}]
        self.assertEqual(conformance.compare([{"result": "accept"}, {"result": "rollback", "location": "$.sequence"}],
                                             cases, expected), [])
        failures = conformance.compare([{"result": "accept"}, {"result": "accept"}], cases, expected)
        self.assertEqual(len(failures), 2)
        self.assertIn("b: result expected 'rollback'", failures[0])
        self.assertEqual(conformance.compare([], cases, expected), ["harness returned 0 results for 2 cases"])


if __name__ == "__main__":
    unittest.main()
