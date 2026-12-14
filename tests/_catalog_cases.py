"""Materializes the declarative catalog fixture corpora (CAT-001 / CAT-002) into exact bytes."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from _support import ROOT

FIXTURES = ROOT / "tests" / "catalog-fixtures"


def canonical(document: Any) -> bytes:
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _value(spec: Any) -> Any:
    if isinstance(spec, dict) and "$repeat" in spec:
        return spec["$repeat"] * spec["count"]
    if isinstance(spec, dict) and "$concat" in spec:
        return "".join(_value(part) for part in spec["$concat"])
    if isinstance(spec, list):
        return [_value(item) for item in spec]
    return copy.deepcopy(spec)


def _parent(document: Any, path: list[Any]) -> tuple[Any, Any]:
    node = document
    for step in path[:-1]:
        node = node[step]
    return node, path[-1]


def _entries(base_entry: dict[str, Any], count: int) -> list[dict[str, Any]]:
    entries = []
    for index in range(count):
        entry = copy.deepcopy(base_entry)
        entry["id"] = f"org.asciiwall.fixtures.e{index:05d}"
        entries.append(entry)
    return entries


def materialize(base: dict[str, Any], case: dict[str, Any]) -> bytes:
    if "raw_text" in case:
        return case["raw_text"].encode("utf-8")
    if "raw_hex" in case:
        return bytes.fromhex(case["raw_hex"])
    document = copy.deepcopy(base)
    byte_ops = []
    for op in case.get("ops", []):
        kind = op["op"]
        if kind == "set":
            parent, key = _parent(document, op["path"])
            parent[key] = _value(op["value"])
        elif kind == "delete":
            parent, key = _parent(document, op["path"])
            del parent[key]
        elif kind == "entries":
            document["entries"] = _entries(document["entries"][0], op["count"])
        elif kind == "append_entry":
            entry = copy.deepcopy(document["entries"][op["from"]])
            entry.update(op.get("set", {}))
            document["entries"].append(entry)
        else:
            byte_ops.append(op)
    raw = canonical(document)
    for op in byte_ops:
        kind = op["op"]
        if kind == "replace_text":
            assert op["old"].encode() in raw, op
            raw = raw.replace(op["old"].encode("utf-8"), op["new"].encode("utf-8"), 1)
        elif kind == "suffix_text":
            raw += op["text"].encode("utf-8")
        elif kind == "prefix_hex":
            raw = bytes.fromhex(op["hex"]) + raw
        elif kind == "pad":
            raw += b" " * (op["total_bytes"] - len(raw))
        else:
            raise ValueError(f"unknown fixture op {kind!r}")
    return raw


def load_corpus(name: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    document = json.loads((FIXTURES / name / "cases.json").read_text(encoding="utf-8"))
    base = document.get("base")
    if base is None:
        base = json.loads((FIXTURES / "schema" / "cases.json").read_text(encoding="utf-8"))["base"]
    return base, document["cases"]
