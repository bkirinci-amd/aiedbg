# AIEdbg — Architecture & Roadmap

March 2026

Purpose: bridge the current TCP debug prototype to the AIEdbg product direction.

Related: [AIE_DEBUG_DESIGN.md](AIE_DEBUG_DESIGN.md) (current protocol & file map) · [AIEDEBUG_NEXT_STEPS.md](../../example/resnet_debug_adapter/AIEDEBUG_NEXT_STEPS.md)

---

## 1. Current prototype

The remote TCP debug channel is implemented: a binary protocol server on VEK280 baremetal (lwIP + XAie) with a Python client on x86. This is the transport + command plane for a future AIEdbg tool.

```
x86 host                                VEK280 APU (baremetal)
  resnet_binary_client.py ──TCP:5555──► debug_server.c ──► aie_debug_handler ──► xaie_integration ──► XAie_* ──► AIE
                                        (lwIP, BOOT.BIN)
```

See [AIE_DEBUG_DESIGN.md](AIE_DEBUG_DESIGN.md) for the wire protocol, file map, and deployment instructions.

### Automated deployment

`clients/aie_debug_attach.py` automates the full lifecycle: board discovery via cluster-ping, power cycling via systest, XSDB programming via TCL scripts, target status inspection, and TCP probe of the debug server.

APU selection modes (`--apu-mode`):

| Mode | Behavior | Use case |
|------|----------|----------|
| `primary` | First Running APU core (default) | Lab owns the board, single application |
| `free` | First idle APU core, preferring higher core # | Debug server alongside a running customer app |
| `explicit` | Fixed xsdb tar index (`--apu-tar N`) | Known target, CI/CD |

The `free` mode correctly identifies idle cores from the xsdb `targets` output. The actual dual-APU deployment (debug server on one A72, customer app on the other) requires BSP/memory/linker support not yet available — today, `device program` of BOOT.BIN replaces the entire PS image.

See [TCP_WITH_AI_AGENT.md](../../example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md) for Claude Code / agent instructions.

---

## 2. Next tasks

### 2.1 Existing solution analysis

Study cuda-dbg, rcom-dbg, and Vitis-AI debugger — their architectures, wire protocols, UX, and limitations. Produce a comparison table and gap analysis against what Versal AIE + aiebaremetal need.

### 2.2 AIEdbg development plan

Formal plan covering: existing solution analysis summary, goal definition, architecture, dataset (golden traces for regression), and testing strategy.

### 2.3 AIEdbg low-level API layer

Define a stable, versioned API (C or IDL) for debug operations. The current `handle_*` + `xaie_debug_*` functions are the starting surface — formalize names, error codes, and semantics. Must support Python bindings, MCP/IDE plugins, and automated agents.

---

## 3. AIEdbg target architecture

A GDB-like interactive debug tool for AMD AIE (AI Engine) hardware.

Debug lock stalls, DMA hangs, stream switch misconfigurations, and core faults with a unified command interface that works against both real hardware (via xsdb) and simulation (via QEMU).

### Design philosophy

aiedbg is a pure software tool — no AI, no LLM, no agent logic internally. Every command produces deterministic output from hardware register reads and decode tables. Human engineers use it interactively (like GDB). AI agents use it via MCP server, JSON CLI mode, or Python API.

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
  └───────────────┘  └──────────────┘  └──────────────────┘
```

### Features

- Tile-based navigation — `tile 0,3` to switch context, then inspect core, locks, DMA, stream switch
- Lock debugging — scan all tiles for stuck locks, inspect individual lock values
- DMA inspection — view channel status, BD chains, transfer progress, stall reasons
- Stream switch analysis — decode circuit-switched and packet-switched routes per tile
- Call stack — `bt` for full backtrace with ELF symbol and DWARF source line resolution
- Dual backend — same commands work against xsdb (real HW) or baremetal agent (QEMU/board)
- Global scans — `scan locks`, `scan dma`, `scan cores` across the entire AIE array

### AI/Agent integration

| Mode | Use case | Example |
|------|----------|---------|
| MCP Server | Cursor, Claude Code — agent calls tools natively | `python -m aiedbg.mcp_server` |
| CLI --json | Shell-based agents, scripts, CI/CD | `aiedbg --json scan locks` |
| Python API | Python agent frameworks, custom toolchains | `from aiedbg.api import AieDebugger` |

### System architecture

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
│  │  XsdbBackend    │  │  BaremetalBackend        │  │
│  │  TCP → xsdb     │  │  TCP → APU agent        │  │
│  │  TCL server     │  │  binary protocol        │  │
│  └─────────────────┘  └─────────────────────────┘  │
└─────────────────────────────────────────────────────┘
         │ TCP                        │ TCP
         ▼                            ▼
  ┌──────────────┐        ┌───────────────────────┐
  │  xsdb TCL    │        │  VEK280 / QEMU        │
  │  server      │        │  ┌─────────────────┐  │
  │  (real HW)   │        │  │ APU baremetal C  │  │
  │              │        │  │ debug server     │  │
  │              │        │  │ (XAie APIs)      │  │
  └──────────────┘        │  └─────────────────┘  │
                          └───────────────────────┘
```

### CLI usage example

```
aiedbg> connect baremetal 10.10.70.10:5555
Connected to VEK280 agent (AIEML, 38 cols x 11 rows)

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

tile(0,3) AIE> bt
  #0  0x00002A40  kernel_main+0x120       (kernel.cc:45)
  #1  0x00001F00  _main+0x28              (crt0.s:12)

tile(0,3) AIE> dma
  Channel 0 (S2MM): RUNNING  BD=3  bytes=512/1024
  Channel 1 (MM2S): IDLE

tile(0,3) AIE> ss
  SOUTH:0 (slave) → NORTH:0 (master)  circuit-switched
  DMA:0  (slave) → EAST:0  (master)   packet-switched  PktId=1

aiedbg> scan locks
  tile(0,3) Lock 2: STUCK (value=-1)
  tile(1,1) Lock 63: STUCK (value=-1)
  2 stuck locks found across 418 tiles
```

### Global commands

| Command | Description |
|---------|-------------|
| `connect <backend> <host:port>` | Connect to xsdb or baremetal agent |
| `disconnect` | Close connection |
| `tile list` | List all tiles with types |
| `tile <col>,<row>` | Switch context to a tile |
| `scan locks` | Scan all tiles for stuck locks |
| `scan dma` | Scan all tiles for stuck DMA channels |
| `scan cores` | Show status of all AIE cores |

### Tile-scoped commands

| Command | Description |
|---------|-------------|
| `core status` | Show core state, PC, SP |
| `bt` | Backtrace with ELF symbols |
| `locks` | List all lock values and states |
| `lock <id>` | Show details for a specific lock |
| `dma` | Show all DMA channel statuses |
| `dma bd <n>` | Show buffer descriptor details |
| `ss` | Show stream switch configuration |
| `reg <addr>` | Raw register read |
| `reg <addr> <val>` | Raw register write |
| `mem <addr> <len>` | Read tile data memory |

### Knowledge layer modules

| Module | Responsibility |
|--------|----------------|
| `tile_map.py` | Tile type detection from (col, row). Row 0 = Shim, 1–2 = MemTile, 3+ = AIE |
| `lock_decoder.py` | Lock register reads, stuck detection. AIE/Shim: 16 locks, MemTile: 64 |
| `dma_decoder.py` | DMA BD and channel status. Decodes transfer progress and stall reasons |
| `ss_decoder.py` | Stream switch config. Circuit-switched and packet-switched route decode |
| `core_decoder.py` | Core status, PC, SP. States: RUNNING, STALLED, DISABLED, DONE, ERROR |
| `stack_unwinder.py` | Stack frame walking via FP chain. Resolves to function names + source lines |
| `elf_resolver.py` | ELF symbol table + DWARF debug info for address resolution |

Register address scheme:

```
abs_addr = device_base + col * col_stride + row * row_stride + reg_offset
```

### Backend interface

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

### XsdbBackend

Connects to xsdb running as a TCL server. Maps `read_reg(col, row, addr)` to `mrd -force <computed_addr>` and parses the hex response.

### BaremetalBackend

Connects to the baremetal debug server (the current prototype) running on VEK280 or inside QEMU. Uses the binary protocol (length-prefixed frames on TCP 5555) defined in `binary_protocol.h`.

### AIEML device geometry

| Parameter | Value |
|-----------|-------|
| Columns | 38 |
| Total rows | 11 |
| Row 0 | Shim tiles (NoC interface, DDR) |
| Row 1–2 | MemTiles (large memory, DMA relay) |
| Row 3–10 | AIE compute tiles (cores, local memory) |
| Locks per AIE/Shim tile | 16 |
| Locks per MemTile | 64 |
| DMA BDs per AIE/MemTile | 16 |
| DMA BDs per Shim | 48 |
| DMA channels per AIE/MemTile | 2 |
| DMA channels per Shim | 6 |

### Planned project structure

```
aiedbg/
├── aiedbg/                      # Python package (x86 debugger)
│   ├── cli.py                   # Interactive CLI (prompt_toolkit)
│   ├── knowledge/               # AIE knowledge layer
│   │   ├── tile_map.py
│   │   ├── lock_decoder.py
│   │   ├── dma_decoder.py
│   │   ├── ss_decoder.py
│   │   ├── core_decoder.py
│   │   ├── stack_unwinder.py
│   │   └── elf_resolver.py
│   ├── backend/
│   │   ├── base.py              # Abstract Backend interface
│   │   ├── xsdb.py              # xsdb TCL server backend
│   │   └── baremetal.py         # Binary protocol backend
│   └── mcp_server.py           # MCP server for AI agents
│
└── tests/
    ├── test_lock_decoder.py
    ├── test_dma_decoder.py
    ├── test_tile_map.py
    └── stub_backend.py          # In-process test double
```

### Technology choices

| Component | Technology | Rationale |
|-----------|-----------|-----------|
| x86 CLI | Python 3.10+ with prompt_toolkit | Rich interactive CLI, tab completion, history |
| ELF parsing | pyelftools | Pure Python ELF/DWARF parser |
| Backend protocol | Binary (length-prefixed) | Matches current prototype, minimal overhead |
| APU agent | Baremetal C | Minimal footprint, direct XAie API access |
| TCP (agent) | lwIP | Standard baremetal TCP stack |
| xsdb backend | TCP socket + text parsing | xsdb TCL server protocol is text-based |
