#!/usr/bin/env python3
"""Reproducible generator for the library's original still-image sources (AST-021..AST-023).

Every image-source recipe under ``wallpapers/<slug>/`` whose ``manifest-source.json`` declares
``source.kind: image`` carries a ``media-source.json`` that names one generator below, its seed
and every parameter. This script turns that record into the recipe's ``assets/<slug>.png``. The
artwork is therefore an original, procedural work by AsciiWall contributors (CC0-1.0): nothing is
downloaded, traced, sampled or copied from third-party imagery, and anyone can regenerate the
exact pixels from the committed record.

``python scripts/generate-still-media.py write <slug>...``
    Regenerates the PNG for each recipe and rewrites the ``output`` digests in its
    ``media-source.json``. Run ``scripts/refresh-receipt.py`` afterwards (the recipe bytes changed).
``python scripts/generate-still-media.py check [<slug>...]``
    Regenerates in memory and requires the decoded pixels to equal the committed asset and the
    record's ``pixels_sha256``. When this interpreter's zlib is the version recorded in
    ``encoder.zlib``, the encoded file bytes must match exactly as well; otherwise only pixels are
    compared and the difference is reported (zlib builds may deflate the same pixels differently).

Determinism: the generators use a 64-bit SplitMix PRNG on Python integers and only IEEE-754
addition, subtraction, multiplication, division and square root (all correctly rounded), never
``sin``/``exp``/``pow`` from the platform math library, so the pixels are the same on every
conforming Python 3.12+ host. Rotations and other trigonometric constants are recorded in the
parameters as decimal literals. Output is an 8-bit grayscale, non-interlaced PNG with one
``IHDR``, one ``IDAT`` (every scanline uses filter type 0, deflated at zlib level 9) and ``IEND``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
WALLPAPERS = ROOT / "wallpapers"
RECORD = "media-source.json"
RECORD_VERSION = 1
MASK64 = (1 << 64) - 1
MAX_SIDE = 2048
RECORD_KEYS = {"media_source_version", "asset", "generator", "seed", "width", "height", "parameters",
               "encoder", "output", "license", "author", "method"}


class MediaError(Exception):
    pass


# --- deterministic primitives --------------------------------------------------------------------

class SplitMix64:
    """SplitMix64 (Steele, Lea, Flood 2014) on Python integers: identical on every host."""

    def __init__(self, seed: int) -> None:
        self.state = seed & MASK64

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        return z ^ (z >> 31)

    def uniform(self) -> float:
        """A float in [0, 1) with 53 random bits."""
        return (self.next() >> 11) / 9007199254740992.0

    def between(self, low: float, high: float) -> float:
        return low + (high - low) * self.uniform()

    def integer(self, low: int, high: int) -> int:
        """An integer in [low, high]."""
        return low + self.next() % (high - low + 1)


def hash01(*values: int) -> float:
    """A stateless value in [0, 1) for integer coordinates (static window lights, stars)."""
    mix = SplitMix64(0)
    state = 0x243F6A8885A308D3
    for value in values:
        mix.state = (state ^ (value & MASK64)) & MASK64
        state = mix.next()
    return (state >> 11) / 9007199254740992.0


def clamp_byte(value: float) -> int:
    if value <= 0.0:
        return 0
    if value >= 255.0:
        return 255
    return int(value + 0.5)


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if x <= edge0:
        return 0.0
    if x >= edge1:
        return 1.0
    t = (x - edge0) / (edge1 - edge0)
    return t * t * (3.0 - 2.0 * t)


def frac(x: float) -> float:
    return x - math.floor(x)


def fractal_profile(rng: SplitMix64, count: int, roughness: float) -> list[float]:
    """1-D midpoint displacement on ``count`` + 1 points (``count`` a power of two), in [-1, 1]."""
    points = [0.0] * (count + 1)
    points[0] = rng.between(-0.5, 0.5)
    points[count] = rng.between(-0.5, 0.5)
    step, scale = count, 1.0
    while step > 1:
        half = step // 2
        for start in range(0, count, step):
            middle = (points[start] + points[start + step]) / 2.0
            points[start + half] = middle + rng.between(-1.0, 1.0) * scale
        scale *= roughness
        step = half
    peak = max(abs(value) for value in points) or 1.0
    return [value / peak for value in points]


def sample(profile: list[float], x: float) -> float:
    """Linear interpolation of ``profile`` at ``x`` in [0, 1]."""
    position = x * (len(profile) - 1)
    index = min(int(position), len(profile) - 2)
    t = position - index
    return profile[index] + (profile[index + 1] - profile[index]) * t


def reflect(column: list[int], surface: int, dim: float, ripple_period: int, ripple_shift: int) -> None:
    """Mirror everything above ``surface`` into the water below it, dimmed, with ripple rows."""
    height = len(column)
    for y in range(surface, height):
        source = 2 * surface - y - ((y - surface) // ripple_period) % 2 * ripple_shift
        value = column[max(0, min(height - 1, source))] * dim
        if (y - surface) % ripple_period == 0:
            value *= 0.55
        column[y] = clamp_byte(value)


# --- generators --------------------------------------------------------------------------------

def mountain_study(width: int, height: int, seed: int, p: dict) -> list[list[int]]:
    """Layered ridgelines with a central snow-capped massif, a moon and a still lake."""
    rng = SplitMix64(seed)
    sky_top, sky_low = p["sky"]["top"], p["sky"]["horizon"]
    horizon = int(p["sky"]["horizon_y"] * height)
    sky = [clamp_byte(sky_top + (sky_low - sky_top) * smoothstep(0.0, 1.0, y / horizon)) for y in range(height)]
    layers = []
    for layer in p["layers"]:
        profile = fractal_profile(rng, 1024, layer["roughness"])
        detail = fractal_profile(rng, 1024, layer["roughness"] + 0.08)
        layers.append((layer, profile, detail))
    massif = p["massif"]
    snow = p["snow"]
    gullies = fractal_profile(rng, 256, 0.62)
    moon = p["moon"]
    mx, my, mr = moon["x"] * width, moon["y"] * height, moon["radius"] * width
    lake = int(p["lake"]["surface_y"] * height)

    def ridge_at(layer: dict, profile: list[float], detail: list[float], u: float) -> tuple[int, float]:
        """(top row of ``layer`` at ``u``, closeness to the massif centre in [0, 1])."""
        ridge = layer["base_y"] - layer["amplitude"] * (sample(profile, u) * 0.75 + sample(detail, u) * 0.25)
        distance = abs(u - massif["x"]) / massif["half_width"]
        near = 1.0 - distance if distance < 1.0 else 0.0
        if layer.get("massif"):
            # Concave flanks: steep near the summit, easing into the range.
            ridge -= massif["lift"] * (near * near * 0.6 + near * 0.4)
            ridge -= massif["roughness"] * near * sample(detail, u * 0.5 + 0.25)
        return max(0, min(height - 1, int(ridge * height))), near

    summit_y = min(ridge_at(*entry, massif["x"])[0] for entry in layers if entry[0].get("massif"))
    columns: list[list[int]] = []
    for x in range(width):
        u = x / (width - 1)
        column = list(sky)
        dx = x - mx
        if abs(dx) <= mr * 2.2:
            for y in range(max(0, int(my - mr * 2.2)), min(height, int(my + mr * 2.2) + 1)):
                d = math.sqrt(dx * dx + (y - my) * (y - my))
                if d <= mr:
                    shade = moon["tone"] - moon["crater_depth"] * smoothstep(0.55, 1.0, d / mr)
                    column[y] = clamp_byte(shade)
                elif d <= mr * 2.2:
                    glow = moon["glow"] * (1.0 - smoothstep(mr, mr * 2.2, d))
                    column[y] = clamp_byte(column[y] + glow)
        for index, (layer, profile, detail) in enumerate(layers):
            top, near = ridge_at(layer, profile, detail, u)
            edge = layer["edge_px"]
            for y in range(top, height):
                depth = (y - top) / height
                tone = layer["fill"] + layer["fill_gradient"] * depth
                strata = layer.get("strata")
                if strata and (x + strata["slope"] * y) // strata["pitch"] % strata["every"] == 0:
                    tone += strata["tone"]
                column[y] = clamp_byte(tone)
            for y in range(top, min(height, top + edge)):
                column[y] = clamp_byte(layer["edge"])
            if layer.get("massif") and near > 1.0 - snow["extent"]:
                depth = snow["depth"] * height * (near - (1.0 - snow["extent"])) / snow["extent"]
                end = min(height, top + edge + int(depth * (0.75 + snow["jag"] * sample(gullies, u))))
                for y in range(top + edge, end):
                    fade = 1.0 - smoothstep(end - snow["fade_px"], end, y)
                    # Gullies radiate down and out from the summit.
                    spread = (x - massif["x"] * (width - 1)) / (y - summit_y + snow["spread_px"])
                    gully = frac(spread * snow["gully_count"] + 0.3 * sample(gullies, u))
                    tone = snow["tone"] if gully > snow["gully_width"] else snow["gully_tone"]
                    column[y] = clamp_byte(column[y] + (tone - column[y]) * fade)
            if index == len(layers) - 1:
                for y in range(top + edge, min(height, top + edge + layer["rim_px"])):
                    column[y] = clamp_byte(layer["edge"] * 0.55)
        reflect(column, lake, p["lake"]["dim"], p["lake"]["ripple_period"], p["lake"]["ripple_shift"])
        for y in range(lake, min(height, lake + p["lake"]["shore_px"])):
            column[y] = clamp_byte(p["lake"]["shore_tone"])
        columns.append(column)
    return [list(row) for row in zip(*columns)]


def botanical_study(width: int, height: int, seed: int, p: dict) -> list[list[int]]:
    """One ovate, finely serrated leaf with midrib, curved secondary veins and reticulate venation."""
    rng = SplitMix64(seed)
    leaf = p["leaf"]
    base_x, base_y = leaf["base_x"] * width, leaf["base_y"] * height
    cos_a, sin_a = leaf["axis_cos"], leaf["axis_sin"]
    length = leaf["length"] * height
    half = leaf["half_width"] * height
    bend = leaf["bend"] * length
    veins = p["veins"]
    pairs = veins["pairs"]
    jitter = [rng.between(-veins["jitter"], veins["jitter"]) for _ in range(2 * pairs + 2)]
    texture = fractal_profile(rng, 512, 0.6)
    teeth, tooth_depth = leaf["teeth"], leaf["tooth_depth"]
    background = p["background"]
    # Normalizer so the shape function peaks at exactly 1.
    peak = max(math.sqrt(t / 400.0) * (1.0 - t / 400.0) * (1.0 + leaf["base_fullness"] * (1.0 - t / 400.0))
               for t in range(1, 400))
    cx, cy = width / 2.0, height / 2.0
    radius2 = cx * cx + cy * cy
    rows: list[list[int]] = []
    for y in range(height):
        row = []
        dy = y - base_y
        for x in range(width):
            vx, vy = x - cx, y - cy
            tone = background["centre"] - background["falloff"] * (vx * vx + vy * vy) / radius2
            dx = x - base_x
            # Leaf frame: u runs from the base toward the tip, v across the blade.
            u = dx * sin_a - dy * cos_a
            v = dx * cos_a + dy * sin_a
            t = u / length
            if -leaf["petiole"] <= t < 0.0:
                if abs(v) <= leaf["petiole_px"] * (1.0 + 0.6 * t / leaf["petiole"]):
                    tone = p["tones"]["midrib"] * (0.82 - 0.4 * t / leaf["petiole"])
            elif 0.0 <= t <= 1.0:
                shape = math.sqrt(t) * (1.0 - t) * (1.0 + leaf["base_fullness"] * (1.0 - t)) / peak
                tooth = frac(t * teeth)
                serration = 1.0 - tooth_depth * (tooth if tooth < 0.7 else (1.0 - tooth) * 2.333333333333333)
                w = half * shape * serration
                centre = bend * t * (1.0 - t)
                offset = v - centre
                if w > 0.5 and abs(offset) <= w:
                    s = offset / w
                    a = abs(s)
                    tones = p["tones"]
                    tone = tones["lamina"] + tones["lamina_centre"] * (1.0 - a) + tones["texture"] * sample(texture, frac(t * 3.0 + a * 0.7))
                    side = 0 if s < 0 else 1
                    # Secondary veins leave the midrib and arch toward the tip.
                    rise = veins["rise"] * a + veins["arch"] * a * a
                    phase = (t - rise) * pairs
                    k = int(math.floor(phase))
                    if 0 <= k < pairs:
                        phase += jitter[2 * k + side]
                    nearest = abs(phase - math.floor(phase + 0.5)) * length / pairs
                    vein_px = veins["width_px"] * (1.0 - 0.65 * a) * (1.0 - 0.5 * t)
                    if nearest <= vein_px and 0.04 < t - rise < 0.97 and a < 0.93:
                        tone = tones["vein"] - 40.0 * a
                    else:
                        along, across = u * 0.06, v * 0.06
                        net = min(abs(frac(along + across * 0.8) - 0.5), abs(frac(along * 0.7 - across) - 0.5))
                        if net > veins["net_threshold"]:
                            tone += tones["net"] * (1.0 - a)
                    midrib_px = veins["midrib_px"] * (1.0 - 0.75 * t)
                    if abs(offset) <= midrib_px:
                        tone = tones["midrib"]
                    if w - abs(offset) <= veins["margin_px"]:
                        tone = tones["margin"]
            row.append(clamp_byte(tone))
        rows.append(row)
    return rows


def city_outline(width: int, height: int, seed: int, p: dict) -> list[list[int]]:
    """An invented night skyline: setback towers, a spire, a dome, lit windows and a harbour."""
    rng = SplitMix64(seed)
    horizon = int(p["horizon_y"] * height)
    sky_top, sky_glow = p["sky"]["top"], p["sky"]["glow"]
    sky = [clamp_byte(sky_top + (sky_glow - sky_top) * smoothstep(0.25, 1.0, y / horizon)) for y in range(height)]

    def row_of_buildings(spec: dict) -> list[dict]:
        buildings, x = [], 0
        while x < width:
            w = rng.integer(spec["min_width"], spec["max_width"])
            centre = abs((x + w / 2.0) / width - 0.5) * 2.0
            envelope = spec["edge_height"] + (spec["centre_height"] - spec["edge_height"]) * (1.0 - centre * centre)
            top = horizon - int(envelope * height * rng.between(spec["min_scale"], 1.0))
            tiers = [(x, x + w, top)]
            if rng.uniform() < spec["setback_chance"] and w > 40:
                inset = w // 5
                tiers.append((x + inset, x + w - inset, top - rng.integer(18, 46)))
            buildings.append({"tiers": tiers, "id": len(buildings)})
            x += w + rng.integer(0, spec["max_gap"])
        return buildings

    back = row_of_buildings(p["back"])
    front = row_of_buildings(p["front"])
    landmarks = []
    for mark in p["landmarks"]:
        x0 = int(mark["x"] * width - mark["width"] / 2)
        tiers, w, top = [], mark["width"], horizon - int(mark["height"] * height)
        for tier in range(mark["tiers"]):
            inset = tier * mark["inset"]
            tiers.append((x0 + inset, x0 + w - inset, top - tier * mark["tier_rise"]))
        landmarks.append({"tiers": tiers, "id": 1000 + len(landmarks), "mark": mark})
    stars = p["stars"]
    tones = p["tones"]
    windows = p["windows"]
    dome = p["dome"]
    dome_x, dome_r = dome["x"] * width, dome["radius"] * width
    columns: list[list[int]] = []
    for x in range(width):
        column = list(sky)
        for y in range(0, int(stars["max_y"] * height)):
            if hash01(seed, x, y) < stars["density"]:
                column[y] = clamp_byte(stars["tone"])

        def draw(building: dict, fill: float, edge: float, edge_px: int, lit: bool) -> None:
            spans = [tier for tier in building["tiers"] if tier[0] <= x < tier[1]]
            if not spans:
                return
            top = min(tier[2] for tier in spans)
            for y in range(top, horizon):
                column[y] = clamp_byte(fill)
            left = min(tier[0] for tier in spans)
            right = max(tier[1] for tier in spans)
            for tier in spans:
                # Each tier's side walls run down to the next wider tier below it.
                if x - tier[0] < edge_px or tier[1] - 1 - x < edge_px:
                    below = [other[2] for other in spans if other[2] > tier[2]]
                    for y in range(tier[2], min(below) if below else horizon):
                        column[y] = clamp_byte(edge * 0.8)
            for tier in spans:
                for y in range(tier[2], min(horizon, tier[2] + edge_px)):
                    column[y] = clamp_byte(edge)
            if lit:
                offset = x - left - windows["margin"]
                if offset >= 0 and right - x > windows["margin"] and offset % windows["pitch_x"] < windows["width"]:
                    window_col = offset // windows["pitch_x"]
                    floor = 0
                    y = top + windows["margin"] + edge_px
                    while y + windows["height"] < horizon - windows["margin"]:
                        on = hash01(seed, building["id"], window_col, floor) < windows["lit_ratio"]
                        tone = tones["window_lit"] if on else fill + tones["window_dark"]
                        for row in range(y, y + windows["height"]):
                            column[row] = clamp_byte(tone)
                        y += windows["pitch_y"]
                        floor += 1

        for building in back:
            draw(building, tones["back_fill"], tones["back_edge"], 2, False)
        for building in landmarks:
            mark = building["mark"]
            draw(building, tones["front_fill"], tones["front_edge"], 3, True)
            centre = mark["x"] * width
            top = min(tier[2] for tier in building["tiers"])
            if abs(x - centre) <= mark["spire_px"]:
                for y in range(top - int(mark["spire"] * height), top):
                    column[y] = clamp_byte(tones["spire"])
        for building in front:
            x0, x1 = building["tiers"][0][0], building["tiers"][0][1]
            if any(abs((x0 + x1) / 2.0 - m["x"] * width) < m["width"] * 0.75 for m in p["landmarks"]):
                continue
            if x1 > dome_x - dome_r * 1.2 and x0 < dome_x + dome_r * 1.2:
                continue
            draw(building, tones["front_fill"] + 6, tones["front_edge"] * 0.9, 2, True)
        dx = x - dome_x
        if abs(dx) <= dome_r:
            cap = int(horizon - dome["drum"] * height - math.sqrt(dome_r * dome_r - dx * dx))
            for y in range(cap, horizon):
                column[y] = clamp_byte(tones["front_fill"])
            for y in range(cap, min(horizon, cap + 3)):
                column[y] = clamp_byte(tones["front_edge"])
            if dome_r - abs(dx) < 3.0:
                for y in range(int(horizon - dome["drum"] * height), horizon):
                    column[y] = clamp_byte(tones["front_edge"] * 0.8)
            for band in range(1, 3):
                y = int(horizon - dome["drum"] * height * band / 3.0)
                column[y] = clamp_byte(tones["front_edge"] * 0.6)
            rib = int(dx // dome["rib_pitch"])
            if abs(dx - rib * dome["rib_pitch"]) < 1.5:
                for y in range(cap, int(horizon - dome["drum"] * height)):
                    column[y] = clamp_byte(tones["front_edge"] * 0.75)
        reflect(column, horizon, p["water"]["dim"], p["water"]["ripple_period"], p["water"]["ripple_shift"])
        for y in range(horizon, min(height, horizon + p["water"]["quay_px"])):
            column[y] = clamp_byte(p["water"]["quay_tone"])
        columns.append(column)
    return [list(row) for row in zip(*columns)]


GENERATORS = {
    "mountain-study": mountain_study,
    "botanical-study": botanical_study,
    "city-outline": city_outline,
}
GENERATOR_VERSION = 1


# --- encoding ----------------------------------------------------------------------------------

def raw_pixels(rows: list[list[int]]) -> bytes:
    return b"".join(bytes(row) for row in rows)


def encode_png(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    scanlines = b"".join(b"\x00" + pixels[y * width:(y + 1) * width] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(scanlines, 9))
            + chunk(b"IEND", b""))


def decode_gray_png(raw: bytes) -> tuple[int, int, bytes]:
    """Pixels of an 8-bit grayscale PNG written by :func:`encode_png` (any filter types)."""
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise MediaError("not a PNG")
    pos, idat, width = 8, b"", 0
    height = 0
    while pos + 12 <= len(raw):
        (length,) = struct.unpack(">I", raw[pos:pos + 4])
        kind, data = raw[pos + 4:pos + 8], raw[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", data)
            if (depth, color, interlace) != (8, 0, 0):
                raise MediaError("expected an 8-bit grayscale non-interlaced PNG")
        elif kind == b"IDAT":
            idat += data
        pos += 12 + length
    data = zlib.decompress(idat)
    out, previous = bytearray(), bytearray(width)
    stride = width + 1
    if len(data) != stride * height:
        raise MediaError("PNG image data has the wrong size")
    for y in range(height):
        kind, line = data[y * stride], bytearray(data[y * stride + 1:(y + 1) * stride])
        for i in range(width):
            left = line[i - 1] if i else 0
            up = previous[i]
            corner = previous[i - 1] if i else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                guess = left + up - corner
                pa, pb, pc = abs(guess - left), abs(guess - up), abs(guess - corner)
                line[i] = (line[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
            elif kind != 0:
                raise MediaError(f"unknown PNG filter {kind}")
        out += line
        previous = line
    return width, height, bytes(out)


# --- records -----------------------------------------------------------------------------------

def load_record(recipe: Path) -> dict:
    path = recipe / RECORD
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MediaError(f"{path.name}: {exc}") from None
    if not isinstance(record, dict) or set(record) != RECORD_KEYS:
        raise MediaError(f"{recipe.name}/{RECORD}: must hold exactly {sorted(RECORD_KEYS)}")
    if record["media_source_version"] != RECORD_VERSION:
        raise MediaError(f"{recipe.name}/{RECORD}: unsupported media_source_version")
    generator = record["generator"]
    if not isinstance(generator, dict) or set(generator) != {"script", "name", "version"}:
        raise MediaError(f"{recipe.name}/{RECORD}: generator must hold script, name and version")
    if generator["script"] != "scripts/generate-still-media.py" or generator["name"] not in GENERATORS:
        raise MediaError(f"{recipe.name}/{RECORD}: unknown generator {generator}")
    if generator["version"] != GENERATOR_VERSION:
        raise MediaError(f"{recipe.name}/{RECORD}: generator version {generator['version']} is not {GENERATOR_VERSION}")
    if record["asset"] != f"assets/{recipe.name}.png":
        raise MediaError(f"{recipe.name}/{RECORD}: asset must be assets/{recipe.name}.png")
    for key in ("width", "height"):
        value = record[key]
        if not isinstance(value, int) or isinstance(value, bool) or not 16 <= value <= MAX_SIDE:
            raise MediaError(f"{recipe.name}/{RECORD}: {key} must be an integer in 16..{MAX_SIDE}")
    seed = record["seed"]
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 0xFFFF_FFFF:
        raise MediaError(f"{recipe.name}/{RECORD}: seed must be a u32 integer")
    if record["license"] != "CC0-1.0" or record["author"] != "AsciiWall contributors":
        raise MediaError(f"{recipe.name}/{RECORD}: generated sources are CC0-1.0 by AsciiWall contributors")
    return record


def generate(record: dict) -> tuple[bytes, bytes]:
    """(raw grayscale pixels, encoded PNG) for a validated record."""
    width, height = record["width"], record["height"]
    rows = GENERATORS[record["generator"]["name"]](width, height, record["seed"], record["parameters"])
    if len(rows) != height or any(len(row) != width for row in rows):
        raise MediaError(f"{record['generator']['name']} produced the wrong canvas size")
    pixels = raw_pixels(rows)
    return pixels, encode_png(width, height, pixels)


def output_record(pixels: bytes, png: bytes) -> dict:
    return {"pixels_sha256": hashlib.sha256(pixels).hexdigest(), "sha256": hashlib.sha256(png).hexdigest(),
            "size": len(png)}


def encoder_record() -> dict:
    return {"format": "png-gray8-filter0", "zlib": zlib.ZLIB_RUNTIME_VERSION, "level": 9}


def write(recipe: Path) -> dict:
    record = load_record(recipe)
    pixels, png = generate(record)
    target = recipe / record["asset"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(png)
    record["encoder"] = encoder_record()
    record["output"] = output_record(pixels, png)
    (recipe / RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    return record


def check(recipe: Path) -> list[str]:
    """Regenerates ``recipe``'s source and compares it with the committed asset and record."""
    try:
        record = load_record(recipe)
        pixels, png = generate(record)
    except MediaError as exc:
        return [str(exc)]
    findings = []
    expected = output_record(pixels, png)
    output = record["output"] if isinstance(record["output"], dict) else {}
    if output.get("pixels_sha256") != expected["pixels_sha256"]:
        findings.append(f"{recipe.name}: regenerated pixels differ from the recorded pixels_sha256")
    asset = recipe / record["asset"]
    if not asset.is_file():
        return [*findings, f"{recipe.name}: {record['asset']} is missing"]
    committed = asset.read_bytes()
    try:
        width, height, committed_pixels = decode_gray_png(committed)
    except (MediaError, zlib.error) as exc:
        return [*findings, f"{recipe.name}: {record['asset']} does not decode ({exc})"]
    if (width, height) != (record["width"], record["height"]) or committed_pixels != pixels:
        findings.append(f"{recipe.name}: {record['asset']} pixels differ from the regenerated source")
    if hashlib.sha256(committed).hexdigest() != output.get("sha256") or len(committed) != output.get("size"):
        findings.append(f"{recipe.name}: {record['asset']} bytes differ from the recorded output digest")
    encoder = record["encoder"] if isinstance(record["encoder"], dict) else {}
    if encoder.get("zlib") == zlib.ZLIB_RUNTIME_VERSION and committed != png:
        findings.append(f"{recipe.name}: zlib {zlib.ZLIB_RUNTIME_VERSION} re-encodes different bytes")
    return findings


def image_recipes() -> list[Path]:
    return sorted(path.parent for path in WALLPAPERS.glob(f"*/{RECORD}"))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("write", "check"))
    parser.add_argument("slugs", nargs="*")
    args = parser.parse_args(argv)
    recipes = [WALLPAPERS / slug for slug in args.slugs] if args.slugs else image_recipes()
    if args.command == "write" and not args.slugs:
        parser.error("write needs at least one recipe slug")
    failures = []
    for recipe in recipes:
        if args.command == "write":
            try:
                record = write(recipe)
            except MediaError as exc:
                failures.append(str(exc))
                continue
            print(f"wrote {recipe.name}/{record['asset']}: {record['output']['size']} bytes, "
                  f"pixels {record['output']['pixels_sha256'][:16]}")
        else:
            failures.extend(check(recipe))
    for failure in failures:
        print(f"ERROR {failure}", file=sys.stderr)
    if failures:
        return 1
    if args.command == "check":
        print(f"PASS: {len(recipes)} generated still source(s) reproduce from their media-source.json records.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
