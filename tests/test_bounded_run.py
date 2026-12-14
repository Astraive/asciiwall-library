"""LQA-001: subprocess ceilings (time, output, memory, process tree) enforced by the OS or the runner."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from _support import load_script

bounded = load_script("bounded-run.py")
PY = sys.executable


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED | SYNCHRONIZE
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    pid_status = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(pid_status) and not pid_status.startswith("Z")


class BoundedRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="bounded-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_py(self, code: str, **limits: object):
        options = {"timeout": 20.0, "max_output": 1 << 20, "max_memory": 512 << 20}
        options.update(limits)
        return bounded.run([PY, "-I", "-c", code], **options)

    def assertBounded(self, code: str, expected: str, **limits: object) -> float:
        start = time.monotonic()
        with self.assertRaises(bounded.BoundedError) as caught:
            self.run_py(code, **limits)
        self.assertEqual(caught.exception.code, expected, caught.exception)
        return time.monotonic() - start

    def test_normal_completion_returns_output_and_status(self) -> None:
        result = self.run_py("import sys; print('ok'); sys.stderr.write('note'); sys.exit(3)")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout.strip(), b"ok")
        self.assertEqual(result.stderr, b"note")

    def test_infinite_work_is_killed_at_the_deadline(self) -> None:
        elapsed = self.assertBounded("while True: pass", "E-TIMEOUT", timeout=1.5)
        self.assertLess(elapsed, 10)

    def test_output_flood_is_killed(self) -> None:
        code = "import sys\nwhile True: sys.stdout.buffer.write(b'x' * 65536)"
        self.assertBounded(code, "E-OUTPUT", max_output=200_000)

    def test_memory_overrun_is_stopped(self) -> None:
        self.assertBounded("blocks = [bytearray(64 << 20) for _ in range(32)]", "E-MEMORY", max_memory=256 << 20)

    def test_no_descendant_survives_a_timeout(self) -> None:
        marker = self.tmp / "grandchild.pid"
        code = (
            "import subprocess, sys, time\n"
            f"child = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(120)'])\n"
            f"open({str(marker)!r}, 'w').write(str(child.pid))\n"
            "time.sleep(120)\n"
        )
        self.assertBounded(code, "E-TIMEOUT", timeout=3)
        pid = int(marker.read_text())
        deadline = time.monotonic() + 5
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(alive(pid), "the grandchild escaped the bounded process tree")

    def test_failure_leaves_no_artifact_when_callers_write_to_temporaries(self) -> None:
        final = self.tmp / "thumbnail.png"
        partial = self.tmp / "thumbnail.png.partial"
        code = f"open({str(partial)!r}, 'wb').write(b'partial'); import time; time.sleep(60)"
        try:
            self.run_py(code, timeout=1.5)
        except bounded.BoundedError:
            partial.unlink(missing_ok=True)
        else:
            os.replace(partial, final)
        self.assertFalse(final.exists())
        self.assertFalse(partial.exists())

    def test_unstartable_program_and_shell_strings_are_refused(self) -> None:
        with self.assertRaises(bounded.BoundedError) as caught:
            bounded.run([str(self.tmp / "missing.exe")], timeout=5, max_output=100, max_memory=None)
        self.assertEqual(caught.exception.code, "E-SPAWN")
        with self.assertRaises(bounded.BoundedError):
            bounded.run("echo hi", timeout=5, max_output=100, max_memory=None)  # type: ignore[arg-type]
        with self.assertRaises(bounded.BoundedError):
            bounded.run([PY, "-c", "pass"], timeout=0, max_output=100, max_memory=None)


if __name__ == "__main__":
    unittest.main()
