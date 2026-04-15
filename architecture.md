# aiedbg Architecture

This document explains how **aiedbg** is structured: what runs on the host, what runs on the board, and how JTAG-based deploy relates to TCP debugging. Framing and opcodes are defined in `example/resnet_debug_adapter/src/binary_protocol.h`.

---

## How it works (read this first)

Two phases, in order:

| Phase | Mechanism | Purpose |
|--------|-----------|---------|
| Deploy | `aiedbg-deploy` → systest + XSDB/JTAG | Full: load BOOT, customer on A72 #0, debug-server ELF on A72 #1, verify `:5555` (`lab_deploy_cli.py` → `aie_debug_attach.py`). Optional parallel COM0 on full and customer-only paths. Customer-only: `deploy_customer_lab.py` (no server ELF). Farm host for SSH ping/TCP checks is resolved from `--board` via cluster-ping. See *Parallel COM0* below. |
| Run | `python3 -m aiedbg` or `resnet_binary_client.py` | TCP to the board IPv4 from a host that can reach it (often the farm after `ssh`). Register and tile memory I/O—this path is not JTAG. |

**Rule of thumb:** JTAG loads and controls cores; Ethernet `:5555` is what you use for interactive AIE state inspection.

**Parallel COM0 (UART during BOOT + customer `con`):** **`aiedbg-deploy`** accepts **`AIEDBG_COM0_HOST`** / **`--com0-farm-host`**, **`--com0-seconds`**, **`--com0-user`**, **`--com0-live`** for both modes: **`--customer-only`** → **`deploy_customer_lab.py`** (XSDB verbatim then COM0 in one transcript); **full deploy** (default) → **`lab_deploy_cli.py`** → **`aie_debug_attach.py`** (same capture worker; UART is printed **after Step 3 `targets`**, before debug-server **Step 5**, so logs match the two-console tutorial order). **`--com0-live`** streams during the post-`con` wait; without it, COM0 is buffered until that section prints.

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Developer workstation (optional)                                       │
│       │  ssh                                                            │
│       ▼                                                                 │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │  Farm host (x86) — must route to board L2                        │   │
│  │                                                                  │   │
│  │   python3 -m aiedbg …        ──┐                                 │   │
│  │   resnet_binary_client.py …  ──┼── TCP :5555                     │   │
│  │   (aiedbg.baremetal)          │                                  │   │
│  └─────────────────────────────────┼────────────────────────────────┘   │
└────────────────────────────────────┼────────────────────────────────────┘
                                     │
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Versal APU — A72 baremetal (e.g. VEK280 lab)                           │
│  ┌──────────────────────────────────────────────────────────────────┐   │
│  │  main.c (lwIP + GEM) → debug_server.c + binary_protocol.h        │   │
│  │  → aie_debug_handler / xaie_integration (shared src)            │   │
│  └───────────────────────────────┬──────────────────────────────────┘   │
│                                  │ XAie / MMIO                          │
│                                  ▼                                      │
│                         AIE array (AIEML tile grid)                     │
└─────────────────────────────────────────────────────────────────────────┘
```

The `Board IP : …` line in the deploy banner is host-only: post-deploy ping/TCP checks and printed examples. It comes from `--board-ip`, then `AIEDBG_BOARD_IP`, then default `10.10.70.10`. It does **not** configure the NIC—match it to the real board address or override the flag.

---

## Lab deploy pieces

| Piece | Role |
|--------|------|
| `aiedbg-deploy` | `aiedbg/unified_deploy.py` — `--board`, `--boot-bin`, `--customer-elf`. Default: `scripts/lab_deploy_cli.py` → subprocess `clients/aie_debug_attach.py` (full load + `:5555` check). `--customer-only`: in-process `scripts/deploy_customer_lab.py` (BOOT + customer only; optional parallel COM0). |
| `lab_deploy_cli.py` | Resolves default server `--elf` from `release/` or `example/resnet_debug_adapter/`; builds `aie_debug_attach.py` argv (`--boot-bin`, `--customer-elf`, `--board-ip`, optional **`--com0-*`**, …). |
| `scripts/deploy_customer_lab.py` | Customer-only XSDB sequence; buffers XSDB steps; optional SSH → systest-client → `connect com0` thread; deferred XSDB then COM0 transcript after **`--com0-seconds`** (`--com0-live` streams during the wait). |
| `clients/aie_debug_attach.py` | Full deploy: systest + XSDB (BOOT, customer on A72 #0, server ELF on A72 #1); optional parallel COM0 during BOOT + customer (shared worker from `deploy_customer_lab.py`); **Step 5b** re-runs `targets` after a successful attach for A72 state. Local **`--com0-live`** systest-client monitor after attach is skipped when farm parallel COM0 already used **`--com0-live`**. Copies `resnet_binary_client.py` to `~/` on the farm when used. |

The pip wheel ships Python and scripts; prebuilt `release/*.elf` files are often not in the wheel—deploy from a clone that has `release/` or pass `--elf`.

---

## End-to-end workflow

From host install through JTAG load to TCP debugging.

| Step | Stage | What happens |
|------|-------|----------------|
| 1 | Install (host) | `aiedbg`, `aiedbg-deploy`, Python deps. No board. |
| 2a | Debug-server ELF | Artifact `resnet_debug_server_dual_apu.elf` from `example/resnet_debug_adapter/` (`main.c`: lwIP, static IP default `10.10.70.10`; `src/debug_server.c`: `tcp_listen` on 5555) plus shared `example/aie_lwip_debug_server/src/` (XAie handlers). Loaded with `dow` on A72 #1 after a full deploy. |
| 2b | Customer BOOT + ELF | Reference flow: `example/testkernel` with `-bootgen` → `build/Vek280BOOT.BIN` + `vek280.elf`. These images go on A72 #0 plus BOOT via `device program`. |
| 2c | Customer-only (optional) | `aiedbg-deploy --customer-only` → `deploy_customer_lab.py`: XSDB BOOT + customer only (no server ELF). UART-first bring-up or before a full deploy. |
| 3 | Full deploy | `aie_debug_attach.py`: systest + XSDB—`device program` BOOT, optional parallel COM0, `dow` customer on A72 #0, `dow` server ELF on A72 #1, `con` on #1. Buffered XSDB through customer `con` is flushed; **Step 3** TCL `targets`; **deferred COM0** section (if enabled); **Step 5** verification. **Step 5b** (after success): `targets` snapshot again for A72 #0/#1. On A72 #1: lwIP and TCP `:5555`. `--board-ip` / `AIEDBG_BOARD_IP` (default `10.10.70.10`) is host-side for ping/TCP checks only—not NIC configuration. |
| 4 | TCP debug | `aiedbg` or `resnet_binary_client.py` to `board_ip:5555` after the server is listening (step 3). |

**Summary:** Steps 2a–2b produce binaries; 2c (optional) or 3 loads over JTAG; 4 is TCP to the server on A72 #1 after a full deploy.

---

## Wire protocol (v1.2) and CLI mapping

Framing: length-prefixed messages, opcodes `0x01`–`0x04`—see `binary_protocol.h`.

| Opcode | Role | `resnet_binary_client.py` | `python3 -m aiedbg` |
|--------|------|---------------------------|---------------------|
| 0x01 | Device / tile geometry | `--info`, `--tile-list` | `tile list`, `scan cores` (uses 0x01 then 0x02) |
| 0x02 | Read reg / MMIO read | `--read-reg`, `--read` | `reg read`, `read-mmio` |
| 0x03 | Write reg / MMIO write | `--write-*` + `--confirm-write` | `reg write`, `write-mmio` |
| 0x04 | Tile memory read (≤256 words/req) | `--read-mem` | `mem read` |

`scan cores` uses opcode 0x02 at tile offset `0x32004` on each AIE tile; decode in `aiedbg/core_status.py`.

The device info response has no protocol version field; **v1.2** here names the opcode set documented in this repo.

**Binary on the wire vs JSON on the host:** Traffic on TCP `:5555` is always the length-prefixed binary protocol. `python3 -m aiedbg --json` only changes how results are printed on stdout; it does not change the wire format. JSON output is pretty-printed (`indent=2`), includes a `command` string, and may add `…_hex` string fields next to integer register values.

### Host commands (TCP clients)

`clients/resnet_binary_client.py` and `python3 -m aiedbg` speak the same framing to `host:5555`. Deploy often copies the client script to `~/` on the farm. Prefer `aiedbg` when installed; otherwise use the client script (`--help`).

| Command / flag | What it does |
|----------------|--------------|
| `resnet_binary_client.py HOST --info` | Opcode 0x01 only; one-line device summary. |
| `tile list` | 0x01, then host builds the tile table (shim / memtile / aie) from rows/cols. |
| `scan cores` | 0x01, then 0x02 at offset `0x32004` on each AIE tile; decode in `aiedbg/core_status.py`. |
| `reg read` / `reg write` | 0x02 / 0x03 with tile-relative address. |
| `read-mmio` / `write-mmio` | 0x02 / 0x03 with full MMIO address. |
| `mem read` | 0x04; up to 256 words per request (server limit). |
| `-t baremetal://HOST[:PORT]` | Default target for the subcommand (same role as `--host` / `--port`). |
| `--json` (global) | Pretty-printed JSON on stdout only; wire protocol unchanged. |

---

## Data flow (example: `scan cores`)

```
python3 -m aiedbg --json scan cores --host BOARD_IP
  → baremetal TCP (0x01 enumerate, 0x02 per tile)
  → debug_server.c → aie_debug_handler / xaie_integration → AIE
  → core_status decode → stdout (JSON object, or human lines without --json)
```

---

## On-board firmware: `resnet_debug_adapter` vs `aie_lwip_debug_server`

The ELF you load (`resnet_debug_server_dual_apu.elf`) is built from `example/resnet_debug_adapter/`, which provides the only `main()` entry (`main.c`).

| Directory | Role |
|-----------|------|
| `example/resnet_debug_adapter/` | Application image: `main.c` (platform, GEM, lwIP, static IPv4 default `10.10.70.10`, `start_debug_tcp_server()`); `src/debug_server.c` and `src/binary_protocol.h` (TCP accept, length-prefixed frames, opcodes 0x01–0x04, `tcp_listen` on `AIE_DEBUG_PORT` 5555). `Makefile` pulls in the shared tree below. |
| `example/aie_lwip_debug_server/src/` | Shared backend only (no `main`, no TCP server): `aie_debug_handler.*`, `xaie_integration.*`. `debug_server.c` calls these after parsing frames. |

Built from the aiebaremetal tree via `example/resnet_debug_adapter/build.sh` / `Makefile`; `Makefile` sets `AIELWIP_SRC := ../aie_lwip_debug_server/src`.

## Code layout (today)

```
aiedbg/
├── aiedbg/              aiedbg_ai_agent.md (AI agent playbook), __main__.py, baremetal.py, tile_map.py, core_status.py, unified_deploy.py
├── scripts/
│   ├── lab_deploy_cli.py       # full deploy driver → aie_debug_attach.py
│   └── deploy_customer_lab.py # customer-only + optional COM0
├── clients/             aie_debug_attach.py, resnet_binary_client.py
├── release/             prebuilt server ELF(s) (not always in pip wheel — use clone)
└── example/
    ├── resnet_debug_adapter/   main.c, src/, Makefile, build.sh
    └── aie_lwip_debug_server/src/   aie_debug_handler.*, xaie_integration.* (linked by Makefile above)
```

---

## Knowledge and backend (today vs direction)

| Area | Today | Later |
|------|--------|--------|
| CLI | argparse subcommands; `--json` | Interactive REPL, tile context |
| Decode | `tile_map.py`, `core_status.py` | Locks, DMA, stream switch, stacks, ELF/symbols |
| Transport | TCP client in `baremetal.py` | Pluggable backend (same TCP + optional xsdb / agent) |

On-board: `debug_server.c`, lwIP, port 5555, XAie—not JSON-RPC on the wire.

XSDB in attach is only for programming the board; an xsdb backend for tile MMIO from the host is not implemented.

---

## AIEML geometry (VEK280 lab — confirm on device)

| | Typical |
|--|--------|
| Columns | 38 |
| Rows | 11 |
| Row 0 | Shim |
| Rows 1–2 | MemTile |
| Rows 3–10 | AIE |

Authoritative: run `tile list` or server `--info` on your running image.

---

## Future architecture (directional)

*Not implemented today; layout and names may change.* Optional local notes may live under `docs/plans/` (that path is gitignored).

Goals: formal backend abstraction; a knowledge layer (locks, DMA, stream switch, core PC/SP, stacks, ELF/DWARF); interactive tile-scoped CLI; optional MCP; xsdb or QEMU-style transports alongside today’s baremetal TCP.

### Target system (diagram)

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
              │   Backend interface    │
              │   read_reg / write_reg │
              │   read_mem …           │
              └───────┬─────────┬──────┘
                      │         │
         ┌────────────┘         └───────────┐
         ▼                                  ▼
┌─────────────────┐              ┌─────────────────────┐
│  Baremetal TCP  │              │  xsdb / QEMU agent  │
│  (today)        │              │  (future)           │
│  binary v1.2    │              │                     │
└────────┬────────┘              └─────────┬───────────┘
         │                                 │
         └─────────────┬───────────────────┘
                       ▼
                 AIE hardware
```

### Example data flow (future: `locks` in tile context)

*Not implemented.*

```
User: "locks" at tile(0,3) prompt
        │
        ▼
  lock_decoder: addresses from tile type + maps
        │
        ▼
  Backend.read_reg(col, row, addr)  × N
        │
        ▼
  Decode → formatted lines
```

### Target repo layout (illustrative)

```
aiedbg/
├── aiedbg/
│   ├── __main__.py              # `aiedbg` / `python -m aiedbg` (tile / scan / reg / mem)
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

Lab context: VEK280-class boards; farm hosts (e.g. muscaria17/18); board IPs often `10.10.70.x`. Timeouts are scaled for large `scan cores` runs.

**Last updated:** 2026-04-09
