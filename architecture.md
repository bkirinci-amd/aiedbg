# aiedbg Architecture

This document explains what **aiedbg** can do NOW versus what's planned, how the system is structured, and the debugging workflow.

---

## What aiedbg Does (Current vs Future)

### Currently Implemented Features

**Basic AIE register/memory access:**
- **Device geometry** - Get AIE tile array dimensions and types (shim/mem/aie)
- **Core status analysis** - Read 0x32004 register on all AIE cores with decoded flags
- **Register access** - Read/write registers via tile coordinates or full MMIO addresses
- **Memory inspection** - Read tile memory (up to 256 words per request)
- **Multi-board support** - VCK190 (AIE Gen1), VEK280/VEK385 (AIE Gen2)
- **Flexible connections** - Direct TCP, proxy through farm hosts, multiple target formats

**Commands that work NOW:**
```bash
python3 -m aiedbg --json tile list                    # Get device geometry
python3 -m aiedbg --json scan cores                   # Read 0x32004 on all AIE cores
python3 -m aiedbg --json reg read COL ROW ADDR        # Read tile-relative register
python3 -m aiedbg --json reg write COL ROW ADDR VALUE # Write tile register
python3 -m aiedbg --json reg read-mmio MMIO_ADDR      # Read via full 64-bit MMIO address
python3 -m aiedbg --json reg write-mmio MMIO_ADDR VALUE # Write via full MMIO address
python3 -m aiedbg --json mem read COL ROW ADDR SIZE   # Read tile memory (≤256 words)
```

**Connection methods that work NOW:**
```bash
# Proxy connection (recommended for AI agents)
export AIEDBG_PROXY_HOST=farmhost  # e.g., muscaria18
export AIEDBG_PROXY_PORT=15555
python3 -m aiedbg --json scan cores    # Routes through proxy automatically

# Direct connection with per-command host
python3 -m aiedbg scan cores --host 10.10.70.10

# Global target specification
python3 -m aiedbg -t baremetal://10.10.70.10 scan cores

# MMIO addressing examples
python3 -m aiedbg --json reg read-mmio 0x20000332004      # Core status for tile (0,3)
python3 -m aiedbg --json reg read 0 3 0x32004             # Same register via coordinates
```

### Planned Future Features

**Advanced debugging (NOT YET IMPLEMENTED):**
- **Tile-based navigation** - `tile 0,3` to switch context per tile
- **Lock debugging** - `scan locks` to find stuck locks across array
- **DMA inspection** - `scan dma` for channel status and transfer debugging
- **Stream switch analysis** - Circuit/packet-switched route debugging
- **Call stack analysis** - `bt` for backtrace with ELF symbol resolution
- **Interactive REPL** - Context-aware debugging shell

---

## System Architecture

### Two-Phase Operation

| Phase | Tool | Purpose | Connection |
|-------|------|---------|------------|
| **Deploy** | `aiedbg-deploy` | Load firmware via JTAG | Serial/XSDB |
| **Debug** | `python3 -m aiedbg` | Inspect AIE state | TCP :5555 |

**Key insight:** JTAG loads firmware, TCP inspects runtime state.

### Network Architecture & TCP Connection Flow

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Your Laptop/Workstation                                                │
│                                                                         │
│  python3 -m aiedbg --json tile list                                     │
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
│  VEK280 Board - Versal ACAP with Dual APU Configuration                 │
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
│  │  │  Rows 3-10: AIE compute cores (304 cores total)         │    │    │
│  │  │                                                         │    │    │
│  │  │  Each core has:                                         │    │    │
│  │  │  - Status register 0x32004 (enable, reset, stalls)      │    │    │
│  │  │  - Memory (up to 256 words readable)                    │    │    │
│  │  │  - Lock registers, DMA registers                        │    │    │
│  │  └─────────────────────────────────────────────────────────┘    │    │
│  └─────────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────────┘
```

**Connection Flow Summary:**
1. **Your laptop** runs `python3 -m aiedbg --json scan cores`
2. **aiedbg CLI** connects to `muscaria18:15555` (proxy)
3. **Proxy** forwards request to `10.10.70.10:5555` (board)
4. **Debug server** processes request and reads AIE registers
5. **Response flows back** through proxy to your laptop
6. **JSON output** shows decoded register states for analysis

---

## Complete Setup Process

### What `aiedbg-setup --board vek280-4` Does

**One command automates this entire flow:**

| Step | Manual Commands | What it Does |
|------|-----------------|--------------|
| **1. Farm Discovery** | `/proj/systest/bin/cluster-ping vek280` | Find which farm host controls vek280-4 → muscaria18 |
| **2. Console Monitor** | `ssh muscaria18; /opt/systest/common/bin/systest-client; connect com0` | Watch board startup messages |
| **3. Build Proxy** | `scp proxy/proxy.c muscaria18:~/aiedbg_proxy.c; gcc -o ~/aiedbg-tcp-forward ~/aiedbg_proxy.c` | Compile TCP forwarder on farm |
| **4. Start Proxy** | `~/aiedbg-tcp-forward 15555 10.10.70.10 5555 &` | Launch background tunnel: laptop→farm→board |
| **5. Deploy Debug Server** | `aiedbg-deploy --board vek280-4` | Upload debug firmware to board's second APU core |
| **6. Test Connection** | `python3 -m aiedbg --json tile list` | Verify end-to-end debugging works |

### Why the Proxy is Needed

**Problem:** Your laptop cannot directly connect to the board
- Board is on isolated lab network (10.10.70.x)
- Only farm computers can reach boards via Ethernet
- Your laptop can reach farm computers via SSH

**Solution:** TCP tunnel through the farm computer
```
Laptop ─SSH─> Farm Host ─Ethernet─> Board
       :15555        :15555 → :5555
```

**Proxy Code:** Simple C program (`proxy/proxy.c`) that:
- Listens on port 15555
- Forwards all data to board:5555
- Enables transparent debugging from your laptop

### Automated vs Manual Setup

**Automated (recommended):**
```bash
aiedbg-setup --board vek280-4    # All steps in one command
export AIEDBG_PROXY_HOST=muscaria18
export AIEDBG_PROXY_PORT=15555
python3 -m aiedbg --json scan cores
```

**Manual (for troubleshooting):**
```bash
# Step by step (see buildfromsrc.md for complete commands)
FARM_HOST=$(/proj/systest/bin/cluster-ping vek280 | grep vek280-4 | awk '{print $2}')
ssh $FARM_HOST  # Build and start proxy manually
aiedbg-deploy --board vek280-4  # Deploy debug server
export AIEDBG_PROXY_HOST=$FARM_HOST
export AIEDBG_PROXY_PORT=15555
python3 -m aiedbg --json tile list  # Test connection
```

---

## Binary Protocol (What Works Now)

The debug server implements 4 opcodes over TCP port 5555:

| Opcode | Function | CLI Command | What it reads |
|--------|----------|-------------|---------------|
| 0x01 | Device info | `tile list` | Device geometry (rows, cols) |
| 0x02 | Register read | `reg read`, `scan cores` | 32-bit register at tile coordinate |
| 0x03 | Register write | `reg write` | 32-bit register write |
| 0x04 | Memory read | `mem read` | Tile memory (≤256 words) |

**Wire format:** Length-prefixed binary frames, little-endian
**Host output:** JSON with `--json` flag for AI agent consumption

### Current Core Status Analysis

The most useful current feature is core status analysis via register 0x32004:

**Decoded flags (from `aiedbg/core_status.py`):**
- Enable (bit 0), Reset (bit 1)
- Memory_Stall (bits 2-5: N/S/E/W directions)
- Lock_Stall (bits 6-9: N/S/E/W directions)
- Debug_Halt, Error_Halt, Core_Done, ECC_Error_Stall, etc.

**Example output:**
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

---

## VEK280 AIE Array Layout

**Typical VEK280 geometry (verified via `tile list`):**
- **38 columns × 11 rows = 418 total tiles**
- **Row 0:** Shim tiles (I/O interface)
- **Rows 1-2:** MemTiles (memory hierarchy)
- **Rows 3-10:** AIE compute cores (304 cores)

**Coordinate system:** (col, row) where col=0-37, row=0-10

### VEK280 Board Compatibility

**Working Engineering Boards:**
- vek280-1, vek280-3, vek280-4, vek280-5 (tested and working)

**Known Issues:**
- **vek280-2**: Ethernet PHY autonegotiation failure (hardware fault)
- **vek280-6+**: Production boards may require different BOOT.BIN (compatibility issues)

---

## Debugging Workflow

### Option 1: Automated Setup (RECOMMENDED)
```bash
# Combined proxy + debug server setup (ResNet flow a-e)
aiedbg-setup --board vek280-4

# Sets up:
# - Farm host discovery
# - Console monitoring
# - Proxy build and deployment
# - Debug server to target 7
# - Network verification + connection test
```

### Option 2: Full Board Deployment (when needed)
```bash
# Complete deployment: BOOT.BIN + customer app + debug server
aiedbg-deploy --board vek280-4 --boot-bin ~/Vek280BOOT.BIN --customer-elf ~/vek280.elf
# Deploys: tar 11 (BOOT.BIN), tar 6 (customer app), tar 7 (debug server)

# Then set up proxy manually (see buildfromsrc.md for steps)
```

### Option 3: Debug Server Only (board already deployed)
```bash
# Attach debug server only (if board already has BOOT + customer ELF)
aiedbg-deploy --board vek280-4
# Deploys: tar 7 (debug server only)

# Then set up proxy manually
```

### Environment Configuration
```bash
# Automatically set by aiedbg-setup or configure manually:
export AIEDBG_PROXY_HOST=farmhost  # e.g., muscaria18
export AIEDBG_PROXY_PORT=15555
export AIEDBG_NO_TIMEOUT=1
export BOARD_TYPE=VEK280
export BOARD_IP=10.10.70.10
```

### Connection Verification
```bash
# aiedbg-setup automatically tests the connection by:
# 1. Setting AIEDBG_PROXY_HOST and AIEDBG_PROXY_PORT environment variables
# 2. Running: python3 -m aiedbg --json tile list
# 3. Verifying the command succeeds (return code 0)
#
# This tests the full chain: aiedbg → proxy → debug server → AIE hardware
```

### Using aiedbg Commands (after setup)
```bash
# Phase 1: Get device architecture
python3 -m aiedbg --json tile list

# Phase 2: Survey all core states
python3 -m aiedbg --json scan cores

# Phase 3: Targeted register analysis
python3 -m aiedbg --json reg read 0 3 0x32004    # Specific tile
python3 -m aiedbg --json mem read 0 3 0x0 16     # Memory inspection
```

---

## What's Missing (Future Implementation)

### Advanced Register Knowledge

**Current limitation:** Only 0x32004 (core status) is fully decoded. Future work requires:
- Lock register addresses and decode logic
- DMA register addresses and channel status decode
- Stream switch register addresses and routing decode
- Program counter and stack pointer registers

### Interactive Debugging

**Planned features:**
```bash
# Future tile-context debugging (NOT IMPLEMENTED)
aiedbg> tile 0,3           # Switch to specific tile context
tile(0,3)> locks           # Show lock status for this tile
tile(0,3)> dma             # Show DMA channels for this tile
tile(0,3)> bt              # Show call stack for this tile
```

### Knowledge Layer Architecture (Future)

```
                    ┌─────────────────────┐
                    │  Knowledge layer    │
                    │  - lock_decoder     │
                    │  - dma_decoder      │
                    │  - elf_resolver     │
                    └─────────┬───────────┘
                              │
              ┌────────────────────────┐
              │   Backend interface    │
              │   read_reg / write_reg │
              │   read_mem             │
              └───────┬────────────────┘
                      │
         ┌────────────┴─────────────┐
         ▼                          ▼
┌─────────────────┐    ┌─────────────────────┐
│  Baremetal TCP  │    │  Future: xsdb/QEMU  │
│  (current)      │    │  (not implemented)  │
│  port 5555      │    │                     │
└─────────────────┘    └─────────────────────┘
```

---

## Current Use Cases

**What works well today:**
1. **Systematic failure analysis** - Use `scan cores` to identify stuck/failed tiles
2. **Hardware state validation** - Verify AIE cores are in expected state after deployment
3. **Pattern recognition** - Distinguish systematic vs isolated failures across tile array
4. **AI agent integration** - JSON output enables automated diagnosis

**What requires future work:**
1. **Lock debugging** - Finding deadlocks and contention
2. **DMA analysis** - Transfer status and bottleneck identification
3. **Stream routing** - Circuit/packet switch configuration debugging
4. **Call stack analysis** - Runtime execution tracing with symbols

---

## Summary

**aiedbg today:** Low-level register access tool with good core status analysis
**aiedbg future:** Comprehensive AIE debugging environment with domain knowledge

The current implementation provides a solid foundation for systematic AIE debugging, especially for AI agents that can interpret register patterns and provide systematic analysis.
