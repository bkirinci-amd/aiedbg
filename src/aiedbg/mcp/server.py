"""MCP server exposing aiedbg's debug API as tools for AI agents.

This module is a thin wrapper around :mod:`aiedbg.api` — each
``@mcp.tool()`` calls into ``api.*`` and converts the result for MCP clients.

The ``mcp`` dependency ships with the base install on Python 3.10+.

Usage::

    aiedbg-mcp              # via console script
    python3 -m aiedbg.mcp.server   # direct invocation
"""

from __future__ import annotations


# Runnable both as `python3 -m aiedbg.<pkg>.<mod>` (or the console script)
# and as a plain script path; see _bootstrap.py. No-op when imported.
if not __package__:
    import _bootstrap  # noqa: F401

from typing import Any, Dict, Optional

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as e:
    # 'mcp' is a base dependency, so reaching here means the environment does not
    # satisfy it: either Python < 3.10 (the SDK publishes no such release, so the
    # pyproject marker skips it) or an mcp 2.x install, which moved FastMCP.
    raise ImportError(
        "aiedbg MCP server needs the 'mcp' package (1.x) on Python 3.10+. "
        "Reinstall aiedbg on a 3.10+ interpreter, or pin: pip install 'mcp<2'"
    ) from e

from aiedbg import api

mcp = FastMCP(
    "aiedbg",
    instructions="""aiedbg is a debugging toolkit for AMD AIE (AI Engine) hardware.

## Debugging Workflow
1. Start with `device_status` to check if the board is reachable.
2. Use `tile_list` to get the device geometry (which tiles exist).
3. Use `scan_cores` to survey all AIE tile core states (reset/enabled/done/stalled/error).
4. Use `scan_dma` to check DMA channel status if data movement issues are suspected.
5. Use `reg_read` to inspect specific registers — use named registers on VEK385/PAL
   (e.g. "corestatus", "eventstatus0") or hex addresses on any device (e.g. "0x32004").
6. Use `reg_lookup` (offline, no connection needed) to find register names by fuzzy search.
7. Use `mem_read` to inspect tile memory contents.
8. Use callstack tools (require --work-dir with debug artifacts) for deep debugging.

## Board Setup & Connection
To connect to a board, the debug server must be running. The workflow is:
1. Call `discover_boards` to find available boards (status "ok" = free).
2. Call `reserve_board("vek280-4")` to reserve the board via systest.
   The reservation is held in the background until `release_board()`.
3. Call `deploy_board("vek280-4")` or `setup_debug("vek280-4")`.
   These validate SSH, then run the deploy directly (may take minutes).
4. Use `device_status` to verify the connection is live.
5. Debug with scan_cores, reg_read, callstack, etc.
6. Call `release_board()` when done — powers off and releases the board.

If SSH keys are not configured, the tools return step-by-step instructions
for the user to set up SSH key auth.

Most tools accept `target`, `host`, and `port` parameters. You can also set environment
variables: `AIEDBG_PROXY_HOST`, `AIEDBG_PROXY_PORT`, or `AIEDBG_TARGET`.
If none are set, the server auto-discovers boards via cluster-ping.

## Supported Devices
- **VCK190** (AIE Gen1): 50×9 tiles, hex register addresses only
- **VEK280** (AIE Gen2): 38×11 tiles, hex register addresses only
- **VEK385** (AIE Gen2): 38×7 tiles, named registers + event decoding
- **PAL** (AIE Gen2): 12×7 tiles, named registers + event decoding

## Core States
When reading `scan_cores` results, the states mean:
- **reset**: core is in reset (normal post-execution state, core_status_reg=2)
- **enabled**: core is running
- **done**: core completed execution
- **stalled**: core is stalled (potential issue)
- **error_halt**: core hit an error (investigate with reg_read/callstack)
- **debug_halt**: core halted for debugging
- **disabled**: core is disabled
""",
)


def _safe_call(fn, *args, **kwargs) -> Dict[str, Any]:
    """Call an API function, catching all exceptions into error dicts."""
    try:
        result = fn(*args, **kwargs)
        return result.to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": f"unexpected error: {e}"}


# ---------------------------------------------------------------------------
# Device info / health
# ---------------------------------------------------------------------------


@mcp.tool()
def device_status(
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Health check: probe the device and report if it is alive.

    Returns device geometry, backend type, and connection latency.
    Never fails for 'device down' — returns alive=False instead.
    """
    try:
        return api.device_status(
            target=target, host=host, port=port, device_type=device_type,
        ).to_dict()
    except Exception as e:
        return {"alive": False, "error": str(e)}


@mcp.tool()
def tile_list(
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Get AIE device geometry and tile layout.

    Returns the tile grid dimensions (num_rows, num_cols) and the type of
    each tile (shim, aie, or memtile). Use this first to understand the
    device layout before reading specific tiles.

    Device types: vck190 (50×9), vek280 (38×11), vek385 (38×7), pal (12×7).
    """
    return _safe_call(
        api.tile_list, target=target, host=host, port=port, device_type=device_type,
    )


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------


@mcp.tool()
def scan_cores(
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Survey core status across all AIE tiles.

    Returns each tile's core state and raw core_status register value.
    States: reset (normal post-run), enabled (running), done (completed),
    stalled (potential issue), error_halt (error — investigate further),
    debug_halt, disabled.

    A healthy post-execution board typically shows all cores in 'reset'
    state (core_status_reg=2). Cores stuck in 'enabled' or 'stalled'
    may indicate hangs. Use reg_read with named registers on VEK385/PAL
    for deeper investigation.
    """
    return _safe_call(
        api.scan_cores, target=target, host=host, port=port, device_type=device_type,
    )


@mcp.tool()
def scan_dma(
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Scan DMA channel status across all AIE tiles.

    Returns per-tile DMA channel states (S2MM_0, S2MM_1, MM2S_0, MM2S_1)
    decoded from memory-module event status registers. Each channel reports
    its state (idle/started/done/error/stalled) and active events.

    Use this when data movement issues are suspected — stalled or error
    states on DMA channels indicate transfer problems.
    """
    return _safe_call(
        api.scan_dma, target=target, host=host, port=port, device_type=device_type,
    )


# ---------------------------------------------------------------------------
# Register access
# ---------------------------------------------------------------------------


@mcp.tool()
def reg_read(
    col: int,
    row: int,
    addr: str,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Read a single 32-bit AIE tile register.

    ``addr`` may be a hex string (e.g. "0x32004") or a named register
    (e.g. "corestatus", "eventstatus0") on devices that support named
    registers (VEK385, PAL).

    On VEK385/PAL, event status registers are automatically decoded to
    show which hardware events are active (e.g. DMA_S2MM_0_finished_burst).
    Use reg_lookup to discover available register names.

    Common registers:
    - corestatus (0x38004 on VEK385): core state flags
    - eventstatus0-3: active hardware events
    - corecontrol: core control register
    """
    return _safe_call(
        api.reg_read, col=col, row=row, addr=addr,
        target=target, host=host, port=port, device_type=device_type,
    )


@mcp.tool()
def reg_write(
    col: int,
    row: int,
    addr: str,
    value: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Write a 32-bit AIE tile register and read back the new value.

    ``addr`` may be a hex string (e.g. "0x32000") or a named register
    (e.g. "corecontrol") on VEK385/PAL devices. The written value is
    read back to confirm the write succeeded.
    """
    return _safe_call(
        api.reg_write, col=col, row=row, addr=addr, value=value,
        target=target, host=host, port=port, device_type=device_type,
    )


@mcp.tool()
def reg_read_mmio(
    mmio_addr: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Read a register via full 64-bit MMIO address.

    The MMIO address (e.g. 0x20000332004) is automatically decomposed
    into tile coordinates (col, row) and register offset. Use this when
    you have a raw MMIO address from hardware documentation or logs.
    """
    return _safe_call(
        api.reg_read_mmio, mmio_addr=mmio_addr,
        target=target, host=host, port=port, device_type=device_type,
    )


@mcp.tool()
def reg_write_mmio(
    mmio_addr: int,
    value: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Write a register via full 64-bit MMIO address and read back.

    The MMIO address is automatically decomposed into tile coordinates.
    """
    return _safe_call(
        api.reg_write_mmio, mmio_addr=mmio_addr, value=value,
        target=target, host=host, port=port, device_type=device_type,
    )


@mcp.tool()
def mem_read(
    col: int,
    row: int,
    addr: int,
    nwords: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Read consecutive 32-bit words from AIE tile memory.

    Reads up to 256 words per request. Returns both raw integer values
    and hex-formatted strings. Use this to inspect data buffers, stack
    contents, or program memory in a specific tile.
    """
    return _safe_call(
        api.mem_read, col=col, row=row, addr=addr, nwords=nwords,
        target=target, host=host, port=port, device_type=device_type,
    )


# ---------------------------------------------------------------------------
# Register lookup (offline)
# ---------------------------------------------------------------------------


@mcp.tool()
def reg_lookup(
    device_type: str,
    scope: str,
    register: str,
) -> Dict[str, Any]:
    """Offline named register lookup — find registers by fuzzy name.

    No connection required. Use scope="core", "mem", or "tile" and
    a partial register name (e.g. register="event").
    Supported on VEK385 and PAL devices only.

    Examples:
    - reg_lookup("vek385", "core", "status") → finds core_status, debug_status, etc.
    - reg_lookup("vek385", "mem", "dma") → finds DMA-related memory module registers
    - reg_lookup("pal", "core", "event") → finds event status registers
    """
    return _safe_call(
        api.reg_lookup, device_type=device_type, scope=scope, register=register,
    )


# ---------------------------------------------------------------------------
# Callstack (requires work-dir with debug artifacts)
# ---------------------------------------------------------------------------


@mcp.tool()
def callstack_show(
    col: int,
    row: int,
    work_dir: str,
    target: Optional[str] = None,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Get GDB-style call stack for an AIE tile.

    Requires work_dir pointing to a directory containing debug artifacts
    at aie/<col>_<row>/Release/<col>_<row>.txt (produced by the AIE compiler).
    Also requires a live hardware connection for register reads.

    Returns stack frames with function names, addresses, source locations,
    and function arguments.
    """
    return _safe_call(
        api.callstack_show, col=col, row=row, work_dir=work_dir,
        target=target, device_type=device_type,
    )


@mcp.tool()
def callstack_host(
    work_dir: str,
) -> Dict[str, Any]:
    """Analyse host ARM CPU processes related to AIE workloads.

    Lists processes whose working directory matches work_dir or whose
    command line contains AIE-related keywords. Useful for checking if
    the host-side application is still running.
    """
    return _safe_call(api.callstack_host, work_dir=work_dir)


@mcp.tool()
def callstack_tiles(
    work_dir: str,
) -> Dict[str, Any]:
    """List tiles that have debug artifacts in the work directory.

    Scans work_dir/aie/*/Release/*.txt for available debug artifacts.
    Use this to discover which tiles can be analysed with callstack_show,
    callstack_layers, or callstack_stream.
    """
    return _safe_call(api.callstack_tiles, work_dir=work_dir)


@mcp.tool()
def callstack_layers(
    col: int,
    row: int,
    work_dir: str,
    target: Optional[str] = None,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Complete L4-to-L1 hierarchical analysis for an AIE tile.

    Returns four layers of analysis:
    - L4 (Computation Semantic): PC, SP, function context, source location
    - L3 (Computation Unit): vector/core utilization, memory banks
    - L2 (Scheduling Logic): DMA channels, locks, stream FIFOs
    - L1 (Physical): raw hardware status registers

    Requires both debug artifacts (work_dir) and a live hardware connection.
    """
    return _safe_call(
        api.callstack_layers, col=col, row=row, work_dir=work_dir,
        target=target, device_type=device_type,
    )


@mcp.tool()
def callstack_stream(
    col: int,
    row: int,
    work_dir: str,
    target: Optional[str] = None,
    device_type: Optional[str] = None,
    enhanced: bool = False,
) -> Dict[str, Any]:
    """Stream-aware callstack with bottleneck analysis for an AIE tile.

    Reconstructs the call stack with stream connection context, showing
    data flow paths and potential bottlenecks. Set enhanced=True for
    function arguments and local variables.

    Requires both debug artifacts (work_dir) and a live hardware connection.
    """
    return _safe_call(
        api.callstack_stream, col=col, row=row, work_dir=work_dir,
        target=target, device_type=device_type, enhanced=enhanced,
    )


# ---------------------------------------------------------------------------
# Board discovery and deployment
# ---------------------------------------------------------------------------


@mcp.tool()
def discover_boards(
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Discover available AIE boards on the farm.

    Scans all device types (or a specific one) via cluster-ping and reports
    which boards exist, their farm hosts, statuses, and whether the proxy
    port (15555) is reachable for debugging.

    No connection parameters needed — this queries the farm infrastructure.
    Use the results to identify a board for deploy_board or setup_debug.
    """
    return _safe_call(api.discover_boards, device_type=device_type)


@mcp.tool()
def deploy_board(
    board: Optional[str] = None,
    host: Optional[str] = None,
    boot_bin: Optional[str] = None,
    customer_elf: Optional[str] = None,
    com0_seconds: float = 20.0,
) -> Dict[str, Any]:
    """Deploy debug server to an AIE board.

    Either ``board`` (e.g. "vek280-4") or ``host`` (SSH farm host) is required.
    Optionally provide ``boot_bin`` and ``customer_elf`` to deploy a customer
    application before attaching the debug server.

    After successful deployment, the board's debug server will be accessible
    via the proxy at farm_host:15555. Use device_status to verify.

    This operation may take several minutes. The deployment process:
    1. Resolves the farm host for the board
    2. Deploys BOOT.BIN + ELF to the board via JTAG
    3. Starts the debug server
    4. Returns connection details
    """
    return _safe_call(
        api.deploy_board, board=board, host=host,
        boot_bin=boot_bin, customer_elf=customer_elf,
        com0_seconds=com0_seconds,
    )


@mcp.tool()
def setup_debug(
    board: Optional[str] = None,
    host: Optional[str] = None,
) -> Dict[str, Any]:
    """Full debug setup: proxy + debug server deployment.

    Equivalent to running ``aiedbg-setup --board <board>``. Performs:
    1. Resolves farm host via cluster-ping
    2. Sets up COM0 console monitoring
    3. Builds and starts TCP proxy on farm host (port 15555)
    4. Deploys debug server to the board

    After success, the board is ready for all aiedbg debugging tools.
    Use device_status to verify the connection is live.

    This operation may take several minutes.
    """
    return _safe_call(api.setup_debug, board=board, host=host)


# ---------------------------------------------------------------------------
# Board reservation (persistent systest session)
# ---------------------------------------------------------------------------


@mcp.tool()
def reserve_board(
    board: str,
    timeout: float = 120.0,
) -> Dict[str, Any]:
    """Reserve an AIE board via systest. Keeps the reservation alive in background.

    Runs ``/proj/systest/bin/systest <board>`` as a persistent background
    process. The reservation stays active until ``release_board`` is called
    or the MCP server exits.

    Only one board can be reserved at a time. Call ``reservation_status``
    to check if a reservation is already active.

    Typical workflow:
    1. ``discover_boards()`` → find a board with status "ok"
    2. ``reserve_board("vek280-4")`` → waits for Systest# prompt
    3. ``deploy_board("vek280-4")`` → pre-check SSH + get deploy command
    4. Run deploy command via Bash
    5. Debug with scan_cores, reg_read, etc.
    6. ``release_board()`` → sends 'exit' to systest, powers off board
    """
    return _safe_call(api.reserve_board, board=board, timeout=timeout)


@mcp.tool()
def reservation_status() -> Dict[str, Any]:
    """Check the current board reservation status.

    Returns whether a reservation is active, which board, the farm host,
    the systest process PID, and recent log output.
    """
    return _safe_call(api.reservation_status)


@mcp.tool()
def release_board() -> Dict[str, Any]:
    """Release the current board reservation.

    Sends 'exit' to the systest process, which powers off the board
    and releases the reservation. The process is then terminated.
    """
    return _safe_call(api.release_board)




# ---------------------------------------------------------------------------
# Screenshot
# ---------------------------------------------------------------------------


@mcp.tool()
def capture_screenshot(
    ansi_text: str,
    output_path: str,
    cols: int = 120,
    rows: int = 40,
) -> Dict[str, Any]:
    """Render ANSI terminal text (e.g. aieshow grid output) to a PNG screenshot.

    Accepts ANSI-colored text (with escape codes for colors) and renders
    it to a PNG image file. Useful for capturing aieshow core/DMA status
    grids as images for reports or documentation.
    """
    return _safe_call(
        api.capture_grid_screenshot, ansi_text, output_path, cols=cols, rows=rows,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point for the aiedbg MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
