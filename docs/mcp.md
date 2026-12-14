# aiedbg MCP Server

MCP (Model Context Protocol) server that exposes aiedbg's AIE hardware debugging capabilities as tools for AI agents (Claude Code, Cursor, etc.).

## Quick Start

```bash
# The MCP dependencies ship with the base install
pip install -e .

# Run the server
aiedbg-mcp
```

### Claude Code Integration

Add to your project's `.mcp.json`:

```json
{
  "mcpServers": {
    "aiedbg": {
      "command": "aiedbg-mcp",
      "args": [],
      "env": {
        "AIEDBG_NO_TIMEOUT": "1"
      }
    }
  }
}
```

Or use the full path if `aiedbg-mcp` isn't on PATH:

```json
{
  "command": "python3",
  "args": ["-m", "aiedbg.mcp.server"]
}
```

## Architecture

```
┌─────────────────┐     ┌──────────────┐     ┌─────────────────┐
│  Claude Code /  │────▶│  MCP Server  │────▶│  aiedbg API     │
│  AI Agent       │◀────│  (FastMCP)   │◀────│  (api.py)       │
└─────────────────┘     └──────────────┘     └────────┬────────┘
                                                       │
                                              ┌────────┴────────┐
                                              │                 │
                                     ┌────────▼──┐    ┌────────▼──┐
                                     │ Baremetal  │    │   XSDB    │
                                     │ TCP Client │    │  Backend  │
                                     └─────┬──────┘    └─────┬─────┘
                                           │                  │
                                     ┌─────▼──────────────────▼─────┐
                                     │    AIE Hardware (VEK280,     │
                                     │    VEK385, VCK190, PAL)     │
                                     └─────────────────────────────┘
```

The MCP server (`aiedbg/mcp/server.py`) is a thin wrapper around the public Python API (`aiedbg/api.py`). The API provides:

- **Typed dataclass returns** with `to_dict()` for JSON serialization
- **Exception hierarchy** (`AiedbgError` base with `ConnectionFailedError`, `DeviceNotFoundError`, `RegisterNotFoundError`, `ProtocolError`, `TimeoutError`)
- **`ConnectionManager`** that wraps both TCP and XSDB backends behind one interface
- **Auto-discovery** of boards via cluster-ping

## MCP Tools (22)

### Board Management

| Tool | Description |
|------|-------------|
| `discover_boards` | Scan the farm for available AIE boards via cluster-ping. Reports board names, farm hosts, status, and proxy reachability. No connection needed. |
| `reserve_board` | Reserve a board via systest. Holds the reservation in the background until `release_board` is called. Only one board at a time. |
| `reservation_status` | Check if a board reservation is currently active. Returns board name, farm host, PID, and recent log. |
| `release_board` | Release the current reservation. Sends `exit` to systest, powers off the board. |
| `deploy_board` | Deploy debug server (and optionally BOOT.BIN + customer ELF) to a board. Runs `aiedbg-deploy` internally. |
| `setup_debug` | Full debug setup: proxy + COM0 + debug server. Runs `aiedbg-setup` internally. |

### Device Status

| Tool | Description |
|------|-------------|
| `device_status` | Health check — probe the device and report alive/dead, geometry, backend, latency. Never raises for "device down". |
| `tile_list` | Get device geometry and tile layout (shim/aie/memtile for each tile). |

### Core & DMA Scanning

| Tool | Description |
|------|-------------|
| `scan_cores` | Survey core status across all AIE tiles. Returns state per tile: reset, enabled, done, stalled, error_halt, debug_halt, disabled. |
| `scan_dma` | Scan DMA channel status (S2MM/MM2S) from event status registers. Reports idle/started/done/error/stalled per channel. |

### Register & Memory Access

| Tool | Description |
|------|-------------|
| `reg_read` | Read a 32-bit tile register. Accepts hex address (`"0x32004"`) or named register (`"corestatus"`, `"eventstatus0"`) on VEK385/PAL. Includes event decoding. |
| `reg_write` | Write a 32-bit tile register and read back. Accepts hex or named addresses. |
| `reg_read_mmio` | Read via full 64-bit MMIO address (auto-decomposes to col/row/offset). |
| `reg_write_mmio` | Write via full 64-bit MMIO address. |
| `reg_lookup` | Offline fuzzy register name search. No connection needed. Supported on VEK385 and PAL. |
| `mem_read` | Read consecutive 32-bit words from tile memory (up to 256 words). |

### Callstack Debugging

| Tool | Description |
|------|-------------|
| `callstack_show` | GDB-style call stack for an AIE tile. Requires `work_dir` with debug artifacts. |
| `callstack_host` | Host ARM CPU process analysis. Lists AIE-related processes. |
| `callstack_tiles` | List tiles that have debug artifacts in the work directory. |
| `callstack_layers` | L4→L1 hierarchical analysis: computation semantics, unit, scheduling logic, physical hardware. |
| `callstack_stream` | Stream-aware callstack with bottleneck analysis and data flow paths. |

### Visualization

| Tool | Description |
|------|-------------|
| `capture_screenshot` | Render ANSI terminal text (e.g. aieshow grid output) to a PNG image. Handles bare brackets, `\033[`, and real ESC bytes. |

## Typical Debugging Workflow

```
1. discover_boards(device_type="vek280") → Find available boards
2. reserve_board("vek280-4")             → Reserve via systest (background)
3. deploy_board("vek280-4",              → Deploy firmware + debug server
     boot_bin="...", customer_elf="...")
4. device_status(host=..., port=15555)   → Verify connection
5. tile_list(device_type="vek280")       → Get device geometry
6. scan_cores(device_type="vek280")      → Survey all core states
7. scan_dma(device_type="vek280")        → Check DMA channels
8. reg_read(col=0, row=3,                → Read specific registers
     addr="corestatus", device_type="vek385")
9. callstack_show(col=0, row=3,          → Deep debugging
     work_dir="/path/to/artifacts")
10. release_board()                       → Done — power off, release
```

## Supported Devices

| Device | Tiles | Named Registers | Event Decoding |
|--------|-------|----------------|----------------|
| VCK190 (AIE Gen1) | 50×9 | No (hex only) | No |
| VEK280 (AIE Gen2) | 38×11 | No (hex only) | No |
| VEK385 (AIE Gen2) | 38×7 | Yes | Yes |
| PAL (AIE Gen2) | 12×7 | Yes | Yes |

### Named Register Examples (VEK385/PAL)

```python
# Read by name instead of hex address
reg_read(col=0, row=3, addr="corestatus", device_type="vek385")
reg_read(col=0, row=3, addr="eventstatus0", device_type="vek385")

# Fuzzy search for registers (offline, no hardware needed)
reg_lookup(device_type="vek385", scope="core", register="event")
reg_lookup(device_type="vek385", scope="mem", register="dma")
```

## Connection Methods

### Environment Variables

```bash
# Proxy connection (most common)
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555

# Direct target
export AIEDBG_TARGET=baremetal://10.10.70.10:5555
export AIEDBG_TARGET=xsdb://10.23.224.213:3121

# Prevent timeouts for long-running AI agent sessions
export AIEDBG_NO_TIMEOUT=1
```

### Tool Parameters

All hardware tools accept `target`, `host`, `port`, and `device_type`:

```python
# Via target URL
scan_cores(target="baremetal://muscaria18:15555", device_type="vek280")

# Via host/port
scan_cores(host="muscaria18", port=15555, device_type="vek280")

# Auto-discovery (no parameters — finds boards via cluster-ping)
scan_cores(device_type="vek280")
```

## Python API (Direct Usage)

The MCP server wraps a public Python API that can also be used directly:

```python
from aiedbg import api

# Typed dataclass returns
result = api.scan_cores(host="muscaria18", port=15555, device_type="vek280")
for core in result.cores:
    if core.state != "reset":
        print(f"tile({core.col},{core.row}): {core.state}")

# JSON serialization
import json
print(json.dumps(result.to_dict(), indent=2))

# Connection manager for multiple operations
with api.ConnectionManager(host="muscaria18", port=15555, device_type="vek280") as conn:
    info = conn.get_device_info()
    value = conn.read_reg(0, 3, 0x32004)

# Offline register lookup
result = api.reg_lookup(device_type="vek385", scope="core", register="status")
print(f"Best: {result.best.register} @ {result.best.offset}")

# Screenshot
api.capture_grid_screenshot(ansi_text, "/tmp/grid.png", cols=80, rows=20)
```

## Error Handling

All MCP tools return `{"error": "..."}` on failure — they never crash. The API layer translates backend exceptions into typed errors:

| API Exception | When |
|--------------|------|
| `ConnectionFailedError` | Cannot connect to board (refused, timeout) |
| `DeviceNotFoundError` | No board found via auto-discovery or target |
| `RegisterNotFoundError` | Named register lookup failed |
| `ProtocolError` | Backend returned malformed data |
| `TimeoutError` | Operation timed out |

`device_status` is the exception — it returns `alive: false` instead of raising, so it's always safe to call.

## Prerequisites

### SSH Keys (One-Time Setup)

Board farm hosts require SSH key-based authentication:

```bash
# Generate key (if none exists)
ssh-keygen -t rsa -f ~/.ssh/id_rsa

# Push to farm hosts you'll use
ssh-copy-id muscaria18    # for vek280 boards
ssh-copy-id gomphus1      # for vek385 boards

# Verify
ssh muscaria18 echo ok
```

Note: SSH only works while a board is reserved via systest. The `reserve_board` MCP tool handles this. The same keys are used for automatic SCP staging during deploy.

### Dependencies

The base install covers the MCP server and screenshot support — there is no
extra to opt into:

```bash
pip install -e .
```

`mcp>=1.0.0,<2` is requested only on Python 3.10+, since the MCP SDK publishes
no release for older interpreters. On 3.8/3.9 the rest of aiedbg installs
normally and `aiedbg-mcp` reports why it cannot start.

## Known Limitations

### Deploy artifact staging (automatic)

When you pass `boot_bin` / `customer_elf` paths (from a project tree, shared path, or `~/` on your build machine), `aiedbg-deploy` and `deploy_board` automatically SCP them to the farm host before XSDB runs `device program` / `dow`. No manual upload step is required beyond the one-time SSH key setup above.

- Uses the **same SSH keys** as the rest of deploy (`BatchMode` / `ssh-copy-id`).
- Remote staging tries `/scratch/staff/$USER/aiedbg-stage`, then `/tmp/aiedbg-$USER`, then `$HOME` on the farm host.
- Override with `AIEDBG_FARM_STAGE_DIR`; set `AIEDBG_SKIP_STAGING=1` to skip farm SCP (debugging only).

If staging fails, check: board reserved (`reserve_board` / systest), `ssh HOST echo ok`, and that the source BIN/ELF path exists on the machine running deploy.

### XSDB Targets Parsing

The XSDB session injects ANSI escape codes that can interfere with output parsing. Step 3 sources a TCL script on the farm host to list targets; allow a few seconds after hw_server start if targets look empty.

### MCP Tool Timeouts

`deploy_board` and `setup_debug` can take several minutes. The MCP client may need to be configured with appropriate timeouts. `deploy_board` has a 300s timeout, `setup_debug` has 600s.

## Files Added/Modified by This PR

| File | Purpose |
|------|---------|
| `aiedbg/api.py` (new) | Public Python API — exceptions, dataclasses, ConnectionManager, 22 functions |
| `aiedbg/mcp/server.py` (new) | MCP server — 22 tools wrapping api.py via FastMCP |
| `mcp.example.json` (new) | Example MCP config |
| `.mcp.json` (new) | Project-level MCP config for development |
| `docs/mcp.md` (new) | This file |
| `aiedbg/__init__.py` | Re-export api, version 0.2.0 |
| `aiedbg/cli/main.py` | Extract functions to api.py, fix reg lookup bug |
| `aiedbg/cli/show.py` | Make render functions public |
| `pyproject.toml` | Add mcp dependency + aiedbg-mcp entry point |
| `aiedbg/deploy/attach.py` | ANSI stripping, targets parsing, farm SCP staging |
| `aiedbg/deploy/farm_staging.py` | Automatic SCP of BOOT.BIN/ELF to farm host for XSDB paths |
