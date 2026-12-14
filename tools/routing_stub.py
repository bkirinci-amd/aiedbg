#!/usr/bin/env python3
"""Swap routingprovenancemap.json for a stub to test dynamic routing in the debug UI.

The static map drives comm_paths at view-build time. Replacing it with an empty
routing_groups stub leaves dmaphop-only paths in Static mode; a Switch scan then
reconstructs routing from live registers and enables the Static/Dynamic toggle.

Usage:
  python3 tools/routing_stub.py stub [workdir]
  python3 tools/routing_stub.py restore [workdir]

Default workdir: aout/worklocal
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

BACKUP_NAME = "routingprovenancemap.compiler.json"
STUB_SOURCE = "stub-for-dynamic-routing-test"


def _regenerate(workdir: str) -> None:
    subprocess.check_call(
        [sys.executable, "-m", "aiedbg.debugui.schedule_view", workdir])


def _read_meta(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def cmd_stub(workdir: str) -> None:
    rp = os.path.join(workdir, "routingprovenancemap.json")
    bk = os.path.join(workdir, BACKUP_NAME)
    if not os.path.isfile(rp):
        raise SystemExit(f"missing {rp}")
    if os.path.isfile(bk):
        raise SystemExit(
            f"backup already exists: {bk}\n"
            "Run restore first, or remove the backup if it is stale."
        )

    meta = _read_meta(rp)
    stub = {
        "version": meta.get("version", 1),
        "startcol": meta.get("startcol", 0),
        "aie_gen": meta.get("aie_gen", "Gen5"),
        "module_attrs": {},
        "source": STUB_SOURCE,
        "routing_groups": [],
    }
    shutil.move(rp, bk)
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(stub, f, indent=2)
        f.write("\n")
    print(f"renamed {rp} -> {bk}")
    print(f"wrote stub {rp} ({len(stub['routing_groups'])} routing_groups)")
    _regenerate(workdir)
    print("regenerated schedule_view.json + host_schedule.html")
    print("Next: open debug UI, Connect, run Switch scan, toggle dynamic routing.")


def cmd_restore(workdir: str) -> None:
    rp = os.path.join(workdir, "routingprovenancemap.json")
    bk = os.path.join(workdir, BACKUP_NAME)
    if not os.path.isfile(bk):
        raise SystemExit(f"no backup to restore: {bk}")
    if os.path.isfile(rp):
        cur = _read_meta(rp)
        if cur.get("source") != STUB_SOURCE:
            raise SystemExit(
                f"refusing to overwrite non-stub {rp}\n"
                f"(source={cur.get('source')!r}; expected {STUB_SOURCE!r})"
            )
        os.remove(rp)
    shutil.move(bk, rp)
    print(f"restored {rp} from {bk}")
    _regenerate(workdir)
    print("regenerated schedule_view.json + host_schedule.html")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("stub", "restore"))
    ap.add_argument("workdir", nargs="?", default="aout/worklocal")
    args = ap.parse_args()
    workdir = os.path.abspath(args.workdir)
    if not os.path.isdir(workdir):
        raise SystemExit(f"not a directory: {workdir}")
    if args.command == "stub":
        cmd_stub(workdir)
    else:
        cmd_restore(workdir)


if __name__ == "__main__":
    main()
