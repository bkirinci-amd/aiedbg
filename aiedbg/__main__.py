"""Host TCP CLI for the baremetal AIE debug server (lwIP :5555).

Purpose: After the board runs ``resnet_debug_server_dual_apu.elf`` on an APU core, this module
implements ``aiedbg`` / ``python3 -m aiedbg`` — tile list, scan cores, reg/mem read-write over
the binary protocol (see ``aiedbg/baremetal.py`` and ``binary_protocol.h``).

Usage: ``aiedbg [--json] [-t baremetal://HOST[:PORT]] {tile,scan,reg,mem} ...``
       Or ``--host`` on each subcommand (placement rules in docs).

Farm XSDB / BOOT / ELF load is *not* here — use ``aiedbg-deploy`` (README.md): reproduce with ``--boot-bin`` +
``--customer-elf``; attach TCP debug server with ``--board`` alone; customer-only is ``aiedbg-deploy --customer-only``
(**buildfromsrc.md** §2). Optional second-console XSDB (``--com0-*``) is for BOOT + customer only; if unset, the farm host
defaults from ``cluster-ping`` for ``--board`` (override with ``AIEDBG_COM0_HOST`` when console 2
must differ).

Spec: docs/aie-debug-framework/aiedbg-cli-spec.md  
Farm TCP proxy (no CLI subcommand): docs/examples/farm-proxy-setup.md
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from aiedbg.baremetal import (
    DeviceInfo,
    ProtocolError,
    get_device_info,
    parse_baremetal_target,
    read_mem,
    read_reg,
    read_reg_mmio,
    read_regs_sequence,
    write_reg,
    write_reg_mmio,
)
from aiedbg.core_status import (
    CORE_STATUS_OFFSET,
    flags_from_core_status,
    summarize_core_status,
)
from aiedbg.tile_map import enumerate_tiles
from aiedbg._discovery import find_best_server

_KIND_LABEL = {"shim": "Shim", "memtile": "MemTile", "aie": "AIE", "unknown": "Unknown"}


def _json_print(obj: object) -> None:
    """Pretty-print JSON for --json (consistent with tile list / scan cores)."""
    print(json.dumps(obj, indent=2))


def _int0(s: str) -> int:
    return int(s, 0)


def _add_host_port(p: argparse.ArgumentParser) -> None:
    p.add_argument("--host", default=None, help="board IP (if no --target / AIEDBG_TARGET)")
    p.add_argument("--port", type=int, default=5555)


def _resolve_endpoint(args: argparse.Namespace) -> tuple[str, int]:
    target = args.target or os.environ.get("AIEDBG_TARGET")
    if target:
        return parse_baremetal_target(target.strip())
    if getattr(args, "host", None):
        return args.host, int(args.port)

    # Auto-discovery logic
    if getattr(args, "auto_discover", False):
        server = find_best_server()
        if server:
            host, port_str = server.split(':')
            print(f"Auto-discovered server: {host}:{port_str}")
            return host, int(port_str)
        else:
            raise ValueError("No debug servers found")

    # Environment variables (simple proxy support)
    if os.environ.get('AIEDBG_PROXY_HOST'):
        host = os.environ.get('AIEDBG_PROXY_HOST')
        port = int(os.environ.get('AIEDBG_PROXY_PORT', '15555'))
        print(f"Using proxy: {host}:{port}")
        return host, port

    # Default behavior - try direct board
    return '10.10.70.10', 5555


def _cmd_tile_list(info: DeviceInfo, tiles: list[dict], *, as_json: bool) -> None:
    if as_json:
        obj = {
            "command": "tile list",
            "backend": "baremetal",
            "device": {
                "num_rows": info.num_rows,
                "num_cols": info.num_cols,
                "backend_id": info.backend_id,
            },
            "tiles": [{"col": t["col"], "row": t["row"], "kind": t["kind"]} for t in tiles],
        }
        _json_print(obj)
    else:
        print(
            f"device: rows={info.num_rows} cols={info.num_cols} backend={info.backend_id}"
        )
        for t in tiles:
            label = _KIND_LABEL.get(str(t["kind"]), str(t["kind"]).title())
            print(f"tile({t['col']},{t['row']})  {label}")


def _cmd_scan_cores(
    host: str,
    port: int,
    tiles: list[dict],
    *,
    as_json: bool,
) -> None:
    aie_tiles = [t for t in tiles if t["kind"] == "aie"]
    reqs = [(int(t["col"]), int(t["row"]), CORE_STATUS_OFFSET) for t in aie_tiles]
    # Use much longer timeout for AI operations or very large timeout if AIEDBG_NO_TIMEOUT is set
    if os.environ.get("AIEDBG_NO_TIMEOUT", "").lower() in ("1", "true", "yes"):
        timeout = 86400.0  # 24 hours (effectively unlimited)
    else:
        # Much more generous timeout for AI operations
        timeout = max(3600.0, 2.0 * len(reqs) + 120.0)
    values = read_regs_sequence(host, port, reqs, timeout=timeout)
    cores: list[dict] = []
    for t, reg in zip(aie_tiles, values):
        summary = summarize_core_status(reg)
        entry = {
            "col": int(t["col"]),
            "row": int(t["row"]),
            "state": summary,
            "core_status_reg": reg,
        }
        if as_json:
            entry["flags"] = flags_from_core_status(reg)
        cores.append(entry)
    if as_json:
        _json_print({"command": "scan cores", "cores": cores})
    else:
        print(f"aie_cores={len(cores)} (core status @ tile offset 0x{CORE_STATUS_OFFSET:X})")
        for c in cores:
            print(
                f"  tile({c['col']},{c['row']})  state={c['state']}  "
                f"reg=0x{c['core_status_reg']:08x}"
            )


def main() -> int:
    root = argparse.ArgumentParser(
        prog="aiedbg",
        description="TCP client for the baremetal AIE debug server (:5555): tile list, core scan, reg/mem.",
        epilog="Farm TCP proxy: set AIEDBG_PROXY_HOST and AIEDBG_PROXY_PORT on your laptop after starting "
        "a forwarder on the farm (see docs/examples/farm-proxy-setup.md).",
    )
    root.add_argument(
        "--json",
        action="store_true",
        help="machine-readable JSON on stdout (one object per invocation)",
    )
    root.add_argument(
        "-t",
        "--target",
        default=None,
        help="baremetal://HOST[:PORT] (default port 5555)",
    )
    root.add_argument(
        "--auto-discover",
        action="store_true",
        help="Automatically discover debug server",
    )

    sub = root.add_subparsers(dest="command", required=True)

    p_tl = sub.add_parser("tile", help="tile commands")
    _add_host_port(p_tl)
    p_tl.add_argument("tile_action", choices=["list"])

    p_sc = sub.add_parser("scan", help="scan commands")
    _add_host_port(p_sc)
    p_sc.add_argument("scan_action", choices=["cores"])

    p_reg = sub.add_parser("reg", help="32-bit tile register read/write (binary protocol)")
    # --host/--port must appear on `reg` before the sub-action, e.g.
    #   aiedbg reg --host IP read COL ROW ADDR
    # (not after `read …` — nested argparse does not attach parent flags there.)
    _add_host_port(p_reg)
    reg_sub = p_reg.add_subparsers(dest="reg_action", required=True)
    pr = reg_sub.add_parser("read", help="tile-relative address (see binary_protocol.h)")
    pr.add_argument("col", type=_int0)
    pr.add_argument("row", type=_int0)
    pr.add_argument("addr", type=_int0)
    prm = reg_sub.add_parser(
        "read-mmio",
        help="full MMIO address (e.g. 0x20000332004)",
    )
    prm.add_argument("mmio_addr", type=_int0)
    pw = reg_sub.add_parser("write", help="write 32-bit; server returns readback value")
    pw.add_argument("col", type=_int0)
    pw.add_argument("row", type=_int0)
    pw.add_argument("addr", type=_int0)
    pw.add_argument("value", type=_int0)
    pwm = reg_sub.add_parser("write-mmio", help="write by full MMIO address")
    pwm.add_argument("mmio_addr", type=_int0)
    pwm.add_argument("value", type=_int0)

    p_mem = sub.add_parser("mem", help="read tile memory (32-bit words)")
    _add_host_port(p_mem)
    mem_sub = p_mem.add_subparsers(dest="mem_action", required=True)
    pmr = mem_sub.add_parser("read", help="up to 256 words per server limit")
    pmr.add_argument("col", type=_int0)
    pmr.add_argument("row", type=_int0)
    pmr.add_argument("addr", type=_int0)
    pmr.add_argument("nwords", type=int)

    args = root.parse_args()

    try:
        host, port = _resolve_endpoint(args)
    except ValueError as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 2

    try:
        if args.command == "tile" and args.tile_action == "list":
            info = get_device_info(host, port)
            tiles = enumerate_tiles(info.num_cols, info.num_rows)
            _cmd_tile_list(info, tiles, as_json=args.json)
            return 0
        if args.command == "scan" and args.scan_action == "cores":
            info = get_device_info(host, port)
            tiles = enumerate_tiles(info.num_cols, info.num_rows)
            _cmd_scan_cores(host, port, tiles, as_json=args.json)
            return 0
        if args.command == "reg":
            if args.reg_action == "read":
                v = read_reg(host, port, args.col, args.row, args.addr)
                if args.json:
                    _json_print(
                        {
                            "command": "reg read",
                            "col": args.col,
                            "row": args.row,
                            "addr": args.addr,
                            "addr_hex": f"0x{args.addr:X}",
                            "value": v,
                            "value_hex": f"0x{v:08X}",
                        }
                    )
                else:
                    print(f"0x{v:08x}")
                return 0
            if args.reg_action == "read-mmio":
                v = read_reg_mmio(host, port, args.mmio_addr)
                if args.json:
                    _json_print(
                        {
                            "command": "reg read-mmio",
                            "mmio": args.mmio_addr,
                            "mmio_hex": f"0x{args.mmio_addr:X}",
                            "value": v,
                            "value_hex": f"0x{v:08X}",
                        }
                    )
                else:
                    print(f"0x{v:08x}")
                return 0
            if args.reg_action == "write":
                v = write_reg(host, port, args.col, args.row, args.addr, args.value)
                if args.json:
                    _json_print(
                        {
                            "command": "reg write",
                            "col": args.col,
                            "row": args.row,
                            "addr": args.addr,
                            "addr_hex": f"0x{args.addr:X}",
                            "written": args.value,
                            "written_hex": f"0x{args.value:08X}",
                            "readback": v,
                            "readback_hex": f"0x{v:08X}",
                        }
                    )
                else:
                    print(f"readback=0x{v:08x}")
                return 0
            if args.reg_action == "write-mmio":
                v = write_reg_mmio(host, port, args.mmio_addr, args.value)
                if args.json:
                    _json_print(
                        {
                            "command": "reg write-mmio",
                            "mmio": args.mmio_addr,
                            "mmio_hex": f"0x{args.mmio_addr:X}",
                            "written": args.value,
                            "written_hex": f"0x{args.value:08X}",
                            "readback": v,
                            "readback_hex": f"0x{v:08X}",
                        }
                    )
                else:
                    print(f"readback=0x{v:08x}")
                return 0
        if args.command == "mem" and args.mem_action == "read":
            words = read_mem(host, port, args.col, args.row, args.addr, args.nwords)
            if args.json:
                _json_print(
                    {
                        "command": "mem read",
                        "col": args.col,
                        "row": args.row,
                        "addr": args.addr,
                        "addr_hex": f"0x{args.addr:X}",
                        "nwords": len(words),
                        "words": words,
                        "words_hex": [f"0x{w:08X}" for w in words],
                    }
                )
            else:
                for i, w in enumerate(words):
                    print(f"  [{i:3d}] 0x{w:08x}")
            return 0
    except (ProtocolError, OSError, ConnectionError, ValueError) as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 1

    root.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
