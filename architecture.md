# aiedbg Architecture

This document explains what **aiedbg** can do NOW, how the system is structured, and the debugging workflow.

---

## What aiedbg Does (Current Features)

### Core AIE Debugging Capabilities

**Device Support:**
- **VCK190** (AIE Gen1) - 50×9 tiles, legacy register addressing
- **VEK280** (AIE Gen2) - 38×11 tiles, legacy register addressing
- **VEK385** (AIE Gen2) - 38×7 tiles, **enhanced with named registers and event decoding**
- **PAL** (AIE Gen2) - 12×7 tiles, **enhanced with named registers and event decoding**

**Commands that work NOW:**
```bash
# Core functionality
aiedbg tile list                    # Device geometry and tile layout
aiedbg scan cores                   # Core status survey across all AIE tiles
aiedbg scan dma                     # DMA channel status and events
aiedbg reg read COL ROW ADDR        # Register access (hex or named)
aiedbg reg write COL ROW ADDR VALUE # Register modification
aiedbg reg lookup SCOPE REGISTER   # Named register search (VEK385/PAL only)
aiedbg mem read COL ROW ADDR SIZE   # Tile memory inspection

# Real-time visualization
aieshow cores                       # Live core status grid
aieshow dmaevent                    # Live DMA event visualization
aieshow dmastatus                   # Live DMA status visualization
```

**VEK385/PAL Enhanced Features:**
```bash
# Named register access with event decoding
aiedbg -d vek385 reg read 0 3 eventstatus0     # Read event status with decoding
aiedbg -d vek385 reg read 0 3 corestatus       # Read core status by name
aiedbg -d vek385 reg read 0 3 corecontrol      # Read core control register
aiedbg -d vek385 reg lookup core event         # Find event-related registers
aiedbg -d vek385 reg lookup mem dma            # Find memory DMA registers
```

**Connection methods:**
```bash
# Proxy connection (recommended for AI agents)
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
aiedbg scan cores    # Routes through proxy automatically

# Direct connection
aiedbg --host 10.10.70.10 scan cores

# Global target specification
aiedbg -t baremetal://10.10.70.10 scan cores

# XSDB/JTAG backend
aiedbg -t xsdb://10.23.224.213 -d vek385 scan cores
```

---

## System Architecture

### Two-Phase Operation

| Phase | Tool | Purpose | Connection |
|-------|------|---------|------------|
| **Deploy** | `aiedbg-deploy` | Load firmware via JTAG | Serial/XSDB |
| **Debug** | `aiedbg` | Inspect AIE state | TCP :5555 or XSDB |

**Key insight:** JTAG loads firmware, TCP/XSDB inspects runtime state.

### Network Architecture & TCP Connection Flow

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Your Laptop/Workstation                                                │
│                                                                         │
│  aiedbg scan cores                                                      │
│  ↓ Connects to AIEDBG_PROXY_HOST:AIEDBG_PROXY_PORT                      │
│  ↓ (muscaria18:15555)                                                   │
│                                                                         │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  JSON output for AI agents:                                     │    │
│  │  {"command": "tile list", "tiles": [...]}                       │    │
│  │  {"command": "scan cores", "cores": [...]}                      │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┼───────┘
                                                                  │
                                 TCP connection                   │
                                                                  ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Farm Host (muscaria18) - x86 Linux computer                            │
│                                                                         │
│  aiedbg-tcp-forward process (runs in background):                       │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  • Listens on port 15555                                        │    │
│  │  • Accepts connection from your laptop                          │    │
│  │  • Forwards all data to board:5555                              │    │
│  │  • Acts as transparent TCP relay/tunnel                         │    │
│  └─────────────────────────────────────────────────────────────────┘    │
│                                                                         │
│  Built from proxy/proxy.c:                                              │
│  gcc -o ~/aiedbg-tcp-forward ~/aiedbg_proxy.c                           │
│  ~/aiedbg-tcp-forward 15555 10.10.70.10 5555 &                          │
└─────────────────────────────────────────────────────────────────┼───────┘
                                                                  │
                            TCP connection over Ethernet          │
                            (10.10.70.10:5555)                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  VEK280/VEK385 Board - Versal ACAP with Dual APU Configuration          │
│                                                                         │
│  ┌─ APU Core 0 (Target 6) ─┐    ┌─ APU Core 1 (Target 7) ───────────┐   │
│  │ Customer Application    │    │ Debug Server Firmware             │   │
│  │ (your AIE program)      │    │                                   │   │
│  │                         │    │ • lwIP TCP/IP stack               │   │
│  │ Runs on AIE array:      │    │ • TCP server on port 5555         │   │
│  │ - Computes/algorithms   │    │ • Binary protocol handler         │   │
│  │ - May have bugs/issues  │    │ • XAie driver interface           │   │
│  └─────────────────────────┘    │ • MMIO register access to AIE     │   │
│                                 └────────────────┼──────────────────┘   │
│                                                  │ Direct hardware      │
│                                                  │ register access      │
│                                                  ▼                      │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  AIE Array (AI Engine tiles)                                    │    │
│  │  ┌─────────────────────────────────────────────────────────┐    │    │
│  │  │  Row 0: Shim tiles (I/O interfaces)                     │    │    │
│  │  │  Rows 1-2: Memory tiles (data storage)                  │    │    │
│  │  │  Rows 3+: AIE compute cores                            │    │    │
│  │  │                                                         │    │    │
│  │  │  Each core has:                                         │    │    │
│  │  │  - Status registers (enable, reset, stalls)            │    │    │
│  │  │  - Memory (up to 256 words readable)                   │    │    │
│  │  │  - Event registers (VEK385/PAL: named + decoded)       │    │    │
│  │  │  - Lock registers, DMA registers                        │    │    │
│  │  └─────────────────────────────────────────────────────────┘    │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────┘
```

**Connection Flow Summary:**
1. **Your laptop** runs `aiedbg scan cores`
2. **aiedbg CLI** connects to `muscaria18:15555` (proxy)
3. **Proxy** forwards request to `10.10.70.10:5555` (board)
4. **Debug server** processes request and reads AIE registers
5. **Response flows back** through proxy to your laptop
6. **JSON output** shows decoded register states for analysis

---

## Device-Specific Capabilities

### Legacy Devices (VCK190, VEK280)
- **Numeric addressing only**: Use hex addresses like `0x32004`
- **Basic core status**: Standard register decoding
- **Standard commands**: All base functionality available

### Enhanced Devices (VEK385, PAL)
- **Named register access**: Use `eventstatus0`, `corestatus`, `corecontrol`
- **Event decoding**: Automatic interpretation of active events
- **Fuzzy lookup**: `reg lookup` command for register discovery
- **Enhanced JSON**: Includes register names and event details

### Device Configuration Matrix

| Device | Columns | Rows | Register Dir | Core Status Offset | Named Registers |
|--------|---------|------|--------------|-------------------|-----------------|
| VCK190 | 50 | 9 | None | 0x00032004 | ❌ |
| VEK280 | 38 | 11 | None | 0x00032004 | ❌ |
| VEK385 | 38 | 7 | aie2ps | 0x00038004 | ✅ |
| PAL | 12 | 7 | aie2ps | 0x00038004 | ✅ |

---

## Binary Protocol Implementation

The debug server implements 4 opcodes over TCP port 5555:

| Opcode | Function | CLI Commands | What it reads |
|--------|----------|-------------|---------------|
| 0x01 | Device info | `tile list` | Device geometry (rows, cols) |
| 0x02 | Register read | `reg read`, `scan cores` | 32-bit register at tile coordinate |
| 0x03 | Register write | `reg write` | 32-bit register write |
| 0x04 | Memory read | `mem read` | Tile memory (≤256 words) |

**Additional features:**
- **DMA scanning**: `scan dma` reads multiple event status registers
- **Named resolution**: VEK385/PAL resolve register names to addresses
- **Event decoding**: Automatic interpretation of event status registers

**Wire format:** Length-prefixed binary frames, little-endian
**Host output:** JSON with `--json` flag for AI agent consumption

---

## Core Register Analysis

### Primary Diagnostic Registers

**Core Status (all devices):**
- **VCK190/VEK280**: `0x32004`
- **VEK385/PAL**: `0x38004` or `corestatus`

**Event Status (VEK385/PAL enhanced):**
- **`eventstatus0`**: Core memory module events with automatic decoding
- **`0x340C0`**: Enable event register (0=clean, >0=active events)

**Decoded flags (from `aiedbg/core_status.py`):**
- Enable (bit 0), Reset (bit 1)
- Memory_Stall (bits 2-5: N/S/E/W directions)
- Lock_Stall (bits 6-9: N/S/E/W directions)
- Debug_Halt, Error_Halt, Core_Done, ECC_Error_Stall

**Example VEK385 enhanced output:**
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

---

## Debugging Workflow

### Automated Setup (RECOMMENDED)
```bash
# Complete proxy and debug server setup
aiedbg-setup --board vek280-4

# Environment automatically configured:
# AIEDBG_PROXY_HOST=muscaria18
# AIEDBG_PROXY_PORT=15555
# Connection tested and verified
```

### VEK385 Board Connection
```bash
# VEK385 only supports XSDB/JTAG connection (debug server elf not supported)
aiedbg -t xsdb://10.23.224.213 -d vek385 scan cores
aiedbg -t xsdb://HOST:3121 -d vek385 tile list
aiedbg -t xsdb://HOST -d vek385 reg read 0 3 corestatus
```

### VEK280 Board Deployment Options
```bash
# Option 1: Complete deployment with BOOT.BIN, customer app, and debug server
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive

# Option 2: Debug server only (board already running)
aiedbg-deploy --board vek280-4
```

### Systematic Debugging Process
```bash
# Phase 1: Device discovery
aiedbg --json tile list

# Phase 2: System-wide survey
aiedbg --json scan cores
aiedbg --json scan dma

# Phase 3: Targeted analysis (VEK385 example)
aiedbg -d vek385 reg read 0 3 corestatus
aiedbg -d vek385 reg read 0 3 eventstatus0

# Phase 4: Register discovery (VEK385/PAL)
aiedbg -d vek385 reg lookup core event
aiedbg -d vek385 reg lookup mem dma

# Phase 5: Memory inspection
aiedbg mem read 0 3 0x0 16
```

---

## Board Compatibility

### VEK280 Engineering Boards
**Working boards:** vek280-1, vek280-3, vek280-4, vek280-5
**Known issues:**
- **vek280-2**: Ethernet PHY failure
- **vek280-6+**: Production boards may need different BOOT.BIN

### VEK385 Support
- **Enhanced debugging capabilities** with named registers and event decoding
- **XSDB/JTAG connection only** (debug server elf not supported)
- **Enhanced features**: `reg lookup`, named register access, automatic event interpretation
- **Device type required**: Must specify `-d vek385` for proper register resolution

---

## Current Use Cases

### Systematic Debugging (AI Agents)
```bash
# Always use JSON for machine-readable output
aiedbg --json scan cores | jq '.cores[] | select(.state != "reset")'
aiedbg --json scan dma | jq '.tiles[] | select(.channels | values[] | .active_events | length > 0)'

# VEK385 enhanced analysis
aiedbg --json -d vek385 reg read 0 3 eventstatus0 | jq '.event_decode'
```

### Hardware Validation
1. **Core state verification** - Ensure cores reach expected states
2. **Event monitoring** - Track AIE hardware events during execution
3. **Pattern recognition** - Distinguish systematic vs isolated failures
4. **DMA analysis** - Monitor data transfer status and completion

### Development Debugging
- **Register exploration** - Use named registers for readable debugging
- **Event correlation** - Connect software actions to hardware events
- **Memory inspection** - Validate data placement and computation results

---

## Summary

**aiedbg current capabilities:**
- Complete device support across VCK190/VEK280/VEK385/PAL platforms
- Enhanced VEK385/PAL features with named registers and event decoding
- Dual backend support (TCP baremetal + XSDB/JTAG)
- Real-time visualization with aieshow
- Comprehensive DMA status monitoring
- AI agent optimized with JSON output and proxy infrastructure

**Architecture benefits:**
- Non-invasive debugging (separate APU core)
- Systematic analysis across entire AIE arrays
- Persistent proxy connections for automation
- Device-specific optimizations (enhanced features where supported)

---

## Next Steps (Not Yet Implemented)

The following features are planned for future implementation:

### 1. Interactive REPL and Long-Running CLI
- **Interactive debugging shell** with tile context switching
- **Long-running CLI session** with persistent state
- **Tile-based navigation** - `tile 0,3` to switch context per tile

### 2. Core Call Stack and Memory Analysis
- **Call stack analysis** with ELF symbol resolution cooperation
- **Integration with aiecompiler output** for source-level debugging
- **Memory pattern analysis** with compiler correlation

### 3. Lock Analysis
- **Lock debugging** - systematic detection of deadlocks and contention
- **Lock state visualization** across AIE tile array
- **Lock acquisition patterns** and timing analysis

### 4. Advanced DMA Analysis
- **DMA transfer timing** and performance monitoring
- **Data size tracing** with transfer completion tracking
- **DMA bottleneck identification** and optimization guidance
- **Stream routing analysis** - circuit/packet switch configuration debugging

**Current Status**: These features require additional firmware capabilities and host-side knowledge layers. The existing register access and binary protocol provide the foundation for these advanced debugging features.

