"""LQA-001: the trusted release boundary (``scripts/release-gate.py``) never trusts a build job's status.

``preflight`` refuses to start a release unless the run is the protected ``main`` head and the
``library-release`` environment exists with required reviewers; ``verify`` re-hashes every receipt,
artifact and catalog byte and refuses forged, stray or foreign-revision files.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from _support import EVENT_HORIZON_VERSION, ROOT, load_script
from test_build_catalog import CLEAN_SOURCE, RELEASE, built_release

build_catalog = load_script("build-catalog.py")
release_gate = load_script("release-gate.py")
GateError = release_gate.GateError
COMMIT = CLEAN_SOURCE["revision"]
CONTEXT = {"ref": "refs/heads/main", "sha": COMMIT, "environment": "library-release", "tag": "library-2026.12.15"}
BRANCH = {"name": "main", "protected": True, "commit": {"sha": COMMIT}}
ENVIRONMENT = {"name": "library-release",
               "protection_rules": [{"type": "wait_timer", "wait_timer": 0},
                                    {"type": "required_reviewers", "reviewers": [{"type": "User", "reviewer": {"login": "m"}}]}],
               "deployment_branch_policy": {"protected_branches": True, "custom_branch_policies": False}}


class PreflightPolicyTests(unittest.TestCase):
    def test_protected_head_with_a_reviewed_environment_passes(self) -> None:
        self.assertEqual(release_gate.evaluate(CONTEXT, BRANCH, ENVIRONMENT, None), [])

    def test_a_missing_environment_is_refused_rather_than_auto_created(self) -> None:
        [problem] = release_gate.evaluate(CONTEXT, BRANCH, None, None)
        self.assertIn("does not exist", problem)

    def test_an_environment_without_reviewers_or_branch_policy_is_refused(self) -> None:
        open_env = {"name": "library-release", "protection_rules": [{"type": "wait_timer", "wait_timer": 30}],
                    "deployment_branch_policy": None}
        problems = release_gate.evaluate(CONTEXT, BRANCH, open_env, None)
        self.assertTrue(any("no required reviewers" in p for p in problems), problems)
        self.assertTrue(any("does not restrict deployments" in p for p in problems), problems)
        empty_reviewers = dict(ENVIRONMENT, protection_rules=[{"type": "required_reviewers", "reviewers": []}])
        self.assertTrue(any("no required reviewers" in p for p in release_gate.evaluate(CONTEXT, BRANCH, empty_reviewers, None)))

    def test_unprotected_moved_or_non_main_runs_are_refused(self) -> None:
        cases = {
            "unprotected": (CONTEXT, dict(BRANCH, protected=False), "not protected"),
            "moved": (CONTEXT, dict(BRANCH, commit={"sha": "f" * 40}), "dispatch again"),
            "missing-branch": (CONTEXT, None, "was not found"),
            "feature-ref": (dict(CONTEXT, ref="refs/heads/feature"), BRANCH, "only from refs/heads/main"),
            "pull-request-ref": (dict(CONTEXT, ref="refs/pull/7/merge"), BRANCH, "only from refs/heads/main"),
            "bad-sha": (dict(CONTEXT, sha="HEAD"), dict(BRANCH, commit={"sha": "HEAD"}), "40-hex"),
        }
        for name, (context, branch, message) in cases.items():
            with self.subTest(case=name):
                problems = release_gate.evaluate(context, branch, ENVIRONMENT, None)
                self.assertTrue(any(message in p for p in problems), problems)

    def test_an_existing_release_is_immutable(self) -> None:
        problems = release_gate.evaluate(CONTEXT, BRANCH, ENVIRONMENT, {"tag_name": CONTEXT["tag"]})
        self.assertEqual(len(problems), 1)
        self.assertIn("immutable", problems[0])

    def test_dispatch_inputs_are_checked(self) -> None:
        good = ("library-2026.12.15", "3", "2026-12-15T00:00:00Z", "2027-01-14T00:00:00Z")
        self.assertEqual(release_gate.check_inputs(*good), [])
        cases = {
            "tag": (("v1.0", *good[1:]), "release tag"),
            "sequence": ((good[0], "0", *good[2:]), "positive integer"),
            "sequence-injection": ((good[0], "3; rm -rf /", *good[2:]), "positive integer"),
            "time": ((*good[:2], "yesterday", good[3]), "real UTC instants"),
            "order": ((*good[:2], good[3], good[2]), "at most 31 days"),
            "validity": ((*good[:3], "2027-01-16T00:00:00Z"), "at most 31 days"),
        }
        for name, (inputs, message) in cases.items():
            with self.subTest(case=name):
                self.assertTrue(any(message in p for p in release_gate.check_inputs(*inputs)))

    def test_preflight_reads_the_api_and_refuses_with_every_problem(self) -> None:
        documents = {"/repos/Astraive/asciiwall-library/branches/main": BRANCH,
                     "/repos/Astraive/asciiwall-library/environments/library-release": None,
                     "/repos/Astraive/asciiwall-library/releases/tags/library-2026.12.15": None}
        calls: list[tuple[str, str | None]] = []

        def fake_get(path: str, token: str | None) -> dict | None:
            calls.append((path, token))
            return documents[path]

        environ = {"GITHUB_REPOSITORY": "Astraive/asciiwall-library", "GITHUB_REF": "refs/heads/main",
                   "GITHUB_SHA": COMMIT, "GH_TOKEN": "read-only-token"}
        with mock.patch.dict(os.environ, environ), mock.patch.object(release_gate, "api_get", fake_get):
            with self.assertRaises(GateError) as caught:
                release_gate.preflight("library-release", "library-2026.12.15", "3", "2026-12-15T00:00:00Z",
                                       "2027-01-14T00:00:00Z")
            self.assertIn("does not exist", str(caught.exception))
            self.assertTrue(all(token == "read-only-token" for _, token in calls))
            documents["/repos/Astraive/asciiwall-library/environments/library-release"] = ENVIRONMENT
            release_gate.preflight("library-release", "library-2026.12.15", "3", "2026-12-15T00:00:00Z",
                                   "2027-01-14T00:00:00Z")
        with mock.patch.dict(os.environ, dict(environ, GITHUB_REPOSITORY="not a repo")):
            with self.assertRaises(GateError):
                release_gate.preflight("library-release", "library-2026.12.15", "3", "2026-12-15T00:00:00Z",
                                       "2027-01-14T00:00:00Z")

    def test_api_reads_stay_on_api_github_com(self) -> None:
        with mock.patch.dict(os.environ, {"GITHUB_API_URL": "https://attacker.example"}):
            with self.assertRaises(GateError) as caught:
                release_gate.api_get("/repos/x/y", None)
        self.assertIn("api.github.com", str(caught.exception))


class TrustedVerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.shared = Path(tempfile.mkdtemp(prefix="lib-release-gate-"))
        release = built_release(cls.shared / "release")
        raw, receipt = build_catalog.build_catalog(release, tag=RELEASE["tag"], catalog_id=RELEASE["catalog_id"],
                                                   sequence=RELEASE["sequence"], published_at=RELEASE["published_at"],
                                                   expires_at=RELEASE["expires_at"], ledger={"ledger_version": 1,
                                                                                             "releases": []})
        (release / "catalog").mkdir()
        (release / "catalog" / "catalog.json").write_bytes(raw)
        (release / "catalog" / "catalog-receipt.json").write_text(build_catalog.format_json(receipt), encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lib-release-gate-case-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.release = self.tmp / "release"
        shutil.copytree(self.shared / "release", self.release, ignore=shutil.ignore_patterns(".cache"))

    def refused(self, commit: str = COMMIT) -> str:
        with self.assertRaises(GateError) as caught:
            release_gate.verify(self.release, commit)
        return str(caught.exception)

    def test_the_built_release_set_verifies_and_lists_every_publishable_file(self) -> None:
        files = release_gate.verify(self.release, COMMIT)
        self.assertEqual(files, sorted(p.relative_to(self.release).as_posix() for p in self.release.rglob("*") if p.is_file()))
        self.assertIn(f"packages/event-horizon-{EVENT_HORIZON_VERSION}.asciiwall", files)
        self.assertIn("catalog/catalog.json", files)
        self.assertEqual(release_gate.main(["verify", "--release", str(self.release), "--commit", COMMIT]), 0)

    def test_a_forged_package_preview_or_attribution_byte_is_refused(self) -> None:
        for name in (f"packages/event-horizon-{EVENT_HORIZON_VERSION}.asciiwall", f"previews/event-horizon-{EVENT_HORIZON_VERSION}-preview.png",
                     f"attribution/event-horizon-{EVENT_HORIZON_VERSION}.txt"):
            with self.subTest(file=name):
                path = self.release / name
                original = path.read_bytes()
                path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                self.assertIn("does not match", self.refused())
                path.write_bytes(original)

    def test_a_forged_receipt_or_catalog_is_refused(self) -> None:
        receipt = self.release / "receipts" / f"event-horizon-{EVENT_HORIZON_VERSION}.json"
        original = receipt.read_bytes()
        receipt.write_bytes(original.replace(b'"builds": 2', b'"builds": 2 '))
        self.assertIn("not the receipt the catalog was built from", self.refused())
        receipt.write_bytes(original)
        catalog = self.release / "catalog" / "catalog.json"
        catalog.write_bytes(catalog.read_bytes().replace(b"\n", b"\r\n"))
        self.assertIn("catalog", self.refused())

    def test_artifacts_from_another_revision_are_refused(self) -> None:
        self.assertIn("not the protected commit", self.refused("e" * 40))
        self.assertIn("40-hex", self.refused("main"))

    def test_stray_files_are_never_published(self) -> None:
        (self.release / "packages" / "extra.asciiwall").write_bytes(b"PK\x05\x06" + bytes(18))
        self.assertIn("no receipt or catalog accounts for", self.refused())

    def test_an_empty_release_publishes_nothing(self) -> None:
        shutil.rmtree(self.release / "receipts")
        self.assertIn("nothing is published", self.refused())


class ReleaseWorkflowTests(unittest.TestCase):
    """The committed release workflow is the only privileged one, and it is wired to the gate."""

    def test_release_workflow_runs_the_gate_before_and_inside_the_privileged_job(self) -> None:
        text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", text)
        self.assertNotIn("pull_request", text.split("jobs:", 1)[0])
        self.assertIn("release-gate.py preflight", text)
        publish = text.split("  publish:", 1)[1]
        self.assertIn("environment: library-release", publish)
        self.assertIn("release-gate.py verify", publish)
        self.assertIn("publish-library.py check-trust", text.split("  build:", 1)[0])
        stage, sign, upload = (publish.index(f"publish-library.py {step}") for step in ("stage", "sign", "publish --"))
        self.assertLess(publish.index("release-gate.py verify"), stage)
        self.assertTrue(stage < sign < upload)
        # The catalog key is the only secret, and only the environment-gated publish job sees it.
        self.assertNotIn("secrets.", text.split("  publish:", 1)[0])
        self.assertEqual(publish.count("secrets."), 1)
        self.assertIn("secrets.LIBRARY_CATALOG_SIGNING_KEY", publish)

    def test_no_other_workflow_grants_write(self) -> None:
        repository = load_script("check-repository.py")
        for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
            lines = [line.split("#", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()]
            writers = {name for name, body in repository.workflow_jobs(lines).items()
                       if any(repository.WRITE_GRANT.match(line) and "security-events" not in line for _, line in body)}
            with self.subTest(workflow=path.name):
                self.assertEqual(writers, {"publish"} if path.name == "release.yml" else set())


if __name__ == "__main__":
    unittest.main()
