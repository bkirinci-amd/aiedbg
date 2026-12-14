# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**aiedbg** is a comprehensive debugging toolkit for AMD AIE (AI Engine) hardware on Xilinx Versal ACAP platforms. It provides real-time debugging capabilities for AIE applications running on baremetal systems through a two-phase debugging approach.

### Core Architecture
- **Deploy Phase**: Use `aiedbg-deploy` with JTAG/XSDB to load firmware and debug server onto target board
- **Debug Phase**: Use `aiedbg` commands with TCP or XSDB connection to inspect live AIE hardware state

### Supported Hardware Platforms
- **VCK190** (AIE Gen1) - 50×9 tiles, legacy register addressing only
- **VEK280** (AIE Gen2) - 38×11 tiles, legacy register addressing only
- **VEK385** (AIE Gen2) - 38×7 tiles, **enhanced with named registers and event decoding**
- **PAL** (AIE Gen2) - 12×7 tiles, **enhanced with named registers and event decoding**

### Key Capabilities
- **Real-time inspection**: Non-invasive reading of AIE registers, memory, and status during execution
- **Named registers**: VEK385/PAL support human-readable register names (e.g., `eventstatus0`, `corestatus`)
- **Event decoding**: Automatic interpretation of event status registers showing active AIE events
- **Systematic debugging**: Survey entire AIE arrays for patterns and failures
- **Dual backends**: TCP (baremetal) and XSDB/JTAG for different deployment scenarios
- **AI agent integration**: JSON output and proxy architecture optimized for automated debugging

## Key Architecture Components

### Main CLI Commands (`aiedbg/cli/main.py`)
```bash
# Core functionality
aiedbg tile list                    # Device geometry and tile layout
aiedbg scan cores                   # Core status survey across all AIE tiles
aiedbg scan dma                     # DMA channel status and events
aiedbg reg read COL ROW ADDR        # Register access (hex or name)
aiedbg reg write COL ROW ADDR VALUE # Register modification
aiedbg reg lookup SCOPE REGISTER   # Named register search (VEK385/PAL)
aiedbg mem read COL ROW ADDR SIZE   # Tile memory inspection

# Real-time visualization
aieshow cores                       # Live core status grid
aieshow dmaevent                    # Live DMA event visualization
aieshow dmastatus                   # Live DMA status visualization
```

### Repository layout

This tree is `tool/aiegdb/` in the AIEHLC repo. The package lives under `src/` (src layout), so it is never importable from the
checkout root by accident. Subpackages are layered bottom-up — each one depends
only on those above it in this list:

```
src/aiedbg/
  device/     geometry, tile map, named registers, and the register JSON (data/)
  transport/  backends: baremetal.py (TCP), xsdb.py / xsdb_py.py (JTAG), sim.py (simulator socket),
              replay.py (captured state, read-only; docs/commands.md "Replay targets")
  decode/     register/event interpretation; pure functions, no I/O
  api.py      stable programmatic surface, re-exported as aiedbg.api
  cli/        main.py (aiedbg), show.py (aieshow), discovery.py (shared lookup)
  deploy/     board deploy + farm/systest orchestration + the TCP proxy
  callstack/  GDB-style callstack reconstruction
  mcp/        MCP server over the api surface
  debugui/    schedule debug UI: daemon, browser app, live diagnostics
  skills/     agent skills in two tiers (shared, embedded)
bin/  docs/  firmware/  tests/  tools/
```

`bin/` holds one symlink per `[project.scripts]` entry, all pointing at
`bin/aiedbg-entry`, which reads `pyproject.toml` and runs that entry point from `src/`
with no install. Add a link when you add a console script
(`tests/test_bin_wrappers.py` enforces it).

### Both invocation styles must keep working

Every entry point runs two ways, and this is a hard constraint:

```bash
python3 -m aiedbg.debugui.schedule_debug_server ...      # or the console script
python3 src/aiedbg/debugui/schedule_debug_server.py ...  # plain script, no PYTHONPATH
```

Script mode is what makes the second line work: Python puts the *script's*
directory on `sys.path` rather than the package root, so each entry point starts
with

```python
if not __package__:
    import _bootstrap  # noqa: F401
```

`_bootstrap.py` walks up to the directory containing `aiedbg/` and inserts it at
`sys.path[0]`. A copy sits in every package directory with script-runnable entry
points, because that bare import can only find a file beside the script.

Two rules follow. **Do not use relative imports** (`from . import x`) anywhere in
the package — they make script mode impossible, not merely awkward. Use
`from aiedbg.debugui import x`. And **add the shim** when you add an entry point.
`tests/test_script_mode.py` enforces both, and asserts the shim copies are
identical.

### Core Python Modules
- **`aiedbg/transport/baremetal.py`** - TCP client implementing binary protocol v1.2
- **`aiedbg/transport/xsdb.py`** - XSDB/JTAG backend for direct hardware access
- **`aiedbg/device/config.py`** - Per-device geometry and register directory configuration
- **`aiedbg/device/regaddr.py`** - Named register resolution and fuzzy lookup (VEK385/PAL)
- **`aiedbg/device/regdata.py`** - The single resolver for the packaged register/event JSON
- **`aiedbg/decode/events.py`** - Event status register decoding (VEK385/PAL)
- **`aiedbg/decode/core_status.py`** - Core register interpretation and status summarization
- **`aiedbg/device/tiles.py`** - Device geometry mapping and tile enumeration
- **`aiedbg/cli/show.py`** - Real-time ANSI terminal visualization

## Device-Specific Features

### Legacy Devices (VCK190, VEK280)
- Numeric register addresses only (e.g., `0x32004`)
- Basic event status (no decoding)
- Standard debugging commands

### Enhanced Devices (VEK385, PAL)
- **Named register access**: Use `eventstatus0`, `corestatus`, `corecontrol` instead of hex
- **Event status decoding**: Automatic interpretation showing active events by name
- **Register lookup**: `aiedbg -d vek385 reg lookup core event` for fuzzy searching
- **Enhanced data**: JSON includes register names and decoded events

### Configuration Mapping
```python
DEVICE_CONFIGS = {
    "vck190": {"cols": 50, "rows": 9,  "reg_dir": None,     "core_status_offset": 0x00032004},
    "vek280": {"cols": 38, "rows": 11, "reg_dir": None,     "core_status_offset": 0x00032004},
    "vek385": {"cols": 38, "rows": 7,  "reg_dir": "aie2ps", "core_status_offset": 0x00038004},
    "pal":    {"cols": 12, "rows": 7,  "reg_dir": "aie2ps", "core_status_offset": 0x00038004},
}
```

`reg_dir` names a subdirectory of the packaged register JSON. Resolve it through
`aiedbg.device.regdata` rather than building a path by hand — that module is the
single place that knows where the data lives, so it works from an installed
wheel as well as a checkout:

```python
from aiedbg.device import data_dir, load_json
data_dir("aie2ps")                                  # -> Path
load_json("aie2ps", "core_mem_module_events.json")  # -> parsed
```

## Connection Methods

### TCP Backend (Recommended)
```bash
# Proxy connection for remote debugging
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
aiedbg scan cores

# Direct connection
aiedbg -t baremetal://10.10.70.10 scan cores
```

### XSDB Backend
```bash
# JTAG connection (requires device type)
aiedbg -t xsdb://10.23.224.213 -d vek385 scan cores
aiedbg -t xsdb://HOST:3121 -d vek280 tile list

# Note: VEK385 only supports XSDB backend (TCP debug server not available)
aiedbg -t xsdb://HOST -d vek385 reg read 0 3 corestatus
```

## Common Development Commands

### Environment Setup
```bash
# One install covers everything: CLI, deploy, debug UI, and MCP servers.
# There is no feature-bearing extra; only `[dev]` (pytest/black/mypy/flake8).
# From the AIEHLC repo root: editable install of this tree (--user, or the active venv)
script/install_aiegdb.sh
script/install_aiegdb.sh --check   # where `aiedbg` resolves

# Or no install: per-command wrappers that run this tree
export PATH="$PWD/tool/aiegdb/bin:$PATH"

# Basic verification
aiedbg --help
aieshow --help
```

### Testing
```bash
# Run the whole suite. pythonpath=["src"] in pyproject means no install needed.
python3 -m pytest

# One area, or one file
python3 -m pytest tests/debugui -v
python3 -m pytest tests/deploy/test_farm_staging.py -v

# Validate the skill tiers + the .cursor/.claude symlinks
PYTHONPATH=src python3 tools/check_skills.py
```

Some tests skip rather than fail when an external tool is absent: `node` (the
browser-JS cross-reference tests), `gcc`/Cython (the trace-decoder parity
tests), and the AIEHLC runtime source (the cross-repo decoder check, found in the
enclosing AIEHLC repo).

### Device Deployment
```bash
# VEK280 deployment (supports TCP debug server)
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --keep-alive

# VEK385 (XSDB only - no debug server deployment)
# Connect directly via JTAG - no deployment needed
aiedbg -t xsdb://HOST -d vek385 scan cores
```

## VEK385 Named Register Examples

### Core Status and Control
```bash
# Read core status by name with event decoding
aiedbg -d vek385 reg read 0 3 corestatus

# Read event status with automatic event interpretation
aiedbg -d vek385 reg read 0 3 eventstatus0

# Control core state
aiedbg -d vek385 reg read 0 3 corecontrol
```

### Register Discovery
```bash
# Find all status-related registers in core module
aiedbg -d vek385 reg lookup core status

# Find DMA-related registers in memory module
aiedbg -d vek385 reg lookup mem dma

# Find event registers across all modules
aiedbg -d vek385 reg lookup tile event
```

### Event Decoding Output Example
```json
{
  "command": "reg read",
  "col": 0, "row": 3,
  "register_name": "eventstatus0",
  "value": 2048,
  "value_hex": "0x00000800",
  "event_decode": {
    "module_type": "core",
    "events": [[11, "DMA_S2MM_0_finished_burst"]],
    "formatted": "[core] reg=0x00000800 (1 events active)\n  bit  11  DMA_S2MM_0_finished_burst"
  }
}
```

## AI Agent Integration

### Optimal Configuration
```bash
# Environment for persistent connections
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
export AIEDBG_NO_TIMEOUT=1
export BOARD_TYPE=VEK280  # or VEK385

# Always use JSON for machine-readable output
aiedbg --json scan cores
aiedbg --json -d vek385 reg read 0 3 eventstatus0
```

### Debugging Workflow for AI Agents
```bash
# 1. Device discovery
aiedbg --json tile list

# 2. System-wide core survey
aiedbg --json scan cores

# 3. DMA status overview
aiedbg --json scan dma

# 4. Targeted register analysis (VEK385 example)
aiedbg --json -d vek385 reg read 0 3 eventstatus0

# 5. Memory inspection when needed
aiedbg --json mem read 0 3 0x0 16
```

### Key Debugging Registers

#### Core Status (All Devices)
- **0x32004** (VCK190/VEK280) or **0x38004** (VEK385/PAL): Primary core status
- **0x340C0**: Enable event register (0=clean, >0=events active)

#### VEK385/PAL Named Alternatives
```bash
aiedbg -d vek385 reg read 0 3 corestatus     # Instead of 0x38004
aiedbg -d vek385 reg read 0 3 eventstatus0   # Event status with decoding
aiedbg -d vek385 reg read 0 3 corecontrol    # Core control register
```

## Development Patterns

### Binary Protocol (TCP Backend)
The baremetal backend implements a binary protocol over TCP port 5555:
- **Opcode 0x01**: Device geometry query
- **Opcode 0x02**: Register read operations
- **Opcode 0x03**: Register write operations
- **Opcode 0x04**: Memory read (≤256 words)

### JSON API Stability
```python
# All commands support structured output
{
  "command": "scan cores",
  "cores": [{"col": 0, "row": 3, "state": "reset", "core_status_reg": 2}]
}
{
  "command": "tile list",
  "device": {"num_rows": 7, "num_cols": 38},
  "tiles": [{"col": 0, "row": 0, "kind": "shim"}]
}
```

### Register Address Resolution
```python
# VEK385/PAL devices support both addressing modes
aiedbg -d vek385 reg read 0 3 0x38004      # Numeric address
aiedbg -d vek385 reg read 0 3 corestatus   # Named register (same result)

# Named resolution with event decoding
aiedbg -d vek385 reg read 0 3 eventstatus0  # Automatic event interpretation
```

## Testing and Validation

### Hardware Status Baselines
**Healthy post-execution state:**
- All AIE cores: `core_status_reg: 2` (Reset=1, Enable=0)
- Event registers: `0x340C0 = 0` (no active events)
- Application output: "Test Passed" on UART

**Critical insight**: Both working and broken applications may show identical core register patterns. Differentiate through:
- UART output validation
- Event register analysis
- Memory content inspection
- Application completion signals

### Testing Commands
```bash
# Core connectivity test
aiedbg --json tile list | jq '.device.num_cols'

# System health survey
aiedbg --json scan cores | jq '.cores[] | select(.state != "reset")'

# VEK385 event analysis
aiedbg --json -d vek385 reg read 0 3 eventstatus0 | jq '.event_decode'
```

## Important Build Notes

### Dependencies
- **Python 3.8+** with `pexpect>=4.8` for JTAG automation
- **Vitis/XSDB** for board deployment and JTAG operations
- **Farm infrastructure** for board access and proxy operations

### License Configuration
```bash
export LM_LICENSE_FILE=1757@xsjlicsrvip
```

### Network Architecture
```
Laptop/AI → Farm Host Proxy → Board Debug Server → AIE Hardware
   (aiedbg)    (muscaria18:15555)   (10.10.70.10:5555)
```

## Troubleshooting Patterns

### Connection Diagnostics
```bash
# Test proxy connectivity
nc -vz $AIEDBG_PROXY_HOST 15555

# Test board debug server
nc -vz 10.10.70.10 5555

# Verify aiedbg functionality
aiedbg --json tile list
```

### Register Analysis Strategy
1. **Start with device geometry**: `aiedbg --json tile list`
2. **Survey all cores**: `aiedbg --json scan cores`
3. **Check DMA status**: `aiedbg --json scan dma`
4. **Deep dive on anomalies**: Use named registers on VEK385/PAL
5. **Memory inspection**: When register analysis indicates issues

### VEK385 Debugging Advantages
- **Readable register names** reduce lookup overhead
- **Automatic event decoding** shows specific hardware events
- **Fuzzy lookup** helps discover relevant registers quickly
- **Enhanced JSON output** includes interpretation context