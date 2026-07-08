"""MCP server exposing aiedbg's debug API as tools for AI agents.

This module is a thin wrapper around :mod:`aiedbg.api` — each
``@mcp.tool()`` calls into ``api.*`` and converts the result for MCP clients.

Requires optional dependencies: ``pip install aiedbg[mcp]``

Usage::

    aiedbg-mcp              # via console script
    python3 -m aiedbg.mcp_server   # direct invocation
"""

from __future__ import annotations

from typing import Any, Dict, Optional

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as e:
    raise ImportError(
        "aiedbg MCP server requires the 'mcp' package. "
        "Install with: pip install aiedbg[mcp]"
    ) from e

from aiedbg import api

mcp = FastMCP("aiedbg")


# ---------------------------------------------------------------------------
# Device info / geometry
# ---------------------------------------------------------------------------


@mcp.tool()
def tile_list(
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Get AIE device geometry and tile layout.

    Returns tile grid dimensions and the type (shim/aie/memtile) of each tile.
    """
    try:
        return api.tile_list(
            target=target, host=host, port=port, device_type=device_type,
        ).to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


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
    return api.device_status(
        target=target, host=host, port=port, device_type=device_type,
    ).to_dict()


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

    Returns each tile's core state (reset, enabled, done, stalled, etc.)
    and the raw core_status register value.
    """
    try:
        return api.scan_cores(
            target=target, host=host, port=port, device_type=device_type,
        ).to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


@mcp.tool()
def scan_dma(
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Scan DMA channel status across all AIE tiles.

    Returns per-tile DMA channel states decoded from event status registers.
    """
    try:
        return api.scan_dma(
            target=target, host=host, port=port, device_type=device_type,
        ).to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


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
    """
    try:
        return api.reg_read(
            col=col, row=row, addr=addr,
            target=target, host=host, port=port, device_type=device_type,
        ).to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


@mcp.tool()
def reg_write(
    col: int,
    row: int,
    addr: int,
    value: int,
    target: Optional[str] = None,
    host: Optional[str] = None,
    port: int = 5555,
    device_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Write a 32-bit AIE tile register and read back the new value."""
    try:
        return api.reg_write(
            col=col, row=row, addr=addr, value=value,
            target=target, host=host, port=port, device_type=device_type,
        ).to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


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
    """Read consecutive 32-bit words from AIE tile memory."""
    try:
        return api.mem_read(
            col=col, row=row, addr=addr, nwords=nwords,
            target=target, host=host, port=port, device_type=device_type,
        ).to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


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
    """
    try:
        return api.reg_lookup(
            device_type=device_type, scope=scope, register=register,
        ).to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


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

    Requires optional dependencies: pip install aiedbg[mcp]
    """
    try:
        result = api.capture_grid_screenshot(
            ansi_text, output_path, cols=cols, rows=rows,
        )
        return result.to_dict()
    except api.AiedbgError as e:
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point for the aiedbg MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
