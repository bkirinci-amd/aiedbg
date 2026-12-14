#!/usr/bin/env python3
"""Probe one tile's stream-switch block via the Vitis xsdb Python API.

Two launch modes:

1. Under Vitis Python (direct session, no subprocess bridge)::

     source .../Vitis/settings64.sh
     vitis -s tools/xsdb_switch_probe.py -- \\
       --target xsdb://HOST:3121 --col 0 --row 3

2. From plain python3 (spawns ``vitis -s tools/xsdb_py_worker.py``)::

     source .../Vitis/settings64.sh
     PYTHONPATH=src python3 tools/xsdb_switch_probe.py \\
       --target xsdb://HOST:3121 --col 0 --row 3

Prints decoded switch config (same format as ``aiegdb show switch``) or JSON
with ``--json``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def _bootstrap():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = os.path.join(root, "src")
    if src not in sys.path:
        sys.path.insert(0, src)


def _tile_type(row: int) -> str:
    if row == 0:
        return "shim"
    if row >= 3:
        return "core"
    return "memtile"


def main() -> int:
    _bootstrap()
    from aiedbg.debugui import aiediag
    from aiedbg.debugui import switch_scan as ss
    from aiedbg.transport import xsdb_py

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, help="xsdb://host:port")
    ap.add_argument("--col", type=int, required=True, help="physical column")
    ap.add_argument("--row", type=int, required=True, help="row")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--direct", action="store_true",
                    help="use XsdbPySession in-process (requires vitis -s)")
    args = ap.parse_args()

    ttype = _tile_type(args.row)
    base, nwords = ss.block_span(ttype)

    try:
        if args.direct:
            with xsdb_py.XsdbPySession.from_target(args.target) as xsdb:
                mem_read_fn = xsdb.mem_read_fn()
                decoded = ss.read_tile_switch(
                    ttype, args.col, args.row, mem_read_fn=mem_read_fn)
        else:
            with xsdb_py.XsdbPyClient.from_target(args.target) as xsdb:
                decoded = ss.read_tile_switch(
                    ttype, args.col, args.row, mem_read_fn=xsdb.mem_read_fn())
    except xsdb_py.XsdbPyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if decoded is None:
        print(f"error: could not read switch tile({args.col},{args.row})",
              file=sys.stderr)
        return 1

    if args.json:
        out = {
            "tile": {"col": args.col, "row": args.row, "type": ttype},
            "block": {"base": base, "nwords": nwords},
            "decoded": decoded,
        }
        print(json.dumps(out, indent=2))
    else:
        print(aiediag.format_switch(args.col, args.row, ttype, decoded))
        en = sum(1 for m in decoded["masters"] if m["enable"])
        print(f"\n  ({nwords} words @ 0x{base:X}, {en} enabled masters)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
