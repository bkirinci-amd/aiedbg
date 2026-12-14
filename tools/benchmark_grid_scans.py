#!/usr/bin/env python3
"""Compare UI grid scan latency: subprocess aiedbg vs pooled xsdb_py."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time


def _bootstrap():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = os.path.join(root, "src")
    if src not in sys.path:
        sys.path.insert(0, src)


def _timeit(label, fn, repeats=1):
    best = None
    last_err = None
    for _ in range(repeats):
        t0 = time.perf_counter()
        try:
            out = fn()
            elapsed = time.perf_counter() - t0
            best = elapsed if best is None else min(best, elapsed)
        except Exception as exc:
            last_err = exc
            elapsed = time.perf_counter() - t0
            best = elapsed if best is None else min(best, elapsed)
    if last_err and repeats == 1:
        raise last_err
    print(f"  {label:40s} {best:7.2f}s")
    return best


def _subprocess_scan(what, target, device):
    cmd = ["aiedbg", "--json", "--target", target, "-d", device, "scan", what]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"scan {what} failed")
    return json.loads(r.stdout)


def _inprocess_scan(what, st, target, device):
    from aiedbg.debugui import schedule_debug_server as sds
    data = sds._run_xsdb_scan_inprocess(what, st, target, device)
    if "error" in data:
        raise RuntimeError(data["error"])
    return data


def _switch_tiles(device):
    from aiedbg.device.config import DEVICE_CONFIGS
    from aiedbg.device.tiles import enumerate_tiles
    cfg = DEVICE_CONFIGS[device]
    tiles = enumerate_tiles(cfg["cols"], cfg["rows"])
    out = []
    core_min = 3
    for t in tiles:
        col, row = int(t["col"]), int(t["row"])
        kind = t["kind"]
        if kind == "shim":
            ttype = "shim"
        elif kind == "aie":
            ttype = "core"
        else:
            ttype = "memtile"
        out.append((col, row, ttype))
    return out


def _switch_subprocess_per_tile(target, device, tiles):
    from aiedbg.debugui import switch_scan as ss
    for col, row, ttype in tiles:
        base, nwords = ss.block_span(ttype)
        cmd = [
            "aiedbg", "--json", "--target", target, "-d", device,
            "mem", "read", str(col), str(row), f"0x{base:X}", str(nwords),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "mem read failed")
        payload = json.loads(r.stdout)
        words = payload.get("words") or []
        if not words:
            raise RuntimeError(f"empty mem read tile({col},{row})")


def _switch_xsdb_pooled(target, tiles):
    from aiedbg.debugui import switch_scan as ss
    from aiedbg.transport import xsdb_py
    mem_read_fn = xsdb_py.get_client(target).mem_read_fn()
    for col, row, ttype in tiles:
        decoded = ss.read_tile_switch(
            ttype, col, row, mem_read_fn=mem_read_fn)
        if decoded is None:
            raise RuntimeError(f"switch read failed tile({col},{row})")


class _St:
    device = "vek385"
    target = None


def main() -> int:
    _bootstrap()
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="xsdb://crimini2:3121")
    ap.add_argument("--device", default="vek385")
    ap.add_argument("--switch-tiles", type=int, default=0,
                    help="limit switch benchmark to N tiles (0=all)")
    args = ap.parse_args()

    target = args.target
    device = args.device
    st = _St()
    st.target = target
    tiles = _switch_tiles(device)
    if args.switch_tiles:
        tiles = tiles[: args.switch_tiles]

    print(f"target={target}  device={device}  switch_tiles={len(tiles)}")
    print()

    print("Per-scan (single invocation):")
    _timeit("cores  BEFORE (aiedbg subprocess)",
            lambda: _subprocess_scan("cores", target, device))
    _timeit("cores  AFTER  (xsdb_py in-process)",
            lambda: _inprocess_scan("cores", st, target, device))
    _timeit("dma    BEFORE (aiedbg subprocess)",
            lambda: _subprocess_scan("dma", target, device))
    _timeit("dma    AFTER  (xsdb_py in-process)",
            lambda: _inprocess_scan("dma", st, target, device))
    print()

    print("Switch grid (one mem read per tile):")
    _timeit("switch BEFORE (aiedbg mem/subprocess/tile)",
            lambda: _switch_subprocess_per_tile(target, device, tiles))
    _timeit("switch AFTER  (xsdb_py pooled/tile)",
            lambda: _switch_xsdb_pooled(target, tiles))
    print()

    print("Full UI refresh (cores + dma + events + switch, one Python process):")
    def _after_full():
        _inprocess_scan("cores", st, target, device)
        _inprocess_scan("dma", st, target, device)
        _inprocess_scan("dma", st, target, device)
        _switch_xsdb_pooled(target, tiles)

    def _before_full():
        _subprocess_scan("cores", target, device)
        _subprocess_scan("dma", target, device)
        _subprocess_scan("dma", target, device)
        _switch_subprocess_per_tile(target, device, tiles)

    _timeit("ALL    BEFORE", _before_full)
    _timeit("ALL    AFTER", _after_full)
    return 0


if __name__ == "__main__":
    sys.exit(main())
