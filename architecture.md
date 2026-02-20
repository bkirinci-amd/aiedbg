# aiedbg Architecture

A GDB-like interactive debug tool for AMD AIE (AI Engine) hardware. Runs on x86 and makes the AIE array a white box -- inspect cores, locks, DMA channels, stream switches, and call stacks across all tiles.

## Design Philosophy: Pure Software Tool for Humans and AI Agents

**aiedbg is a pure software tool.** It contains no AI, no LLM, no machine learning, and no agent logic internally. Every command produces deterministic output derived entirely from hardware register reads and well-defined decode tables.

**aiedbg serves two classes of users:**

- **Human engineers** -- via the interactive CLI with rich text formatting, tab completion, command history, and contextual prompts. The same hands-on experience as using GDB directly.
- **AI agents and coding assistants** (Cursor, Claude Code, Copilot, etc.) -- via MCP server, JSON CLI mode, or Python API. Agents invoke commands, consume structured output, and reason about AIE hardware state programmatically.

Both user types interact with the same core tool. The difference is only the interface layer:

```
                    ┌───────────────────┐
                    │    aiedbg core    │
                    │  (Knowledge Layer │
                    │   + Backends)     │
                    └──┬─────┬──────┬──┘
                       │     │      │
          ┌────────────┘     │      └────────────┐
          ▼                  ▼                   ▼
  ┌───────────────┐  ┌──────────────┐  ┌──────────────────┐
  │ Interactive   │  │  CLI --json  │  │  MCP Server /    │
  │ CLI (human)   │  │  (scripts)   │  │  Python API (AI) │
  └───────┬───────┘  └──────┬───────┘  └────────┬─────────┘
          ▼                  ▼                   ▼
     Human engineer    Shell scripts       AI agents
                       CI/CD pipelines     (Cursor, Claude)
```

| Concern | Where it lives |
|---------|---------------|
| Register reading, decoding, formatting | **aiedbg** (deterministic, pure software) |
| Interactive exploration, visual inspection | **Human user** (via interactive CLI) |
| Automated reasoning, root cause analysis | **AI agent** (via MCP / JSON / API) |
| Hardware constraint knowledge (port limits, tile types) | **aiedbg** (encoded as data tables, not AI) |

Think of it like GDB: GDB itself has no AI -- it reads registers, decodes stack frames, and formats output. A human debugs interactively with it; an AI agent can script it for automated analysis. aiedbg follows the same model for AIE hardware.

## Overview

aiedbg connects to AIE hardware through two interchangeable backends (xsdb for real boards, a baremetal agent for QEMU simulation) and provides a unified tile-based command interface for debugging lock stalls, DMA hangs, stream switch misconfigurations, and core faults.

## System Architecture

```
┌─────────────────────────────────────────────────────┐
│                 x86 Host (Python)                   │
│                                                     │
│  ┌───────────────────────────────────────────────┐  │
│  │            aiedbg CLI (prompt_toolkit)         │  │
│  │  tile 0,3 > locks                             │  │
│  │  tile 0,3 > core status                       │  │
│  │  tile 0,3 > dma channels                      │  │
│  └──────────────────┬────────────────────────────┘  │
│                     │                               │
│  ┌──────────────────▼────────────────────────────┐  │
│  │         AIE Knowledge Layer                    │  │
│  │  - Register map (lock regs, DMA regs, SS regs)│  │
│  │  - Tile type detection (row → shim/mem/aie)   │  │
│  │  - Lock state decoder                         │  │
│  │  - DMA BD/channel status decoder              │  │
│  │  - Stream switch config decoder               │  │
│  │  - ELF symbol resolver + stack unwinder        │  │
│  └──────────────────┬────────────────────────────┘  │
│                     │                               │
│  ┌──────────────────▼────────────────────────────┐  │
│  │         Backend Interface (ABC)                │  │
│  │  read_reg(tile, addr) → u32                   │  │
│  │  write_reg(tile, addr, val)                   │  │
│  │  read_mem(tile, addr, size) → bytes           │  │
│  │  connect() / disconnect()                     │  │
│  └────────┬─────────────────────┬────────────────┘  │
│           │                     │                   │
│  ┌────────▼────────┐  ┌────────▼────────────────┐  │
│  │  XsdbBackend    │  │  QemuAgentBackend       │  │
│  │  TCP → xsdb     │  │  TCP → APU agent        │  │
│  │  TCL server     │  │  JSON-RPC               │  │
│  └─────────────────┘  └─────────────────────────┘  │
└─────────────────────────────────────────────────────┘
         │ TCP                        │ TCP
         ▼                            ▼
  ┌──────────────┐        ┌───────────────────────┐
  │  xsdb TCL    │        │  QEMU                 │
  │  server      │        │  ┌─────────────────┐  │
  │  (real HW)   │        │  │ APU baremetal C  │  │
  │              │        │  │ debug agent      │  │
  │              │        │  │ (XAie APIs)      │  │
  └──────────────┘        │  └─────────────────┘  │
                          └───────────────────────┘
```

## Component Details

### 1. CLI Layer (`aiedbg`)

The interactive command-line interface, built with Python `prompt_toolkit`.

**Navigation model: tile-based hierarchy.** The user selects a tile by coordinate, then inspects resources within that tile.

```
aiedbg> connect qemu 192.168.1.10:5555
Connected to QEMU agent (AIEML, 38 cols x 11 rows)

aiedbg> tile list
  tile(0,0)  Shim     tile(1,0)  Shim     tile(2,0)  Shim   ...
  tile(0,1)  MemTile  tile(1,1)  MemTile  tile(2,1)  MemTile...
  tile(0,2)  MemTile  tile(1,2)  MemTile  tile(2,2)  MemTile...
  tile(0,3)  AIE      tile(1,3)  AIE      tile(2,3)  AIE    ...
  ...

aiedbg> tile 0,3
tile(0,3) AIE>

tile(0,3) AIE> core status
  State:   RUNNING
  PC:      0x00002A40  (kernel_main+0x120)
  SP:      0x00007FE0

tile(0,3) AIE> locks
  Lock  0: value=2   (available)
  Lock  1: value=0   (acquired)
  Lock  2: value=-1  *** STUCK ***
  ...

tile(0,3) AIE> bt
  #0  0x00002A40  kernel_main+0x120       (kernel.cc:45)
  #1  0x00001F00  _main+0x28              (crt0.s:12)

tile(0,3) AIE> dma
  Channel 0 (S2MM): RUNNING  BD=3  bytes=512/1024
  Channel 1 (MM2S): IDLE

tile(0,3) AIE> ss
  SOUTH:0 (slave) → NORTH:0 (master)  circuit-switched
  DMA:0  (slave) → EAST:0  (master)   packet-switched  PktId=1

aiedbg> tile 1,1
tile(1,1) MemTile> locks
  Lock  0: value=64  (available)
  Lock 63: value=-1  *** STUCK ***

tile(1,1) MemTile> back
aiedbg>
```

**Global commands** (work without switching to a tile):

| Command | Description |
|---------|-------------|
| `connect <backend> <host:port>` | Connect to xsdb or QEMU agent |
| `disconnect` | Close connection |
| `tile list` | List all tiles with types |
| `tile <col>,<row>` | Switch context to a tile |
| `scan locks` | Scan ALL tiles for stuck locks |
| `scan dma` | Scan ALL tiles for stuck DMA channels |
| `scan cores` | Show status of all AIE cores |
| `help` | Command reference |

**Tile-scoped commands** (operate on the currently selected tile):

| Command | Description |
|---------|-------------|
| `core status` | Show core state, PC, SP |
| `bt` | Backtrace (stack unwinding with ELF symbols) |
| `locks` | List all lock values and states |
| `lock <id>` | Show details for a specific lock |
| `dma` | Show all DMA channel statuses |
| `dma bd <n>` | Show buffer descriptor details |
| `ss` | Show stream switch configuration |
| `reg <addr>` | Raw register read |
| `reg <addr> <val>` | Raw register write |
| `mem <addr> <len>` | Read tile data memory |

### 2. AIE Knowledge Layer

The core intelligence of the tool. Translates raw register values into human-readable debug information.

**Modules:**

| Module | Responsibility |
|--------|----------------|
| `tile_map.py` | AIEML tile type detection from (col, row). Row 0 = Shim, Row 1-2 = MemTile, Row 3+ = AIE. Maps tile type to register base addresses. |
| `lock_decoder.py` | Reads lock registers, interprets values. Detects stuck locks (value stuck at acquire threshold). Knows lock counts per tile type (AIE/Shim: 16, MemTile: 64). |
| `dma_decoder.py` | Reads DMA BD and channel status registers. Decodes BD chain state, transfer progress, stall reasons. Knows BD/channel limits per tile type. |
| `ss_decoder.py` | Reads stream switch configuration registers. Decodes circuit-switched and packet-switched routes. Validates port type availability per tile type (e.g., MemTile has no EAST/WEST). |
| `core_decoder.py` | Reads core status, PC, SP registers. Detects core states: RUNNING, STALLED, DISABLED, DONE, ERROR. |
| `stack_unwinder.py` | Given PC and SP from core registers, walks stack frames using frame pointer chain. Resolves addresses to function names and source lines using ELF symbol table + DWARF debug info. |
| `elf_resolver.py` | Loads ELF files for AIE cores. Provides symbol lookup (address → function+offset) and source line mapping (address → file:line). |

**Register address scheme:**

Each tile type has a known base address offset in the AIE memory map. The knowledge layer computes absolute addresses:

```
abs_addr = device_base + col * col_stride + row * row_stride + reg_offset
```

The knowledge layer sends `read_reg(tile, abs_addr)` to the backend and decodes the result.

### 3. Backend Interface

Abstract base class with minimal surface area:

```python
class Backend(ABC):
    @abstractmethod
    def connect(self, host: str, port: int) -> None: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def read_reg(self, col: int, row: int, addr: int) -> int: ...

    @abstractmethod
    def write_reg(self, col: int, row: int, addr: int, val: int) -> None: ...

    @abstractmethod
    def read_mem(self, col: int, row: int, addr: int, size: int) -> bytes: ...
```

All AIE interpretation happens above this interface. Backends are pure data transport.

### 4. XsdbBackend

Connects to xsdb running as a TCL server on a remote host (or localhost).

**Connection:** TCP socket to xsdb's TCL server port.

**Translation:** Maps `read_reg(col, row, addr)` to xsdb TCL commands:

```tcl
# Read a 32-bit register at an AIE tile address
mrd -force 0x20000000000 + <computed_offset>
```

**Parsing:** Extracts hex values from xsdb's text response.

**Use case:** Debugging on real hardware. xsdb connects to the board via JTAG, aiedbg connects to xsdb over the network.

### 5. QemuAgentBackend

Connects to a baremetal C debug agent running on the APU inside QEMU.

**Protocol:** JSON-RPC 2.0 over TCP.

**Request/response examples:**

```json
// Read register
→ {"jsonrpc":"2.0","id":1,"method":"read_reg","params":{"col":0,"row":3,"addr":224}}
← {"jsonrpc":"2.0","id":1,"result":{"value":3735928559}}

// Read memory block
→ {"jsonrpc":"2.0","id":2,"method":"read_mem","params":{"col":0,"row":3,"addr":4096,"size":256}}
← {"jsonrpc":"2.0","id":2,"result":{"data":"DEADBEEF..."}}

// Write register
→ {"jsonrpc":"2.0","id":3,"method":"write_reg","params":{"col":0,"row":3,"addr":224,"value":0}}
← {"jsonrpc":"2.0","id":3,"result":{"ok":true}}
```

### 6. APU Baremetal Debug Agent

A minimal C program running on the APU (ARM Cortex-A) inside QEMU or on real hardware.

**Responsibilities:**
- Listen on a TCP port for JSON-RPC connections
- Parse JSON-RPC requests
- Execute XAie register read/write via `XAie_Read32` / `XAie_Write32` or memory-mapped IO
- Return results as JSON-RPC responses

**Size target:** < 500 lines of C (excluding JSON parser library).

**Dependencies:**
- XAie driver headers (`xaiengine.h`) for register access
- A minimal JSON parser (e.g., cJSON, or hand-rolled for baremetal)
- lwIP or bare sockets for TCP (depending on baremetal BSP)

**Startup:**

```c
int main() {
    XAie_DevInst dev;
    // Initialize XAie device
    aie_init(&dev);
    // Start TCP server on port 5555
    tcp_server_start(5555, &dev);
    // Event loop: accept connections, parse JSON-RPC, dispatch
    tcp_server_run();
}
```

## Data Flow

A typical debug command flows through the system as follows:

```
User types: "locks"
     │
     ▼
CLI parses command, knows current tile is (0,3)
     │
     ▼
AIE Knowledge Layer:
  - tile_map: (0,3) → AIE tile, 16 locks
  - lock_decoder: needs to read 16 lock registers
  - Computes register addresses for lock 0..15
     │
     ▼
Backend.read_reg(0, 3, lock_0_addr) → 0x00000002
Backend.read_reg(0, 3, lock_1_addr) → 0x00000000
Backend.read_reg(0, 3, lock_2_addr) → 0xFFFFFFFF
  ...
     │
     ▼
lock_decoder interprets:
  - Lock 0: value=2 (available)
  - Lock 1: value=0 (acquired)
  - Lock 2: value=-1 (STUCK)
     │
     ▼
CLI formats and displays:
  Lock  0: value=2   (available)
  Lock  1: value=0   (acquired)
  Lock  2: value=-1  *** STUCK ***
```

## Stack Unwinding

The backtrace feature (`bt` command) works as follows:

1. **Read PC and SP** from the AIE core status registers
2. **Load the ELF** for this tile (user provides path at startup or via `elf load <tile> <path>`)
3. **Resolve PC** to function name + offset using the ELF symbol table
4. **Walk the stack:**
   - Read frame pointer (FP) from current stack frame
   - Read return address (RA) from frame
   - Resolve RA to function name
   - Follow FP chain until it reaches 0 or stack base
5. **DWARF info** (if available): resolve addresses to source file and line number

This requires understanding the AIE core's calling convention (how FP and RA are stored in stack frames).

## AIEML Device Geometry

aiedbg targets AIEML (Versal AI Core) devices:

| Parameter | Value |
|-----------|-------|
| Columns | 38 |
| Total rows | 11 |
| Row 0 | Shim tiles (NoC interface, DDR) |
| Row 1-2 | MemTiles (large memory, DMA relay) |
| Row 3-10 | AIE compute tiles (cores, local memory) |
| Locks per AIE/Shim tile | 16 |
| Locks per MemTile | 64 |
| DMA BDs per AIE/MemTile | 16 |
| DMA BDs per Shim | 48 |
| DMA channels per AIE/MemTile | 2 |
| DMA channels per Shim | 6 |

## Project Structure

```
aiedbg/
├── architecture.md              # This document
├── README.md                    # Quick start and usage
├── setup.py                     # Python package setup
├── requirements.txt             # Python dependencies
│
├── aiedbg/                      # Python package (x86 debugger)
│   ├── __init__.py
│   ├── cli.py                   # Interactive CLI (prompt_toolkit)
│   ├── knowledge/               # AIE knowledge layer
│   │   ├── tile_map.py          # Tile type detection
│   │   ├── lock_decoder.py      # Lock register decoder
│   │   ├── dma_decoder.py       # DMA BD/channel decoder
│   │   ├── ss_decoder.py        # Stream switch decoder
│   │   ├── core_decoder.py      # Core status decoder
│   │   ├── stack_unwinder.py    # Stack frame walker
│   │   └── elf_resolver.py      # ELF symbol/DWARF resolver
│   ├── backend/                 # Backend implementations
│   │   ├── base.py              # Abstract Backend interface
│   │   ├── xsdb.py              # xsdb TCL server backend
│   │   └── qemu_agent.py        # QEMU APU agent backend
│   └── protocol/
│       └── jsonrpc.py           # JSON-RPC client helpers
│
├── agent/                       # APU baremetal debug agent (C)
│   ├── main.c                   # Entry point, TCP server loop
│   ├── jsonrpc_handler.c        # JSON-RPC parser + dispatcher
│   ├── aie_access.c             # XAie register read/write wrapper
│   ├── tcp_server.c             # Minimal TCP server
│   ├── cJSON.c / cJSON.h        # JSON parser (vendored)
│   └── Makefile                 # Build with XAie SDK
│
└── tests/
    ├── test_lock_decoder.py
    ├── test_dma_decoder.py
    ├── test_tile_map.py
    └── mock_backend.py          # Mock backend for unit testing
```

## Technology Choices

| Component | Technology | Rationale |
|-----------|-----------|-----------|
| x86 CLI | Python 3.10+ with prompt_toolkit | Rich interactive CLI, tab completion, history, easy to extend |
| ELF parsing | pyelftools | Pure Python ELF/DWARF parser, no native dependencies |
| JSON-RPC client | Custom (thin wrapper over socket + json) | Minimal dependency, full control |
| APU agent | Baremetal C | Minimal footprint, direct XAie API access, no OS dependency |
| JSON parsing (agent) | cJSON | Single-file, widely used, MIT license |
| TCP (agent) | lwIP or BSP sockets | Standard baremetal TCP stack |
| xsdb backend | TCP socket + text parsing | xsdb TCL server protocol is text-based |
