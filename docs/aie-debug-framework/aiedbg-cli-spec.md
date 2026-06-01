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
python3 -m pip install --user ".[attach]"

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
| `-d`, `--device` | Device type: `vck190`, `vek280`, `vek385`, `pal` (required for XSDB) |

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
# Per-command host specification
aiedbg --host 10.10.70.10 scan cores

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
