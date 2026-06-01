# AIEdbg — existing solutions and integration map

**Purpose:** Compare AIEdbg to familiar debug ecosystems and spell out **what to reuse in design** vs **what does not apply** to AIE.

**Status:** April 2026

**Related:** Root [`architecture.md`](../../architecture.md) (lab stack + TCP mapping), [aiedbg-low-level-api.md](aiedbg-low-level-api.md) (wire contract).

---

## How to use this document

Each section has:

- **What it is** — short context  
- **Integrate into aiedbg** — concrete design moves (host CLI, knowledge layer, wire protocol, agents)  
- **Do not chase** — scope limits for AIE / baremetal TCP  

---

## 1. GDB (GNU Debugger)

**What it is:** Host debugger over RSP/MI; ELF/DWARF for symbols; stepping and breakpoints on CPUs.

**Integrate into aiedbg**

| Idea | How we use it in aiedbg |
|------|-------------------------|
| Host-owned interpretation | Keep **decoders and symbol logic on x86 Python**; firmware stays **thin** (`READ_REG` / `WRITE_REG` / `READ_MEMORY`). |
| Structured automation | **`--json`** on the CLI = same role as GDB **MI** for scripts and agents. |
| ELF / backtrace | **Future:** `pyelftools` + stack walk for **`bt`**; no need to embed GDB. |
| Remote read/write primitive | **Today:** binary opcodes replace RSP for AIE MMIO; tile `(col, row)` is explicit on every access. |

**Do not chase**

- Stop-the-world **breakpoints / single-step** on AIE tiles from PS-only paths without JTAG (product-specific).  
- Treating the array as **one CPU register file** — geometry is **2-D tiles**, not threads.

---

## 2. CUDA-GDB (NVIDIA)

**What it is:** GDB extended for GPU; warp/lane; still GDB + driver stack on Linux.

**Integrate into aiedbg**

| Idea | How we use it |
|------|----------------|
| “One familiar UX” story | Position **aiedbg** as **GDB-like in intent** (inspect state, scriptable), not as GDB-compatible wire. |
| Agent workflows | Prefer **small TCP + JSON** over requiring a **live GDB session** in CI or agents. |

**Do not chase**

- **Linux-only** GPU debug stacks — **verified** path is **baremetal lwIP** on APU.  
- Parity with **CUDA warp** models — AIE uses **locks, DMA, stream switches**, not warps.

---

## 3. ROCgdb + ROCdbgapi (AMD GPU)

**What it is:** GDB + **amd-dbgapi**: thin library for device state; debugger owns symbols and unwind.

**Integrate into aiedbg**

| Idea | How we use it |
|------|----------------|
| **Thin device / thick host** | **Today:** `debug_server.c` + opcodes; **host** `baremetal.py` + future **knowledge** modules interpret. Same split as ROCdbgapi vs ROCgdb. |
| Stable C ABI (future) | If multiple hosts must link C++, a **small dbgapi-like C shim** over TCP could wrap the same opcodes — optional, not required for Python-first lab flow. |

**Do not chase**

- Versal **AIE** is **not** in ROCdbgapi — no drop-in library; **our protocol is the portable layer**.

---

## 4. Vitis-AI (DPU) debug

**What it is:** Model / tensor / layer visibility for DPU graphs; IDE and runtime logging.

**Integrate into aiedbg**

| Idea | How we use it |
|------|----------------|
| User expectations | Some users will ask for “**like Vitis-AI**” — answer with **register + topology** truth, or **export structured JSON** they can correlate to models **offline**. |
| IDE hooks (future) | **Optional:** consume **`--json`** from tasks or a thin VS Code wrapper — not tensor dumps inside aiedbg core. |

**Do not chase**

- **Tensor-centric** “which layer” debugging inside aiedbg — that stays **framework-specific**; aiedbg stays **hardware truth** (registers, tiles, DMA/lock state when decoders land).

---

## 5. XSDB / JTAG flows (Xilinx)

**What it is:** TCL, targets, `mrd`/`mwr`, lab bring-up — already used **inside** `aie_debug_attach.py` for deploy.

**Integrate into aiedbg**

| Idea | How we use it |
|------|----------------|
| Deploy vs observe | Keep **XSDB in attach** (BOOT.BIN, `dow`, cores); keep **observation** on **TCP :5555** for repeatability and agents. |
| Future **XsdbBackend** | Optional second **Backend** implementation of the same **read_reg** abstraction (see root `architecture.md`) for sites without the baremetal server. |

**Do not chase**

- Replacing **binary TCP** with **TCL scraping** as the default agent path — fragile; TCP stays the **reference** transport for agent-driven AIE inspection in this repo.

---

## 6. Summary comparison

| | GDB | CUDA-GDB | ROCgdb / dbgapi | Vitis-AI | **AIEdbg (VEK280/VEK385)** |
|---|-----|----------|-----------------|----------|---------------------------|
| Target | CPU | NVIDIA GPU | AMD GPU | DPU | **AMD AIE Gen2 (VEK280/VEK385)** |
| Wire | RSP / MI | GDB-shaped | Driver + API | N/A | **Binary TCP :5555 + XSDB** |
| Symbols | Built-in | Built-in | Built-in | N/A | **Named registers (VEK385)** |
| Invasive | Often halts | Often halts | Often halts | N/A | **Non-invasive** (separate A72) |
| Baremetal agent | gdbserver | No | No | No | **Yes (lwIP + XSDB dual)** |

**AIEdbg differentiators (keep investing here)**

- **Short, certifiable wire spec** (`binary_protocol.h` + [aiedbg-low-level-api.md](aiedbg-low-level-api.md)).
- **Farm TCP proxy + clean commands** for laptops without L2 route; no per-command SSH for tile/reg/mem reads.
- **Persistent proxy infrastructure** with tmux for reliable AI agent operations and connection recovery.
- **Automated setup and troubleshooting** with integrated connection diagnostics.
- **Tile coordinates** as first-class parameters — non-negotiable for AIE.
- **Multi-platform support** - VEK280/VEK385 with device-specific optimizations.
- **VEK385 named registers** - Human-readable register access with automatic event decoding.
- **Dual backend support** - TCP baremetal + XSDB/JTAG for different deployment scenarios.

**Gaps to close (roadmap, not regressions)**

- **Call stack / symbols** (GDB lesson: host-side ELF).  
- **Decoders** for locks, DMA, stream switch (knowledge layer only; still `READ_REG` storms until optional batch opcode).  
- **Interactive CLI** (GDB lesson: tile context + REPL).

---

## 7. Farm Proxy Infrastructure

**What it is:** TCP relay system that allows AI agents and laptops to access board debug servers through farm hosts without requiring SSH for each command.

**Architecture:**
```
Laptop/AI Agent → Farm Host Proxy → Board Debug Server
     (laptop)      (muscaria18)      (10.10.70.10:5555)
```

**Integrate into aiedbg**

| Component | Implementation |
|-----------|----------------|
| **Proxy Binary** | Simple C TCP forwarder (`proxy/proxy.c`) compiled on farm host |
| **Persistent Operation** | tmux session ensures proxy survives SSH disconnects |
| **Environment Configuration** | `AIEDBG_PROXY_HOST` and `AIEDBG_PROXY_PORT` for automatic routing |
| **Automated Setup** | `aiedbg-setup` command handles complete setup workflow |
| **Connection Testing** | Systematic diagnostics using `nc` and aiedbg commands |
| **Multi-Board Support** | VEK280/VEK385 optimized configuration via farm hosts |
| **Clean Command Interface** | Simple commands like `aiedbg scan cores` without complex prefixes |

**Benefits for AI Agents:**
- **No SSH per command** - single persistent connection
- **Timeout handling** - `AIEDBG_NO_TIMEOUT=1` for long AI operations
- **Connection recovery** - automatic proxy and debug server restart
- **Systematic troubleshooting** - built-in diagnostic capabilities
- **VEK385 enhanced features** - Named registers and event decoding through proxy
- **JSON optimization** - Machine-readable output for automated analysis

**Do not chase**
- Complex VPN solutions - simple TCP forwarding is sufficient and reliable
- Per-command SSH tunneling - defeats the purpose of persistent connections
- Native board access for every laptop - farm proxy is the scalable solution

---

## 8. Action list for designers (priority-shaped)

1. **Preserve** thin server / thick host — any new firmware opcode must justify latency or safety; prefer host decoders first.  
2. **Treat `--json` as a public API** — stable keys matter for MCP (optional) and CI.  
3. **Document wire changes** in `aiedbg-low-level-api.md` **before** flashing new firmware.  
4. **Resist DPU/tensor scope** — integrate **at the boundary** (export JSON), not inside core decoders.  
5. **Optional second backend (xsdb)** — same abstract `read_reg`; never fork the **meaning** of tile addresses.
