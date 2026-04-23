"""Laptop-first entry point: find the baremetal debug server, then probe or run ``aiedbg``.

Console: ``aiedbg-local`` or ``python3 -m aiedbg.local_board``.

This does **not** start ``ssh`` or reserve boards; it only discovers an existing TCP path to **:5555**.
See **docs/local-aiedbg-workflow.md** and **README.md** §3.4 / §4.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys

from aiedbg.discover import _default_ports, resolve_debug_target


def _parse_ports(s: str | None) -> list[int] | None:
    if not s or not str(s).strip():
        return None
    return [int(x.strip(), 10) for x in str(s).split(",") if x.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="aiedbg-local",
        description=(
            "Find baremetal debug TCP (:5555 wire), then print target or run aiedbg. "
            "Uses same defaults as aiedbg-discover (host 10.10.70.10, port 5555; override with --host/--ports)."
        ),
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Probe this host (default: AIEDBG_PROBE_HOST or 10.10.70.10). Use 127.0.0.1 after ssh -L.",
    )
    parser.add_argument(
        "--ports",
        default=None,
        metavar="N,N,N",
        help="Comma-separated ports (default: AIEDBG_PROBE_PORTS or 5555).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=0.35,
        help="Per-port probe timeout (default %(default)s).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_probe = sub.add_parser("probe", help="Print baremetal://HOST:PORT (and exit 0) or exit 2.")
    p_probe.add_argument(
        "--export-shell",
        action="store_true",
        help="Also print export AIEDBG_TARGET=… for eval.",
    )
    p_run = sub.add_parser(
        "run",
        help="Find server then exec: python3 -m aiedbg <ARGS> (e.g. --json tile list).",
    )
    p_run.add_argument(
        "aiedbg_args",
        nargs=argparse.REMAINDER,
        metavar="ARGS",
        help="Passed to python3 -m aiedbg after discovery (leading -- stripped if present).",
    )

    args = parser.parse_args()
    ports = _parse_ports(args.ports)
    if ports is None:
        ports = _default_ports()

    target = resolve_debug_target(args.host, ports, timeout=args.timeout)
    if target is None:
        # Fallback to auto-discovery when basic probe fails
        from aiedbg.local_discovery import AutoDiscovery

        print("Basic probe failed, attempting auto-discovery...", file=sys.stderr)
        discovery = AutoDiscovery(
            hosts=[args.host] if args.host else None,
            ports=ports,
            timeout=args.timeout
        )

        server = discovery.get_best_server()
        if server:
            host, port = server
            target = f"baremetal://{host}:{port}"
            print(f"Auto-discovery found: {target}", file=sys.stderr)
        else:
            host = (args.host or os.environ.get("AIEDBG_PROBE_HOST") or "10.10.70.10").strip()
            print(
                f"aiedbg-local: no debug server found on {host} ports {ports} or via auto-discovery. "
                "See README §4 and docs/local-aiedbg-workflow.md (ssh -L or aiedbg-tcp-proxy).",
                file=sys.stderr,
            )
            return 2

    if args.cmd == "probe":
        print(target, flush=True)
        if getattr(args, "export_shell", False):
            print(f"export AIEDBG_TARGET={shlex.quote(target)}", flush=True)
        return 0

    # run
    rest = list(args.aiedbg_args)
    if rest and rest[0] == "--":
        rest = rest[1:]
    if not rest:
        print("aiedbg-local run: need arguments for aiedbg, e.g.  --json tile list", file=sys.stderr)
        return 2
    env = os.environ.copy()
    env["AIEDBG_TARGET"] = target
    cmd = [sys.executable, "-m", "aiedbg", *rest]
    print(f"+ {' '.join(shlex.quote(c) for c in cmd)}", flush=True)
    return subprocess.call(cmd, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
