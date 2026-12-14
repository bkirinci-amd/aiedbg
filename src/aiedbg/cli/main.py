"""CLI for AIE debug: baremetal TCP server or XSDB/hw_server backend.

Backends:
  - ``baremetal://HOST[:PORT]`` — TCP debug server on the board (default port 5555)
  - ``xsdb://HOST[:PORT]``     — XSDB over JTAG via hw_server (default port 3121, no ELF needed)
  - ``sim://SOCKET``           — a running simulator's debug socket (read-only)
  - ``replay://RUN_DIR[?app=APP_DIR]`` — a captured board state (offline, read-only)

Usage::

    aiedbg [--json] [-t baremetal://HOST[:PORT]] {tile,scan,reg,mem} ...
    aiedbg [--json] [-t xsdb://HOST[:PORT]] [--device-type DEVICE] {tile,scan,reg,mem} ...
    # Or ``--host`` on each subcommand (placement rules in docs).

Farm XSDB / BOOT / ELF load is *not* here — use ``aiedbg-deploy`` (README.md): reproduce with ``--boot-bin`` +
``--customer-elf``; attach TCP debug server with ``--board`` alone; customer-only is ``aiedbg-deploy --customer-only``
(**docs/deploy/build-from-source.md** §2). Optional second-console XSDB (``--com0-*``) is for BOOT + customer only; if unset, the farm host
defaults from ``cluster-ping`` for ``--board`` (override with ``AIEDBG_COM0_HOST`` when console 2
must differ).

Spec: docs/cli/reference.md
"""

from __future__ import annotations


# Runnable both as `python3 -m aiedbg.<pkg>.<mod>` (or the console script)
# and as a plain script path; see _bootstrap.py. No-op when imported.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import json
import os
import socket
import subprocess
import sys

from aiedbg import api as _api
from aiedbg.cli.discovery import (
    auto_discover_board as _auto_discover_board,
    test_proxy_connection as _test_proxy_connection,
)
from aiedbg.transport.baremetal import (
    DeviceInfo,
    ProtocolError,
    decompose_mmio_addr,
    get_device_info,
    parse_baremetal_target,
    read_mem,
    read_reg,
    read_reg_mmio,
    read_regs_sequence,
    write_reg,
    write_reg_mmio,
)
from aiedbg.decode.core_status import (
    CORE_STATUS_OFFSET,
    flags_from_core_status,
    summarize_core_status,
)
from aiedbg.device.config import DEVICE_CONFIGS, get_core_status_offset
from aiedbg.device.tiles import enumerate_tiles

_KIND_LABEL = {"shim": "Shim", "memtile": "MemTile", "aie": "AIE", "unknown": "Unknown"}

def _announce_connection(host: str, port: int, as_json: bool = False) -> None:
    """Announce the active connection details to stderr (unless JSON mode)."""
    if not as_json:
        proxy_port = os.environ.get("AIEDBG_PROXY_PORT", "15555")
        print(f"[Using proxy farm host: {host} (baremetal://{host}:{proxy_port})]", file=sys.stderr)


def parse_device_spec(device_spec: str | None) -> tuple[str | None, str | None]:
    """Parse device specification into (device_type, board_name).

    Examples:
        "vek280" -> ("vek280", None)
        "vek280-4" -> ("vek280", "vek280-4")
        "vek385-2" -> ("vek385", "vek385-2")
        None -> (None, None)
    """
    if not device_spec:
        return (None, None)

    # Check if it contains a board number (e.g., vek280-4)
    if '-' in device_spec and device_spec.split('-')[-1].isdigit():
        device_type = device_spec.rsplit('-', 1)[0]
        board_name = device_spec
    else:
        device_type = device_spec
        board_name = None

    # Validate device type
    if device_type not in DEVICE_CONFIGS:
        raise ValueError(f"Unknown device type: {device_type}. Choices: {', '.join(sorted(DEVICE_CONFIGS))}")

    return (device_type, board_name)


def _json_print(obj: object) -> None:
    """Pretty-print JSON for --json (consistent with tile list / scan cores)."""
    print(json.dumps(obj, indent=2))


def _int0(s: str) -> int:
    return int(s, 0)


def _resolve_register_address(col: int, row: int, addr_or_name: str, device_type: str | None) -> tuple[int, str | None]:
    """Resolve register address from numeric value or name. Delegates to api module."""
    try:
        return _api.resolve_register_address(col, row, addr_or_name, device_type)
    except _api.RegisterNotFoundError as e:
        raise ValueError(str(e)) from e


def _add_host_port(p: argparse.ArgumentParser) -> None:
    p.add_argument("--host", default=None, help="board IP (if no --target / AIEDBG_TARGET)")
    p.add_argument("--port", type=int, default=5555)





def _parse_xsdb_target(target: str) -> tuple[str, int]:
    """Parse ``xsdb://host`` or ``xsdb://host:port``."""
    prefix = "xsdb://"
    if not target.lower().startswith(prefix):
        raise ValueError(f"expected target starting with {prefix!r}, got {target!r}")
    rest = target[len(prefix):]
    if not rest:
        raise ValueError("empty host in xsdb target URL")
    if ":" in rest:
        host, port_s = rest.rsplit(":", 1)
        return host.strip(), int(port_s.strip())
    return rest.strip(), 3121


def _resolve_endpoint(args: argparse.Namespace) -> tuple[str, str, int]:
    """Return ``(scheme, host, port)`` where *scheme* is ``"baremetal"`` or ``"xsdb"``."""
    try:
        return _api.resolve_endpoint(
            target=args.target,
            host=getattr(args, "host", None),
            port=getattr(args, "port", 5555),
        )
    except _api.DeviceNotFoundError as e:
        raise ConnectionError(str(e)) from e


def _cmd_tile_list(info: DeviceInfo, tiles: list[dict], *, as_json: bool, backend_name: str = "baremetal") -> None:
    if as_json:
        obj = {
            "command": "tile list",
            "backend": backend_name,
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
    core_status_offset: int = CORE_STATUS_OFFSET,
) -> None:
    aie_tiles = [t for t in tiles if t["kind"] == "aie"]
    reqs = [(int(t["col"]), int(t["row"]), core_status_offset) for t in aie_tiles]
    timeout = max(120.0, 0.25 * len(reqs) + 10.0)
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
        print(f"aie_cores={len(cores)} (core status @ tile offset 0x{core_status_offset:X})")
        for c in cores:
            print(
                f"  tile({c['col']},{c['row']})  state={c['state']}  "
                f"reg=0x{c['core_status_reg']:08x}"
            )


def _cmd_scan_dma_baremetal(
    host: str,
    port: int,
    tiles: list[dict],
    *,
    as_json: bool,
    device_type: str,
) -> None:
    """Read memory-module event_status0–3 for each AIE tile and decode DMA events."""
    from aiedbg.decode.dma_status import (
        CHANNEL_ORDER,
        MEM_EVENT_STATUS_OFFSETS,
        decode_tile_dma,
    )

    aie_tiles = [t for t in tiles if t["kind"] == "aie"]

    # Build read requests: 4 event_status registers per tile
    reqs: list[tuple[int, int, int]] = []
    for t in aie_tiles:
        col, row = int(t["col"]), int(t["row"])
        for off in MEM_EVENT_STATUS_OFFSETS:
            reqs.append((col, row, off))

    timeout = max(120.0, 1.0 * len(reqs) + 10.0)  # 4x more registers than core scan
    values = read_regs_sequence(host, port, reqs, timeout=timeout)

    # Group results: 4 register values per tile
    tile_results: list[dict] = []
    for i, t in enumerate(aie_tiles):
        col, row = int(t["col"]), int(t["row"])
        regs = (values[i * 4], values[i * 4 + 1],
                values[i * 4 + 2], values[i * 4 + 3])
        channels = decode_tile_dma(regs)
        entry: dict = {
            "col": col,
            "row": row,
            "event_status": list(regs),
            "event_status_hex": [f"0x{r:08X}" for r in regs],
            "channels": channels,
        }
        tile_results.append(entry)

    if as_json:
        _json_print({"command": "scan dma", "device": device_type, "tiles": tile_results})
    else:
        print(f"aie_tiles={len(aie_tiles)}  (mem event_status0–3 per tile)")
        for tr in tile_results:
            print(f"  tile({tr['col']},{tr['row']})  "
                  f"evt=[{', '.join(tr['event_status_hex'])}]")
            for ch in CHANNEL_ORDER:
                info = tr["channels"][ch]
                evts = ", ".join(info["active_events"]) if info["active_events"] else "none"
                print(f"    {ch}: {info['state']:8s}  events: {evts}")


def scan_dma_xsdb_payload(
    backend: object,
    tiles: list[dict],
    *,
    device_type: str = "pal",
) -> dict:
    """XSDB scan dma result dict (same shape as ``aiedbg --json scan dma``)."""
    from aiedbg.decode.dma_status import (
        CHANNEL_ORDER,
        DMA_STATUS_OFFSETS,
        MEM_EVENT_STATUS_OFFSETS,
        SHIM_DMA_STATUS_OFFSETS,
        SHIM_EVENT_STATUS_OFFSETS,
        decode_aie_channel_status,
        decode_shim_channel_status,
        decode_shim_tile_dma,
        decode_tile_dma,
    )

    aie_tiles = [t for t in tiles if t["kind"] == "aie"]
    shim_tiles = [t for t in tiles if t["kind"] == "shim"]

    reqs: list[tuple[int, int, int]] = []
    for t in aie_tiles:
        col, row = int(t["col"]), int(t["row"])
        for off in MEM_EVENT_STATUS_OFFSETS:
            reqs.append((col, row, off))
        for off in DMA_STATUS_OFFSETS:
            reqs.append((col, row, off))
    aie_req_count = len(reqs)

    for t in shim_tiles:
        col, row = int(t["col"]), int(t["row"])
        for off in SHIM_EVENT_STATUS_OFFSETS:
            reqs.append((col, row, off))
        for off in SHIM_DMA_STATUS_OFFSETS:
            reqs.append((col, row, off))

    values = backend.read_regs_sequence(reqs)  # type: ignore[attr-defined]

    tile_results: list[dict] = []
    for i, t in enumerate(aie_tiles):
        col, row = int(t["col"]), int(t["row"])
        base = i * 8
        evt_regs = (values[base], values[base + 1],
                    values[base + 2], values[base + 3])
        sta_regs = (values[base + 4], values[base + 5],
                    values[base + 6], values[base + 7])
        if None in evt_regs or None in sta_regs:  # replay: not captured
            continue
        channels = decode_tile_dma(evt_regs)
        for ch_idx, ch in enumerate(CHANNEL_ORDER):
            channels[ch]["dma_status"] = decode_aie_channel_status(ch, sta_regs[ch_idx])
        tile_results.append({
            "col": col,
            "row": row,
            "tile_type": "aie",
            "event_status": list(evt_regs),
            "event_status_hex": [f"0x{r:08X}" for r in evt_regs],
            "channels": channels,
        })

    for i, t in enumerate(shim_tiles):
        col, row = int(t["col"]), int(t["row"])
        base = aie_req_count + i * 8
        evt_regs = (values[base], values[base + 1],
                    values[base + 2], values[base + 3])
        sta_regs = (values[base + 4], values[base + 5],
                    values[base + 6], values[base + 7])
        if None in evt_regs or None in sta_regs:  # replay: not captured
            continue
        channels = decode_shim_tile_dma(evt_regs)
        for ch_idx, ch in enumerate(CHANNEL_ORDER):
            channels[ch]["dma_status"] = decode_shim_channel_status(ch, sta_regs[ch_idx])
        tile_results.append({
            "col": col,
            "row": row,
            "tile_type": "shim",
            "event_status": list(evt_regs),
            "event_status_hex": [f"0x{r:08X}" for r in evt_regs],
            "channels": channels,
        })

    return {"command": "scan dma", "device": device_type, "tiles": tile_results}


def _cmd_scan_switch_print(payload: dict, *, as_json: bool) -> None:
    from aiedbg.debugui import switch_scan as ss
    if as_json:
        _json_print(payload)
        return
    print(
        f"stream_switch tiles={payload['tiles_total']}  "
        f"programmed={payload['programmed']}  "
        f"idle={payload['idle']}  "
        f"unreachable={payload['unreachable']}"
    )
    for t in payload["tiles"]:
        if t["state"] == ss.UNREACHABLE:
            print(f"  tile({t['col']},{t['row']}) {t['type']:7s}  unreachable")
            continue
        if t["state"] == ss.EMPTY:
            continue
        parts = []
        for c in t["connections"]:
            if c["mode"] == "circuit":
                parts.append(f"{c['slave']}->{c['master']}")
            else:
                parts.append(
                    f"{c['master']}[pkt arb={c['arbiter']} msel_en=0x{c['msel_en']:x}]")
        print(
            f"  tile({t['col']},{t['row']}) {t['type']:7s}  "
            f"masters={t['enabled_masters']}  {', '.join(parts)}"
        )


def _cmd_scan_switch_xsdb(
    backend: object,
    *,
    as_json: bool,
    device_type: str,
) -> None:
    from aiedbg.debugui import switch_scan as ss
    info = backend.get_device_info()
    # A backend with no bulk read (the simulator) exposes reg_read_fn instead:
    # its read_mem is a per-word round trip, so walking the whole switch block
    # costs ~5x the registers read_switch actually decodes.
    reg_read_fn = getattr(backend, "reg_read_fn", None)
    reg_read_fn = reg_read_fn() if callable(reg_read_fn) else None
    captured = getattr(backend, "captured_tiles", None)
    payload = ss.scan_grid(
        None if reg_read_fn else backend.read_mem,
        info.num_cols, info.num_rows, device_type=device_type,
        reg_read_fn=reg_read_fn,
        tiles=captured() if callable(captured) else None)
    _cmd_scan_switch_print(payload, as_json=as_json)


def _cmd_scan_switch_baremetal(
    host: str,
    port: int,
    num_cols: int,
    num_rows: int,
    *,
    as_json: bool,
    device_type: str,
) -> None:
    from aiedbg.debugui import switch_scan as ss

    def mem_read_fn(phys_col, row, addr, nwords):
        return read_mem(host, port, phys_col, row, addr, nwords)

    payload = ss.scan_grid(
        mem_read_fn, num_cols, num_rows, device_type=device_type)
    _cmd_scan_switch_print(payload, as_json=as_json)


def scan_cores_xsdb_payload(
    backend: object,
    tiles: list[dict],
    *,
    device_type: str,
) -> dict:
    """XSDB scan cores result dict (same shape as ``aiedbg --json scan cores``)."""
    cs_offset = get_core_status_offset(device_type)
    aie_tiles = [t for t in tiles if t["kind"] == "aie"]
    reqs = [(int(t["col"]), int(t["row"]), cs_offset) for t in aie_tiles]
    values = backend.read_regs_sequence(reqs)  # type: ignore[attr-defined]
    cores: list[dict] = []
    for t, reg in zip(aie_tiles, values):
        if reg is None:  # replay: not captured
            continue
        cores.append({
            "col": int(t["col"]),
            "row": int(t["row"]),
            "state": summarize_core_status(reg),
            "core_status_reg": reg,
            "flags": flags_from_core_status(reg),
        })
    return {"command": "scan cores", "cores": cores}


def _cmd_scan_dma_xsdb(
    backend: object,
    tiles: list[dict],
    *,
    as_json: bool,
    device_type: str = "pal",
) -> None:
    """Read event_status0–3 for each AIE tile (mem module) and shim tile (PL module) and decode DMA events."""
    from aiedbg.decode.dma_status import CHANNEL_ORDER

    payload = scan_dma_xsdb_payload(backend, tiles, device_type=device_type)
    tile_results = payload["tiles"]
    aie_tiles = [t for t in tiles if t["kind"] == "aie"]
    shim_tiles = [t for t in tiles if t["kind"] == "shim"]

    if as_json:
        _json_print(payload)
    else:
        print(f"aie_tiles={len(aie_tiles)} shim_tiles={len(shim_tiles)}  (event_status0–3 + dma_status per tile)")
        for tr in tile_results:
            ttype = tr.get("tile_type", "aie")
            label = "shim" if ttype == "shim" else "tile"
            print(f"  {label}({tr['col']},{tr['row']})  "
                  f"evt=[{', '.join(tr['event_status_hex'])}]")
            for ch in CHANNEL_ORDER:
                info = tr["channels"][ch]
                evts = ", ".join(info["active_events"]) if info["active_events"] else "none"
                ds = info.get("dma_status", {})
                status_str = ""
                if ds:
                    flds = ds.get("fields", {})
                    status_str = (f"  status={ds.get('value_hex', '?')}"
                                  f" running={flds.get('Channel_Running', '?')}"
                                  f" qsz={flds.get('Task_Queue_Size', '?')}"
                                  f" curBD={flds.get('Cur_BD', '?')}")
                print(f"    {ch}: {info['state']:8s}  events: {evts}{status_str}")


def _cmd_reg_lookup(args: argparse.Namespace) -> int:
    """Handle ``reg lookup <scope> <register>`` (offline, no backend)."""
    from aiedbg.device.regaddr import addr as reg_addr

    device = args.device_type
    if not device:
        print("aiedbg: device type required for register lookup (use --device)", file=sys.stderr)
        return 1
    cfg = DEVICE_CONFIGS.get(device)
    if cfg is None or cfg.get("reg_dir") is None:
        print(
            f"aiedbg: device {device!r} has no register definitions; "
            f"use a device with reg_dir (e.g. pal)",
            file=sys.stderr,
        )
        return 2

    try:
        result = reg_addr(device, args.scope, args.register)
    except ValueError as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 1

    if result is None:
        if args.json:
            _json_print({"command": "reg lookup", "device": device, "matches": []})
        else:
            print(f"no matches for scope={args.scope!r} register={args.register!r}")
        return 1

    if args.json:
        _json_print({
            "command": "reg lookup",
            "device": device,
            "scope": args.scope,
            "query": args.register,
            "best": {
                "module": result["module"],
                "register": result["register"],
                "offset": result["offset"],
                "score": result["score"],
            },
            "matches": result["all_matches"],
        })
    else:
        best = result
        print(f"best: {best['module']}  {best['register']}  {best['offset']}  (score={best['score']})")
        matches = result["all_matches"]
        if len(matches) > 1:
            print(f"\nall matches ({len(matches)}):")
            for m in matches[:15]:
                marker = " <--" if m["register"] == best["register"] and m["module"] == best["module"] else ""
                print(f"  {m['module']:30s}  {m['register']:45s}  {m['offset']:12s}  score={m['score']}{marker}")
            if len(matches) > 15:
                print(f"  ... and {len(matches) - 15} more")
    return 0


def _run_xsdb(args: argparse.Namespace, host: str, port: int, device_type: str,
              *, backend: object = None, backend_name: str = "xsdb") -> int:
    """Execute the requested command against a register backend.

    Shared by the XSDB and simulator paths: a ``SimBackend`` exposes the same
    read surface (``read_reg`` / ``read_mem`` / ``read_regs_sequence`` /
    ``get_device_info``), so it is passed in as ``backend`` and this dispatch is
    byte-for-byte identical. ``backend_name`` only tags the tile-list output."""
    import contextlib
    from aiedbg.transport.xsdb import XsdbBackend, XsdbError  # noqa: F401

    if not device_type:
        print("aiedbg: device type required for XSDB backend (use --device)", file=sys.stderr)
        return 1

    if backend is None and not args.json:
        print(f"[Using XSDB farm host: {host} (xsdb://{host}:{port})]", file=sys.stderr)

    ctx = (contextlib.nullcontext(backend) if backend is not None
           else XsdbBackend(host, port, device_type=device_type))
    with ctx as be:
        if args.command == "tile" and args.tile_action == "list":
            info = be.get_device_info()
            tiles = enumerate_tiles(info.num_cols, info.num_rows)
            _cmd_tile_list(info, tiles, as_json=args.json, backend_name=backend_name)
            return 0
        from aiedbg.transport.replay import scan_tiles
        if args.command == "scan" and args.scan_action == "cores":
            cs_offset = get_core_status_offset(device_type)
            info = be.get_device_info()
            tiles = scan_tiles(be, info)
            aie_tiles = [t for t in tiles if t["kind"] == "aie"]
            reqs = [(int(t["col"]), int(t["row"]), cs_offset) for t in aie_tiles]
            values = be.read_regs_sequence(reqs)
            cores: list[dict] = []
            for t, reg in zip(aie_tiles, values):
                if reg is None:  # replay: not captured
                    continue
                summary = summarize_core_status(reg)
                entry = {
                    "col": int(t["col"]),
                    "row": int(t["row"]),
                    "state": summary,
                    "core_status_reg": reg,
                }
                if args.json:
                    entry["flags"] = flags_from_core_status(reg)
                cores.append(entry)
            if args.json:
                _json_print({"command": "scan cores", "cores": cores})
            else:
                print(f"aie_cores={len(cores)} (core status @ tile offset 0x{cs_offset:X})")
                for c in cores:
                    print(
                        f"  tile({c['col']},{c['row']})  state={c['state']}  "
                        f"reg=0x{c['core_status_reg']:08x}"
                    )
            return 0
        if args.command == "scan" and args.scan_action == "dma":
            info = be.get_device_info()
            tiles = scan_tiles(be, info)
            _cmd_scan_dma_xsdb(be, tiles, as_json=args.json, device_type=device_type)
            return 0
        if args.command == "scan" and args.scan_action == "switch":
            _cmd_scan_switch_xsdb(be, as_json=args.json, device_type=device_type)
            return 0
        if args.command == "reg":
            if args.reg_action == "read":
                # Resolve named register if needed
                resolved_addr, event_decode_type = _resolve_register_address(
                    args.col, args.row, args.addr, device_type
                )
                v = be.read_reg(args.col, args.row, resolved_addr)

                # Decode events if this is an event status register
                event_info = None
                addr_lower = args.addr.lower()
                if event_decode_type and ("eventstatus" in addr_lower or "event_status" in addr_lower or "coremem" in addr_lower):
                    from aiedbg.decode.events import decode_event_status, format_event_status
                    events = decode_event_status(event_decode_type, v)
                    event_info = {
                        "module_type": event_decode_type,
                        "events": events,
                        "formatted": format_event_status(event_decode_type, v, events)
                    }

                if args.json:
                    output = {
                        "command": "reg read",
                        "col": args.col,
                        "row": args.row,
                        "addr": resolved_addr,
                        "addr_hex": f"0x{resolved_addr:X}",
                        "value": v,
                        "value_hex": f"0x{v:08X}",
                    }
                    if isinstance(args.addr, str) and not args.addr.isdigit():
                        output["register_name"] = args.addr
                    if event_info:
                        output["event_decode"] = event_info
                    _json_print(output)
                else:
                    # Enhanced readable format: ----ADDRESS --- REGISTER_NAME-- VALUE
                    # Check if this is a numeric address (hex or decimal) vs named register
                    is_numeric = False
                    try:
                        int(args.addr, 0)  # Try to parse as numeric (handles hex too)
                        is_numeric = True
                    except ValueError:
                        is_numeric = False

                    if not is_numeric:
                        # Named register - show address, name, and value
                        reg_name = args.addr.upper()
                        formatted_output = f"----0x{resolved_addr:X} --- {reg_name}-- 0x{v:08X}"
                        if event_info:
                            print(event_info["formatted"])
                            print(f"Raw: {formatted_output}")
                        else:
                            print(formatted_output)
                    else:
                        # Numeric register - show enhanced format with address
                        formatted_output = f"----0x{resolved_addr:X} --- REG_0x{resolved_addr:X}-- 0x{v:08X}"
                        if event_info:
                            print(event_info["formatted"])
                            print(f"Raw: {formatted_output}")
                        else:
                            print(formatted_output)
                return 0
            if args.reg_action == "read-mmio":
                col, row, off = decompose_mmio_addr(args.mmio_addr)
                v = be.read_reg(col, row, off)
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
                v = be.write_reg(args.col, args.row, args.addr, args.value)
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
                col, row, off = decompose_mmio_addr(args.mmio_addr)
                v = be.write_reg(col, row, off, args.value)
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
            words = be.read_mem(args.col, args.row, args.addr, args.nwords)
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

        if args.command == "show":
            # Construct aieshow command and delegate for XSDB
            aieshow_cmd = ["python3", "-m", "aiedbg.cli.show"]

            # Add the show action (cores, dmaevent, dmastatus)
            if hasattr(args, 'show_action'):
                aieshow_cmd.append(args.show_action)

            # Add target information - construct xsdb target
            target = f"xsdb://{host}:{port}"
            aieshow_cmd.extend(["-t", target])

            # Add device type (required for XSDB)
            aieshow_cmd.extend(["-d", device_type])

            # Add interval if specified
            if hasattr(args, 'interval'):
                aieshow_cmd.extend(["-i", str(args.interval)])

            # Execute aieshow with graceful interrupt handling
            try:
                return subprocess.call(aieshow_cmd)
            except KeyboardInterrupt:
                print("\n[aiedbg] Interrupted by user")
                return 0

        if args.command == "callstack":
            # Handle unified callstack command with XSDB backend
            from aiedbg.callstack.unified_cli import handle_unified_callstack
            return handle_unified_callstack(args, host, port, device_type)

        if args.command == "advanced-callstack":
            # Handle advanced callstack command with XSDB backend
            from aiedbg.callstack.advanced_cli import BaremetalClient
            from aiedbg.callstack.txt_parser import TxtParser
            from aiedbg.callstack.l4_l1_state import L4L1StateReader
            from aiedbg.callstack.stream_callstack import StreamCallStackReconstructor
            from pathlib import Path

            try:
                # Create a wrapper that uses XSDB backend for register reads
                class XsdbClientWrapper:
                    def __init__(self, backend):
                        self.backend = backend

                    def read_register(self, col: int, row: int, addr: int) -> int:
                        return self.backend.read_reg(col, row, addr)

                client = XsdbClientWrapper(be)

                if args.advanced_callstack_action == "tiles":
                    work_path = Path(args.work_dir)
                    aie_dir = work_path / "aie"

                    if not aie_dir.exists():
                        if args.json:
                            print(json.dumps({"error": f"AIE directory not found: {aie_dir}"}))
                        else:
                            print(f"Error: AIE directory not found: {aie_dir}")
                        return 1

                    print("Available AIE Tiles for Call Stack Analysis:")
                    print()
                    print("Col Row  Release Dir                    Artifacts")
                    print("--- ---  -----------------------------  ---------")

                    for tile_dir in sorted(aie_dir.iterdir()):
                        if tile_dir.is_dir() and "_" in tile_dir.name:
                            release_dir = tile_dir / "Release"
                            if release_dir.exists():
                                col, row = tile_dir.name.split("_")
                                artifacts = "TXT" if list(release_dir.glob("*.txt")) else "NONE"
                                print(f"{int(col):3} {int(row):3}  {str(release_dir):<29}  {artifacts}")
                    return 0

                # For backtrace and layers, we'd need to adapt the existing logic
                # This is a placeholder - the full implementation would need more XSDB integration
                print("Advanced callstack backtrace/layers not yet fully implemented for XSDB backend")
                return 1

            except Exception as e:
                print(f"Error: {e}", file=sys.stderr)
                return 1

    return 2


def _run_sim(args: argparse.Namespace, socket_path: str, device_type: str) -> int:
    """Execute the requested command against a simulator debug socket.

    The socket answers READ32 for any address, so every read-only command runs
    through the same backend dispatch the board backends use. Only what the
    socket genuinely cannot serve is refused, with simulator-specific guidance
    rather than a board error."""
    from aiedbg.transport.sim import SimBackend, SimError

    if not device_type:
        print("aiedbg: simulator backend requires a device (use -d DEVICE for "
              "array geometry)", file=sys.stderr)
        return 2

    if not args.json:
        print(f"[Using simulator debug socket: {socket_path}]", file=sys.stderr)

    if args.command == "show":
        print("aiedbg: live 'show' grids need a repainting terminal loop; on the "
              "simulator use 'scan cores|dma|switch' for a one-shot read",
              file=sys.stderr)
        return 2
    if args.command in ("callstack", "advanced-callstack", "callstack-legacy"):
        print("aiedbg: callstack unwinding opens its own JTAG connection, so it "
              "cannot target the simulator; use scan/reg/mem reads instead",
              file=sys.stderr)
        return 2
    if args.command == "reg" and getattr(args, "reg_action", None) in (
            "write", "write-mmio"):
        print("aiedbg: the simulator debug socket is read-only; relaunch the sim "
              "with AIEHLC_DBG_ALLOW_WRITE=1 if you need register writes",
              file=sys.stderr)
        return 2

    try:
        be = SimBackend(socket_path, device_type=device_type)
        return _run_xsdb(args, socket_path, 0, device_type,
                         backend=be, backend_name="sim")
    except (SimError, OSError, ValueError) as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 1


def _run_replay(args: argparse.Namespace, target: str, device_type: str | None) -> int:
    """Execute the requested command against a captured board state.

    Every read-only command runs through the shared backend dispatch; writes,
    live grids and callstack unwinding have no device behind them and are
    refused."""
    from aiedbg.transport.replay import ReplayError, get_backend, refusal

    try:
        be = get_backend(target, device_type=device_type)
    except (ReplayError, OSError, ValueError) as e:
        print(f"aiedbg: replay target: {e}", file=sys.stderr)
        return 1
    device_type = device_type or be.device_type
    if not args.json:
        print(f"[Using {be.describe()}]", file=sys.stderr)

    if args.command == "show":
        print("aiedbg: " + refusal("the live 'show' grid", target)
              + " Use 'scan cores|dma|switch'.", file=sys.stderr)
        return 2
    if args.command in ("callstack", "advanced-callstack", "callstack-legacy"):
        print("aiedbg: " + refusal("callstack unwinding (JTAG)", target),
              file=sys.stderr)
        return 2
    if args.command == "reg" and getattr(args, "reg_action", None) in (
            "write", "write-mmio"):
        print("aiedbg: " + refusal("a register write", target), file=sys.stderr)
        return 2
    try:
        return _run_xsdb(args, be.run_dir, 0, device_type,
                         backend=be, backend_name="replay")
    except (ReplayError, OSError, ValueError) as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 1


def main() -> int:
    root = argparse.ArgumentParser(
        prog="aiedbg",
        description="AIE debug CLI: baremetal TCP or XSDB/hw_server backend.",
        epilog="""
Available Commands:
  tile list                              Get AIE device geometry and tile layout
  scan cores                             Survey core status on all AIE tiles (reads 0x32004)
  scan dma                               Survey DMA event status on AIE tiles and shim tiles
  scan switch                            Survey stream-switch config on every tile (bulk mem read)
  reg read COL ROW OFFSET                Read register via tile coordinates or name
  reg write COL ROW OFFSET VALUE         Write register via tile coordinates
  reg read-mmio MMIO_ADDR                Read register via full MMIO address
  reg write-mmio MMIO_ADDR VALUE         Write register via full MMIO address
  reg lookup SCOPE REGISTER              Find register addresses by name (VEK385/PAL only)
  mem read COL ROW ADDR NWORDS           Read tile memory (up to 256 words)
  show {cores,dmaevent,dmastatus}        Real-time visualizations (use 'aiedbg show --help' for details)
  callstack show COL ROW                 Enhanced GDB-style call stack for AIE tile (requires --work-dir)
  callstack host                         Host ARM CPU callstack and process debugging (requires --work-dir)
  callstack tiles                        List available tiles with call stack artifacts (requires --work-dir)
  callstack layers COL ROW               Complete L4→L1 hierarchical analysis (requires --work-dir)
  callstack stream COL ROW               Stream-aware callstack with bottleneck analysis (requires --work-dir)

VEK385/PAL Features:
  Named Register Access:                 Use register names instead of hex addresses
  Event Status Decoding:                 Automatic decoding of event status registers
  Register Fuzzy Lookup:                 Search for registers by name patterns

Examples:

```
aiedbg -d vek280 scan cores                   # Core status survey
aiedbg -d vek280 scan dma                     # DMA status survey
aiedbg -d vek385 scan switch                  # Stream-switch config survey
aiedbg -d vek280 tile list                    # Device geometry
aiedbg -d vek280 reg read 0 3 0x32004         # Read register
aiedbg -d vek280 reg read-mmio 0x20000332004  # Read via MMIO address
aiedbg -d vek280 reg write 0 3 0x32000 1      # Write register
aiedbg -d vek280 mem read 0 3 0x0 16          # Read tile memory

# VEK385/PAL Named Registers:
aiedbg -d vek385 reg read 0 3 eventstatus0     # Read event status with decoding
aiedbg -d vek385 reg read 0 3 corestatus       # Read core status by name
aiedbg -d vek385 reg read 0 3 corecontrol      # Read core control register
aiedbg -d vek385 reg lookup core event         # Find event-related registers
aiedbg -d vek385 reg lookup mem dma            # Find memory DMA registers
```

Connection:
  Use --host IP or -t baremetal://IP for direct connection
  Set AIEDBG_PROXY_HOST/AIEDBG_PROXY_PORT environment variables for proxy connection
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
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
        help="baremetal://HOST[:PORT] or xsdb://HOST[:PORT]",
    )
    _device_choices = sorted(DEVICE_CONFIGS)
    root.add_argument(
        "-d",
        "--device",
        dest="device_spec",
        default=None,
        help=f"device specification: DEVICE or DEVICE-BOARD (e.g., vek280, vek280-4, vek385-2). Device choices: {', '.join(_device_choices)}. Required for all aiedbg CLI commands.",
    )
    # Hidden backward-compat alias: --device-type still works
    root.add_argument(
        "--device-type",
        dest="device_type",
        default=argparse.SUPPRESS,
        choices=_device_choices,
        help=argparse.SUPPRESS,
    )

    sub = root.add_subparsers(dest="command", required=True)

    p_tl = sub.add_parser("tile", help="Device geometry: 'list' shows AIE device layout (38x11 on VEK280)")
    _add_host_port(p_tl)
    p_tl.add_argument("tile_action", choices=["list"], help="get AIE device geometry and tile types")

    p_sc = sub.add_parser("scan", help="Hardware survey: cores, dma, or stream-switch config")
    _add_host_port(p_sc)
    p_sc.add_argument("scan_action", choices=["cores", "dma", "switch"],
                      help="cores: core status; dma: DMA events; switch: stream-switch routing")

    p_reg = sub.add_parser("reg", help="Register access: read/write/read-mmio/write-mmio (32-bit operations)")
    # --host/--port must appear on `reg` before the sub-action, e.g.
    #   aiedbg reg --host IP read COL ROW ADDR
    # (not after `read …` — nested argparse does not attach parent flags there.)
    _add_host_port(p_reg)
    reg_sub = p_reg.add_subparsers(dest="reg_action", required=True)
    pr = reg_sub.add_parser("read", help="read register via tile coordinates")
    pr.add_argument("col", type=_int0, help="tile column (0-based)")
    pr.add_argument("row", type=_int0, help="tile row (0-based)")
    pr.add_argument("addr", type=str, help="tile-relative register offset (e.g. 0x32004) or register name (e.g. eventstatus0)")
    prm = reg_sub.add_parser(
        "read-mmio",
        help="read register via full 64-bit MMIO address",
    )
    prm.add_argument("mmio_addr", type=_int0, help="64-bit MMIO address")
    pw = reg_sub.add_parser("write", help="write 32-bit register via tile coordinates")
    pw.add_argument("col", type=_int0, help="tile column (0-based)")
    pw.add_argument("row", type=_int0, help="tile row (0-based)")
    pw.add_argument("addr", type=_int0, help="tile-relative register offset")
    pw.add_argument("value", type=_int0, help="32-bit value to write")
    pwm = reg_sub.add_parser("write-mmio", help="write register via full 64-bit MMIO address")
    pwm.add_argument("mmio_addr", type=_int0, help="64-bit MMIO address")
    pwm.add_argument("value", type=_int0, help="32-bit value to write")
    plookup = reg_sub.add_parser(
        "lookup",
        help="fuzzy register lookup (requires -d with a device that has register definitions)",
    )
    plookup.add_argument("scope", help="tile type or module name (shim, tile, mem, core, ...)")
    plookup.add_argument("register", help="register name or substring (fuzzy matched)")

    p_mem = sub.add_parser("mem", help="Memory access: 'read' for tile memory inspection (up to 256 words)")
    _add_host_port(p_mem)
    mem_sub = p_mem.add_subparsers(dest="mem_action", required=True)
    pmr = mem_sub.add_parser("read", help="read tile memory (up to 256 words per request)")
    pmr.add_argument("col", type=_int0, help="tile column (0-based)")
    pmr.add_argument("row", type=_int0, help="tile row (0-based)")
    pmr.add_argument("addr", type=_int0, help="memory start address (word offset)")
    pmr.add_argument("nwords", type=int, help="number of 32-bit words to read (1-256)")

    p_show = sub.add_parser("show", help="Real-time visualization: live core status grid and DMA monitoring",
                             epilog="""
Examples:
  aiedbg -d vek280 show cores                   # Live core status grid
  aiedbg -d vek280 show dmaevent                # Live DMA event status grid
  aiedbg -d vek280 show dmastatus               # Live DMA status grid
  aiedbg -d vek280 show cores -i 10             # 10-second refresh interval

Status Indicators:
  Core Status: DI=disabled, EN=enabled, DO=done, ST=stalled, EH=error_halt, DH=debug_halt, RS=reset
  DMA Events:  idle/started/done/error/stalled (color-coded background)
  DMA Status:  ID=idle, ST=starting, RN=running, ER=error, SL=stalled (color-coded background)
""",
                             formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_host_port(p_show)
    show_sub = p_show.add_subparsers(dest="show_action", required=True)

    psh_cores = show_sub.add_parser("cores", help="Live core status grid")
    psh_cores.add_argument("-i", "--interval", type=int, default=5, help="refresh interval in seconds (default: 5)")

    psh_dmaevent = show_sub.add_parser("dmaevent", help="Live DMA event status grid")
    psh_dmaevent.add_argument("-i", "--interval", type=int, default=5, help="refresh interval in seconds (default: 5)")

    psh_dmastatus = show_sub.add_parser("dmastatus", help="Live DMA status grid")
    psh_dmastatus.add_argument("-i", "--interval", type=int, default=5, help="refresh interval in seconds (default: 5)")

    # ── unified callstack (NEW: replaces callstack + advanced-callstack) ──
    p_callstack = sub.add_parser("callstack", help="Comprehensive AIE application debugging: host ARM CPU and AIE tile analysis")
    _add_host_port(p_callstack)
    callstack_sub = p_callstack.add_subparsers(dest="callstack_action", required=True)

    # callstack show: Enhanced GDB-style callstack for AIE tile (replaces old 'callstack')
    cs_show = callstack_sub.add_parser("show", help="Enhanced GDB-style callstack for AIE tile")
    cs_show.add_argument("col", type=int, help="tile column (logical coordinate from directory name like 1_2)")
    cs_show.add_argument("row", type=int, help="tile row (logical coordinate from directory name like 1_2)")
    cs_show.add_argument("--work-dir", required=True, help="Work directory containing Work/aie/*/Release/ artifacts")

    # callstack host: Host ARM CPU debugging (NEW)
    cs_host = callstack_sub.add_parser("host", help="Host ARM CPU callstack and process debugging")
    cs_host.add_argument("--work-dir", required=True, help="Work directory to search for AIE processes")
    cs_host.add_argument("--pid", type=int, help="Specific process ID to debug")
    cs_host.add_argument("--discover", action="store_true", help="Just discover processes, don't debug")

    # callstack tiles: List available tiles (replaces 'advanced-callstack tiles')
    cs_tiles = callstack_sub.add_parser("tiles", help="List available tiles with debug artifacts")
    cs_tiles.add_argument("--work-dir", required=True, help="Work directory containing aie/*/Release/ artifacts")

    # callstack layers: L4→L1 analysis (replaces 'advanced-callstack layers')
    cs_layers = callstack_sub.add_parser("layers", help="Complete L4→L1 hierarchical analysis")
    cs_layers.add_argument("col", type=int, help="tile column (logical coordinate)")
    cs_layers.add_argument("row", type=int, help="tile row (logical coordinate)")
    cs_layers.add_argument("--work-dir", required=True, help="Work directory containing aie/*/Release/ artifacts")

    # callstack stream: Stream-aware analysis (replaces 'advanced-callstack backtrace')
    cs_stream = callstack_sub.add_parser("stream", help="Stream-aware AIE callstack with bottleneck analysis")
    cs_stream.add_argument("col", type=int, help="tile column (logical coordinate)")
    cs_stream.add_argument("row", type=int, help="tile row (logical coordinate)")
    cs_stream.add_argument("--work-dir", required=True, help="Work directory containing aie/*/Release/ artifacts")
    cs_stream.add_argument("--enhanced", action="store_true", help="Use enhanced callstack with function arguments")

    # ── legacy commands (DEPRECATED - to be removed in future version) ──
    p_legacy_callstack = sub.add_parser("callstack-legacy", help="[DEPRECATED] Legacy callstack syntax for backward compatibility")
    _add_host_port(p_legacy_callstack)
    p_legacy_callstack.add_argument("col", type=int, help="tile column (logical coordinate)")
    p_legacy_callstack.add_argument("row", type=int, help="tile row (logical coordinate)")
    p_legacy_callstack.add_argument("--work-dir", required=True, help="Work directory containing aie/*/Release/ artifacts")

    p_advanced_callstack = sub.add_parser("advanced-callstack", help="[DEPRECATED] Use 'callstack layers/stream' instead")
    _add_host_port(p_advanced_callstack)
    advanced_callstack_sub = p_advanced_callstack.add_subparsers(dest="advanced_callstack_action", required=True)

    acs_backtrace = advanced_callstack_sub.add_parser("backtrace", help="[DEPRECATED] Use 'callstack stream' instead")
    acs_backtrace.add_argument("col", type=int, help="tile column (0-based)")
    acs_backtrace.add_argument("row", type=int, help="tile row (0-based)")
    acs_backtrace.add_argument("--work-dir", required=True, help="Work directory containing aie/*/Release/ artifacts")

    acs_layers = advanced_callstack_sub.add_parser("layers", help="[DEPRECATED] Use 'callstack layers' instead")
    acs_layers.add_argument("col", type=int, help="tile column (0-based)")
    acs_layers.add_argument("row", type=int, help="tile row (0-based)")
    acs_layers.add_argument("--work-dir", required=True, help="Work directory containing aie/*/Release/ artifacts")

    acs_tiles = advanced_callstack_sub.add_parser("tiles", help="[DEPRECATED] Use 'callstack tiles' instead")
    acs_tiles.add_argument("--work-dir", required=True, help="Work directory containing aie/*/Release/ artifacts")

    args = root.parse_args()

    # Parse device specification
    try:
        device_type, board_name = parse_device_spec(getattr(args, 'device_spec', None))
        # Backward compatibility: handle legacy --device-type
        if hasattr(args, 'device_type') and args.device_type and not device_type:
            device_type, board_name = parse_device_spec(str(args.device_type))
        args.board_name = board_name
        args.device_type = device_type
    except ValueError as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 2

    # ── reg lookup — offline, no backend connection needed ──
    if args.command == "reg" and getattr(args, "reg_action", None) == "lookup":
        return _cmd_reg_lookup(args)

    try:
        scheme, host, port = _resolve_endpoint(args)

        if scheme in ("xsdb", "sim") and not device_type:
            label = "XSDB" if scheme == "xsdb" else "simulator"
            print(f"aiedbg: {label} backend requires explicit device specification (use -d DEVICE)", file=sys.stderr)
            print(f"aiedbg: Available devices: {', '.join(sorted(DEVICE_CONFIGS))}", file=sys.stderr)
            print(f"aiedbg: Examples: -d vek280, -d vek280-4, -d vek385", file=sys.stderr)
            return 2
    except ValueError as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 2

    if scheme == "sim":
        return _run_sim(args, host, device_type)
    if scheme == "replay":
        return _run_replay(args, (args.target or os.environ.get("AIEDBG_TARGET")
                                  or "").strip(), device_type)

    # ── XSDB backend ──
    if scheme == "xsdb":
        from aiedbg.transport.xsdb import XsdbError

        if not device_type:
            print("aiedbg: Device specification required (use -d DEVICE)", file=sys.stderr)
            print(f"aiedbg: Available devices: {', '.join(sorted(DEVICE_CONFIGS))}", file=sys.stderr)
            return 2
        try:
            return _run_xsdb(args, host, port, device_type)
        except (XsdbError, OSError, ValueError) as e:
            print(f"aiedbg: {e}", file=sys.stderr)
            return 1

    # ── Baremetal TCP backend (existing) ──
    # ── Baremetal TCP backend ──
    # Require device specification for consistency
    if args.command in ["tile", "scan", "reg", "mem", "show", "advanced-callstack", "callstack"] and not device_type:
        print("aiedbg: Device specification required (use -d DEVICE)", file=sys.stderr)
        print(f"aiedbg: Available devices: {', '.join(sorted(DEVICE_CONFIGS))}", file=sys.stderr)
        return 2

    try:
        # Type assertion - device_type is guaranteed to be non-None due to validation above
        device_type: str = device_type  # type: ignore

        if args.command == "tile" and hasattr(args, 'tile_action') and args.tile_action == "list":
            info = get_device_info(host, port)
            _announce_connection(host, port, args.json)
            cfg = DEVICE_CONFIGS[device_type]
            info = DeviceInfo(num_rows=cfg["rows"], num_cols=cfg["cols"], backend_id=info.backend_id)
            tiles = enumerate_tiles(info.num_cols, info.num_rows)
            _cmd_tile_list(info, tiles, as_json=args.json)
            return 0
        if args.command == "scan" and args.scan_action == "cores":
            info = get_device_info(host, port)
            _announce_connection(host, port, args.json)
            cfg = DEVICE_CONFIGS[device_type]
            info = DeviceInfo(num_rows=cfg["rows"], num_cols=cfg["cols"], backend_id=info.backend_id)
            tiles = enumerate_tiles(info.num_cols, info.num_rows)
            _cmd_scan_cores(
                host, port, tiles, as_json=args.json,
                core_status_offset=get_core_status_offset(device_type),
            )
            return 0
        if args.command == "scan" and args.scan_action == "dma":
            info = get_device_info(host, port)
            _announce_connection(host, port, args.json)
            cfg = DEVICE_CONFIGS[device_type]
            info = DeviceInfo(num_rows=cfg["rows"], num_cols=cfg["cols"], backend_id=info.backend_id)
            tiles = enumerate_tiles(info.num_cols, info.num_rows)
            _cmd_scan_dma_baremetal(host, port, tiles, as_json=args.json, device_type=device_type)
            return 0
        if args.command == "scan" and args.scan_action == "switch":
            info = get_device_info(host, port)
            _announce_connection(host, port, args.json)
            cfg = DEVICE_CONFIGS[device_type]
            _cmd_scan_switch_baremetal(
                host, port, cfg["cols"], cfg["rows"],
                as_json=args.json, device_type=device_type)
            return 0
        if args.command == "reg":
            if args.reg_action == "read":
                # Resolve named register if needed
                resolved_addr, event_decode_type = _resolve_register_address(
                    args.col, args.row, args.addr, device_type
                )
                # Make a quick connection to announce it (read_reg will use the same connection)
                _announce_connection(host, port, args.json)
                v = read_reg(host, port, args.col, args.row, resolved_addr)

                # Decode events if this is an event status register
                event_info = None
                addr_lower = args.addr.lower()
                if event_decode_type and ("eventstatus" in addr_lower or "event_status" in addr_lower or "coremem" in addr_lower):
                    from aiedbg.decode.events import decode_event_status, format_event_status
                    events = decode_event_status(event_decode_type, v)
                    event_info = {
                        "module_type": event_decode_type,
                        "events": events,
                        "formatted": format_event_status(event_decode_type, v, events)
                    }

                if args.json:
                    output = {
                        "command": "reg read",
                        "col": args.col,
                        "row": args.row,
                        "addr": resolved_addr,
                        "addr_hex": f"0x{resolved_addr:X}",
                        "value": v,
                        "value_hex": f"0x{v:08X}",
                    }
                    if isinstance(args.addr, str) and not args.addr.isdigit():
                        output["register_name"] = args.addr
                    if event_info:
                        output["event_decode"] = event_info
                    _json_print(output)
                else:
                    # Enhanced readable format: ----ADDRESS --- REGISTER_NAME-- VALUE
                    # Check if this is a numeric address (hex or decimal) vs named register
                    is_numeric = False
                    try:
                        int(args.addr, 0)  # Try to parse as numeric (handles hex too)
                        is_numeric = True
                    except ValueError:
                        is_numeric = False

                    if not is_numeric:
                        # Named register - show address, name, and value
                        reg_name = args.addr.upper()
                        formatted_output = f"----0x{resolved_addr:X} --- {reg_name}-- 0x{v:08X}"
                        if event_info:
                            print(event_info["formatted"])
                            print(f"Raw: {formatted_output}")
                        else:
                            print(formatted_output)
                    else:
                        # Numeric register - show enhanced format with address
                        formatted_output = f"----0x{resolved_addr:X} --- REG_0x{resolved_addr:X}-- 0x{v:08X}"
                        if event_info:
                            print(event_info["formatted"])
                            print(f"Raw: {formatted_output}")
                        else:
                            print(formatted_output)
                return 0
            if args.reg_action == "read-mmio":
                _announce_connection(host, port, args.json)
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
                _announce_connection(host, port, args.json)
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
                _announce_connection(host, port, args.json)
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
            _announce_connection(host, port, args.json)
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

        if args.command == "show":
            # Announce connection for show commands
            _announce_connection(host, port, args.json)

            # Construct aieshow command and delegate
            aieshow_cmd = ["python3", "-m", "aiedbg.cli.show"]

            # Add the show action (cores, dmaevent, dmastatus)
            if hasattr(args, 'show_action'):
                aieshow_cmd.append(args.show_action)

            # Add target information - construct baremetal target
            target = f"baremetal://{host}:{port}"
            aieshow_cmd.extend(["-t", target])

            # Add device type (required for all commands)
            aieshow_cmd.extend(["-d", device_type])

            # Add interval if specified
            if hasattr(args, 'interval'):
                aieshow_cmd.extend(["-i", str(args.interval)])

            # Execute aieshow with graceful interrupt handling
            try:
                return subprocess.call(aieshow_cmd)
            except KeyboardInterrupt:
                print("\n[aiedbg] Interrupted by user")
                return 0

        if args.command == "advanced-callstack":
            # [DEPRECATED] Show deprecation warning and redirect to new commands
            print("Warning: 'advanced-callstack' is deprecated. Use 'callstack layers/stream' instead.", file=sys.stderr)

            # Announce connection for callstack commands
            _announce_connection(host, port, args.json)

            # Import advanced callstack functionality
            from aiedbg.callstack.advanced_cli import BaremetalClient
            from aiedbg.callstack.txt_parser import TxtParser
            from aiedbg.callstack.l4_l1_state import L4L1StateReader
            from aiedbg.callstack.stream_callstack import StreamCallStackReconstructor
            from pathlib import Path

            try:
                client = BaremetalClient(host, port)

                if args.advanced_callstack_action == "tiles":
                    work_path = Path(args.work_dir)
                    aie_dir = work_path / "aie"

                    if not aie_dir.exists():
                        print(f"Error: AIE directory not found: {aie_dir}", file=sys.stderr)
                        return 1

                    print("Available AIE Tiles for Call Stack Analysis:")
                    print("")
                    print("Col Row  Release Dir                    Artifacts")
                    print("--- ---  -----------------------------  ---------")

                    for tile_dir in aie_dir.iterdir():
                        if tile_dir.is_dir() and '_' in tile_dir.name:
                            try:
                                col, row = map(int, tile_dir.name.split('_'))
                                release_dir = tile_dir / "Release"

                                artifacts = []
                                if release_dir.exists():
                                    if list(release_dir.glob("*.txt")):
                                        artifacts.append("TXT")
                                    if list(release_dir.glob("*.calltree")):
                                        artifacts.append("CALL")
                                    if list(release_dir.glob("*.map")):
                                        artifacts.append("MAP")

                                artifacts_str = "+".join(artifacts) if artifacts else "None"
                                print(f"{col:3d} {row:3d}  {str(release_dir):30s} {artifacts_str}")

                            except ValueError:
                                continue
                    return 0

                elif args.advanced_callstack_action in ["backtrace", "layers"]:
                    col, row = args.col, args.row

                    if args.advanced_callstack_action == "layers":
                        state_reader = L4L1StateReader(client, device_type)
                        state = state_reader.get_multilevel_state(col, row)

                        print(f"L4→L1 Analysis for Tile ({col},{row}):")
                        print("")

                        print("L4 Computation Semantic:")
                        print(f"  PC: 0x{state.L4.pc:08x}")
                        print(f"  Function: {state.L4.function_context or 'unknown'}")
                        print(f"  Source: {state.L4.source_location or 'unknown'}")
                        print(f"  Status: {state.L4.call_status}")
                        print("")

                        print("L3 Computation Unit:")
                        print(f"  Vector Utilization: {state.L3.vector_utilization or 'unknown'}%")
                        print(f"  Core Utilization: {state.L3.core_utilization or 'unknown'}%")
                        print(f"  Memory Banks: {len(state.L3.memory_banks or {})} banks")
                        print("")

                        print("L2 Scheduling Logic:")
                        print(f"  DMA Channels: {state.L2.dma_channels}")
                        print(f"  Locks: {state.L2.locks}")
                        print(f"  Stream FIFOs: {state.L2.stream_fifos}")
                        print("")

                        print("L1 Physical:")
                        print(f"  Tile Coordinates: {state.L1.tile_coordinates}")
                        print(f"  Hardware Status: 0x{state.L1.hardware_status:08x}")
                        print(f"  Registers: {len(state.L1.raw_registers)} registers")
                        return 0

                    elif args.advanced_callstack_action == "backtrace":
                        # Find Release directory for this core
                        work_path = Path(args.work_dir)
                        release_dir = work_path / "aie" / f"{col}_{row}" / "Release"

                        if not release_dir.exists():
                            print(f"Error: Release directory not found: {release_dir}", file=sys.stderr)
                            return 1

                        # Find required artifacts
                        txt_files = list(release_dir.glob("*.txt"))

                        if not txt_files:
                            print(f"Error: No .txt file found in {release_dir}", file=sys.stderr)
                            return 1

                        # Initialize components
                        txt_parser = TxtParser(str(txt_files[0]))
                        state_reader = L4L1StateReader(client, device_type)
                        reconstructor = StreamCallStackReconstructor(txt_parser, None, state_reader)

                        # Reconstruct call stack
                        callstack_result = reconstructor.reconstruct_callstack(col, row, str(release_dir))

                        if args.json:
                            import json
                            output = {
                                "command": "callstack backtrace",
                                "col": col,
                                "row": row,
                                "frames": [
                                    {
                                        "frame": f"#{frame.frame_index}",
                                        "function": frame.function_name,
                                        "source": frame.source_location,
                                        "pc": f"0x{frame.pc_address:08x}",
                                        "L4_context": frame.L4_context,
                                        "stream_context": frame.stream_context
                                    }
                                    for frame in callstack_result.frames
                                ],
                                "call_analysis": {
                                    "current_function": callstack_result.frames[0].function_name,
                                    "tile": callstack_result.tile_coordinates,
                                    "call_issue": callstack_result.call_issue,
                                    "stack_usage": callstack_result.stack_usage
                                },
                                "stream_analysis": {
                                    "connections": callstack_result.stream_connections,
                                    "data_flow": callstack_result.data_flow_analysis
                                }
                            }
                            print(json.dumps(output, indent=2))
                        else:
                            # GDB-style output
                            output = reconstructor.format_gdb_style_output(callstack_result)
                            print(output)
                        return 0

            except Exception as e:
                print(f"Error: {e}", file=sys.stderr)
                return 1

        if args.command == "callstack":
            # Handle unified callstack command
            _announce_connection(host, port, args.json)

            from aiedbg.callstack.unified_cli import handle_unified_callstack
            return handle_unified_callstack(args, host, port, device_type, args.json)

    except (ProtocolError, OSError, ConnectionError, ValueError) as e:
        print(f"aiedbg: {e}", file=sys.stderr)
        return 1

    root.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

