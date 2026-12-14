#!/usr/bin/env python3
"""Benchmark aiegdb show-switch read path: per-reg vs bulk mem read."""

from __future__ import annotations

import argparse
import io
import os
import sys
import time
import contextlib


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
            fn()
            elapsed = time.perf_counter() - t0
            best = elapsed if best is None else min(best, elapsed)
        except Exception as exc:
            last_err = exc
            elapsed = time.perf_counter() - t0
            best = elapsed if best is None else min(best, elapsed)
    if last_err and repeats == 1:
        raise last_err
    print(f"  {label:44s} {best:7.2f}s")
    return best


def _tile(target, device, col, row):
    from aiedbg.debugui import aiediag as d
    phys_col = col
    ttype = d.tile_type_for_row(row, "2ps")
    return phys_col, row, ttype


def _read_old_per_reg(phys_col, row, ttype, target, device):
    from aiedbg.debugui import aiediag as d

    def reg_read(off):
        return d.run_aiedbg_reg_read(
            phys_col, row, off, target=target, device=device)

    return d.read_switch(ttype, reg_read)


def _read_new_bulk(phys_col, row, ttype, target, device):
    from aiedbg.debugui import switch_scan as ss
    from aiedbg.transport import xsdb_py

    mem_read_fn = None
    if xsdb_py.is_xsdb_target(target):
        mem_read_fn = xsdb_py.get_client(target).mem_read_fn()
    dec = ss.read_tile_switch(
        ttype, phys_col, row,
        mem_read_fn=mem_read_fn,
        target=target, device=device)
    if dec is None:
        raise RuntimeError(f"switch read failed tile({phys_col},{row})")
    return dec


def _aiegdb_show_switch(target, device, col, row):
    from aiedbg.debugui import aiegdb
    cli = aiegdb.AieGdb(target=target, device=device, aie_version="2ps")
    cli._target(["tile", str(col), str(row)])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ok = cli.run_line("show switch")
    if not ok:
        raise RuntimeError("show switch returned False")
    out = buf.getvalue()
    if "stream switch tile" not in out:
        raise RuntimeError(f"unexpected output: {out[:200]!r}")


def main() -> int:
    _bootstrap()
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="xsdb://crimini2:3121")
    ap.add_argument("--device", default="vek385")
    ap.add_argument("--col", type=int, default=0)
    ap.add_argument("--row", type=int, default=3)
    ap.add_argument("--scan-tiles", type=int, default=0,
                    help="if >0, BFS-read this many tiles (old vs new)")
    args = ap.parse_args()

    phys_col, row, ttype = _tile(args.target, args.device, args.col, args.row)
    print(f"target={args.target}  device={args.device}  "
          f"tile=({phys_col},{row}) [{ttype}]")
    print()

    print("Single tile decode (underlying read path):")
    _timeit("BEFORE  per-reg read_switch",
            lambda: _read_old_per_reg(
                phys_col, row, ttype, args.target, args.device))
    _timeit("AFTER   read_tile_switch (bulk mem)",
            lambda: _read_new_bulk(
                phys_col, row, ttype, args.target, args.device))
    print()

    print("aiegdb show switch (full command):")
    _timeit("aiegdb show switch",
            lambda: _aiegdb_show_switch(
                args.target, args.device, args.col, args.row))
    print()

    if args.scan_tiles > 0:
        from aiedbg.device.config import DEVICE_CONFIGS
        from aiedbg.device.tiles import enumerate_tiles
        cfg = DEVICE_CONFIGS[args.device]
        tiles = []
        for t in enumerate_tiles(cfg["cols"], cfg["rows"])[: args.scan_tiles]:
            col, row = int(t["col"]), int(t["row"])
            kind = t["kind"]
            if kind == "shim":
                ttype = "shim"
            elif kind == "aie":
                ttype = "core"
            else:
                ttype = "memtile"
            tiles.append((col, row, ttype))

        def _scan_old():
            for col, row, ttype in tiles:
                _read_old_per_reg(col, row, ttype, args.target, args.device)

        def _scan_new():
            from aiedbg.transport import xsdb_py
            from aiedbg.debugui import switch_scan as ss
            mem_read_fn = None
            if xsdb_py.is_xsdb_target(args.target):
                mem_read_fn = xsdb_py.get_client(args.target).mem_read_fn()
            for col, row, ttype in tiles:
                dec = ss.read_tile_switch(
                    ttype, col, row,
                    mem_read_fn=mem_read_fn,
                    target=args.target, device=args.device)
                if dec is None:
                    raise RuntimeError(f"failed ({col},{row})")

        print(f"Multi-tile scan ({len(tiles)} tiles, like scan switch BFS sample):")
        _timeit("BEFORE  per-reg/tile",
                _scan_old)
        _timeit("AFTER   bulk mem/tile",
                _scan_new)

    return 0


if __name__ == "__main__":
    sys.exit(main())
