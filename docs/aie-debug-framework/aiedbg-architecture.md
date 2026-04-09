# AIEdbg — architecture

**Status:** April 2026. Phase 0 (transport) complete; **Phase 1 (knowledge layer) implemented**.

## Current Working Architecture (April 2026)

The working development flow described in `README.md` is implemented and hardware-verified:

```
Farm Host (x86)                           VEK280 APU (baremetal, A72 #1)
  resnet_binary_client.py  ──TCP:5555──►    debug_server.c
  python3 -m aiedbg                         ├── binary_protocol.h
  from aiedbg.api import AieDebugger        ├── aie_debug_handler.c
                                            └── xaie_integration.c ──► XAie_Read32() ──► AIE
```

**What works today:**
- SSH to farm host + TCP binary protocol to VEK280
- `aiedbg scan locks`, `aiedbg scan dma`, `aiedbg scan performance` with `--json`
- Python API: `AieDebugger` class with comprehensive methods
- Knowledge layer: 6 modules (core, lock, DMA decoders + ELF/stack analysis)
- 78 tests covering all functionality

**For current implementation details:** See `CURRENT_IMPLEMENTATION_STATUS.md` in repo root.

---

## 1. What exists today

A binary TCP debug channel from x86 to VEK280 baremetal AIE hardware.

```
x86 / farm host                         VEK280 APU (baremetal, A72 #1)
  resnet_binary_client.py  ──TCP:5555──►  debug_server.c
  python3 -m aiedbg                       ├── binary_protocol.h
                                          ├── aie_debug_handler.c
                                          └── xaie_integration.c ──► XAie_Read32() ──► AIE
```

Two Python entry points drive the same server:

| Entry point | Style | Use case |
|-------------|-------|----------|
| `clients/resnet_binary_client.py` | Flat flags (`--info`, `--read-reg`, `--read`) | Lab, quick checks, AI agent SSH one-liners |
| `python3 -m aiedbg` or `aiedbg` (after `pip install .`) | Subcommands (`tile list`, `scan cores`, `reg read`) | Structured output, `--json`, `import aiedbg.baremetal`. Requires direct TCP to board (often farm host; no SSH proxy yet). |

Both use identical TCP :5555 binary framing defined in `binary_protocol.h`.

### Implemented modules

| Module | What it does |
|--------|-------------|
| `aiedbg/baremetal.py` | TCP framing, `GET_DEVICE_INFO`, `read_reg`, `write_reg`, `read_mem`, `read_regs_sequence`, MMIO helpers |
| `aiedbg/tile_map.py` | Row-to-kind mapping (row 0 = shim, 1–2 = memtile, 3+ = aie), `enumerate_tiles` |
| `aiedbg/core_status.py` | Core status register decode at offset `0x32004` — state summary + flag names |
| `aiedbg/__main__.py` | CLI: `tile list`, `scan cores`, `reg read/write/read-mmio/write-mmio`, `mem read`, `--json` |

### Automated deployment

`clients/aie_debug_attach.py` automates board setup: optional cluster-ping, systest, XSDB target listing, `dow -force` of the debug ELF on the selected A72 core, and TCP probe. It does not run `device program`.

| `--apu-core` | Behavior |
|--------------|----------|
| 1 (default) | Deploy dual-APU ELF on A72 #1; customer app on A72 #0 stays running. GEM RX is polled on #1. |
| 0 | Deploy on A72 #0 — replaces the customer app. AIE tile state persists. |

---

## 2. What doesn't exist yet (gap tracker)

The aiedbg repo README was originally a vision doc. This section tracks what it described vs reality, so the gaps are clear as the tool is built out.

**Not yet implemented — host-side Python (no firmware changes needed):**

| Feature | What's needed | Planned in |
|---------|--------------|------------|
| Lock debugging (`scan locks`, per-tile `locks`) | `lock_decoder.py` — read lock registers, detect stuck state | Dev plan step 2 |
| DMA inspection (`scan dma`, per-tile `dma`) | `dma_decoder.py` — channel status, BD chains, stall reasons | Dev plan step 3 |
| Call stack (`bt`) | `elf_resolver.py` + `stack_unwinder.py` — resolve PC to source via `pyelftools` | Dev plan step 1 |
| Core decoder (full) | `core_decoder.py` — PC, SP, stall reason decode (beyond current `core_status.py`) | Dev plan step 1 |
| Stream switch analysis | `ss_decoder.py` — circuit/packet route decode | Not yet scheduled |
| Interactive REPL | `cli.py` with `prompt_toolkit` — tile context, tab completion, history | After decoders ship |
| `aiedbg.api.AieDebugger` class | High-level Python API wrapping all decoders | After decoders ship |

**Not yet implemented — infrastructure:**

| Feature | What's needed | Notes |
|---------|--------------|-------|
| MCP server (`python -m aiedbg.mcp_server`) | `mcp_server.py` exposing tools like `aiedbg_scan_locks` | On pause — agents use `--json` CLI and `aiedbg.baremetal` imports instead |
| XsdbBackend | Maps `read_reg` to `mrd -force` over a TCL server connection | Planned after decoders |
| Backend ABC | Abstract base class so decoders work against any backend | Refactor when XsdbBackend is needed |

**What exists and works today:**

- Binary TCP protocol on port 5555 (4 opcodes: `GET_DEVICE_INFO`, `READ_REG`, `WRITE_REG` WIP, `READ_MEMORY`)
- `clients/resnet_binary_client.py` — flat lab client (`--info`, `--read-reg`, `--read`, `--read-mem`, `--write-reg`)
- `aiedbg/` package — `python3 -m aiedbg tile list`, `scan cores`, `reg read/write`, `mem read`, `--json`
- `from aiedbg.baremetal import read_reg, write_reg, read_mem, get_device_info`
- Dual-core deployment — debug server on A72 #1, customer app on A72 #0 undisturbed
- `clients/aie_debug_attach.py` — automated board attach via systest/XSDB
- AI agent integration — Claude Code debugs via SSH + Python one-liners
- Hardware-verified on vek280-3 and vek280-4

---

## 3. Target architecture

The end state is a GDB-like tool for AIE hardware. Same transport, plus a knowledge layer that interprets register values.

```
┌──────────────────────────────────────────────┐
│              x86 Host (Python)               │
│                                              │
│  ┌────────────────────────────────────────┐  │
│  │       CLI (prompt_toolkit REPL)        │  │
│  │  tile 0,3 > locks                      │  │
│  │  tile 0,3 > bt                         │  │
│  └──────────────┬─────────────────────────┘  │
│                 │                             │
│  ┌──────────────▼─────────────────────────┐  │
│  │       Knowledge Layer                  │  │
│  │  core_decoder    lock_decoder          │  │
│  │  dma_decoder     ss_decoder            │  │
│  │  elf_resolver    stack_unwinder        │  │
│  └──────────────┬─────────────────────────┘  │
│                 │                             │
│  ┌──────────────▼─────────────────────────┐  │
│  │       Backend Interface (ABC)          │  │
│  │  read_reg(col, row, addr) → u32        │  │
│  │  write_reg(col, row, addr, val)        │  │
│  │  read_mem(col, row, addr, size)        │  │
│  └───────┬──────────────────┬─────────────┘  │
│          │                  │                │
│  ┌───────▼──────┐  ┌───────▼──────────┐     │
│  │ XsdbBackend  │  │ BaremetalBackend │     │
│  │ TCL server   │  │ binary TCP :5555 │     │
│  └──────────────┘  └──────────────────┘     │
└──────────────────────────────────────────────┘
```

### Knowledge layer modules

| Module | What it does | Status |
|--------|-------------|--------|
| `tile_map.py` | Tile type from (col, row). Row 0 = shim, 1–2 = memtile, 3+ = aie | Done |
| `core_status.py` | Core status register decode (enabled, reset, stall bits) | Done |
| `core_decoder.py` | Full core inspection: status + PC + SP + stall reason | Planned |
| `lock_decoder.py` | Read all lock registers, detect stuck locks. AIE: 16 locks, MemTile: 64 | Planned |
| `dma_decoder.py` | DMA channel status, BD chains, stall reasons | Planned |
| `ss_decoder.py` | Stream switch circuit/packet route decode | Planned |
| `elf_resolver.py` | ELF symbol table + DWARF for address-to-source resolution | Planned |
| `stack_unwinder.py` | Frame pointer chain walk for backtrace | Planned |

### Commands

**Implemented:**

| Command | Description |
|---------|-------------|
| `tile list` | List all tiles with type (shim/memtile/aie) |
| `scan cores` | Core status for all AIE tiles |
| `reg read/write` | 32-bit register access by (col, row, addr) |
| `reg read-mmio/write-mmio` | 32-bit register access by full MMIO address |
| `mem read` | Tile memory read (up to 256 words) |

**Planned:**

| Command | Description |
|---------|-------------|
| `scan locks` | Find stuck locks across all tiles |
| `scan dma` | Find stalled DMA channels across all tiles |
| `tile <col>,<row> core` | Core status + PC + SP for one tile |
| `tile <col>,<row> locks` | All lock values for one tile |
| `tile <col>,<row> dma` | DMA channel status for one tile |
| `bt <col> <row>` | Backtrace with ELF symbol resolution |

### Example session (target REPL — not yet implemented)

```
aiedbg> connect baremetal 10.10.70.10:5555
Connected to VEK280 agent (AIEML, 38 cols x 11 rows)

aiedbg> scan locks
  tile(0,3) Lock 2: STUCK (value=-1)
  tile(1,1) Lock 63: STUCK (value=-1)
  2 stuck locks found across 418 tiles

aiedbg> tile 0,3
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
```

---

## 4. Backend interface

Not yet implemented as an ABC. `aiedbg/baremetal.py` is a direct protocol client. Refactor toward this interface when XsdbBackend is needed.

```python
class Backend(ABC):
    def connect(self, host: str, port: int) -> None: ...
    def disconnect(self) -> None: ...
    def read_reg(self, col: int, row: int, addr: int) -> int: ...
    def write_reg(self, col: int, row: int, addr: int, val: int) -> None: ...
    def read_mem(self, col: int, row: int, addr: int, size: int) -> bytes: ...
```

All AIE interpretation happens above this interface. Backends are pure data transport.

**BaremetalBackend** — current implementation. Binary length-prefixed frames on TCP :5555 per `binary_protocol.h`.

**XsdbBackend** (planned) — connects to xsdb running as a TCL server. Maps `read_reg(col, row, addr)` to `mrd -force <computed_addr>` and parses the hex response. Useful for setups where deploying the baremetal debug ELF isn't possible.

---

## 5. AIEML device geometry (VEK280)

| Parameter | Value |
|-----------|-------|
| Columns | 38 |
| Total rows | 11 |
| Row 0 | Shim tiles (NoC interface, DDR) |
| Rows 1–2 | MemTiles (large memory, DMA relay) |
| Rows 3–10 | AIE compute tiles (cores, local memory) |
| Locks per AIE/Shim tile | 16 |
| Locks per MemTile | 64 |
| DMA BDs per AIE/MemTile | 16 |
| DMA BDs per Shim | 48 |

Register address formula: `abs_addr = device_base + (col << 25) + (row << 20) + offset`

---

## 6. Project structure

**Current (flat package at repo root):**

```
aiedbg/
├── __init__.py
├── __main__.py       # CLI: tile list, scan cores, reg, mem read
├── baremetal.py      # TCP framing + all opcodes
├── core_status.py    # Core status decode for scan cores
└── tile_map.py       # Row → kind, enumerate_tiles

tests/
├── test_aiedbg_tile_map.py
├── test_aiedbg_baremetal_parse.py
└── test_aiedbg_core_status.py
```

**Target (when knowledge layer ships):**

```
aiedbg/
├── __main__.py
├── cli.py                # Interactive REPL (prompt_toolkit)
├── knowledge/
│   ├── tile_map.py
│   ├── lock_decoder.py
│   ├── dma_decoder.py
│   ├── ss_decoder.py
│   ├── core_decoder.py
│   ├── stack_unwinder.py
│   └── elf_resolver.py
├── backend/
│   ├── base.py           # Backend ABC
│   ├── xsdb.py
│   └── baremetal.py
└── tests/
```

---

## 7. Technology choices

| Component | Technology | Rationale |
|-----------|-----------|-----------|
| Host CLI | Python 3.10+ with prompt_toolkit | Tab completion, history, tile context |
| ELF parsing | pyelftools | Pure Python ELF/DWARF parser |
| Wire protocol | Binary (length-prefixed) | Matches firmware, minimal overhead |
| APU agent | Baremetal C + lwIP | Direct XAie API access, no OS |
| xsdb backend | TCP + text parsing | xsdb TCL server is text-based |

---

## Related docs

| Doc | What it covers |
|-----|---------------|
| `aiedbg-development-plan.md` | Timeline, deliverables, next steps (April–May 2026) |
| `aiedbg-existing-solutions-analysis.md` | Comparison with GDB, CUDA-GDB, ROCgdb, Vitis-AI |
| `aiedbg-low-level-api.md` | Wire protocol specification |
| `aiedbg-cli-spec.md` | CLI subcommands and JSON output |
| `example/resnet_debug_adapter/README.md` | Lab bring-up and hardware verification |
| `example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md` | AI agent debugging runbook |
