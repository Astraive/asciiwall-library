"""LQA-001: adversarial CI fixtures for the untrusted build path.

``tests/catalog-fixtures/ci-adversarial/cases.json`` lists every case. Media cases feed real hostile
bytes (bad CRC, truncation, corrupt zlib, oversize dimensions, a zlib bomb) through the isolated
decoder worker. Worker, preview and engine cases replace the child program with a real hostile
process (an infinite loop, a 2 GiB allocation against a 256 MiB ceiling, an output flood, a forged
reply, a crash) that ``scripts/bounded-run.py`` must terminate. Every case must refuse the whole
release set and leave no package, preview, attribution or receipt: no publishable artifact and no
successful thumbnail marker.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time
import unittest
from unittest import mock
import zlib

import _media
from _support import ROOT
from test_build_release import STILL, BuildRefused, ReleaseCase, ScriptedEngine, build_library, image_fixture, jpeg_still

CASES = json.loads((ROOT / "tests" / "catalog-fixtures" / "ci-adversarial" / "cases.json").read_text(encoding="utf-8"))
SHORT_TIMEOUT = 3
SMALL_MEMORY = 256 * 1024 * 1024
DEADLINE_SECONDS = 60

HOSTILE = {
    "hang": "import time\nwhile True:\n    time.sleep(0.05)\n",
    "allocate": "hog = bytearray(1 << 31)\nprint(len(hog))\n",
    "flood": "import sys\nwhile True:\n    sys.stdout.write('x' * 65536)\n    sys.stdout.flush()\n",
    "forge": ("import json, sys\nrequest = json.loads(sys.stdin.buffer.read())\n"
              "print(json.dumps({'results': [{'name': item['name'], 'sha256': '0' * 64, 'size': 0, 'report': None}"
              " for item in request['files']]}))\n"),
    "crash": "import sys\nsys.stderr.write('decoder aborted')\nsys.exit(3)\n",
}


def hostile(kind: str) -> list[str]:
    return [sys.executable, "-I", "-S", "-c", HOSTILE[kind]]


def png_chunks(data: bytes) -> list[tuple[int, bytes]]:
    position, chunks = 8, []
    while position < len(data):
        length = int.from_bytes(data[position:position + 4], "big")
        chunks.append((position, data[position + 4:position + 8]))
        position += 12 + length
    return chunks


def hostile_input(kind: str) -> tuple[str, bytes, str]:
    """``(path, bytes, media_type)`` of one adversarial source image."""
    header = _media.png_chunk(b"IHDR", (64).to_bytes(4, "big") * 2 + bytes((8, 2, 0, 0, 0)))
    signature, end = b"\x89PNG\r\n\x1a\n", _media.png_chunk(b"IEND", b"")
    if kind == "png-bad-crc":
        offset = next(position for position, name in png_chunks(STILL) if name == b"IDAT")
        corrupt = bytearray(STILL)
        corrupt[offset + 8 + 16] ^= 0xFF
        return "assets/still.png", bytes(corrupt), "image/png"
    if kind == "png-truncated":
        return "assets/still.png", STILL[:len(STILL) // 2], "image/png"
    if kind == "png-corrupt-zlib":
        return "assets/still.png", signature + header + _media.png_chunk(b"IDAT", b"\x78\x9c" + b"\xff" * 96) + end, "image/png"
    if kind == "png-oversize-dimensions":
        width, height, rgb = _media.engine_still_rgb(16, 9)
        return "assets/still.png", _media.encode_png(width, height, rgb, ihdr=(20000, 20000)), "image/png"
    if kind == "png-zlib-bomb":
        bomb = zlib.compress(bytes(64 * 1024 * 1024), 9)  # 64 MiB of scanlines for a 64x64 header (12 KiB)
        return "assets/still.png", signature + header + _media.png_chunk(b"IDAT", bomb) + end, "image/png"
    if kind == "jpeg-truncated":
        path, data, media_type = jpeg_still()
        return path, data[:len(data) * 2 // 3], media_type
    raise AssertionError(f"unknown adversarial input {kind}")


class HostileEngine(ScriptedEngine):
    """The real :class:`build_library.Engine` run path (``bounded-run.py``) around a hostile program."""

    def __init__(self, program: str) -> None:
        super().__init__()
        self.program = program

    def command(self, args: tuple[str, ...]) -> list[str]:
        self.calls.append(" ".join(args[:2]))
        return hostile(self.program)

    def pack(self, source: Path, output: Path) -> dict:
        return build_library.Engine.pack(self, source, output)

    def validate(self, archive: Path) -> dict:
        return build_library.Engine.validate(self, archive)


class AdversarialCiTests(ReleaseCase):
    def run_case(self, case: dict) -> None:
        stage = case["stage"]
        recipe = image_fixture(self.tmp / case["name"], still=hostile_input(case["input"]) if stage == "media" else None)
        engine = HostileEngine(case["worker"]) if stage == "engine" else ScriptedEngine()
        patches = [mock.patch.object(build_library, "MEDIA_TIMEOUT_SECONDS", SHORT_TIMEOUT),
                   mock.patch.object(build_library, "MEDIA_MEMORY_LIMIT", SMALL_MEMORY),
                   mock.patch.object(build_library, "ENGINE_TIMEOUT_SECONDS", SHORT_TIMEOUT),
                   mock.patch.object(build_library, "ENGINE_MEMORY_LIMIT", SMALL_MEMORY)]
        if stage == "worker":
            patches.append(mock.patch.object(build_library, "media_inspector", lambda: hostile(case["worker"])))
        elif stage == "preview":
            real, calls = build_library.media_inspector, []

            def inspector() -> list[str]:  # inputs decode normally; the thumbnail stage meets the hostile worker
                calls.append(1)
                return real() if len(calls) == 1 else hostile(case["worker"])

            patches.append(mock.patch.object(build_library, "media_inspector", inspector))
        started = time.monotonic()
        with ExitStack() as stack, self.assertRaises(BuildRefused) as caught:
            for patch in patches:
                stack.enter_context(patch)
            build_library.build_release([recipe], self.out, engine, allow_fixture=True)
        self.assertLess(time.monotonic() - started, DEADLINE_SECONDS, "a bounded failure must terminate promptly")
        self.assertEqual(sorted({finding.code for finding in caught.exception.findings}), sorted(case["expect"]))
        if "detail" in case:
            self.assertIn(case["detail"], str(caught.exception))
        self.assertEqual(bool(engine.calls), case["engine_runs"], engine.calls)
        self.assertNothingPublished()
        for directory in ("packages", "previews", "attribution", "receipts"):
            self.assertFalse((self.out / directory).exists(), f"{directory}/ must not exist after a refused set")

    def test_every_adversarial_case_refuses_the_set_and_publishes_nothing(self) -> None:
        names = [case["name"] for case in CASES["cases"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue({"media", "worker", "preview", "engine"} <= {case["stage"] for case in CASES["cases"]})
        for case in CASES["cases"]:
            with self.subTest(case=case["name"]):
                self.out = self.tmp / f"out-{case['name']}"
                self.run_case(case)

    def test_the_hostile_case_set_still_builds_when_the_inputs_are_honest(self) -> None:
        """Control: the same recipe shape builds through the real isolated worker, so each refusal above
        is caused by the hostile input or process alone."""
        receipts = build_library.build_release([image_fixture(self.tmp / "honest")], self.out, ScriptedEngine(),
                                               allow_fixture=True)
        self.assertEqual(len(receipts), 1)
        self.assertTrue((self.out / receipts[0]["artifact"]["path"]).is_file())
        self.assertEqual([item["role"] for item in receipts[0]["previews"]], ["preview"])


if __name__ == "__main__":
    unittest.main()
