"""Farm-side TCP relay for baremetal debug (:5555).

``scripts/aiedbg-farm-proxy`` calls this module. It delegates to
``aiedbg.tcp_proxy`` (same binary protocol relay: listen → forward to board).
"""

from __future__ import annotations


def main() -> int:
    from aiedbg.tcp_proxy import main as tcp_proxy_main

    return tcp_proxy_main()
