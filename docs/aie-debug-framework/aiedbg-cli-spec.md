# aiedbg CLI Specification

**Version:** 1.2
**Purpose:** TCP client for AIE debug server running on baremetal Versal boards

---

## Overview

`aiedbg` is the command-line interface for debugging AIE applications via TCP connection to a debug server running on the target board. The debug server runs on port 5555 and implements a binary protocol for hardware register and memory access.

**Two-phase workflow:**
1. **Deploy** - Use `aiedbg-deploy` to load firmware via JTAG
2. **Debug** - Use `aiedbg` commands via TCP for register/memory inspection

## Installation and Setup

```bash
# Install aiedbg package
python3 -m pip install --user ".[attach]"

# Verify installation
aiedbg --help
```

## Global Options

| Option | Description |
|--------|-------------|
| `--help` | Show help message |
| `--json` | Output structured JSON (recommended for AI agents) |
| `-t`, `--target` | Connection target: `baremetal://HOST[:PORT]` |

## Connection Methods

### Proxy Connection (Recommended for AI Agents)

Set up persistent TCP proxy through farm host:
```bash
# Environment configuration
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10

# Commands route through proxy automatically
python3 -m aiedbg --json tile list
```

### Direct Connection

Connect directly to board (when on same network):
```bash
# Per-command host specification
python3 -m aiedbg tile list --host 10.10.70.10

# Global target specification
python3 -m aiedbg -t baremetal://10.10.70.10 tile list
```

## Currently Implemented Commands

### `tile list` - Device Geometry

Get AIE device architecture and tile layout:

```bash
# Get device information
python3 -m aiedbg --json tile list
```

**Output:** Device dimensions, tile coordinates and types (shim/mem/aie)

### `scan cores` - Core Status Survey

Read core status register (0x32004) from all AIE tiles:

```bash
# Survey all AIE core states
python3 -m aiedbg --json scan cores
```

**Output:** Core status for each AIE tile with decoded flags:
- Enable, Reset, Memory_Stall, Lock_Stall
- Debug_Halt, Error_Halt, Core_Done
- ECC_Error_Stall, Stream_Stall, etc.

### `reg read/write` - Register Access

Read or write individual 32-bit registers:

```bash
# Read tile-relative register
python3 -m aiedbg --json reg read COL ROW OFFSET

# Write tile register (use with caution)
python3 -m aiedbg reg --host BOARD_IP write COL ROW OFFSET VALUE

# Read via full MMIO address
python3 -m aiedbg --json reg read-mmio 0x20000332004
```

**Note:** `OFFSET` is tile-relative address. MMIO addresses use full 64-bit addressing.

### `mem read` - Memory Inspection

Read tile memory content (up to 256 words per request):

```bash
# Read tile memory
python3 -m aiedbg --json mem read COL ROW START_ADDR NUM_WORDS
```

**Output:** Memory contents as word array with hex representation

## JSON Output Format

All commands support `--json` flag for structured output:

```json
{
  "command": "scan cores",
  "cores": [
    {
      "col": 0,
      "row": 3,
      "state": "reset",
      "core_status_reg": 2,
      "flags": ["Reset"]
    }
  ]
}
```

## VEK280 Board Configuration

**Typical VEK280 geometry:**
- 38 columns × 11 rows = 418 total tiles
- Row 0: Shim tiles (I/O interface)
- Rows 1-2: MemTiles (memory hierarchy)
- Rows 3-10: AIE compute cores (304 cores)

**Default network configuration:**
- Board IP: `10.10.70.10`
- Debug server port: `5555`
- Proxy port: `15555`

## Command Syntax Details

### Host/Port Placement Rules

`--host` and `--port` are subcommand-specific, not global:

| Valid | Invalid |
|-------|---------|
| `aiedbg tile list --host IP` | `aiedbg --host IP tile list` |
| `aiedbg reg --host IP read ...` | `aiedbg reg read ... --host IP` |
| `aiedbg -t baremetal://IP reg read ...` | `aiedbg reg read ... -t baremetal://IP` |

### Examples by Command Family

**Device commands:**
```bash
aiedbg tile list --host 10.10.70.10
aiedbg scan cores --host 10.10.70.10
```

**Register commands:**
```bash
aiedbg reg --host 10.10.70.10 read 0 3 0x32004
aiedbg reg --host 10.10.70.10 write 0 3 0x32000 1
```

**Memory commands:**
```bash
aiedbg mem --host 10.10.70.10 read 0 3 0x0 16
```

## Planned Future Features

**Not currently implemented:**

- **Interactive REPL** - `aiedbg` shell with tile context switching
- **Lock debugging** - `scan locks` for deadlock detection
- **DMA analysis** - `scan dma` for transfer status
- **Stream switch debugging** - Route configuration analysis
- **Call stack analysis** - `bt` command with ELF symbol resolution
- **Performance counters** - Event monitoring and analysis

## Troubleshooting

### Connection Issues

**Proxy not responding:**
```bash
# Test proxy connectivity
nc -vz $AIEDBG_PROXY_HOST 15555

# Check proxy status on farm host
ssh $USER@$AIEDBG_PROXY_HOST 'tmux capture-pane -t aiedbgproxy -p'
```

**Debug server not responding:**
```bash
# Test direct connection to board
nc -vz 10.10.70.10 5555

# Restart debug server if needed
aiedbg-deploy --board vek280-4
```

### JSON Parsing

**Validate JSON output:**
```bash
python3 -m aiedbg --json tile list | python3 -m json.tool
```

**Extract specific data:**
```bash
# Get number of AIE cores
python3 -m aiedbg --json scan cores | jq '.cores | length'

# Find cores in reset state
python3 -m aiedbg --json scan cores | jq '.cores[] | select(.state == "reset")'
```

## Integration Notes

**For AI agents and automation:**
- Always use `--json` flag for machine-readable output
- Set proxy environment variables for persistent connections
- Use `scan cores` as primary diagnostic command
- Parse core status flags for systematic failure analysis
- Sample multiple tiles for spatial failure pattern recognition

**Wire protocol:** Binary framing with opcodes 0x01-0x04 over TCP port 5555. JSON formatting is host-side only.
