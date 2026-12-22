"""LQA-004: the independent ascii-clip inspector and the lock-gated ``ascii-clip`` source kind.

The negative corpus is derived from one well-formed clip written by an independent in-test encoder
(``_media.encode_ascii_clip``) so every refusal is a single-field mutation. The real-engine cases that
bake a clip and pack it live in ``test_build_release.RealEngineTests``.
"""
from __future__ import annotations

import copy
import struct
import unittest
import zlib

import _media
from _support import load_script

inspect_media = load_script("inspect-media.py")
build_library = load_script("build-library.py")
verify_engine = load_script("verify-engine.py")
MediaError = inspect_media.MediaError
CLIP = inspect_media.CLIP_TYPE


def good() -> bytearray:
    cells = [(x + y) % 3 for y in range(2) for x in range(4)]
    return bytearray(_media.encode_ascii_clip(4, 2, [" ", ".", "#"], [cells, cells[::-1], cells]))


def refusal(data: bytes) -> str:
    try:
        inspect_media.inspect("clip.ascii-clip", CLIP, bytes(data))
    except MediaError as exc:
        return exc.code
    return "accepted"


class ClipInspectorTests(unittest.TestCase):
    def test_a_well_formed_clip_is_reported(self) -> None:
        report = inspect_media.inspect("clip.ascii-clip", CLIP, bytes(good()))
        self.assertEqual(report, {"columns": 4, "rows": 2, "glyphs": 3, "distinct_glyphs": 3, "frames": 3,
                                  "duration_us": 600_000, "codec": "raw", "version": 1})

    def test_each_header_field_is_checked(self) -> None:
        cases = {
            "magic": (0, b"ASCIICL2"), "version": (8, struct.pack("<H", 2)), "zstd flag": (10, struct.pack("<H", 1)),
            "unknown flag": (10, struct.pack("<H", 2)), "header length": (12, struct.pack("<I", 65)),
            "zero columns": (16, struct.pack("<I", 0)), "zero rows": (20, struct.pack("<I", 0)),
            "huge grid": (16, struct.pack("<I", 2000)), "zero glyphs": (24, struct.pack("<I", 0)),
            "too many glyphs": (24, struct.pack("<I", 4097)), "time base": (32, struct.pack("<I", 2)),
            "zero frames": (36, struct.pack("<Q", 0)), "too many frames": (36, struct.pack("<Q", 65_537)),
            "glyph offset inside header": (44, struct.pack("<Q", 8)),
            "index offset past the end": (52, struct.pack("<Q", 1 << 40)), "reserved": (60, struct.pack("<I", 1)),
        }
        for name, (offset, value) in cases.items():
            with self.subTest(name):
                data = good()
                data[offset:offset + len(value)] = value
                # a wrong magic is already a declared-type lie (the sniffer), everything else a clip error
                self.assertEqual(refusal(data), "E-MEDIA-TYPE" if name == "magic" else "E-MEDIA-CLIP")

    def test_structural_corruption_is_refused(self) -> None:
        data = good()
        index = struct.unpack_from("<Q", data, 52)[0]
        entry = lambda number: index + 40 * number
        payload_start = struct.unpack_from("<Q", data, entry(0) + 16)[0]

        def mutated(edit) -> bytes:
            copy_ = bytearray(data)
            edit(copy_)
            return bytes(copy_)

        cases = {
            "truncated": bytes(data[:-1]),
            "trailing bytes": bytes(data) + b"\0",
            "shorter than header": bytes(data[:63]),
            "payload bit flip (crc)": mutated(lambda d: d.__setitem__(payload_start + 1, d[payload_start + 1] ^ 1)),
            "glyph index out of range": mutated(lambda d: (d.__setitem__(slice(payload_start, payload_start + 4), struct.pack("<I", 3)),
                                                           d.__setitem__(slice(entry(0) + 36, entry(0) + 40),
                                                                         struct.pack("<I", zlib.crc32(bytes(d[payload_start:payload_start + 96])))))),
            "zstd codec": mutated(lambda d: d.__setitem__(entry(0) + 32, 1)),
            "delta frame kind": mutated(lambda d: d.__setitem__(entry(0) + 33, 1)),
            "raw length lie": mutated(lambda d: d.__setitem__(slice(entry(0) + 28, entry(0) + 32), struct.pack("<I", 95))),
            "zero duration": mutated(lambda d: d.__setitem__(slice(entry(1) + 8, entry(1) + 16), bytes(8))),
            "non increasing pts": mutated(lambda d: d.__setitem__(slice(entry(1), entry(1) + 8), struct.pack("<q", 0))),
            "payload overlaps index": mutated(lambda d: d.__setitem__(slice(entry(0) + 16, entry(0) + 24), struct.pack("<Q", index))),
            "payload past the end": mutated(lambda d: d.__setitem__(slice(entry(2) + 16, entry(2) + 24), struct.pack("<Q", len(d) - 10))),
            "duplicate payload region": mutated(lambda d: d.__setitem__(slice(entry(1) + 16, entry(1) + 24), d[entry(0) + 16:entry(0) + 24])),
        }
        for name, bad in cases.items():
            with self.subTest(name):
                self.assertEqual(refusal(bad), "E-MEDIA-CLIP")

    def test_glyph_table_rules(self) -> None:
        for name, glyphs in {"empty glyph": [""], "control character": ["\x1b"], "too long": ["a" * 33]}.items():
            with self.subTest(name):
                self.assertEqual(refusal(_media.encode_ascii_clip(1, 1, glyphs, [[0]])), "E-MEDIA-CLIP")
        invalid = bytearray(_media.encode_ascii_clip(1, 1, ["a"], [[0]]))
        invalid[66] = 0xFF  # the glyph byte is no longer UTF-8
        self.assertEqual(refusal(invalid), "E-MEDIA-CLIP")

    def test_decoded_budget_and_declared_type_are_enforced(self) -> None:
        data = good()
        data[16:20] = struct.pack("<I", 1024)
        data[20:24] = struct.pack("<I", 1024)
        self.assertEqual(refusal(data), "E-MEDIA-CLIP")  # 1,048,576 cells fit; the frames do not fit the 64 MiB cap
        with self.assertRaises(MediaError) as caught:  # a clip whose bytes are labelled as text
            inspect_media.inspect("clip.txt", "text/plain", bytes(good()))
        self.assertEqual(caught.exception.code, "E-MEDIA-TYPE")
        with self.assertRaises(MediaError) as caught:  # the extension must be .ascii-clip
            inspect_media.inspect("clip.asciiclip", CLIP, bytes(good()))
        self.assertEqual(caught.exception.code, "E-MEDIA-TYPE")

    def test_webm_stays_uninspectable(self) -> None:
        self.assertEqual(list(inspect_media.UNINSPECTABLE), ["video/webm"])
        with self.assertRaises(MediaError) as caught:
            inspect_media.inspect("clip.webm", "video/webm", b"\x1a\x45\xdf\xa3" + bytes(60))
        self.assertEqual(caught.exception.code, "E-MEDIA-BLOCKED")


class ClipKindGateTests(unittest.TestCase):
    def lock(self, status: str) -> dict:
        lock = copy.deepcopy(verify_engine.load_lock())
        for entry in lock["interfaces"]:
            if entry["command"] == "bake":
                entry["status"] = status
        return lock

    def test_ascii_clip_builds_only_when_bake_is_conformant_in_the_lock(self) -> None:
        self.assertEqual(build_library.kind_gate_findings(self.lock("conformant"), "ascii-clip"), [])
        for status in ("implemented", "planned", "unavailable"):
            [finding] = build_library.kind_gate_findings(self.lock(status), "ascii-clip")
            self.assertEqual(finding.code, "E-SOURCE-BLOCKED")
            self.assertIn("bake", str(finding))
        self.assertEqual(build_library.kind_gate_findings(self.lock("implemented"), "image"), [])

    def test_matrix_follows_the_lock(self) -> None:
        blocked = build_library.source_kind_matrix(self.lock("implemented"))["source_kinds"]["ascii-clip"]
        self.assertEqual(blocked["status"], "blocked")
        open_ = build_library.source_kind_matrix(self.lock("conformant"))["source_kinds"]
        self.assertEqual(open_["ascii-clip"], {"status": "buildable", "media_types": [CLIP]})
        self.assertEqual({k: v["status"] for k, v in open_.items() if k != "ascii-clip"},
                         {"scene": "buildable", "image": "buildable", "video": "blocked", "rendered-video": "blocked"})

    def test_media_policy_accepts_the_clip_type_for_the_clip_kind_only(self) -> None:
        def findings(kind: str, media_type: str, path: str) -> list[str]:
            found: list = []
            build_library.check_media_policy({"source": {"kind": kind, "path": path},
                                              "assets": [{"path": path, "media_type": media_type}]}, found)
            return [f.code for f in found]

        self.assertEqual(findings("ascii-clip", CLIP, "assets/clip.ascii-clip"), [])
        self.assertEqual(findings("image", CLIP, "assets/clip.ascii-clip"), ["E-MEDIA-TYPE"])
        self.assertEqual(findings("ascii-clip", "image/png", "assets/still.png"), ["E-MEDIA-TYPE"])
        self.assertEqual(findings("video", "video/webm", "assets/clip.webm"), ["E-MEDIA-BLOCKED", "E-SOURCE-BLOCKED"])


if __name__ == "__main__":
    unittest.main()
