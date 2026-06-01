"""Real-time AIE tile status visualizer — ANSI color grid in the terminal.

Reads core_status (0x32004) for every AIE tile, maps each to a short
label + color, and redraws the grid every *--interval* seconds.

Supports both ``xsdb://`` and ``baremetal://`` backends.

Modes:
    cores      — core status grid (default)
    dmaevent   — per-tile DMA channel status from event registers (S2MM/MM2S × 2 channels)
    dmastatus  — per-tile DMA channel status from DMA status registers

Usage::

    aieshow -t xsdb://10.23.224.213:3121
    aieshow dmaevent -t xsdb://10.23.224.213:3121
    aieshow dmastatus -t xsdb://10.23.224.213:3121
    aieshow -t baremetal://10.10.70.10:5555 -i 2
    AIEDBG_TARGET=xsdb://10.23.224.213 aieshow
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from typing import Dict, List, Tuple

from aiedbg.baremetal import (
    DeviceInfo,
    get_device_info,
    parse_baremetal_target,
    read_regs_sequence,
)
from aiedbg.core_status import CORE_STATUS_OFFSET, summarize_core_status
from aiedbg.device_config import DEVICE_CONFIGS, get_core_status_offset
from aiedbg.tile_map import AIE_ROW_MIN, enumerate_tiles

# ── ANSI helpers ─────────────────────────────────────────────────────────

_RESET = "\033[0m"

# (short_label, ansi_escape)
_STATE_STYLE: Dict[str, Tuple[str, str]] = {
    "disabled":   ("DI", "\033[2m"),                # dim
    "enabled":    ("EN", "\033[30;43m"),             # black on yellow
    "done":       ("DO", "\033[30;42m"),             # black on green
    "stalled":    ("ST", "\033[97;41m"),             # white on red
    "error_halt": ("EH", "\033[1;97;41m"),           # bold white on red
    "debug_halt": ("DH", "\033[97;45m"),             # white on magenta
    "reset":      ("RS", "\033[30;46m"),             # black on cyan
}

_UNKNOWN_STYLE = ("??", "\033[7m")  # reverse video fallback


def _cell(state: str) -> str:
    label, ansi = _STATE_STYLE.get(state, _UNKNOWN_STYLE)
    return f"{ansi}{label}{_RESET}"


# ── Grid rendering ───────────────────────────────────────────────────────

def _render_grid(
    states: Dict[Tuple[int, int], str],
    num_cols: int,
    num_rows: int,
) -> str:
    """Build the colored grid string.

    *states* maps ``(col, row)`` → state string.
    Rows are printed in descending order; only AIE rows (>= AIE_ROW_MIN) are shown.
    """
    lines: List[str] = []

    # Column header
    hdr_parts = ["    Col:"]
    for c in range(num_cols):
        hdr_parts.append(f"{c:>3}")
    lines.append("".join(hdr_parts))

    # Data rows (descending)
    for row in range(num_rows - 1, AIE_ROW_MIN - 1, -1):
        parts = [f"Row {row:>2}: "]
        for col in range(num_cols):
            st = states.get((col, row), "disabled")
            parts.append(f" {_cell(st)}")
        lines.append("".join(parts))

    return "\n".join(lines)


# ── DMA ANSI helpers ─────────────────────────────────────────────────────

# Map state -> ANSI background escape for a 2-char colored block
_DMA_BG: Dict[str, str] = {
    "idle":    "\033[100m",   # dark gray background
    "started": "\033[43m",    # yellow background
    "done":    "\033[42m",    # green background
    "error":   "\033[41m",    # red background
    "stalled": "\033[45m",    # magenta background
}


def _dma_cell(state: str, label: str) -> str:
    bg = _DMA_BG.get(state, "\033[7m")
    return f"{bg}{label}{_RESET}"  # 2-char label with background color


# ── DMA grid rendering ──────────────────────────────────────────────────

def _render_dma_grid(
    dma_states: Dict[Tuple[int, int], Tuple[str, str, str, str]],
    num_cols: int,
    num_rows: int,
) -> str:
    """Build the colored DMA grid string in compact format.

    Displays tiles in a compact grid format where each tile shows S2MM and MM2S
    channel states as colored 2-char blocks. For wide grids (>20 cols), splits
    into sections to fit standard terminal widths.
    """
    lines: List[str] = []

    # If grid is too wide, split into sections
    max_cols_per_section = 20 if num_cols > 20 else num_cols
    num_sections = (num_cols + max_cols_per_section - 1) // max_cols_per_section

    for section in range(num_sections):
        start_col = section * max_cols_per_section
        end_col = min(start_col + max_cols_per_section, num_cols)

        if num_sections > 1:
            lines.append(f"\n=== Columns {start_col}-{end_col-1} ===")

        # Column header
        hdr = "    "  # Row label space
        for c in range(start_col, end_col):
            hdr += f"{c:>4}"
        lines.append(hdr)

        # AIE rows (descending from top)
        for row in range(num_rows - 1, AIE_ROW_MIN - 1, -1):
            # S2MM row
            s2mm_line = f"R{row:2}S:"
            # MM2S row
            mm2s_line = f"  M:"

            for col in range(start_col, end_col):
                s0, s1, m0, m1 = dma_states.get(
                    (col, row), ("idle", "idle", "idle", "idle"))
                s2mm_line += f"{_dma_cell(s0, 's0')}{_dma_cell(s1, 's1')}"
                mm2s_line += f"{_dma_cell(m0, 'm0')}{_dma_cell(m1, 'm1')}"

            lines.append(s2mm_line)
            lines.append(mm2s_line)
            if row > AIE_ROW_MIN:  # Add spacing between rows except for last one
                lines.append("")

        # Shim row 0
        from aiedbg.tile_map import SHIM_ROW
        has_shim = any(k[1] == SHIM_ROW and start_col <= k[0] < end_col for k in dma_states)
        if has_shim:
            lines.append("")
            s2mm_line = "Sh0S:"
            mm2s_line = "  M:"

            for col in range(start_col, end_col):
                s0, s1, m0, m1 = dma_states.get(
                    (col, SHIM_ROW), ("idle", "idle", "idle", "idle"))
                s2mm_line += f"{_dma_cell(s0, 's0')}{_dma_cell(s1, 's1')}"
                mm2s_line += f"{_dma_cell(m0, 'm0')}{_dma_cell(m1, 'm1')}"

            lines.append(s2mm_line)
            lines.append(mm2s_line)

    return "\n".join(lines)


def _dma_legend() -> str:
    idle = f"\033[100m  \033[0m"
    started = f"\033[43m  \033[0m"
    done = f"\033[42m  \033[0m"
    error = f"\033[41m  \033[0m"
    stalled = f"\033[45m  \033[0m"
    return (f"Legend: {idle}=idle  {started}=started  {done}=done  {error}=error  {stalled}=stalled\n"
            f"        Each tile shows 4 DMA channels: RxxS=S2MM ch0,ch1  M=MM2S ch0,ch1")


def _scan_dma_fake(
    aie_tiles: List[dict],
    shim_tiles: List[dict] | None = None,
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    from aiedbg.dma_status import fake_dma_scan, fake_shim_dma_scan
    out = fake_dma_scan(aie_tiles)
    if shim_tiles:
        out.update(fake_shim_dma_scan(shim_tiles))
    return out


# ── DMA Status Register ANSI helpers ─────────────────────────────────

_DMASTATUS_BG: Dict[str, str] = {
    "idle":     "\033[100m",   # dark gray background
    "starting": "\033[43m",    # yellow background
    "running":  "\033[42m",    # green background
    "error":    "\033[41m",    # red background
    "stalled":  "\033[45m",    # magenta background
}


_STATUS_ABBREV = {
    "idle":     "ID",
    "starting": "ST",
    "running":  "RN",
    "error":    "ER",
    "stalled":  "SL",
}


def _dmastatus_cell(state: str, label: str) -> str:
    bg = _DMASTATUS_BG.get(state, "\033[7m")
    abbrev = _STATUS_ABBREV.get(state, "??")
    return f"{bg}{abbrev}{_RESET}"


# ── DMA Status grid rendering ───────────────────────────────────────

def _render_dmastatus_grid(
    dma_states: Dict[Tuple[int, int], Tuple[str, str, str, str]],
    num_cols: int,
    num_rows: int,
) -> str:
    """Build the colored DMA status-register grid string in compact format.

    Same compact layout as ``_render_dma_grid`` but shows status-register-derived states.
    """
    lines: List[str] = []

    # If grid is too wide, split into sections
    max_cols_per_section = 20 if num_cols > 20 else num_cols
    num_sections = (num_cols + max_cols_per_section - 1) // max_cols_per_section

    for section in range(num_sections):
        start_col = section * max_cols_per_section
        end_col = min(start_col + max_cols_per_section, num_cols)

        if num_sections > 1:
            lines.append(f"\n=== Columns {start_col}-{end_col-1} ===")

        # Column header
        hdr = "    "  # Row label space
        for c in range(start_col, end_col):
            hdr += f"{c:>4}"
        lines.append(hdr)

        # AIE rows (descending from top)
        for row in range(num_rows - 1, AIE_ROW_MIN - 1, -1):
            # S2MM row
            s2mm_line = f"R{row:2}S:"
            # MM2S row
            mm2s_line = f"  M:"

            for col in range(start_col, end_col):
                s0, s1, m0, m1 = dma_states.get(
                    (col, row), ("idle", "idle", "idle", "idle"))
                s2mm_line += f"{_dmastatus_cell(s0, 's0')}{_dmastatus_cell(s1, 's1')}"
                mm2s_line += f"{_dmastatus_cell(m0, 'm0')}{_dmastatus_cell(m1, 'm1')}"

            lines.append(s2mm_line)
            lines.append(mm2s_line)
            if row > AIE_ROW_MIN:  # Add spacing between rows except for last one
                lines.append("")

        # Shim row 0
        from aiedbg.tile_map import SHIM_ROW
        has_shim = any(k[1] == SHIM_ROW and start_col <= k[0] < end_col for k in dma_states)
        if has_shim:
            lines.append("")
            s2mm_line = "Sh0S:"
            mm2s_line = "  M:"

            for col in range(start_col, end_col):
                s0, s1, m0, m1 = dma_states.get(
                    (col, SHIM_ROW), ("idle", "idle", "idle", "idle"))
                s2mm_line += f"{_dmastatus_cell(s0, 's0')}{_dmastatus_cell(s1, 's1')}"
                mm2s_line += f"{_dmastatus_cell(m0, 'm0')}{_dmastatus_cell(m1, 'm1')}"

            lines.append(s2mm_line)
            lines.append(mm2s_line)

    return "\n".join(lines)


def _dmastatus_legend() -> str:
    idle = f"\033[100mID\033[0m"
    starting = f"\033[43mST\033[0m"
    running = f"\033[42mRN\033[0m"
    error = f"\033[41mER\033[0m"
    stalled = f"\033[45mSL\033[0m"
    return (f"Legend: {idle}=IDLE  {starting}=STARTING  {running}=RUNNING  {error}=ERROR  {stalled}=STALLED\n"
            f"        Each tile shows 4 DMA channels: RxxS=S2MM ch0,ch1  M=MM2S ch0,ch1")


def _scan_dmastatus_xsdb(
    backend: object,
    aie_tiles: List[dict],
    shim_tiles: List[dict] | None = None,
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    from aiedbg.dma_status import (
        DMA_STATUS_OFFSETS,
        SHIM_DMA_STATUS_OFFSETS,
        shim_states_tuple_from_status_regs,
        states_tuple_from_status_regs,
    )

    reqs: List[Tuple[int, int, int]] = []
    for t in aie_tiles:
        col, row = int(t["col"]), int(t["row"])
        for off in DMA_STATUS_OFFSETS:
            reqs.append((col, row, off))
    aie_req_count = len(reqs)

    if shim_tiles:
        for t in shim_tiles:
            col, row = int(t["col"]), int(t["row"])
            for off in SHIM_DMA_STATUS_OFFSETS:
                reqs.append((col, row, off))

    values = backend.read_regs_sequence(reqs)  # type: ignore[attr-defined]

    out: Dict[Tuple[int, int], Tuple[str, str, str, str]] = {}
    for i, t in enumerate(aie_tiles):
        col, row = int(t["col"]), int(t["row"])
        sta_regs = (values[i*4], values[i*4+1], values[i*4+2], values[i*4+3])
        out[(col, row)] = states_tuple_from_status_regs(sta_regs)

    if shim_tiles:
        for i, t in enumerate(shim_tiles):
            col, row = int(t["col"]), int(t["row"])
            base = aie_req_count + i * 4
            sta_regs = (values[base], values[base+1], values[base+2], values[base+3])
            out[(col, row)] = shim_states_tuple_from_status_regs(sta_regs)

    return out


def _scan_dmastatus_fake(
    aie_tiles: List[dict],
    shim_tiles: List[dict] | None = None,
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    from aiedbg.dma_status import fake_dmastatus_scan, fake_shim_dmastatus_scan
    out = fake_dmastatus_scan(aie_tiles)
    if shim_tiles:
        out.update(fake_shim_dmastatus_scan(shim_tiles))
    return out


# ── Core status helpers ──────────────────────────────────────────────────

def _summary_line(states: Dict[Tuple[int, int], str]) -> str:
    counts: Dict[str, int] = {}
    for st in states.values():
        counts[st] = counts.get(st, 0) + 1
    order = ["enabled", "done", "disabled", "stalled", "error_halt", "debug_halt", "reset"]
    parts = []
    for key in order:
        if key in counts:
            parts.append(f"{key}:{counts[key]}")
    # Include any unexpected states
    for key, val in sorted(counts.items()):
        if key not in order:
            parts.append(f"{key}:{val}")
    return "  ".join(parts)


# ── Scanning ─────────────────────────────────────────────────────────────

def _scan_once_baremetal(
    host: str,
    port: int,
    aie_tiles: List[dict],
    core_status_offset: int = CORE_STATUS_OFFSET,
) -> Dict[Tuple[int, int], str]:
    reqs = [(int(t["col"]), int(t["row"]), core_status_offset) for t in aie_tiles]
    timeout = max(120.0, 0.25 * len(reqs) + 10.0)
    values = read_regs_sequence(host, port, reqs, timeout=timeout)
    out: Dict[Tuple[int, int], str] = {}
    for tile, reg in zip(aie_tiles, values):
        out[(int(tile["col"]), int(tile["row"]))] = summarize_core_status(reg)
    return out


def _scan_once_xsdb(
    backend: object,
    aie_tiles: List[dict],
    core_status_offset: int = CORE_STATUS_OFFSET,
) -> Dict[Tuple[int, int], str]:
    reqs = [(int(t["col"]), int(t["row"]), core_status_offset) for t in aie_tiles]
    values = backend.read_regs_sequence(reqs)  # type: ignore[attr-defined]
    out: Dict[Tuple[int, int], str] = {}
    for tile, reg in zip(aie_tiles, values):
        out[(int(tile["col"]), int(tile["row"]))] = summarize_core_status(reg)
    return out


def _scan_dma_xsdb(
    backend: object,
    aie_tiles: List[dict],
    shim_tiles: List[dict] | None = None,
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    from aiedbg.dma_status import (
        MEM_EVENT_STATUS_OFFSETS,
        SHIM_EVENT_STATUS_OFFSETS,
        shim_states_tuple_from_events,
        states_tuple_from_events,
    )

    reqs: List[Tuple[int, int, int]] = []
    for t in aie_tiles:
        col, row = int(t["col"]), int(t["row"])
        for off in MEM_EVENT_STATUS_OFFSETS:
            reqs.append((col, row, off))
    aie_req_count = len(reqs)

    if shim_tiles:
        for t in shim_tiles:
            col, row = int(t["col"]), int(t["row"])
            for off in SHIM_EVENT_STATUS_OFFSETS:
                reqs.append((col, row, off))

    values = backend.read_regs_sequence(reqs)  # type: ignore[attr-defined]

    out: Dict[Tuple[int, int], Tuple[str, str, str, str]] = {}
    for i, t in enumerate(aie_tiles):
        col, row = int(t["col"]), int(t["row"])
        event_regs = (values[i*4], values[i*4+1], values[i*4+2], values[i*4+3])
        out[(col, row)] = states_tuple_from_events(event_regs)

    if shim_tiles:
        for i, t in enumerate(shim_tiles):
            col, row = int(t["col"]), int(t["row"])
            base = aie_req_count + i * 4
            event_regs = (values[base], values[base+1], values[base+2], values[base+3])
            out[(col, row)] = shim_states_tuple_from_events(event_regs)

    return out


def _scan_dma_baremetal(
    host: str,
    port: int,
    aie_tiles: List[dict],
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    """Scan DMA status for all AIE tiles using baremetal TCP backend."""
    from aiedbg.dma_status import MEM_EVENT_STATUS_OFFSETS, states_tuple_from_events

    reqs: List[Tuple[int, int, int]] = []
    for t in aie_tiles:
        col, row = int(t["col"]), int(t["row"])
        for off in MEM_EVENT_STATUS_OFFSETS:
            reqs.append((col, row, off))

    timeout = max(120.0, 1.0 * len(reqs) + 10.0)
    values = read_regs_sequence(host, port, reqs, timeout=timeout)

    out: Dict[Tuple[int, int], Tuple[str, str, str, str]] = {}
    for i, t in enumerate(aie_tiles):
        col, row = int(t["col"]), int(t["row"])
        event_regs = (values[i*4], values[i*4+1], values[i*4+2], values[i*4+3])
        out[(col, row)] = states_tuple_from_events(event_regs)
    return out


# ── Endpoint resolution (mirrors __main__._resolve_endpoint) ─────────

def _parse_xsdb_target(target: str) -> Tuple[str, int]:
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


def _resolve_endpoint(target: str | None) -> Tuple[str, str, int, str | None]:
    """Return ``(scheme, host, port, device_type)``."""
    if target:
        target = target.strip()
        if target.lower().startswith("xsdb://"):
            host, port = _parse_xsdb_target(target)
            return "xsdb", host, port, None
        host, port = parse_baremetal_target(target)
        return "baremetal", host, port, None

    # Check for proxy environment variables (like aiedbg does)
    proxy_host = os.environ.get('AIEDBG_PROXY_HOST')
    if proxy_host:
        port = int(os.environ.get('AIEDBG_PROXY_PORT', '15555'))
        print(f"Using proxy: {proxy_host}:{port}")
        return "baremetal", proxy_host, port, None

    # Auto-discovery: try to find active board and setup proxy connection
    try:
        from aiedbg.__main__ import _auto_discover_board
        device_type, farm_host, proxy_port = _auto_discover_board()
        print(f"Auto-discovered active board: {farm_host}:{proxy_port}")
        return "baremetal", farm_host, proxy_port, device_type
    except Exception as e:
        print(f"Auto-discovery failed: {e}", file=sys.stderr)

    raise ValueError(
        "no target specified — use -t / --target, set AIEDBG_TARGET env var, or run aiedbg-setup to configure proxy"
    )


# ── Legend ───────────────────────────────────────────────────────────────

def _legend() -> str:
    parts: List[str] = []
    for state, (short, _ansi) in _STATE_STYLE.items():
        parts.append(f"{short}={state}")
    return "Legend: " + "  ".join(parts)


# ── Main ─────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        prog="aieshow",
        description="Real-time AIE tile status grid (ANSI terminal).",
        epilog="""
Display Modes:
  cores                                  Core status visualization (default)
  dmaevent                               DMA channel status from event registers
  dmastatus                              DMA channel status from status registers

Examples:
  aieshow                                # Default core status visualization
  aieshow -d vek385 -t xsdb://HOST       # VEK385 via XSDB with enhanced features
  aieshow dmaevent -t baremetal://HOST   # DMA event status visualization
  aieshow dmastatus -d vek385 -i 2       # DMA status registers, 2s refresh

Connection:
  Use -t to specify target, or set AIEDBG_TARGET environment variable
  Use AIEDBG_PROXY_HOST/AIEDBG_PROXY_PORT for proxy connections
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default="cores",
        choices=["cores", "dmaevent", "dmastatus"],
        help="display mode: cores (default), dmaevent, or dmastatus",
    )
    parser.add_argument(
        "-t", "--target",
        default=None,
        help="xsdb://HOST[:PORT] or baremetal://HOST[:PORT] (or AIEDBG_TARGET env)",
    )
    _device_choices = sorted(DEVICE_CONFIGS)
    parser.add_argument(
        "-d",
        "--device",
        dest="device_type",
        default=None,  # Device type auto-detected from board name or user can specify
        choices=_device_choices,
        help=f"device type (choices: {', '.join(_device_choices)}; auto-detected from board name if not specified)",
    )
    parser.add_argument(
        "--device-type",
        dest="device_type",
        default=argparse.SUPPRESS,
        choices=_device_choices,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "-i", "--interval",
        type=float,
        default=5.0,
        help="refresh interval in seconds (default: 5)",
    )
    args = parser.parse_args()

    target = args.target or os.environ.get("AIEDBG_TARGET")

    try:
        scheme, host, port, discovered_device_type = _resolve_endpoint(target)
        # Set device_type from auto-discovery if not already specified
        if not args.device_type and discovered_device_type:
            args.device_type = discovered_device_type
    except ValueError as e:
        print(f"aieshow: {e}", file=sys.stderr)
        return 2

    # Validate device type is set
    if not args.device_type:
        print("aieshow: device type not specified and auto-discovery failed. Use -d/--device flag.", file=sys.stderr)
        return 2

    # ── Connect + enumerate tiles ────────────────────────────────────
    xsdb_be = None
    if scheme == "xsdb":
        from aiedbg.xsdb_backend import XsdbBackend, XsdbError

        try:
            xsdb_be = XsdbBackend(host, port, device_type=args.device_type)
        except (XsdbError, ValueError) as e:
            print(f"aieshow: {e}", file=sys.stderr)
            return 1
        info = xsdb_be.get_device_info()
    else:
        try:
            info = get_device_info(host, port)
        except (OSError, ConnectionError) as e:
            print(f"aieshow: {e}", file=sys.stderr)
            return 1

    # Override grid dimensions from device config (the -d flag is authoritative)
    cfg = DEVICE_CONFIGS[args.device_type]
    info = DeviceInfo(num_rows=cfg["rows"], num_cols=cfg["cols"], backend_id=info.backend_id)

    tiles = enumerate_tiles(info.num_cols, info.num_rows)
    aie_tiles = [t for t in tiles if t["kind"] == "aie"]
    shim_tiles = [t for t in tiles if t["kind"] == "shim"]

    if not aie_tiles:
        print("aieshow: no AIE tiles found", file=sys.stderr)
        return 1

    # Header
    if scheme == "xsdb":
        target_label = f"xsdb://{host}:{port}"
    else:
        target_label = f"baremetal://{host}:{port}"

    is_dmaevent = args.mode == "dmaevent"
    is_dmastatus = args.mode == "dmastatus"

    if is_dmaevent:
        header = (
            f"AIE DMA Event Status \u2014 {target_label} ({args.device_type})"
            f"   [refresh: {args.interval}s]  Ctrl-C to exit"
        )
        legend = _dma_legend()
    elif is_dmastatus:
        header = (
            f"AIE DMA Register Status \u2014 {target_label} ({args.device_type})"
            f"   [refresh: {args.interval}s]  Ctrl-C to exit"
        )
        legend = _dmastatus_legend()
    else:
        cs_offset = get_core_status_offset(args.device_type)
        header = (
            f"AIE Core Status \u2014 {target_label} ({args.device_type})"
            f"   [refresh: {args.interval}s]  Ctrl-C to exit"
        )
        legend = _legend()

    # ── Signal handling: clean exit on Ctrl-C ────────────────────────
    _running = True

    def _sigint_handler(signum: int, frame: object) -> None:
        nonlocal _running
        _running = False

    signal.signal(signal.SIGINT, _sigint_handler)

    # Hide cursor
    sys.stdout.write("\033[?25l")
    # Clear screen once
    sys.stdout.write("\033[2J")
    sys.stdout.flush()

    try:
        while _running:
            # Scan
            try:
                if is_dmaevent:
                    if xsdb_be is not None:
                        dma_states = _scan_dma_xsdb(xsdb_be, aie_tiles, shim_tiles)
                    else:
                        dma_states = _scan_dma_fake(aie_tiles, shim_tiles)
                elif is_dmastatus:
                    if xsdb_be is not None:
                        dma_states = _scan_dmastatus_xsdb(xsdb_be, aie_tiles, shim_tiles)
                    else:
                        dma_states = _scan_dmastatus_fake(aie_tiles, shim_tiles)
                elif xsdb_be is not None:
                    states = _scan_once_xsdb(xsdb_be, aie_tiles, cs_offset)
                else:
                    states = _scan_once_baremetal(host, port, aie_tiles, cs_offset)
            except (OSError, ConnectionError, Exception) as e:
                # Move cursor home, show error, keep trying
                sys.stdout.write("\033[H")
                sys.stdout.write(f"\033[2K\033[31mScan error: {e}{_RESET}\n")
                sys.stdout.flush()
                time.sleep(args.interval)
                continue

            # Render
            if is_dmaevent:
                grid = _render_dma_grid(dma_states, info.num_cols, info.num_rows)
            elif is_dmastatus:
                grid = _render_dmastatus_grid(dma_states, info.num_cols, info.num_rows)
            else:
                grid = _render_grid(states, info.num_cols, info.num_rows)
                summary = _summary_line(states)

            # Cursor home, clear entire screen, then redraw
            sys.stdout.write("\033[H\033[2J")
            sys.stdout.write(f"{header}\n")
            sys.stdout.write("\n")
            for line in grid.split("\n"):
                sys.stdout.write(f"{line}\n")
            sys.stdout.write("\n")
            if not (is_dmaevent or is_dmastatus):
                sys.stdout.write(f"{summary}\n")
                sys.stdout.write("\n")
            sys.stdout.write(f"{legend}\n")
            sys.stdout.flush()

            time.sleep(args.interval)
    finally:
        # Show cursor, clear screen
        sys.stdout.write("\033[?25h")
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
        if xsdb_be is not None:
            xsdb_be.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
