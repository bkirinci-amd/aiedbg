"""Bidirectional TCP proxy for the baremetal debug protocol (:5555).

CLI: ``python3 -m aiedbg.tcp_proxy`` or console entry ``aiedbg-tcp-proxy``.
"""

from __future__ import annotations

import argparse
import os
import socket
import struct
import sys
import threading


def _parse_hostport(s: str, default_port: int | None = None) -> tuple[str, int]:
    s = s.strip()
    if not s:
        raise ValueError("empty host:port")
    if s.startswith("["):
        host, _, rest = s.partition("]")
        host = host[1:]
        if not rest.startswith(":"):
            raise ValueError(f"expected ]:port in {s!r}")
        return host, int(rest[1:])
    if ":" in s:
        host, _, port_s = s.rpartition(":")
        return host.strip(), int(port_s)
    if default_port is None:
        raise ValueError(f"need :PORT in {s!r}")
    return s, default_port


def _pump(_name: str, src: socket.socket, dst: socket.socket, shutdown_evt: threading.Event) -> None:
    try:
        while not shutdown_evt.is_set():
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        shutdown_evt.set()
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _relay(client: socket.socket, remote_host: str, remote_port: int) -> None:
    shutdown = threading.Event()
    remote = socket.create_connection((remote_host, remote_port), timeout=30)
    try:
        t1 = threading.Thread(target=_pump, args=("c2r", client, remote, shutdown), daemon=True)
        t2 = threading.Thread(target=_pump, args=("r2c", remote, client, shutdown), daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=3600)
        t2.join(timeout=3600)
    finally:
        try:
            remote.close()
        except OSError:
            pass


def probe_remote(host: str, port: int, timeout: float = 5.0) -> int:
    """Send opcode 0x01; print one line on success (same layout as ``resnet_binary_client``)."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(struct.pack("<IB", 5, 0x01))
            hdr = b""
            while len(hdr) < 5:
                chunk = s.recv(5 - len(hdr))
                if not chunk:
                    print(f"probe: {host}:{port} closed before response header", file=sys.stderr)
                    return 1
                hdr += chunk
            msg_len = struct.unpack_from("<I", hdr, 0)[0]
            if msg_len < 5 or msg_len > 8192:
                print(f"probe: invalid length {msg_len}", file=sys.stderr)
                return 1
            rest = b""
            while len(hdr) + len(rest) < msg_len:
                chunk = s.recv(msg_len - len(hdr) - len(rest))
                if not chunk:
                    break
                rest += chunk
            frame = hdr + rest
            if len(frame) < 48:
                print(f"probe: short frame {len(frame)} (need 48 for device_info)", file=sys.stderr)
                return 1
            _length, status, num_rows, num_cols, backend_b = struct.unpack_from(
                "<IBxxxII32s", frame, 0
            )
            backend = backend_b.split(b"\0", 1)[0].decode("ascii", errors="replace")
            if status != 0x00:
                print(f"probe: status=0x{status:02x}", file=sys.stderr)
                return 1
            print(
                f"probe OK {host}:{port}  rows={num_rows} cols={num_cols} backend={backend!r}",
                flush=True,
            )
            return 0
    except OSError as e:
        print(f"probe: {host}:{port} {e}", file=sys.stderr)
        return 1


def main() -> int:
    """TCP byte-stream proxy: bind locally, forward to board :5555 (or any host:port).

    Run on any host that **can** open TCP to the board. Bind a local port; point
    ``python3 -m aiedbg -t baremetal://127.0.0.1:LOCALPORT ...`` at the proxy.

    **B. Laptop does not route to board** — one SSH tunnel, then local ``aiedbg``::

        ssh -N -L 15555:10.10.70.10:5555 you@farm
        python3 -m aiedbg -t baremetal://127.0.0.1:15555 tile list --host 127.0.0.1

    (With ``-t``, omit per-subcommand ``--host`` or keep it consistent; see cli-spec.)

    **C. Proxy on jump host** — on machine that sees the board::

        python3 -m aiedbg.tcp_proxy --listen 0.0.0.0:15555 --remote 10.10.70.10:5555

    This does **not** reserve the farm or load ELFs; use ``aiedbg-deploy`` for that.
    """
    p = argparse.ArgumentParser(
        description="TCP proxy: listen locally, forward to board debug server (binary protocol).",
    )
    p.add_argument(
        "--listen",
        default="127.0.0.1:15555",
        metavar="HOST:PORT",
        help="Bind address (default 127.0.0.1:15555). 0.0.0.0 only on trusted networks.",
    )
    p.add_argument(
        "--remote",
        default=None,
        metavar="HOST:PORT",
        help="Forward target (default: AIEDBG_PROXY_REMOTE env or 10.10.70.10:5555).",
    )
    p.add_argument(
        "--probe-remote",
        action="store_true",
        help="Send one GET_DEVICE_INFO to --remote and exit (sanity check).",
    )
    args = p.parse_args()

    remote_s = (args.remote or "").strip() or (os.environ.get("AIEDBG_PROXY_REMOTE") or "").strip()
    if not remote_s:
        remote_s = "10.10.70.10:5555"
    rhost, rport = _parse_hostport(remote_s, 5555)

    if args.probe_remote:
        return probe_remote(rhost, rport)

    lhost, lport = _parse_hostport(args.listen, 15555)

    ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        ls.bind((lhost, lport))
    except OSError as e:
        print(f"bind {lhost}:{lport} failed: {e}", file=sys.stderr)
        return 2
    ls.listen(8)
    print(
        f"aiedbg.tcp_proxy: listen {lhost}:{lport} -> {rhost}:{rport}  "
        f"(Ctrl+C to stop; use: python3 -m aiedbg -t baremetal://{lhost}:{lport} ...)",
        flush=True,
    )
    try:
        while True:
            client, addr = ls.accept()
            print(f"  client {addr[0]}:{addr[1]} -> relay", flush=True)
            try:
                _relay(client, rhost, rport)
            finally:
                try:
                    client.close()
                except OSError:
                    pass
            print(f"  client {addr[0]}:{addr[1]} done", flush=True)
    except KeyboardInterrupt:
        print("\naiedbg.tcp_proxy: exit", flush=True)
        return 0
    finally:
        ls.close()


if __name__ == "__main__":
    raise SystemExit(main())
