# AIEdbg — existing solution analysis

**Purpose:** Position AIEdbg against existing debug ecosystems and clarify what this project adds.

**Status:** April 2026

---

## 1. GDB (GNU Debugger)

The standard debugger for C/C++ on Linux. Breakpoints, stepping, variable inspection, backtraces, watchpoints. Runs on the host and talks to the target via a debug stub (gdbserver, JTAG probe, or remote serial protocol).

**Key features relevant to AIEdbg:**

- **Remote Serial Protocol (RSP)** — text-based protocol over TCP or serial for reading/writing registers and memory. Commands like `m addr,length` (read memory) and `p regnum` (read register) are similar in spirit to our binary opcodes.
- **ELF/DWARF** — GDB loads the target ELF to resolve addresses to function names and source lines. This is exactly what Phase 1 (core call stack) needs.
- **Python scripting** — GDB's Python API lets users write custom commands and pretty-printers. Our host-side Python decoders follow the same pattern without requiring GDB itself.
- **Machine interface (MI)** — `--interpreter=mi` gives structured output for IDE/tool integration. Our `--json` flag serves the same purpose.

**How this affects AIEdbg:** GDB's architecture (host debugger with ELF symbols + remote protocol to target) is the model for our knowledge layer + transport layer split. The difference is that GDB assumes a single CPU with a standard register file and call convention, while AIE is a 2D tile array (38x11) where each tile has its own core, locks, DMA, and memory. GDB's RSP doesn't understand tile coordinates — our binary protocol adds `(col, row)` to every command because AIE is fundamentally a spatial architecture.

**What we take from GDB:** ELF symbol resolution (`pyelftools` replaces GDB's built-in BFD), backtrace via frame pointer walking, structured output for automation. **What we don't take:** interactive stepping/breakpoints (AIE cores can't be halted from the PS without JTAG), watchpoints, thread model (tiles aren't threads).

---

## 2. CUDA-GDB (NVIDIA)

GDB extended for CUDA — CPU + GPU in one debug session on Linux. Breakpoints on GPU kernels, warp/lane inspection, multi-GPU support. Heavyweight: requires a GDB session, Linux host with NVIDIA drivers, and GPU debug mode.

Agents and CI use GDB/MI (`--interpreter=mi`) for automation. There is no simple "binary RPC" spec comparable to our length-prefixed frames — integration is GDB-shaped, not a custom register protocol.

**Relevance to AIE:** Conceptual. Validates the GDB-like UX direction and structured output for automation. Does not provide AIE geometry, XAie register maps, or a baremetal APU agent model.

---

## 3. ROCgdb + ROCdbgapi (AMD GPU)

ROCgdb is a GDB-based heterogeneous debugger for AMD GPU waves and host CPU. ROCdbgapi (amd-dbgapi) is a C library between the debugger and the driver — waves, queues, breakpoints in device code. The debugger owns ELF/DWARF and unwinding; the library handles device communication.

**Relevance to AIE:** The architectural split (thin device-facing layer + thick debugger that owns decode and symbols) maps well to our BaremetalBackend (`READ_REG` over TCP) vs knowledge layer (tile map, future decoders). No Versal AIE support in ROCdbgapi.

---

## 4. Vitis-AI (DPU)

Debug and bring-up for compiled graphs on DPU IP — logging, VART environment variables, tensor/intermediate dumps, Vitis IDE flows. Works at the model layer ("which layer produced wrong output?"), not the hardware register layer.

**Relevance to AIE:** Ecosystem and expectations. Customers may ask for "like Vitis-AI debug" meaning logs + IDE. AIEdbg is register- and topology-centric for AIE, not tensor-centric for DPU.

---

## 5. Comparison

| | GDB | CUDA-GDB | ROCgdb | Vitis-AI | **AIEdbg** |
|---|---|---|---|---|---|
| Target | CPU | NVIDIA GPU | AMD GPU | DPU | AMD AIE |
| UX | GDB + MI | GDB + MI | GDB + library API | IDE / logs | CLI + `--json` + Python API |
| Wire protocol | RSP (text) | GDB remote | Driver + dbgapi | None | Binary TCP :5555 |
| ELF/symbols | Built-in | Built-in | Built-in | N/A | Planned (`pyelftools`) |
| Non-invasive | No (halts target) | No | No | N/A | Yes (separate core) |
| AI-agent friendly | Via MI | Via MI | Via MI | No | Native (`--json`, SSH one-liners) |
| Baremetal | Via gdbserver | No (needs Linux) | No (needs Linux) | No (needs Linux) | Yes (lwIP) |

**What AIEdbg adds that the others don't:**

- **Direct register access over TCP** — send 17 bytes, get a 32-bit value. No GDB session, no driver setup. A 170-line Python script is the entire client.
- **Non-invasive, live** — debug server on a separate A72 core reads AIE registers via MMIO without stopping the application.
- **AI-agent friendly** — the protocol is "SSH + Python one-liner." Any tool that can run shell commands can debug AIE hardware.
- **Baremetal, no OS** — runs on bare metal with lwIP. CUDA-GDB and ROCgdb require Linux.

**What the others have that AIEdbg doesn't (yet):**

- Source-level debugging (breakpoints, stepping, variable inspection)
- Symbol/DWARF awareness (named variables instead of raw addresses)
- Lock/DMA/stream switch decoders (planned)

---

## 6. Takeaways for AIEdbg development

1. GDB-shaped CLI + `--json` aligns with how GPU stacks serve humans and agents without requiring GDB on the wire.
2. Explicit binary opcodes (`binary_protocol.h`) fit lab and certification better than ad-hoc RPC.
3. Tile context (`col`, `row`, offset) is mandatory for AIE — don't assume a single process holds accelerator state like a CUDA context.
4. Avoid scope creep toward DPU tensor debug or full GPU parity. Track AIE-specific milestones: decoders, scan commands, ELF symbols.
5. The ROCdbgapi split (thin device layer + thick debugger) validates our architecture: firmware does raw reads, Python does interpretation.
