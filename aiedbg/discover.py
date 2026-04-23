"""Find a baremetal **debug server** (binary protocol on TCP **5555**).

**Default** (lab boards): probe **10.10.70.10:5555** — same IP/port as the restnet debug adapter unless you
changed the firmware. Override with **``AIEDBG_PROBE_HOST``** / **``AIEDBG_PROBE_PORTS``** or **``--host``** /
**``--ports``**.

If your machine does **not** route to the board L2 IP, use a **one-time** tunnel or TCP proxy, then point
discover at localhost (same role as ``proxy.c`` in the ResNet18 demo, but for **:5555**):

- **SSH:** ``ssh -N -L 15555:10.10.70.10:5555 user@farm`` then **``python3 -m aiedbg.discover --host 127.0.0.1 --ports 15555``**
- **aiedbg-tcp-proxy** toward **10.10.70.10:5555**, then probe the listen address/port you bound.

This script only speaks the **aiedbg / resnet_debug_adapter** opcode **0x01** probe (not ResNet18 port **7**
classification traffic). ResNet18 flow: see **aiebaremetal** ``example/example_ai_model/aeg/res18sw/demo/``.
"""

from __future__ import annotations

import argparse
import os
import shlex
import socket
import struct
import subprocess
import sys


def _probe_debug_server(host: str, port: int, timeout: float) -> bool:
    """Return True if host:port answers GET_DEVICE_INFO (0x01) with RESP_SUCCESS."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(struct.pack("<IB", 5, 0x01))
            hdr = b""
            while len(hdr) < 5:
                chunk = s.recv(5 - len(hdr))
                if not chunk:
                    return False
                hdr += chunk
            msg_len = struct.unpack_from("<I", hdr, 0)[0]
            if msg_len < 5 or msg_len > 8192:
                return False
            rest = b""
            while len(hdr) + len(rest) < msg_len:
                chunk = s.recv(msg_len - len(hdr) - len(rest))
                if not chunk:
                    break
                rest += chunk
            frame = hdr + rest
            if len(frame) < 9:
                return False
            status = frame[4]
            return status == 0x00
    except OSError:
        return False


def _default_host() -> str:
    return (os.environ.get("AIEDBG_PROBE_HOST") or "10.10.70.10").strip() or "10.10.70.10"


def _default_ports() -> list[int]:
    raw = (os.environ.get("AIEDBG_PROBE_PORTS") or "5555").strip()
    out: list[int] = []
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        out.append(int(part, 10))
    return out or [5555]


def resolve_debug_target(
    host: str | None = None,
    ports: list[int] | None = None,
    *,
    timeout: float = 0.35,
) -> str | None:
    """Return ``baremetal://HOST:PORT`` for the first endpoint that answers opcode 0x01, or ``None``."""
    h = (host if host is not None else _default_host()).strip()
    plist = ports if ports is not None else _default_ports()
    for port in plist:
        if _probe_debug_server(h, port, timeout):
            return f"baremetal://{h}:{port}"
    return None


def main() -> int:
    p = argparse.ArgumentParser(
        description="Probe for a baremetal debug TCP server (default 10.10.70.10:5555).",
    )
    p.add_argument(
        "--host",
        default=None,
        metavar="ADDR",
        help="Host to scan (default: env AIEDBG_PROBE_HOST or 10.10.70.10). Use 127.0.0.1 after ssh -L.",
    )
    p.add_argument(
        "--ports",
        default=None,
        metavar="N,N,N",
        help="Comma-separated ports (default: env AIEDBG_PROBE_PORTS or 5555).",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=0.35,
        help="Per-port TCP connect + probe timeout seconds (default %(default)s).",
    )
    p.add_argument(
        "--export-shell",
        action="store_true",
        help="Print a shell `export AIEDBG_TARGET=...` line suitable for eval.",
    )
    p.add_argument(
        "--run",
        nargs=argparse.REMAINDER,
        metavar="ARGS",
        help="After a successful probe, run: python3 -m aiedbg ARGS with AIEDBG_TARGET set (pass after --).",
    )
    args = p.parse_args()

    if args.ports:
        ports = [int(x.strip(), 10) for x in args.ports.split(",") if x.strip()]
    else:
        ports = _default_ports()

    host = (args.host if args.host is not None else _default_host()).strip()
    target = resolve_debug_target(host, ports, timeout=args.timeout)
    if target is not None:
        print(f"Found debug server: {target}", flush=True)
        if args.export_shell:
            print(f"export AIEDBG_TARGET={shlex.quote(target)}", flush=True)
        if args.run is not None:
            run_args = args.run
            if run_args and run_args[0] == "--":
                run_args = run_args[1:]
            env = os.environ.copy()
            env["AIEDBG_TARGET"] = target
            cmd = [sys.executable, "-m", "aiedbg", *run_args]
            print(f"+ {' '.join(shlex.quote(c) for c in cmd)}", flush=True)
            return subprocess.call(cmd, env=env)
        return 0

    print(
        f"No baremetal debug server (opcode 0x01) on {host} ports {ports}. "
        "If you have L3 to the board, expect 10.10.70.10:5555 (override with AIEDBG_PROBE_HOST / AIEDBG_PROBE_PORTS). "
        "Otherwise start a tunnel (e.g. ssh -L 15555:10.10.70.10:5555 farm) and run "
        "`python3 -m aiedbg.discover --host 127.0.0.1 --ports 15555`, or "
        "`python3 -m aiedbg.tcp_proxy --listen 127.0.0.1:15555 --remote 10.10.70.10:5555`. "
        "(ResNet18 classification uses a different protocol — see aiebaremetal demo/proxy.c.)",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
