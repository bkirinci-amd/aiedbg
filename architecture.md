# aiedbg Architecture

**Scope:** What this repo **implements** now vs what is **planned** (interactive CLI, more backends, richer decoders).  
**Companion:** [`README.md`](README.md) (install / deploy / run), [`README_Long.md`](README_Long.md) (extended manual), [`README.full.md`](README.full.md) (snapshot at commit `a5ddccb`), [`buildfromsrc.md`](buildfromsrc.md), [`docs/aie-debug-framework/`](docs/aie-debug-framework/).  
**Wire protocol (v1.2):** opcodes `0x01`–`0x04` in `example/resnet_debug_adapter/src/binary_protocol.h`.

---

A GDB-like tool for **AMD AIE**: **today** you get deterministic **TCP :5555** access (device info, regs, tile memory) plus **tile / core-status** decode; **later** — locks, DMA, stream switch, stacks. Lab proof is **VEK280-centric**; **`release/`** may hold board-named ELFs that use the **same** on-wire protocol.

---

## Design philosophy: pure software for humans and AI agents

aiedbg is a **pure software** tool. It contains **no** embedded LLM, no machine learning, and no agent logic inside the debugger. Commands produce **deterministic** output from **hardware register reads** (and, today, a small amount of **fixed decode** for tile kinds and core status).

aiedbg is meant to serve **two classes of users** (same idea as GDB: one engine, multiple surfaces):

| Audience | **Today** | **Full vision** |
|----------|-----------|------------------|
| **Human engineers** | `python3 -m aiedbg …`, **`aiedbg-deploy`** / **`lab_deploy_cli.py`**, **`resnet_binary_client.py`** on the farm; often `ssh` | Interactive REPL, tile context |
| **AI agents / automation** | **`--json`**, **`resnet_binary_client.py`**, **`import aiedbg.baremetal`** | Same + optional **MCP**, higher-level API |

**Separation of concerns**

| Concern | Where it lives |
|---------|----------------|
| Register I/O, framing, deterministic decode | aiedbg / `aiedbg` (**no AI**) |
| Interactive exploration | Human (CLI / SSH session) |
| Reasoning about root cause | Human or **external** agent (uses tool output) |
| Tile geometry rules (row → shim / memtile / AIE) | Encoded as data + code (`tile_map.py`) |

**GDB analogy:** GDB does not “think”; it reads state and formats it. A human debugs interactively; an agent can script the same commands. aiedbg follows the same model for AIE—**today** over TCP to baremetal, **tomorrow** with more backends and a thicker knowledge layer.

---

## Overview

### Today: baremetal TCP (lab: VEK280-class)

**Workstation** → **SSH** → **Farm host** (L2) → **TCP :5555** → **debug server** on **A72** → **XAie** → **AIE**.

**Tile I/O** uses only **`binary_protocol.h`** framing — **not** JSON-RPC on the wire.

**XSDB** is used inside **`aie_debug_attach.py`** to **program** the board (ELF/BOOT.BIN). That is **bring-up**, not the register-read **backend** for **`aiedbg`**.

### Future (complete architecture)

The **target** architecture adds:

- A **formal backend interface** (multiple transports: xsdb, QEMU/agent, and the **existing** binary TCP path as one backend).
- A **full knowledge layer** (locks, DMA, stream switch, core PC/SP, stack unwinding, ELF/DWARF).
- An **interactive**, tile-scoped CLI and **global** commands such as `scan locks` / `scan dma` (see end of this file and [`README.full.md`](README.full.md) *Future Implementation*).

---

## System architecture — today

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Developer workstation (optional)                                       │
│       │  ssh                                                           │
│       ▼                                                                 │
│  ┌──────────────────────────────────────────────────────────────────┐  │
│  │  Farm host (x86) — must route to board L2                        │  │
│  │                                                                   │  │
│  │   python3 -m aiedbg …        ──┐                             │  │
│  │   resnet_binary_client.py …  ──┼── TCP :5555                 │  │
│  │   (aiedbg.baremetal)          │                             │  │
│  └─────────────────────────────────┼────────────────────────────────┘  │
└────────────────────────────────────┼──────────────────────────────────┘
                                     │
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Versal APU — A72 baremetal (e.g. VEK280 lab)                             │
│  ┌──────────────────────────────────────────────────────────────────┐  │
│  │  debug_server.c  +  binary_protocol.h                            │  │
│  │  lwIP TCP, length-prefixed frames, opcodes 0x01–0x04             │  │
│  └───────────────────────────────┬──────────────────────────────────┘  │
│                                  │ XAie_Read32 / Write32, MMIO          │
│                                  ▼                                       │
│                         AIE array (AIEML tile grid)                      │
└─────────────────────────────────────────────────────────────────────────┘
```

### Lab deploy stack

| Piece | Role |
|------|------|
| **`aiedbg-deploy`** | Console entry point ([`aiedbg/deploy.py`](aiedbg/deploy.py)); loads **`scripts/lab_deploy_cli.py`** and forwards **`sys.argv`**. Same flags as **`lab_deploy_cli`**. |
| **`scripts/lab_deploy_cli.py`** | Resolves the debug-server **`--elf`** (walks cwd upward for a clone with **`release/`** / **`example/resnet_debug_adapter/`**, else error or explicit **`--elf`**). Forwards **`--boot-bin`** / **`--customer-elf`**, **`--check-only`**, **`--then-cli`**, etc. |
| **`clients/aie_debug_attach.py`** | Farm automation: **systest** (power, board selection), **XSDB** (**`device program`**, **`dow`** to A72 cores). Full lab: power cycle, **BOOT.BIN**, customer on **A72 #0**, server ELF on **A72 #1**; attach-only: server ELF only. Verifies **:5555**, copies **`resnet_binary_client.py`** to **`~/`** on the farm. |

**User-facing commands** and copy-paste examples: [`README.md`](README.md) **Deploy**.

**`pip` wheel:** [`pyproject.toml`](pyproject.toml) **`force-include`** ships **`aiedbg/`** + **`scripts/lab_deploy_cli.py`** + **`clients/*.py`** so **`aiedbg-deploy`** works after install. Prebuilt **`release/*.elf`** is **not** in the wheel unless explicitly **`force-include`**d — use a clone + **`cd`** at deploy, or **`--elf`**.

### TCP wire protocol ↔ host commands

Normative framing: [`example/resnet_debug_adapter/src/binary_protocol.h`](example/resnet_debug_adapter/src/binary_protocol.h). Port **5555**.

| Opcode | Meaning | `resnet_binary_client.py` | `python3 -m aiedbg` |
|--------|---------|---------------------------|---------------------|
| **0x01** | `GET_DEVICE_INFO` | `--info` | *(no `info` subcommand)* — **`tile list`** / **`scan cores`** call it first |
| **0x01** (host-side table) | Tile kinds from row rules | `--tile-list` | **`tile list`** |
| **0x02** | Register R/W | `--read-reg` · `--read` (MMIO) | **`reg read`** · **`read-mmio`** |
| **0x03** | Register write | `--write-reg` / `--write` require **`--confirm-write`** | **`reg write`** / **`write-mmio`** — no confirm guard |
| **0x04** | Tile memory read | `--read-mem` | **`mem read`** (server caps **256** words per request) |

**Core scan:** **`--scan-cores`** / **`scan cores`** issue **0x02** at tile offset **0x32004** on each AIE tile (see [`aiedbg/core_status.py`](aiedbg/core_status.py)).

**Example: agent + testkernel** — Break: comment **`gr.run(1);`** in **`aiebaremetal/example/testkernel/src/graph.cpp`**. Build: **`cd example/testkernel && source ./build.sh 2 -bootgen`** → **`build/Vek280BOOT.BIN`**, **`build/vek280.elf`**. **Deploy** with **`aiedbg-deploy --boot-bin … --customer-elf …`** pointing at those paths + server ELF from **`release/`**. Power down when done: **`/proj/systest/bin/systest BOARD`** → **`power 0`**.

---

## System architecture — target (future complete)

*Directional only; only pieces of this exist today.*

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
User / agent:  python3 -m aiedbg scan cores --host BOARD_IP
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

*Not implemented today.*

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
| Implementation | `aiedbg/__main__.py` (argparse) | Interactive REPL, tile-scoped prompts |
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
| Abstraction | **Concrete** TCP client in `aiedbg/baremetal.py` (no ABC) | `Backend` ABC; pluggable xsdb / agent / TCP |
| Protocol | **Binary** length-prefixed, opcodes `0x01`–`0x04` | Same path remains valid; optional extra opcodes only if **firmware and host** both adopt them |
| On-board | `debug_server.c` (lwIP), **not** JSON-RPC | Optional QEMU JSON-RPC **agent** is a **different** shape than today’s server |

---

### 4. Baremetal debug server (on board)

- **Sources:** `example/resnet_debug_adapter/src/debug_server.c`, `binary_protocol.h`, XAie integration under `example/`.
- **Port:** 5555 (default).
- **Role:** Execute `GET_DEVICE_INFO`, `READ_REG`, `WRITE_REG`, `READ_MEMORY` over TCP.

---

### 5. xsdb as tile MMIO backend *(future)*

Optional host path: **`aiedbg`** drives **xsdb TCL** for reads/writes (separate from **`aie_debug_attach.py`**, which uses XSDB only to **flash** the TCP server). **Not implemented** today.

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
├── README.full.md
├── buildfromsrc.md
├── architecture.md
├── pyproject.toml
├── aiedbg/
│   ├── __main__.py              # CLI
│   ├── deploy.py                # aiedbg-deploy → lab_deploy_cli
│   ├── baremetal.py
│   ├── tile_map.py
│   ├── core_status.py
│   └── cli.py
├── scripts/
│   └── lab_deploy_cli.py
├── release/                     # prebuilt ELF(s); optional example_boot.bin / example_customer.elf
├── clients/
│   ├── aie_debug_attach.py
│   └── resnet_binary_client.py
├── example/resnet_debug_adapter/
├── docs/aie-debug-framework/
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

Copy-paste flows: [`README.md`](README.md) **Deploy** and **Run**. Server ELF build: [`buildfromsrc.md`](buildfromsrc.md) §1.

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

Aligned with [`README.full.md`](README.full.md) *Future Implementation*:

- **Call stack / backtrace** with ELF symbols and source correlation.  
- **Global scans** and **rich decoders** for locks, DMA, stream switches (beyond ad-hoc `reg read`).  
- **Interactive REPL** with tile context.  
- **SSH proxy / UX** so workstations run fewer manual `ssh` one-liners.  
- **Optional MCP server** for agent IDEs.  
- **Additional backends:** xsdb, QEMU/agent-style paths **alongside** today’s **baremetal TCP** (which remains the verified reference).  

**Last updated:** 2026-04-09
