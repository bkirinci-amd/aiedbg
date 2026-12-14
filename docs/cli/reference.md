# aiedbg CLI Specification

**Version:** 2.0
**Purpose:** Multi-backend AIE debugging toolkit with TCP and XSDB support

---

## Overview

`aiedbg` is the command-line interface for debugging AIE applications on Xilinx Versal platforms. It supports multiple connection backends and device-specific features including named registers and event decoding for enhanced platforms.

**Two-phase workflow:**
1. **Deploy** - Use `aiedbg-deploy` to load firmware via JTAG
2. **Debug** - Use `aiedbg` commands via TCP or XSDB for inspection

## Installation and Setup

```bash
# Install aiedbg package with deployment support
python3 -m pip install --user .

# Verify installation
aiedbg --help
aieshow --help
```

## Global Options

| Option | Description |
|--------|-------------|
| `--help` | Show help message and examples |
| `--json` | Output structured JSON (recommended for AI agents) |
| `-t`, `--target` | Connection target: `baremetal://HOST[:PORT]` or `xsdb://HOST[:PORT]` |
| `-d`, `--device` | Device type: `vck190`, `vek280`, `vek385`, `pal`, or a board name such as `vek385-2`. Required by every command on every backend; examples below that omit it fail with `Device specification required` |

## Device Support Matrix

| Device | Architecture | Tiles | Named Registers | Event Decoding | Core Status Offset |
|--------|-------------|-------|-----------------|----------------|-------------------|
| **VCK190** | AIE Gen1 | 50×9 | ❌ | ❌ | 0x32004 |
| **VEK280** | AIE Gen2 | 38×11 | ❌ | ❌ | 0x32004 |
| **VEK385** | AIE Gen2 | 38×7 | ✅ | ✅ | 0x38004 |
| **PAL** | AIE Gen2 | 12×7 | ✅ | ✅ | 0x38004 |

## Connection Methods

### TCP Backend (Baremetal)

**Proxy Connection (Recommended for AI Agents):**
```bash
# Environment configuration
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555

# Commands route through proxy automatically
aiedbg tile list
aiedbg scan cores
```

**Direct Connection:**
```bash
# Per-command host specification (--host/--port belong to the subcommand)
aiedbg scan cores --host 10.10.70.10

# Global target specification
aiedbg -t baremetal://10.10.70.10 tile list
```

### XSDB Backend (JTAG)

**JTAG Connection:**
```bash
# XSDB connection requires device type
aiedbg -t xsdb://10.23.224.213 -d vek385 scan cores
aiedbg -t xsdb://HOST:3121 -d vek280 tile list
```

## Core Commands

### Device Discovery

**`tile list` - Get Device Geometry**
```bash
# Get device architecture
aiedbg tile list
aiedbg --json tile list  # JSON output for automation
```

**Output:** Device dimensions, tile coordinates and types (shim/memtile/aie)

### System Survey

**`scan cores` - Core Status Survey**
```bash
# Survey all AIE core states
aiedbg scan cores
aiedbg --json scan cores  # JSON output with decoded flags
```

**`scan dma` - DMA Status Survey**
```bash
# Survey DMA channel status and events
aiedbg scan dma
aiedbg --json scan dma  # Detailed DMA event analysis
```

**`scan switch` - Stream-switch Config Survey**
```bash
# Read stream-switch config on every tile (one bulk mem read per tile)
aiedbg scan switch
aiedbg --json scan switch
```

Live hardware routing: enabled masters, circuit vs packet mode, and the slave
feeding each master. Same fast path as the debug UI Switch overlay. For a
single-tile decode or a BFS flow-trace from one tile, use `aiegdb`
(`show switch` / `scan switch`).

### Register Operations

**`reg read` - Register Access**
```bash
# Read by numeric address (all devices)
aiedbg reg read 0 3 0x32004

# Read by register name (VEK385/PAL only)
aiedbg -d vek385 reg read 0 3 corestatus
aiedbg -d vek385 reg read 0 3 eventstatus0  # With automatic event decoding

# Read via full MMIO address
aiedbg reg read-mmio 0x20000332004
```

**`reg write` - Register Modification**
```bash
# Write tile register (use with caution)
aiedbg reg write 0 3 0x32000 1

# Write via MMIO address
aiedbg reg write-mmio 0x20000332000 1
```

**`reg lookup` - Named Register Discovery (VEK385/PAL)**
```bash
# Find registers by module and pattern
aiedbg -d vek385 reg lookup core status
aiedbg -d vek385 reg lookup mem dma
aiedbg -d vek385 reg lookup tile event
```

### Memory Operations

**`mem read` - Memory Inspection**
```bash
# Read tile memory (up to 256 words)
aiedbg mem read 0 3 0x0 16
aiedbg --json mem read 0 3 0x0 64
```

## Unified Call Stack Debugging

**Comprehensive AIE application debugging: host ARM CPU and AIE tile analysis.**

### Unified Command Structure

The new `callstack` command combines host and AIE debugging in a single interface:

```bash
aiedbg callstack show 4 1 --work-dir Work/               # Enhanced AIE tile callstack
aiedbg callstack host --work-dir Work/                   # Host ARM CPU debugging
aiedbg callstack tiles --work-dir Work/                  # List available tiles
aiedbg callstack layers 4 1 --work-dir Work/             # L4→L1 hierarchical analysis
aiedbg callstack stream 4 1 --work-dir Work/             # Stream-aware analysis
```

### AIE Tile Debugging (`callstack show`)
```bash
# Enhanced callstack with function arguments (requires Work/ directory)
aiedbg -d vek280 callstack show 4 1 --work-dir Work/
aiedbg --json -d vek280 callstack show 4 1 --work-dir Work/  # JSON output
```

**Expected Output Format:**
```
Enhanced AIE Callstack for Tile (4,1)
=====================================

Hardware State:
  PC: 0x00002a40  SP: 0x00027ff0
  Core Status: Running  Stack Usage: 892/8192 bytes (10.9%)

AIE Tile (4,1) Call Stack:
=> #0   0x00002a40  vector_add+0x45        at kernels.cpp:234      ← Currently executing
     Arguments:
       input_a = 0x00020000 (vector ptr)
       input_b = 0x00020400 (vector ptr)
       output = 0x00020800 (vector ptr)
       size = 1024

   #1   0x00002a60  gemm_kernel+0x12       at kernels.cpp:156      ← Called from matrix multiply
     Arguments:
       M = 32, N = 32, K = 32

   #2   0x00002a80  compute_layer+0x8      at neural_net.cpp:89    ← Called from layer computation
     Arguments:
       layer_id = 3

   #3   0x00002aa0  run_inference+0x4      at neural_net.cpp:23    ← Called from main inference
     Arguments:
       batch_id = 42

   #4   0x00002ac0  main+0x0               at aie_main.cpp:12      ← AIE tile entry point

Analysis: AIE tile is executing normally in vector_add, not hung
```

### Host ARM CPU Debugging (`callstack host`)
```bash
# Debug the host process controlling AIE hardware
aiedbg -d vek280 callstack host --work-dir Work/
aiedbg -d vek280 callstack host --work-dir Work/ --pid 12345  # Specific process
```

**Expected Output Format:**
```
Host ARM CPU Callstack Analysis
========================================

Process Information:
  PID: 12345
  Name: aie_graph_app
  Working Directory: /home/user/Work
  Detection: CWD matches work directory (confidence: 3/3)

Call Stack:
=> #0   0x7fff8d2a4d90  XAie_GraphWait                at graph.c:234
     Arguments:
       GraphInst = 0x555555768080
       TimeOut = 1000
     Local variables:
       Status = 0
       ElapsedTime = 245

   #1   0x555555556789  wait_for_graph_completion     at graph_manager.cpp:89
     Arguments:
       graph_id = 1
       timeout_ms = 1000

   #2   0x555555556234  run_inference_pipeline        at main.cpp:156

   #3   0x555555555890  main                          at main.cpp:45

Issue Analysis (1 issues detected):
  1. [●●●] Host is STUCK in XAie_GraphWait() - waiting for AIE to finish
     Action: Check AIE tile status and graph execution state
```

**Requirements:**
- Compilation artifacts in `Work/aie/col_row/Release/col_row.txt` format
- Works with both TCP (`-t baremetal://`) and XSDB (`-t xsdb://`) backends

**Example Output:**
```
#0  vector_add (src1=0x2000, src2=0x3000, dst=0x4000, len=256) | vector_ops.cc:45
    i = 128
    temp_val = 0x42
#1  process_batch (batch_id=5, data_ptr=0x2000) | processing.cc:128
    processed = 127
#2  main (argc=1, argv=0x1000) | 4_1.cc:28

Stack depth: 3 frames
```

### Available Callstack Commands

**`callstack` - AIE Tile Debugging**

**List Debug Artifacts:**
```bash
aiedbg -d vek280 callstack tiles --work-dir Work/
```

**Enhanced AIE Callstack:**
```bash
# GDB-style callstack with function arguments and source correlation
aiedbg -d vek280 callstack show 4 1 --work-dir Work/
```

**Host ARM CPU Debugging:**
```bash
# Debug the host process controlling AIE hardware
aiedbg -d vek280 callstack host --work-dir Work/
```

**Use Cases:**
- **Hung/stalled execution** - Identify stuck functions with PC and call stack
- **Function arguments** - See parameters passed to current function
- **Source correlation** - Map hardware state to source code lines
- **Host debugging** - Analyze ARM CPU process state

## Real-Time Visualization (aieshow)

### Display Modes
```bash
# Core status visualization (default)
aieshow cores

# DMA event status visualization
aieshow dmaevent

# DMA status register visualization
aieshow dmastatus

# With specific device and connection
aieshow -d vek385 -t xsdb://HOST dmaevent
```

### Visualization Options
| Option | Description |
|--------|-------------|
| `-d`, `--device` | Device type (auto-detected if not specified) |
| `-t`, `--target` | Connection target (same as aiedbg) |
| `-i`, `--interval` | Refresh interval in seconds (default: 5) |

## Enhanced VEK385/PAL Features

### Named Register Access
```bash
# Core registers by name
aiedbg -d vek385 reg read 0 3 corestatus      # Core status
aiedbg -d vek385 reg read 0 3 corecontrol     # Core control
aiedbg -d vek385 reg read 0 3 eventstatus0    # Event status with decoding

# Memory module registers
aiedbg -d vek385 reg read 0 3 dma_bd0_0       # DMA buffer descriptor
```

### Event Status Decoding
```bash
# Automatic event interpretation
aiedbg -d vek385 reg read 0 3 eventstatus0
```

**Example Enhanced Output:**
```json
{
  "command": "reg read",
  "register_name": "eventstatus0",
  "value": 2048,
  "event_decode": {
    "module_type": "core",
    "events": [[11, "DMA_S2MM_0_finished_burst"]],
    "formatted": "[core] reg=0x00000800 (1 events active)\n  bit  11  DMA_S2MM_0_finished_burst"
  }
}
```

### Register Discovery
```bash
# Find event-related registers
aiedbg -d vek385 reg lookup core event
# Returns: eventstatus0, eventstatus1, event_gen, etc.

# Find DMA-related registers in memory module
aiedbg -d vek385 reg lookup mem dma
# Returns: dma_bd0_0, dma_status_0, etc.
```

## JSON Output Format

All commands support `--json` flag for structured output:

```json
{
  "command": "scan cores",
  "cores": [
    {
      "col": 0, "row": 3,
      "state": "reset",
      "core_status_reg": 2,
      "flags": ["Reset"]
    }
  ]
}
```

**VEK385/PAL Enhanced JSON:**
```json
{
  "command": "reg read",
  "register_name": "corestatus",
  "addr": 155652,
  "addr_hex": "0x26004",
  "value": 2,
  "value_hex": "0x00000002"
}
```

## Command Examples

### Basic Usage
```bash
# Core functionality
aiedbg tile list                    # Device geometry
aiedbg scan cores                   # Core status survey
aiedbg scan dma                     # DMA status survey
aiedbg reg read 0 3 0x32004         # Read register
aieshow cores                       # Live core status grid

# Call stack debugging
aiedbg -d vek280 callstack show 4 1 --work-dir Work/      # Enhanced GDB-style callstack
aiedbg -d vek280 callstack tiles --work-dir Work/         # List debug artifacts
aiedbg -d vek280 callstack host --work-dir Work/          # Host ARM CPU debugging

# VEK385 named registers
aiedbg -d vek385 reg read 0 3 corestatus       # Named register access
aiedbg -d vek385 reg read 0 3 eventstatus0     # With event decoding
aiedbg -d vek385 reg lookup core status        # Register discovery
```

### Connection Examples
```bash
# TCP via proxy
export AIEDBG_PROXY_HOST=muscaria18
aiedbg scan cores

# Direct TCP
aiedbg -t baremetal://10.10.70.10 scan cores

# XSDB/JTAG
aiedbg -t xsdb://10.23.224.213 -d vek385 scan cores
```

## Troubleshooting

### Connection Diagnostics

**TCP Backend:**
```bash
# Test proxy connectivity
nc -vz $AIEDBG_PROXY_HOST 15555

# Test board debug server
nc -vz 10.10.70.10 5555

# Verify aiedbg functionality
aiedbg tile list
```

**XSDB Backend:**
```bash
# Test XSDB connection
aiedbg -t xsdb://HOST -d DEVICE tile list

# Check JTAG connectivity
xsdb -interactive
# xsdb% connect
# xsdb% targets
```

### Data Analysis

**Core Analysis:**
```bash
# Find cores not in reset state
aiedbg --json scan cores | jq '.cores[] | select(.state != "reset")'

# Count cores by state
aiedbg --json scan cores | jq '.cores | group_by(.state) | map({state: .[0].state, count: length})'
```

**VEK385 Event Analysis:**
```bash
# Decode events for all cores
for col in {0..37}; do
  for row in {3..6}; do
    aiedbg --json -d vek385 reg read $col $row eventstatus0
  done
done | jq '.event_decode // empty'
```

## Integration Guidelines

### AI Agent Best Practices
- **Always use `--json`** for machine-readable output
- **Set proxy environment variables** for persistent connections
- **Use device-specific features** (VEK385/PAL named registers)
- **Leverage systematic commands** (`scan cores`, `scan dma`)
- **Parse enhanced output** (register names, event decoding)

### Automation Patterns
```bash
# Systematic debugging workflow
aiedbg --json tile list                          # 1. Device discovery
aiedbg --json scan cores                         # 2. Core survey
aiedbg --json scan dma                           # 3. DMA survey
aiedbg --json -d vek385 reg read 0 3 eventstatus0 # 4. Enhanced analysis
```

### Output Processing
```bash
# Extract specific information
aiedbg --json scan cores | jq '.cores | length'  # Core count
aiedbg --json tile list | jq '.device'           # Device info
aiedbg --json -d vek385 reg read 0 3 eventstatus0 | jq '.event_decode'  # Events
```

---

## Wire Protocol Details

**TCP Backend:** Binary protocol v1.2 over port 5555
- Opcode 0x01: Device info
- Opcode 0x02: Register read
- Opcode 0x03: Register write
- Opcode 0x04: Memory read

**XSDB Backend:** TCL command interface over JTAG
- `mrd`/`mwr` for register access
- Direct hardware communication
- No board-side server required
