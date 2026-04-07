# AIEdbg — development plan

**Purpose:** Track AIEdbg development from transport layer through full AIE debugger.

**Status:** April 2026. Phase 0 (transport) complete and hardware-verified on VEK280.

---

## Development plan deliverables

Ties the plan to **docs** and **code** so goal, architecture, dataset, and testing are explicit.

### Existing solution analysis

- **Scope:** CUDA-GDB, ROCgdb + ROCdbgapi (AMD GPU debugger stack), Vitis-AI debugger, baseline GDB patterns.
- **Doc:** `docs/aie-debug-framework/aiedbg-existing-solutions-analysis.md` — positioning, borrowed ideas (host/tool split, MI/JSON, ELF), and gaps (AIE 2D tiles, baremetal APU agent, binary framing).

### Goal

- **Direction:** GDB-like access to AIE hardware state (cores, locks, DMA, memory) for humans and agents, with less raw register knowledge.
- **Phase 0 (done):** TCP **:5555** binary path from farm/x86 to VEK280 baremetal (`debug_server.c`, **XAie**), host tools **`clients/resnet_binary_client.py`** and **`python3 -m aiedbg`**, and documentation.
- **Next:** Knowledge layer — ELF/PC/symbols, backtrace, lock and DMA decoders (see **Next steps**).

### Architecture

- **Split:** Host **transport** (framing, opcodes) vs **knowledge** (decode registers into diagnoses). Firmware: thin **XAie** RPC over lwIP.
- **Big picture:** `docs/aie-debug-framework/aiedbg-architecture.md`.
- **Wire spec and C structs:** `docs/aie-debug-framework/aiedbg-low-level-api.md`, `example/resnet_debug_adapter/src/binary_protocol.h`, `example/resnet_debug_adapter/src/debug_server.c`.
- **Block diagram:** **§ System architecture** below.

### Dataset

Repeatable inputs to validate Python decoders and protocol code without always using hardware.

#### Tile geometry and kinds

- VEK280-style rules: row 0 shim, rows 1–2 memtile, row 3+ AIE; full grid from `num_cols` × `num_rows` (e.g. 38×11).
- Code: `aiedbg/tile_map.py`. Expectations: `tests/test_aiedbg_tile_map.py`.

#### Core status vectors

- Canned values at tile offset `0x32004` → summaries (`disabled`, `enabled`, `done`, `error_halt`, `stalled`, etc.).
- Code: `aiedbg/core_status.py`. Tests: `tests/test_aiedbg_core_status.py`.

#### Binary protocol corpus

- Packed requests (`GET_DEVICE_INFO`, `READ_REG`), synthetic success and error responses, MMIO decompose round-trip vs `AIE_MMIO_BASE`.
- Tests: `tests/test_aiedbg_baremetal_parse.py`.

#### Layout invariants

- Python `struct` sizes match packed little-endian C layouts in `binary_protocol.h` (headers, read/write/mem commands, device info and read-reg responses, read-mem header).
- Tests: `tests/test_binary_protocol_layout.py`.

#### Live and integration

- Procedures and examples live in `example/resnet_debug_adapter/README.md`. Large register dumps are not stored in git; boards used in lab include vek280-3 and vek280-4.

#### Future (knowledge layer)

- Optional anonymized register snapshots (JSON) from failing graphs; `aiecompiler` `Work/` ELF paths for symbol tests; lock/DMA golden vectors next to future decoder modules and tests.

### Testing

#### Unit

- Tile map, core status decode, protocol pack/unpack, binary layout vs C headers.
- Run:

  `pytest tests/test_aiedbg_tile_map.py tests/test_aiedbg_core_status.py tests/test_aiedbg_baremetal_parse.py tests/test_binary_protocol_layout.py -q`

#### Client and attach CLI

- `aie_debug_attach.py` argument validation: `pytest tests/clients/ -q`

#### Integration

- Live TCP to a board with `resnet_binary_client.py` or `python3 -m aiedbg` on port 5555; follow `example/resnet_debug_adapter/README.md` when hardware is available.

#### Agent workflows

- Remote TCP and register-oriented flows: `example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`

---

## What AIEdbg is

A GDB-like tool for AMD AIE: inspect real hardware state (core status, locks, DMA, memory) and eventually tie register values to source. Today the **firmware path is done**; further work is **host-side Python** on top of `READ_REG` / `READ_MEMORY` without new opcodes for most planned features.

**Management ask:** Encode debugging logic in tools so agents and humans reach answers faster than manual register hunting.

---

## Phase 0 completed (transport)

- Existing solution analysis — `docs/aie-debug-framework/aiedbg-existing-solutions-analysis.md`
- This plan (goal, architecture, dataset, testing) — **§ Development plan deliverables**
- Low-level API — `docs/aie-debug-framework/aiedbg-low-level-api.md`
- CLI spec — `docs/aie-debug-framework/aiedbg-cli-spec.md`
- Binary server (lwIP :5555) — `example/resnet_debug_adapter/`
- Lab Python client — `clients/resnet_binary_client.py`
- Structured host CLI — `aiedbg/` (`python3 -m aiedbg`)
- Dual APU layout (debug on A72 #1) — `main.c`, `lscript_dual_apu.ld`, `Makefile` under the adapter tree
- Attach automation — `clients/aie_debug_attach.py`
- Agent notes — `example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`
- Hardware bring-up — VEK280 lab systems (e.g. vek280-3, vek280-4)

---

## Next steps (April 6 – May 8)

For the full gap tracker (what exists vs what's aspirational), see `aiedbg-architecture.md` §2.

### 1. Core call stack and memory analysis (cooperating with aiecompiler output)

Read the program counter register from each AIE core. Use `pyelftools` to resolve PC addresses to function names and source lines from the AIE kernel ELF files produced by `aiecompiler`. This turns raw addresses like `0x00002A40` into `kernel_main+0x120 (kernel.cc:45)`.

**What to build:**

- `elf_resolver.py` — load AIE kernel ELF, resolve address to symbol + source line
- `stack_unwinder.py` — walk frame pointer chain to produce a backtrace (`bt` command)
- `core_decoder.py` — read core status (0x32004), PC (0x32020), SP, decode stall reason bits
- Integrate with `aiecompiler` output directory (Work/ folder with .elf files)

**Depends on:** existing `READ_REG` transport (done), AIE kernel ELF files from `aiecompiler`

### 2. Lock analysis

Read all lock registers for each tile and report stuck locks. AIE tiles have 16 locks, MemTiles have 64. A lock is "stuck" when a kernel is waiting to acquire it but the producing kernel never released it — classic deadlock.

**What to build:**

- `lock_decoder.py` — read lock value registers, detect stuck state (value = -1 or 0 when expected to be available)
- `scan locks` command — scan all tiles, report only stuck locks
- Per-tile `locks` command — show all lock values for a specific tile

**Register offsets:** Lock values at `0x1F000` + (lock_id * 0x10) for AIE tiles

### 3. DMA analysis

Read DMA channel status and buffer descriptor chains. A stalled DMA channel is often the root cause of a stuck graph — the channel is waiting for a lock, a buffer descriptor, or an AXI response.

**What to build:**

- `dma_decoder.py` — read channel status registers, decode stall reasons, parse BD chains
- `scan dma` command — scan all tiles for stalled DMA channels
- Per-tile `dma` command — show channel status + active BD details

### 4. DMA transfer times and data size tracing

Enable performance counters on DMA channels to measure transfer throughput and identify bottlenecks. This requires reading performance counter configuration registers and DMA event registers.

**What to build:**

- Performance counter read/decode for DMA events
- Transfer size and timing analysis from counter values
- Bottleneck identification (which DMA channel is the slowest)

**Note:** this may require `WRITE_REG` support to configure performance counters (currently work in progress on the firmware side).

---

## System architecture

The debugger has two layers. The transport layer (done) handles the wire protocol. The knowledge layer (next steps) interprets register values.

```
  Host (Python, x86)                          VEK280 (baremetal, A72 #1)
  ┌──────────────────────────────┐            ┌─────────────────────────┐
  │  Knowledge layer (next)      │            │  debug_server.c         │
  │  ├── core_decoder.py         │            │  ├── binary_protocol.h  │
  │  ├── lock_decoder.py         │   TCP      │  ├── aie_debug_handler  │
  │  ├── dma_decoder.py          │ ◄─:5555──► │  └── xaie_integration   │
  │  ├── elf_resolver.py         │  binary    │      └── XAie_Read32()  │
  │  └── stack_unwinder.py       │  frames    └─────────────────────────┘
  │                              │
  │  Transport layer (done)      │
  │  ├── aiedbg/baremetal.py     │
  │  └── resnet_binary_client.py │
  └──────────────────────────────┘
```

Each decoder is a pure Python module that calls `read_reg` / `read_mem` and returns structured results. No firmware changes for any of the next steps (except possibly `WRITE_REG` for performance counter configuration in step 4).

**Host transport:** `aiedbg/baremetal.py` and `clients/resnet_binary_client.py` share the same opcodes.

---

## Related docs

- Lab bring-up — `example/resnet_debug_adapter/README.md`
- AI agent TCP flow — `example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`
- Existing solutions — `docs/aie-debug-framework/aiedbg-existing-solutions-analysis.md`
- Wire protocol — `docs/aie-debug-framework/aiedbg-low-level-api.md`
- CLI — `docs/aie-debug-framework/aiedbg-cli-spec.md`
- Product architecture — `docs/aie-debug-framework/aiedbg-architecture.md`
