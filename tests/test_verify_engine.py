"""Engine pin verification (LIB-002): reviewed pins pass, tampering and overrides fail closed."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from _support import ROOT, load_script

verify_engine = load_script("verify-engine.py")
PinError = verify_engine.PinError
FIXTURES = ROOT / "tests" / "catalog-fixtures" / "engine-pin"
TARGET = "x86_64-unknown-fixture"
CLEAN_ENV: dict[str, str] = {}


def run_git(cwd: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
                "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env, check=True,
                            timeout=30)
    return result.stdout.strip()


class EnginePinTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="engine-pin-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def verify(self, lock: Path = FIXTURES / "reviewed-lock.json", **kwargs) -> dict:
        kwargs.setdefault("environ", CLEAN_ENV)
        return verify_engine.verify(lock, **kwargs)

    def assert_code(self, code: str, **kwargs) -> PinError:
        with self.assertRaises(PinError) as caught:
            self.verify(**kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return caught.exception

    # Reviewed pin: valid bytes pass and the receipt is reproducible.

    def test_reviewed_pin_with_matching_bytes_passes(self) -> None:
        receipt = self.verify(schema_dir=FIXTURES / "schemas", engine_bin=FIXTURES / "fixture-engine.txt", target=TARGET)
        self.assertEqual(receipt["result"], "pass")
        self.assertEqual(receipt["engine"]["commit"], "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual([s["id"] for s in receipt["schemas"]], ["manifest-1.0", "scene-1.2"])
        self.assertEqual(receipt["executable"]["target"], TARGET)
        self.assertNotIn(str(FIXTURES), json.dumps(receipt), "receipts must not leak local paths")

    def test_receipt_is_byte_identical_across_runs(self) -> None:
        first = verify_engine.receipt_bytes(self.verify(schema_dir=FIXTURES / "schemas"))
        second = verify_engine.receipt_bytes(self.verify(schema_dir=FIXTURES / "schemas"))
        self.assertEqual(first, second)
        self.assertIn(b'"lock_sha256"', first)

    # Tampered engine bytes are rejected before anything runs.

    def test_tampered_schema_is_rejected(self) -> None:
        schemas = self.tmp / "schemas"
        shutil.copytree(FIXTURES / "schemas", schemas)
        data = bytearray((schemas / "scene-1.2.json").read_bytes())
        data[10] ^= 0x01
        (schemas / "scene-1.2.json").write_bytes(bytes(data))
        self.assert_code("E-SCHEMA-TAMPERED", schema_dir=schemas)

    def test_truncated_or_missing_schema_is_rejected(self) -> None:
        schemas = self.tmp / "schemas"
        shutil.copytree(FIXTURES / "schemas", schemas)
        (schemas / "manifest-1.0.json").write_bytes(b"{}")
        self.assert_code("E-SCHEMA-TAMPERED", schema_dir=schemas)
        (schemas / "manifest-1.0.json").unlink()
        self.assert_code("E-SCHEMA-MISSING", schema_dir=schemas)

    def test_tampered_executable_is_rejected_and_never_probed(self) -> None:
        exe = self.tmp / "asciiwall"
        data = bytearray((FIXTURES / "fixture-engine.txt").read_bytes())
        data[0] ^= 0x20
        exe.write_bytes(bytes(data))
        original = verify_engine.probe_interfaces
        verify_engine.probe_interfaces = lambda *_: self.fail("a tampered executable must never be started")
        try:
            self.assert_code("E-EXECUTABLE-TAMPERED", engine_bin=exe, target=TARGET, probe=True)
        finally:
            verify_engine.probe_interfaces = original

    def test_probe_rejects_an_executable_without_the_pinned_commands(self) -> None:
        lock = verify_engine.load_lock(FIXTURES / "reviewed-lock.json")
        with self.assertRaises(PinError) as caught:
            verify_engine.probe_interfaces(lock, Path(sys.executable))
        self.assertEqual(caught.exception.code, "E-EXECUTABLE-PROBE")

    def test_executable_for_unpinned_target_is_rejected(self) -> None:
        self.assert_code("E-EXECUTABLE-UNPINNED", engine_bin=FIXTURES / "fixture-engine.txt",
                         target="aarch64-unknown-fixture")

    # Contributor-supplied pins are never authority.

    def test_branch_and_short_sha_pins_are_rejected(self) -> None:
        self.assert_code("E-PIN-MUTABLE", lock=FIXTURES / "branch-pin-lock.json")
        self.assert_code("E-PIN-MUTABLE", lock=FIXTURES / "short-sha-lock.json")

    def test_mutable_latest_url_pin_is_rejected(self) -> None:
        error = self.assert_code("E-LOCK-SHAPE", lock=FIXTURES / "latest-url-lock.json")
        self.assertIn("url", str(error))

    def test_fork_source_and_path_pins_are_rejected(self) -> None:
        self.assert_code("E-PIN-SOURCE", lock=FIXTURES / "fork-source-lock.json")
        self.assert_code("E-PIN-PATH", lock=FIXTURES / "path-binary-lock.json")

    def test_pin_without_passing_compatibility_results_is_rejected(self) -> None:
        self.assert_code("E-LOCK-REVIEW", lock=FIXTURES / "failed-compatibility-lock.json")

    def test_command_line_ref_override_is_rejected(self) -> None:
        for argument in ("--engine-ref=feature/contributor", "--branch", "--engine-url=https://x.invalid/latest",
                         "--commit=0123456789abcdef0123456789abcdef01234567"):
            with self.subTest(argument=argument):
                self.assert_code("E-PIN-OVERRIDE", argv=[argument])

    def test_environment_override_is_rejected(self) -> None:
        self.assert_code("E-PIN-OVERRIDE", environ={"ASCIIWALL_ENGINE_REF": "refs/pull/99/head"})
        self.assert_code("E-PIN-OVERRIDE", environ={"ASCIIWALL_PACKER": "C:/tools/asciiwall.exe"})

    def test_cli_rejects_override_before_reading_anything(self) -> None:
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "verify-engine.py"), "--engine-ref", "main"],
                                capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("E-PIN-OVERRIDE", result.stderr)

    def test_duplicate_keys_in_lock_are_rejected(self) -> None:
        raw = (FIXTURES / "reviewed-lock.json").read_text(encoding="utf-8")
        lock = self.tmp / "lock.json"
        lock.write_text(raw.replace('"lock_version": 1,', '"lock_version": 1, "lock_version": 1,', 1), encoding="utf-8")
        self.assert_code("E-LOCK-JSON", lock=lock)

    # Interfaces stay unavailable until conformant.

    def test_interfaces_must_be_conformant_to_be_used(self) -> None:
        self.verify(interfaces=["package pack"])
        self.assert_code("E-INTERFACE-UNAVAILABLE", interfaces=["package validate"])
        self.assert_code("E-INTERFACE-UNAVAILABLE", interfaces=["bake"])

    # Schema bytes from git objects at the pinned commit.

    def make_engine_repo(self) -> tuple[Path, str, dict]:
        repo = self.tmp / "engine"
        target = repo / "crates" / "ascii-package" / "schemas"
        target.mkdir(parents=True)
        shutil.copy(FIXTURES / "schemas" / "manifest-1.0.json", target)
        shutil.copy(FIXTURES / "schemas" / "scene-1.2.json", target)
        run_git(repo, "init", "-q")
        run_git(repo, "add", ".")
        run_git(repo, "commit", "-q", "-m", "fixture engine")
        commit = run_git(repo, "rev-parse", "HEAD")
        lock = json.loads((FIXTURES / "reviewed-lock.json").read_text(encoding="utf-8"))
        lock["engine"]["commit"] = commit
        return repo, commit, lock

    def write_lock(self, lock: dict) -> Path:
        path = self.tmp / "lock.json"
        path.write_text(json.dumps(lock), encoding="utf-8")
        return path

    def test_checkout_mode_reads_pinned_git_objects_not_the_working_tree(self) -> None:
        repo, commit, lock = self.make_engine_repo()
        schema = repo / "crates" / "ascii-package" / "schemas" / "scene-1.2.json"
        schema.write_text('{"tampered": true}\n', encoding="utf-8")
        receipt = self.verify(lock=self.write_lock(lock), engine_checkout=repo)
        self.assertEqual({s["source"] for s in receipt["schemas"]}, {"git-object"})
        self.assertEqual(receipt["engine"]["commit"], commit)

    def test_checkout_mode_ignores_git_replace_refs(self) -> None:
        repo, commit, lock = self.make_engine_repo()
        original = run_git(repo, "rev-parse", f"{commit}:crates/ascii-package/schemas/scene-1.2.json")
        forged = self.tmp / "forged.json"
        forged.write_text('{"forged": true}\n', encoding="utf-8")
        replacement = run_git(repo, "hash-object", "-w", str(forged))
        run_git(repo, "replace", original, replacement)
        receipt = self.verify(lock=self.write_lock(lock), engine_checkout=repo)
        self.assertEqual(receipt["result"], "pass")

    def test_checkout_mode_rejects_schema_changed_at_a_new_commit(self) -> None:
        repo, commit, lock = self.make_engine_repo()
        schema = repo / "crates" / "ascii-package" / "schemas" / "scene-1.2.json"
        schema.write_text('{"changed": true}\n', encoding="utf-8")
        run_git(repo, "commit", "-q", "-am", "contributor change")
        lock["engine"]["commit"] = run_git(repo, "rev-parse", "HEAD")
        self.assert_code("E-SCHEMA-TAMPERED", lock=self.write_lock(lock), engine_checkout=repo)

    def test_checkout_mode_rejects_unknown_commit(self) -> None:
        repo, _, lock = self.make_engine_repo()
        lock["engine"]["commit"] = "f" * 40
        self.assert_code("E-ENGINE-SOURCE", lock=self.write_lock(lock), engine_checkout=repo)


class RepositoryLockTests(unittest.TestCase):
    def test_committed_lock_is_structurally_valid(self) -> None:
        lock = verify_engine.load_lock()
        self.assertEqual(lock["engine"]["repository"], "Astraive/asciiwall")
        statuses = {entry["command"]: entry["status"] for entry in lock["interfaces"]}
        self.assertEqual(set(statuses), set(verify_engine.INTERFACES))
        self.assertEqual({entry["id"] for entry in lock["schemas"]},
                         {"manifest-1.0", "scene-1.0", "scene-1.1", "scene-1.2", "scene-1.3", "scene-1.4"})

    def test_cli_verifies_committed_lock_structure(self) -> None:
        env = {key: value for key, value in os.environ.items() if not key.startswith("ASCIIWALL_")}
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "verify-engine.py")], capture_output=True,
                                text=True, timeout=60, check=False, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASS: engine pin", result.stdout)

    def test_library_builds_cannot_use_unconformed_interfaces(self) -> None:
        lock = verify_engine.load_lock()
        for entry in lock["interfaces"]:
            if entry["status"] != "conformant":
                with self.assertRaises(PinError):
                    verify_engine.require_interfaces(lock, [entry["command"]])


if __name__ == "__main__":
    unittest.main()
