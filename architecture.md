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

**Commands that work NOW (consistent -d board syntax for all methods):**
```bash
# Core functionality - works with both Method 1 (TCP) and Method 2 (XSDB)
aiedbg -d vek280 tile list                    # Device geometry and tile layout
aiedbg -d vek280 scan cores                   # Core status survey across all AIE tiles
aiedbg -d vek280 scan dma                     # DMA channel status and events
aiedbg -d vek280 reg read COL ROW ADDR        # Register access (hex or named)
aiedbg -d vek280 reg write COL ROW ADDR VALUE # Register modification
aiedbg -d vek385 reg lookup SCOPE REGISTER   # Named register search (VEK385/PAL only)
aiedbg -d vek280 mem read COL ROW ADDR SIZE   # Tile memory inspection

# Real-time visualization with clean Ctrl-C exit
aiedbg -d vek280 show cores                   # Live core status grid
aiedbg -d vek280 show dmaevent                # Live DMA event visualization
aiedbg -d vek280 show dmastatus               # Live DMA status visualization
```

**VEK385/PAL Enhanced Features:**
```bash
# Named register access with enhanced readable output format
aiedbg -d vek385 reg read 0 3 eventstatus0     # Enhanced: ----0x340C0 --- EVENTSTATUS0-- 0x00000800
aiedbg -d vek385 reg read 0 3 corestatus       # Enhanced: ----0x38004 --- CORESTATUS-- 0x00000002
aiedbg -d pal reg read 3 0 mm2sstatus0         # Enhanced: ----0x8001C --- MM2SSTATUS0-- 0x00800010
aiedbg -d vek385 reg lookup core event         # Find event-related registers
aiedbg -d vek385 reg lookup mem dma            # Find memory DMA registers
```

**Connection Methods:**
```bash
# Method 1: TCP/Baremetal Backend with Debug Server
# (Requires debug server firmware running on board APU Core 1)
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
aiedbg scan cores    # Routes through proxy automatically

# Direct TCP connection (if no proxy)
aiedbg -t baremetal://10.10.70.10 scan cores

# Method 2: XSDB Backend (Through existing XSDB session)
# (Reads AIE registers directly via JTAG, no debug server needed)
aiedbg -t xsdb://muscaria18:3121 -d vek280 scan cores
aiedbg -t xsdb://HOST:3121 -d vek385 scan cores
```

---

## System Architecture

### Two Connection Methods for AIE Debugging

aiedbg supports **two independent connection methods** to access AIE hardware:

| Method | Protocol | Prerequisites | Use Cases |
|--------|----------|---------------|-----------|
| **Method 1: TCP/Baremetal** | TCP Binary Protocol | Debug server running on board | Automated debugging, AI agents, production |
| **Method 2: XSDB Backend** | JTAG Register Access | Active XSDB session | Development, immediate debugging, no firmware setup |

### Two-Phase Operation (Method 1 only)

| Phase | Tool | Purpose | Connection |
|-------|------|---------|------------|
| **Deploy** | `aiedbg-deploy` | Load firmware via JTAG | Serial/XSDB |
| **Debug** | `aiedbg` | Inspect AIE state | TCP :5555 or XSDB |

**Key insight:** Method 1 needs setup phase, Method 2 works with existing XSDB.

### Method 1: TCP/Baremetal Connection Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Your Laptop/Workstation                                                │
│                                                                         │
│  aiedbg -t baremetal://muscaria18:15555 scan cores                      │
│  ↓ TCP Binary Protocol v1.2                                            │
│                                                                         │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  JSON output for AI agents:                                     │    │
│  │  {"command": "tile list", "tiles": [...]}                       │    │
│  │  {"command": "scan cores", "cores": [...]}                      │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┼───────┘
                                 TCP connection                    │
                                                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Farm Host (muscaria18) - Proxy Server                                  │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  proxy.c listening on :15555                                    │    │
│  │  • Forwards to board 10.10.70.10:5555                          │    │
│  │  • Transparent TCP relay                                        │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┼───────┘
                            TCP over Ethernet                     │
                                                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  VEK280 Board - Dual APU Setup (Method 1)                               │
│                                                                         │
│  ┌─ APU Core 0 (Target 6) ─┐    ┌─ APU Core 1 (Target 7) ───────────┐   │
│  │ ResNet-18 Application   │    │ Debug Server Firmware             │   │
│  │ (your problematic code) │    │ • TCP server port :5555           │   │
│  │ Running & may be hung   │    │ • Binary protocol handler         │   │
│  └─────────────────────────┘    │ • Direct AIE register access      │   │
│                                 └────────────────┼──────────────────┘   │
│                                                  │ Hardware access      │
│                                                  ▼                      │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  AIE Array (38×11 tiles on VEK280)                              │    │
│  │  • Row 0: Shim (I/O)   • Rows 1-2: MemTile   • Rows 3-10: AIE  │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────┘
```

### Method 2: XSDB Backend Architecture (Your Current Setup)

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Your Laptop/Workstation                                                │
│                                                                         │
│  aiedbg -t xsdb://muscaria18:3121 -d vek280 scan cores                  │
│  ↓ Connects via existing XSDB session                                  │
│                                                                         │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  Same JSON output for debugging:                                │    │
│  │  {"command": "scan cores", "cores": [...]}                      │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┼───────┘
                              XSDB Protocol                       │
                                                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Farm Host (muscaria18) - XSDB Session (Updated Setup)                  │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  hw_server -stcp:0.0.0.0:3121 &                                 │    │
│  │  connect -url TCP:<board_ip>:3121                               │    │
│  │  • Connected to board JTAG                                      │    │
│  │  • aiedbg reuses this connection                                 │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────┼───────┘
                              JTAG over USB                       │
                                                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  VEK280 Board - Single Core Setup (Method 2)                            │
│                                                                         │
│  ┌─ APU Core 0 (Target 6 - Running) ──────────────────────────────────┐ │
│  │ ResNet-18 Application (your problematic code)                     │ │
│  │ • Running diagnostic transaction                                   │ │
│  │ • May be in MP timeout loops                                      │ │
│  │ • No debug server needed                                          │ │
│  └─────────────────────────────┼──────────────────────────────────────┘ │
│                                │                                        │
│  ┌─ JTAG TAP ─────────────────┐│                                        │
│  │ Direct register access     ││ App continues running                  │
│  │ via JTAG (from aiedbg)     ▼│                                        │
│  └────────────────────────────┼┘                                        │
│                               ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────┐    │
│  │  AIE Array (38×11 tiles on VEK280)                              │    │
│  │  • aiedbg reads registers while ResNet-18 runs                  │    │
│  │  • Non-invasive debugging via JTAG                              │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────┘
```

**Connection Flow Summary:**

**Method 1 (TCP/Baremetal):**
1. **Your laptop** runs `aiedbg -t baremetal://muscaria18:15555 scan cores`
2. **aiedbg CLI** connects to `muscaria18:15555` (proxy)
3. **Proxy** forwards request to `10.10.70.10:5555` (debug server on board)
4. **Debug server** processes request and reads AIE registers via XAie driver
5. **Response flows back** through proxy to your laptop
6. **JSON output** shows decoded register states for analysis

**Method 2 (XSDB Backend - Your Current Setup):**
1. **Your laptop** runs `aiedbg -t xsdb://muscaria18:3121 -d vek280 scan cores`
2. **aiedbg CLI** connects to existing XSDB session on muscaria18:3121
3. **XSDB session** directly reads AIE registers via JTAG TAP
4. **Register data** flows back through XSDB to aiedbg
5. **JSON output** shows same decoded register states without debug server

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

# Option 2: Debug server setup (updated connection method)
# Start hw_server and establish connection
hw_server -stcp:0.0.0.0:3121 &
connect -url TCP:<ip>:3121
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
- Real-time visualization with aiedbg show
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

