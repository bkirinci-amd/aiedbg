# aiedbg Architecture

**Branch:** `verified-tcp-flow`  
**Scope:** This document describes **what is implemented and lab-verified today**, and **how that fits a longer-term, full aiedbg architecture** (interactive CLI, multiple backends, rich knowledge layer).  
**Companion:** Step-by-step usage is in [`README.md`](README.md).  
**Wire protocol (namesake v1.2):** opcodes `0x01`–`0x04` in `example/resnet_debug_adapter/src/binary_protocol.h`.

---

A GDB-like debug tool for **AMD AIE (AI Engine)** hardware. The **goal** is to make the AIE array a **white box**: inspect cores, and—**in the full vision**—locks, DMA, stream switches, and call stacks across tiles. On **`verified-tcp-flow`**, the **hardware-proven** path is **baremetal TCP** from a **farm host** to a **debug server** on **VEK280**.

---

## Design philosophy: pure software for humans and AI agents

aiedbg is a **pure software** tool. It contains **no** embedded LLM, no machine learning, and no agent logic inside the debugger. Commands produce **deterministic** output from **hardware register reads** (and, today, a small amount of **fixed decode** for tile kinds and core status).

aiedbg is meant to serve **two classes of users** (same idea as GDB: one engine, multiple surfaces):

| Audience | How they use it **today** (`verified-tcp-flow`) | How they use it **in the full vision** |
|----------|--------------------------------------------------|----------------------------------------|
| **Human engineers** | Subcommand CLI (`python3 -m aie_debugger …`) or `resnet_binary_client.py` on the farm host; often wrapped in `ssh` from a laptop | Rich **interactive** CLI (tile context, history, completion—e.g. prompt_toolkit) |
| **AI agents / automation** | **JSON** mode on the verified CLI, scriptable `resnet_binary_client.py`, or `import aie_debugger.baremetal` | Same, plus **optional MCP server** and a higher-level Python API |

**Separation of concerns**

| Concern | Where it lives |
|---------|----------------|
| Register I/O, framing, deterministic decode | aiedbg / `aie_debugger` (**no AI**) |
| Interactive exploration | Human (CLI / SSH session) |
| Reasoning about root cause | Human or **external** agent (uses tool output) |
| Tile geometry rules (row → shim / memtile / AIE) | Encoded as data + code (`tile_map.py`) |

**GDB analogy:** GDB does not “think”; it reads state and formats it. A human debugs interactively; an agent can script the same commands. aiedbg follows the same model for AIE—**today** over TCP to baremetal, **tomorrow** with more backends and a thicker knowledge layer.

---

## Overview

### Today (verified): baremetal TCP on VEK280

The lab-verified stack is:

**Workstation** → **SSH** → **Farm host** (L2 to board) → **TCP :5555** → **Baremetal debug server** on **A72** → **XAie** → **AIE array**.

There is **no** xsdb TCL backend and **no** JSON-RPC agent protocol in this branch. The on-board server speaks the **length-prefixed binary protocol** in `binary_protocol.h`.

### Future (complete architecture)

The **target** architecture adds:

- A **formal backend interface** (multiple transports: xsdb, QEMU/agent, and the **existing** binary TCP path as one backend).
- A **full knowledge layer** (locks, DMA, stream switch, core PC/SP, stack unwinding, ELF/DWARF).
- An **interactive**, tile-scoped CLI and **global** commands such as `scan locks` / `scan dma` across the array (see **Future complete architecture** at the end of this file and the README *Future implementation* list).

---

## System architecture — today (`verified-tcp-flow`)

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Developer workstation (optional)                                       │
│       │  ssh                                                           │
│       ▼                                                                 │
│  ┌──────────────────────────────────────────────────────────────────┐  │
│  │  Farm host (x86) — must route to board L2                        │  │
│  │                                                                   │  │
│  │   python3 -m aie_debugger …   ──┐                                │  │
│  │   resnet_binary_client.py …  ──┼── TCP :5555                     │  │
│  │   (from aie_debugger.baremetal) │                                │  │
│  └─────────────────────────────────┼────────────────────────────────┘  │
└────────────────────────────────────┼──────────────────────────────────┘
                                     │
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  VEK280 — Cortex-A72 (e.g. core #1) baremetal                           │
│  ┌──────────────────────────────────────────────────────────────────┐  │
│  │  debug_server.c  +  binary_protocol.h                            │  │
│  │  lwIP TCP, length-prefixed frames, opcodes 0x01–0x04             │  │
│  └───────────────────────────────┬──────────────────────────────────┘  │
│                                  │ XAie_Read32 / Write32, MMIO          │
│                                  ▼                                       │
│                         AIE array (AIEML tile grid)                      │
└─────────────────────────────────────────────────────────────────────────┘
```

**Deploy / attach:** `clients/aie_debug_attach.py` (systest, XSDB, load debug ELF, copy `resnet_binary_client.py` to `~/` on the farm). Details: [`README.md`](README.md) Step 2.

---

## System architecture — target (future complete)

*This is the **directional** picture (aligned with the original aiedbg vision doc). Only subsets exist on `verified-tcp-flow` today.*

```
                    ┌─────────────────────┐
                    │    aiedbg core      │
                    │  (Knowledge layer   │
                    │   + backends)       │
                    └─────────┬───────────┘
                              │
          ┌───────────────────┼───────────────────┐
          ▼                   ▼                   ▼
  ┌───────────────┐   ┌──────────────┐   ┌──────────────────┐
  │ Interactive   │   │  CLI --json  │   │  MCP (optional)  │
  │ CLI (human)   │   │  + Python    │   │  + higher-level  │
  │ (future)      │   │    import    │   │    API (future)  │
  └───────┬───────┘   └──────┬───────┘   └────────┬─────────┘
          │                  │                    │
          └────────────────┬┴────────────────────┘
                           ▼
              ┌────────────────────────┐
              │   Backend interface     │
              │   read_reg / write_reg  │
              │   read_mem …            │
              └───────┬─────────┬───────┘
                      │         │
         ┌────────────┘         └────────────┐
         ▼                                  ▼
┌─────────────────┐              ┌──────────────────────┐
│  Baremetal TCP  │              │  xsdb / QEMU agent   │
│  (today)        │              │  (future)            │
│  binary v1.2    │              │                      │
└────────┬────────┘              └──────────┬───────────┘
         │                                 │
         └─────────────┬───────────────────┘
                       ▼
                 AIE hardware
```

---

## Data flow — today (example: `scan cores`)

```
User / agent:  python3 -m aie_debugger scan cores --host BOARD_IP
        │
        ▼
  __main__.py  →  get_device_info (opcode 0x01)
        │         enumerate_tiles(num_cols, num_rows)  [tile_map.py]
        │         for each AIE tile: read_reg(…, CORE_STATUS_OFFSET)  [baremetal.py]
        ▼
  TCP frames  ↔  debug_server.c  ↔  XAie  ↔  AIE registers
        │
        ▼
  core_status.summarize_core_status  →  text or --json on stdout
```

---

## Data flow — future (example: `locks` in tile context)

*Not implemented on `verified-tcp-flow`.*

```
User: "locks" at tile(0,3) prompt
        │
        ▼
  lock_decoder: compute lock register addresses from tile type + maps
        │
        ▼
  Backend.read_reg(col, row, addr)  × N locks
        │
        ▼
  Decode stuck / acquired / available → formatted lines
```

---

## Component details

### 1. CLI layer

| Aspect | Today | Future (complete architecture) |
|--------|--------|---------------------------------|
| Implementation | `aie_debugger/__main__.py` (argparse); program name in help: `aiedbg` | Interactive REPL, tile-scoped prompts, tab completion |
| Navigation | Per-invocation subcommands (`tile list`, `scan cores`, `reg …`, `mem read …`) | `tile <c>,<r>` context, `back`, global `scan locks` / `scan dma` |
| Output | Human text + optional `--json` | Rich text + JSON + optional MCP tool payloads |

**Verified commands today** (see also [docs/aie-debug-framework/aiedbg-cli-spec.md](docs/aie-debug-framework/aiedbg-cli-spec.md)):

| Command | Purpose |
|---------|---------|
| `tile list` | All tiles with kind (shim / memtile / aie) |
| `scan cores` | Core status register `0x32004` on every AIE tile |
| `reg read` / `reg write` / `reg read-mmio` / `reg write-mmio` | 32-bit register access |
| `mem read COL ROW ADDR NWORDS` | Up to 256 words per request |

---

### 2. AIE knowledge layer

| Module | Today | Future |
|--------|--------|--------|
| `tile_map.py` | **Yes** — row → shim / memtile / aie | Same, extended if new device families differ |
| `core_status.py` | **Yes** — decode core status bits / summary | Deeper `core_decoder` (PC/SP, stall classes) |
| `lock_decoder.py` | **No** | Read lock regs, stuck detection, per-tile lock counts |
| `dma_decoder.py` | **No** | Channel / BD / stall reasons |
| `ss_decoder.py` | **No** | Stream switch routing decode |
| `elf_resolver.py` / `stack_unwinder.py` | **No** | `bt`, symbols, source lines |

Register addressing **today** follows the **binary protocol**: tile `(col, row)` + **tile-relative** offset for `read_reg` / `read_mem` (see `binary_protocol.h`).

---

### 3. Backend / transport

| Aspect | Today | Future |
|--------|--------|--------|
| Abstraction | **Concrete** TCP client in `aie_debugger/baremetal.py` (no ABC) | `Backend` ABC; pluggable xsdb / agent / TCP |
| Protocol | **Binary** length-prefixed, opcodes `0x01`–`0x04` | Same path remains valid; optional extra opcodes only if **firmware and host** both adopt them |
| On-board | `debug_server.c` (lwIP), **not** JSON-RPC | Optional QEMU JSON-RPC **agent** is a **different** shape than today’s server |

---

### 4. Baremetal debug server (on board)

- **Sources:** `example/resnet_debug_adapter/src/debug_server.c`, `binary_protocol.h`, XAie integration under `example/`.
- **Port:** 5555 (default).
- **Role:** Execute `GET_DEVICE_INFO`, `READ_REG`, `WRITE_REG`, `READ_MEMORY` over TCP.

---

### 5. xsdb backend *(future)*

Connect x86 aiedbg to **xsdb TCL** over TCP; map `read_reg` / `write_reg` to memory reads/writes in the AIE address map. **Not** in `verified-tcp-flow`.

---

### 6. QEMU / alternate agent *(future)*

A **separate** direction from the current server is a **JSON-RPC** (or similar) agent on an APU for emulation. Today’s **production** lab path is the **binary** server above—not JSON-RPC.

---

## Wire protocol v1.2 (stable, today)

### Framing

Each message: `length:4` (LE, includes the 4 bytes), `command` or status byte, then payload. See `binary_protocol.h`.

### Opcodes

| Opcode | Command | Payload | Response |
|--------|---------|---------|----------|
| 0x01 | device_info | (none) | `num_rows`, `num_cols`, `backend` string |
| 0x02 | read_reg | col, row, addr | 32-bit value |
| 0x03 | write_reg | col, row, addr, value | readback |
| 0x04 | read_memory | col, row, addr, size_words | words |

### Device info and `resnet_binary_client.py --info`

There is **no** version or feature bitmask in the device_info payload. The farm client prints **one line**, e.g.:

`status=0x00 rows=11 cols=38 backend=resnet_binary`

**“v1.2”** names the **documented opcode set** in this repo—not a field inside `GET_DEVICE_INFO`.

---

## AIEML geometry (VEK280 lab)

Values **typical** for verified lab boards; **authoritative** numbers always come from **`--info`** / `tile list` on your running server.

| Parameter | Typical value (this repo / lab) |
|-----------|----------------------------------|
| Columns | 38 |
| Rows | 11 |
| Row 0 | Shim |
| Rows 1–2 | MemTile |
| Rows 3–10 | AIE |

*Lock/DMA/BD counts per tile type belong in the **future** knowledge-layer spec when those features are implemented; they are not exposed as dedicated wire commands today.*

---

## Project structure — today (repository)

```
aiedbg/
├── README.md
├── architecture.md              # This document
├── pyproject.toml               # pip install (package name: aiedbg; imports: aie_debugger)
├── aie_debugger/
│   ├── __main__.py              # CLI (verified commands, --json)
│   ├── baremetal.py             # TCP binary client
│   ├── tile_map.py
│   ├── core_status.py
│   └── …                        # other modules as present on branch
├── clients/
│   ├── aie_debug_attach.py
│   └── resnet_binary_client.py
├── example/resnet_debug_adapter/ # debug server ELF build
├── docs/aie-debug-framework/     # README index, CLI spec, low-level API, solutions analysis
└── tests/
```

---

## Project structure — target (future, illustrative)

*Aspirational layout from the full-product vision; filenames may differ when implemented.*

```
aiedbg/
├── aiedbg/                      # or consolidated package name
│   ├── cli.py                   # interactive CLI (prompt_toolkit)
│   ├── knowledge/
│   │   ├── tile_map.py
│   │   ├── lock_decoder.py
│   │   ├── dma_decoder.py
│   │   ├── ss_decoder.py
│   │   ├── core_decoder.py
│   │   ├── stack_unwinder.py
│   │   └── elf_resolver.py
│   └── backend/
│       ├── base.py
│       ├── baremetal_tcp.py     # today’s protocol as a Backend impl
│       ├── xsdb.py
│       └── qemu_agent.py
└── agent/                       # optional C agent for QEMU / other BSPs
```

---

## Technology choices

| Piece | Today | Future option |
|-------|--------|----------------|
| CLI | Python 3, argparse | prompt_toolkit interactive |
| TCP client | stdlib `socket`, `struct` | unchanged or shared with backends |
| ELF / DWARF | — | pyelftools |
| On-board | Baremetal C, lwIP, XAie | same family; optional JSON stack for agents |

---

## Verified workflows (commands)

```bash
# Build dual-APU debug server ELF
cd example/resnet_debug_adapter && ./build.sh 2 --dual-apu

# Attach debug server (board already booted with customer app — typical)
python3 clients/aie_debug_attach.py \
    --elf example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf \
    --farm-host muscaria17 --board vek280-3

# From farm (or ssh wrapped)
python3 ~/resnet_binary_client.py 10.10.70.10 --info
python3 -m aie_debugger tile list --host 10.10.70.10
python3 -m aie_debugger scan cores --host 10.10.70.10
```

---

## Hardware verification (summary)

- **Platforms:** VEK280 (AIE Gen 2), lab boards (e.g. vek280-3, vek280-4).
- **Farm hosts:** e.g. muscaria17, muscaria18; board IPs often `10.10.70.x`.
- **Proven:** TCP bring-up, device info, register and memory access, core scan, attach automation.

---

## Technical notes

- **Port:** 5555 for the baremetal debug server.
- **Timeouts:** CLI uses scaled timeouts for large `scan cores` (many tiles).
- **Customer app:** Default attach loads debug ELF on **A72 #1**; customer on **#0** remains running (dual-APU flow).

---

## Future complete architecture (summary)

Aligned with [`README.md`](README.md) *Future implementation*:

- **Call stack / backtrace** with ELF symbols and source correlation.  
- **Global scans** and **rich decoders** for locks, DMA, stream switches (beyond ad-hoc `reg read`).  
- **Interactive REPL** with tile context.  
- **SSH proxy / UX** so workstations run fewer manual `ssh` one-liners.  
- **Optional MCP server** for agent IDEs.  
- **Additional backends:** xsdb, QEMU/agent-style paths **alongside** today’s **baremetal TCP** (which remains the verified reference).  

**Last updated:** 2026-04-09
