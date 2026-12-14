#!/usr/bin/env python3
"""Long-lived xsdb Python worker for :mod:`aiedbg.transport.xsdb_py`.

Spawned by ``XsdbPyClient`` via ``vitis -s``.  Not intended for direct use.
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def _bootstrap():
    src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if src not in sys.path:
        sys.path.insert(0, src)


def main() -> int:
    _bootstrap()
    from aiedbg.transport.xsdb_py import XsdbPySession

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default=os.environ.get("AIEDBG_XSDB_HOST"))
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("AIEDBG_XSDB_PORT", "3121")))
    args = ap.parse_args()
    if not args.host:
        print(json.dumps({"ok": False, "error": "missing host (--host or AIEDBG_XSDB_HOST)"}),
              flush=True)
        return 1

    session = XsdbPySession(args.host, args.port)
    try:
        session.connect()
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), flush=True)
        return 1

    print(json.dumps({"ok": True, "ready": True}), flush=True)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        cmd = req.get("cmd")
        if cmd == "quit":
            break
        try:
            if cmd == "read_mem":
                words = session.read_mem(
                    int(req["col"]), int(req["row"]),
                    int(req["addr"]), int(req["nwords"]))
                print(json.dumps({"ok": True, "words": words}), flush=True)
            elif cmd == "read_mem_bin":
                n = session.read_mem_bin(
                    int(req["col"]), int(req["row"]), int(req["addr"]),
                    int(req["nbytes"]), req["path"])
                print(json.dumps({"ok": True, "nbytes": n}), flush=True)
            elif cmd == "read_phys_bin":
                n = session.read_phys_bin(
                    int(req["addr"]), int(req["nbytes"]), req["path"])
                print(json.dumps({"ok": True, "nbytes": n}), flush=True)
            elif cmd == "targets_text":
                print(json.dumps({"ok": True, "text": session.targets_text()}), flush=True)
            elif cmd == "stop_app":
                info = session.stop_app(req.get("filter"))
                print(json.dumps({"ok": True, "info": info}), flush=True)
            elif cmd == "read_reg":
                val = session.read_reg(
                    int(req["col"]), int(req["row"]), int(req["addr"]))
                print(json.dumps({"ok": True, "value": val}), flush=True)
            elif cmd == "write_reg":
                val = session.write_reg(
                    int(req["col"]), int(req["row"]),
                    int(req["addr"]), int(req["value"]))
                print(json.dumps({"ok": True, "value": val}), flush=True)
            else:
                print(json.dumps({"ok": False, "error": f"unknown cmd: {cmd!r}"}),
                      flush=True)
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}), flush=True)

    session.disconnect()
    return 0


if __name__ == "__main__":
    sys.exit(main())
