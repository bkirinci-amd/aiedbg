"""Parallel-ish probe of common debug-server endpoints (opcode 0x01 on :5555).

Used by ``aiedbg.local_board`` (fallback) and ``scripts/aiedbg-discover-auto``.
This does **not** query lab APIs; it probes **(host × port)** in order.
"""

from __future__ import annotations

import os
from typing import Iterable

from aiedbg.discover import _probe_debug_server


class AutoDiscovery:
    """Probe configured hosts/ports for a baremetal debug server."""

    def __init__(
        self,
        hosts: Iterable[str] | None = None,
        ports: Iterable[int] | None = None,
        *,
        timeout: float = 2.0,
    ) -> None:
        if hosts is None:
            h = ["10.10.70.10", "127.0.0.1"]
            ph = os.environ.get("AIEDBG_PROXY_HOST", "").strip()
            if ph and ph not in h:
                h.insert(0, ph)
            self.hosts = list(h)
        else:
            self.hosts = list(hosts)

        if ports is None:
            plist: list[int] = []
            pp = os.environ.get("AIEDBG_PROXY_PORT", "").strip()
            if pp:
                try:
                    plist.append(int(pp, 10))
                except ValueError:
                    pass
            plist.append(5555)
            seen: set[int] = set()
            self.ports = [x for x in plist if x not in seen and not seen.add(x)]
        else:
            self.ports = list(ports)

        self.timeout = float(timeout)

    def get_best_server(self) -> tuple[str, int] | None:
        """Return ``(host, port)`` for the first endpoint that answers opcode 0x01, else ``None``."""
        for host in self.hosts:
            for port in self.ports:
                if _probe_debug_server(host, port, self.timeout):
                    return host, port
        return None


def main() -> int:
    """CLI: print ``baremetal://HOST:PORT`` or exit 2 (for ``scripts/aiedbg-discover-auto``)."""
    import sys

    d = AutoDiscovery()
    s = d.get_best_server()
    if s:
        host, port = s
        print(f"baremetal://{host}:{port}", flush=True)
        return 0
    print("No debug servers found", file=sys.stderr)
    return 2
