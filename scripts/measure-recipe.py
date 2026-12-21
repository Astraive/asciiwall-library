#!/usr/bin/env python3
"""Measure every preset of a draft recipe on a named reference machine (LQA-002, maintainers only).

The measurement runs the pinned engine's whole-graph executor (``ascii-render`` example
``scene_preview``: the scene compiler, executor and bundled generator sources a host plays) for
each preset at the preset's own grid (``grid.columns`` on a 16:9 output of 8 x 16 pixel cells)
and presentation FPS, with every optional feed and the network off:

* **CPU**: each preset is played for 1 and for 10 seconds of presented frames after the same
  simulated start (step 3600), five times each. The process CPU cycles (``QueryProcessCycleTime``,
  converted with a measured cycles-per-second rate) of the medians differ by exactly nine seconds of
  presentation, so start-up, catch-up, rasterization and PNG encoding cancel. ``cpu_percent`` is
  that per-second cost as a percentage of one logical processor, and the procedure records the
  noise floor (median absolute deviation of the runs on the same scale): a value inside it means
  "below what this method resolves", and a negative difference is recorded as 0;
* **memory**: the largest peak working set of those runs. It includes rasterizing and encoding a
  PNG of the whole grid, so it over-states the executor alone;
* **determinism / idle**: two identical runs must print the same executed-frame hash. For a
  reduced-motion preset the frame at step 3600 and step 4200 must be identical (an unchanged
  static scene gives a host nothing to redraw); animated presets record that their frame changes;
* **GPU**: the headless executor renders on the CPU, so ``gpu_percent`` is ``null`` (not measured),
  never an invented number.

Image-source recipes (``source.kind: image``) run the library still harness instead
(``scripts/still-harness.py``: the pinned engine's PNG decoder, stage-cached conversion pipeline and
rasterizer) at each preset's grid with its settings. A still converts once; each presented frame is
a replay of the same request, which must be answered from the matched-cell cache with an identical
frame. The 1 s and 10 s runs present ``playback.fps`` x 1 and x 10 replays, so the CPU difference is
the steady cost of re-presenting the unchanged still, and ``idle_redraw`` records that the frame
never changes.

Results replace ``recipe.json`` ``resource_observations`` (status ``measured``); budgets are
checked by ``scripts/check-budgets.py``. Afterwards run ``scripts/refresh-receipt.py`` (the
recipe bytes changed) and rebind the pending review record. Windows only; nothing is downloaded.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import importlib.util
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RUNS = 9
SHORT, LONG = 1, 10
START_STEP = 3600
IDLE_STEPS = 600
TIMEOUT = 600


class MeasureError(Exception):
    pass


def _load(filename: str):
    name = filename.removesuffix(".py").replace("-", "_")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if sys.platform == "win32":
    from ctypes import wintypes

    class _Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def _process_usage(process: subprocess.Popen) -> tuple[int, float, float]:
    """(CPU cycles, CPU seconds, peak working set MiB) of an exited child still holding its handle."""
    handle = wintypes.HANDLE(int(process._handle))  # type: ignore[attr-defined]
    cycles = ctypes.c_ulonglong()
    if not ctypes.windll.kernel32.QueryProcessCycleTime(handle, ctypes.byref(cycles)):
        raise MeasureError("QueryProcessCycleTime failed")
    times = [wintypes.FILETIME() for _ in range(4)]
    if not ctypes.windll.kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
        raise MeasureError("GetProcessTimes failed")
    seconds = sum((t.dwHighDateTime << 32 | t.dwLowDateTime) / 1e7 for t in times[2:])
    counters = _Counters()
    counters.cb = ctypes.sizeof(_Counters)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        raise MeasureError("GetProcessMemoryInfo failed")
    return cycles.value, seconds, counters.PeakWorkingSetSize / (1024 * 1024)


def _run(command: list[str]) -> tuple[str, int, float, float]:
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out, err = process.communicate(timeout=TIMEOUT)
        if process.returncode != 0:
            raise MeasureError(f"{Path(command[0]).name} failed: {err.strip()[-2000:]}")
        cycles, seconds, peak = _process_usage(process)
    finally:
        if process.poll() is None:
            process.kill()
    return out, cycles, seconds, peak


def cycles_per_second() -> float:
    """CPU cycles per CPU second on this machine, from a busy child measured both ways."""
    rates = []
    for _ in range(3):
        _, cycles, seconds, _ = _run([sys.executable, "-I", "-c",
                                      "import time\nend=time.perf_counter()+1.5\nwhile time.perf_counter()<end: pass"])
        if seconds <= 0.5:
            raise MeasureError("could not calibrate the cycle counter")
        rates.append(cycles / seconds)
    return statistics.median(rates)


def frame_hash(stdout: str) -> str:
    for line in stdout.splitlines():
        if line.startswith("frame "):
            return line.split()[1]
    raise MeasureError("scene_preview printed no frame line")


def _cim(query: str) -> str:
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", query],
                          capture_output=True, text=True, timeout=60)
    return " + ".join(line.strip() for line in done.stdout.splitlines() if line.strip()) or "unknown"


def machine_facts() -> dict[str, str]:
    return {
        "os_build": f"{platform.system()} {platform.version()}",
        "cpu": _cim("(Get-CimInstance Win32_Processor).Name"),
        "gpu": _cim("(Get-CimInstance Win32_VideoController).Name"),
        "gpu_driver": _cim("(Get-CimInstance Win32_VideoController).DriverVersion"),
    }


def build_example(checkout: Path) -> Path:
    env = dict(os.environ)
    env.setdefault("CARGO_TARGET_DIR", str(checkout / "target"))
    env.setdefault("CARGO_BUILD_JOBS", "4")
    done = subprocess.run(["cargo", "build", "--quiet", "--release", "--locked", "-p", "ascii-render", "--example",
                           "scene_preview"], cwd=checkout, env=env, capture_output=True, text=True, timeout=3600)
    if done.returncode != 0:
        raise MeasureError(f"cargo build failed:\n{done.stderr.strip()[-3000:]}")
    exe = Path(env["CARGO_TARGET_DIR"]) / "release" / "examples" / "scene_preview.exe"
    if not exe.is_file():
        raise MeasureError(f"{exe} was not built")
    return exe


def measure_preset(exe: Path, scene: Path, layout: str, fps: int, rate: float, reduced: bool) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="asciiwall-measure-") as tmp:
        def play(seconds: int, step: int = START_STEP) -> tuple[str, int, float, float]:
            return _run([str(exe), "--out", tmp, "--scene", str(scene), "--layout", layout, "--step", str(step),
                         "--fps", str(fps), "--warmup", str(seconds)])

        short = [play(SHORT) for _ in range(RUNS)]
        long = [play(LONG) for _ in range(RUNS)]
        frames = {frame_hash(run[0]) for run in long}
        if len(frames) != 1 or len({frame_hash(run[0]) for run in short}) != 1:
            raise MeasureError(f"{scene.name}: identical runs executed different frames (not deterministic)")
        later = frame_hash(play(LONG, START_STEP + IDLE_STEPS)[0])
    extra_cycles = statistics.median(r[1] for r in long) - statistics.median(r[1] for r in short)
    cpu_percent = max(0.0, extra_cycles / rate / (LONG - SHORT)) * 100
    spread = [r[1] for r in short + long]
    centre = statistics.median(spread)
    noise = statistics.median(abs(c - centre) for c in spread) / rate / (LONG - SHORT) * 100
    frame = frames.pop()
    if reduced:
        idle = (f"frame unchanged across {IDLE_STEPS} steps ({frame}); host redraw suppression is not observable headless"
                if later == frame else f"frame changed across {IDLE_STEPS} steps ({frame} -> {later})")
    else:
        idle = (f"animated: frame changes across {IDLE_STEPS} steps; identical runs reproduce frame {frame}"
                if later != frame else f"frame unchanged across {IDLE_STEPS} steps ({frame})")
    return {"cpu_percent": round(cpu_percent, 3), "memory_mib": round(max(r[3] for r in short + long), 1),
            "idle_redraw": idle, "noise_percent": round(noise, 3)}


def measure_still(exe: Path, image: Path, layout: str, args: list[str], fps: int, rate: float) -> dict[str, object]:
    """The image-recipe equivalent of :func:`measure_preset` through the still harness."""
    harness = _load("still-harness.py")

    def play(seconds: int) -> tuple[str, int, float, float]:
        with tempfile.TemporaryDirectory(prefix="asciiwall-measure-") as tmp:
            return _run([str(exe), "--out", tmp, "--image", str(image), "--layout", layout, "--name", "still",
                         *args, "--present", str(fps * seconds)])

    short = [play(SHORT) for _ in range(RUNS)]
    long = [play(LONG) for _ in range(RUNS)]
    frames = {harness.frame_hash(run[0]) for run in short + long}
    if len(frames) != 1:
        raise MeasureError(f"{image.name}: identical runs converted different frames (not deterministic)")
    for run in short + long:
        if "matches=1 " not in run[0]:
            raise MeasureError(f"{image.name}: a replay re-ran the matcher instead of the cache")
    extra_cycles = statistics.median(r[1] for r in long) - statistics.median(r[1] for r in short)
    cpu_percent = max(0.0, extra_cycles / rate / (LONG - SHORT)) * 100
    spread = [r[1] for r in short + long]
    centre = statistics.median(spread)
    noise = statistics.median(abs(c - centre) for c in spread) / rate / (LONG - SHORT) * 100
    frame = frames.pop()
    idle = (f"frame unchanged across {fps * LONG} replays ({frame}): a still converted once, each replay a "
            "matched-cell cache hit; host redraw suppression is not observable headless")
    return {"cpu_percent": round(cpu_percent, 3), "memory_mib": round(max(r[3] for r in short + long), 1),
            "idle_redraw": idle, "noise_percent": round(noise, 3)}


def measure(recipe: Path, checkout: Path, machine: str) -> list[dict[str, object]]:
    budgets_module = _load("check-budgets.py")
    budgets, errors = budgets_module.load_budgets()
    if budgets is None:
        raise MeasureError("; ".join(errors))
    if machine not in {m["name"] for m in budgets["reference_machines"]}:
        raise MeasureError(f"{machine!r} is not a reference machine in schemas/recipe-budgets.json")
    conformance = _load("app-conformance.py")
    try:
        commit = conformance.check_checkout(checkout)
    except conformance.ConformanceError as exc:
        raise MeasureError(str(exc)) from None
    receipt = json.loads((recipe / "engine-receipt.json").read_text(encoding="utf-8"))
    if receipt["engine"]["commit"] != commit:
        raise MeasureError(f"the receipt was produced at {receipt['engine']['commit']}, the checkout is {commit}")
    meta = json.loads((recipe / "recipe.json").read_text(encoding="utf-8"))
    image = _load("check-recipe.py").source_kind(recipe) == "image"
    if image:
        harness = _load("still-harness.py")
        exe = harness.build(checkout, commit)
        manifest = json.loads((recipe / "manifest-source.json").read_text(encoding="utf-8"))
        source = recipe / manifest["source"]["path"]
    else:
        exe = build_example(checkout)
    rate = cycles_per_second()
    facts = machine_facts()
    today = datetime.date.today().isoformat()
    records = []
    for preset in meta["presets"]:
        columns, fps = preset["settings"]["grid.columns"], preset["settings"]["playback.fps"]
        rows = budgets_module.preset_rows(columns, budgets)
        layout = f"{columns}x{rows}"
        if image:
            result = measure_still(exe, source, layout, harness.flags(preset["settings"]), fps, rate)
            executor = "library still harness (pinned decoder, conversion pipeline and rasterizer)"
        else:
            result = measure_preset(exe, recipe / preset["scene"], layout, fps, rate, preset["role"] == "reduced-motion")
            executor = "scene_preview executor"
        records.append({
            "machine": machine, **facts, "engine_commit": commit, "preset": preset["id"], "layout": layout,
            "columns": columns, "rows": rows, "fps": fps, "cpu_percent": result["cpu_percent"],
            "memory_mib": result["memory_mib"], "gpu_percent": None, "idle_redraw": result["idle_redraw"],
            "measured_at": today,
            "procedure": (f"python scripts/measure-recipe.py wallpapers/{recipe.name} --machine {machine}: pinned "
                          f"{executor} at {layout} cells and {fps} FPS"
                          + ("" if image else f" from step {START_STEP}") + f", {RUNS} runs of "
                          f"{SHORT}s and {LONG}s presentation; CPU = median cycle difference / {LONG - SHORT}s as % of one "
                          f"logical processor (noise floor {result['noise_percent']}%); memory = peak working set incl. PNG rasterization; optional feeds and "
                          "network off; headless CPU rasterizer, GPU not exercised"),
        })
        print(f"  {preset['id']}: {layout} @ {fps} FPS cpu={result['cpu_percent']}% "
              f"(noise {result['noise_percent']}%) mem={result['memory_mib']} MiB; {result['idle_redraw']}")
    return records


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recipe", type=Path)
    parser.add_argument("--engine-checkout", type=Path, required=True)
    parser.add_argument("--machine", required=True, help="reference machine name from schemas/recipe-budgets.json")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("FAIL: measurement uses Windows process counters; no other host is a reference machine yet", file=sys.stderr)
        return 1
    recipe = args.recipe.resolve()
    try:
        records = measure(recipe, args.engine_checkout.resolve(), args.machine)
    except (MeasureError, subprocess.TimeoutExpired, OSError, ValueError, KeyError,
            _load("still-harness.py").HarnessError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    path = recipe / "recipe.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    meta["resource_observations"] = {"status": "measured", "measurements": records}
    path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"PASS: {recipe.name}: {len(records)} preset measurement(s) recorded in recipe.json; now run "
          "scripts/refresh-receipt.py and rebind reviews/<slug>/<version>.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
