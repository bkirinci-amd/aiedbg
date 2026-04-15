# aiedbg Architecture

**What this is:** Host-side tooling for **AMD AIE** on Versal: a **GDB-like** CLI that reads/writes AIE state over **TCP** to a **baremetal debug server** on the APU (lwIP, **port 5555**, opcodes in [`example/resnet_debug_adapter/src/binary_protocol.h`](example/resnet_debug_adapter/src/binary_protocol.h)).

**Companion:** **full** farm deploy in [`README.md`](README.md); build **ELF / BOOT** and **customer-only** farm boot in [`buildfromsrc.md`](buildfromsrc.md); **AI agent** farm + **`aiedbg --json`** checklist in [`example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`](example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md).

---

## How it works (read this first)

You do **two different things** in order:

| Phase | Mechanism | Purpose |
|--------|-----------|---------|
| **Deploy** | **`aiedbg-deploy`** → systest + **XSDB / JTAG** | **Full:** BOOT + customer + debug-server load, **:5555** check (**`lab_deploy_cli`** → **`aie_debug_attach.py`**). **Customer-only:** **`deploy_customer_lab.py`** (no server ELF). **`--farm-host`** optional (**cluster-ping** from **`--board`**). See **Customer-only COM0** below. |
| **Run** | **`python3 -m aiedbg`** or **`resnet_binary_client.py`** | **TCP :5555** to the board’s **IPv4** from a host that reaches it (often **farm** after `ssh`). Register and tile memory I/O — **not** JTAG. |

**Rule of thumb:** **JTAG** = load and control cores; **Ethernet :5555** = what you use for day-to-day debugging.

**Customer-only COM0:** Only **`aiedbg-deploy --customer-only`** passes **`AIEDBG_COM0_HOST`** / **`--com0-farm-host`**, **`--com0-seconds`**, **`--com0-live`** into **`deploy_customer_lab.py`**. Default: UART is buffered in parallel, then **XSDB + COM0** print in one block after the wait; **`--com0-live`** streams UART during the wait. **Full** **`aiedbg-deploy`** does not wire those flags — use a **second terminal** (**`systest-client`** → **`connect com0`**) or **`aie_debug_attach.py --com0-live`** when driving attach directly.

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

**`Board IP : …` in the deploy banner** — Host-only: used for post-deploy **ping / TCP checks** and printed example commands. Source: **`--board-ip`**, else **`AIEDBG_BOARD_IP`**, else **`10.10.70.10`**. It does **not** configure the board’s NIC; match it to the board’s real address (lab DHCP/static) or override the flag.

---

## Lab deploy pieces

| Piece | Role |
|--------|------|
| **`aiedbg-deploy`** | [`aiedbg/unified_deploy.py`](aiedbg/unified_deploy.py) — **`--board`**, **`--boot-bin`**, **`--customer-elf`**. **Default** → **`scripts/lab_deploy_cli.py`** → subprocess **`clients/aie_debug_attach.py`** (full load + **:5555** check). **`--customer-only`** → in-process **`scripts/deploy_customer_lab.py`** (BOOT + customer only; optional parallel COM0). |
| **`lab_deploy_cli.py`** | Resolves default debug-server **`--elf`** from **`release/`** or **`example/resnet_debug_adapter/`**; builds **`aie_debug_attach.py`** argv (**`--boot-bin`**, **`--customer-elf`**, **`--board-ip`**, …). |
| **`scripts/deploy_customer_lab.py`** | **Customer-only** XSDB sequence; buffers XSDB steps; optional **SSH → systest-client → `connect com0`** thread; default **deferred** XSDB+COM0 transcript after **`--com0-seconds`** ( **`--com0-live`** for streaming). |
| **`clients/aie_debug_attach.py`** | **Full** deploy: systest + XSDB load path; optional **`--com0-live`** starts a filtered COM0 monitor after attach (**`--help`**). Copies **`resnet_binary_client.py`** to **`~/`** on the farm when used. |

Wheel ships Python + scripts; **`release/*.elf`** usually **not** in the wheel — deploy from a clone with **`release/`** or pass **`--elf`**.

---

## End-to-end workflow (README + buildfromsrc)

Order of operations and what each step does for the **architecture** (JTAG bring-up vs **TCP** debug path).

| Step | You follow (docs) | What happens architecturally |
|------|-------------------|------------------------------|
| **1** | [`README.md`](README.md) — **Install** (`pip install --user ".[attach]"`) | **Host only:** `aiedbg`, `aiedbg-deploy`, Python packages. No board, no lwIP. |
| **2a** | [`README.md`](README.md) — **Prebuilt** or [`buildfromsrc.md`](buildfromsrc.md) **section 1** | You obtain **`resnet_debug_server_dual_apu.elf`**. Built from **[`example/resnet_debug_adapter/`](example/resnet_debug_adapter)** (see **On-board firmware** below): **[`main.c`](example/resnet_debug_adapter/main.c)** (**`lwip_init`**, **`xemac_add`**, static IPv4 default **10.10.70.10**), **[`src/debug_server.c`](example/resnet_debug_adapter/src/debug_server.c)** (**`tcp_listen`** **5555**), plus shared **[`example/aie_lwip_debug_server/src/`](example/aie_lwip_debug_server/src)** (**XAie** + **`handle_*`**). Runs only after **`dow`** on **A72 #1**. |
| **2b** | [`buildfromsrc.md`](buildfromsrc.md) **section 2** or **section 3** | **Section 2:** **`tutorial/deploydemo`** → **`dependency/testkernel.BIN`** + **`main.elf`**. **Section 3:** **`example/testkernel`** → **`build/Vek280BOOT.BIN`** + **`vek280.elf`**. These are the **customer** images loaded on **A72 #0** (plus BOOT via **`device program`**). |
| **2c** | [`buildfromsrc.md`](buildfromsrc.md) — **customer-only** (optional) | **`aiedbg-deploy --customer-only`** runs **`deploy_customer_lab.py`**: same XSDB **BOOT + customer** path as the deploydemo manual two-console flow in **section 2**, no server ELF. Use for UART-only bring-up or before a **full** deploy. |
| **3** | [`README.md`](README.md) — **Deploy** (`aiedbg-deploy` …, no **`--customer-only`**) | **`aie_debug_attach.py`**: systest + **XSDB** — **`device program`** BOOT, **`dow`** customer on **A72 #0**, **`dow`** server ELF on **A72 #1**, **`con`**. **On A72 #1** the server **`main()`** runs: GEM + **lwIP** + **TCP :5555**. **`--board-ip`** / **`AIEDBG_BOARD_IP`** (default **10.10.70.10**) is **host-side** for ping/TCP checks only; it does **not** configure the NIC. |
| **4** | [`README.md`](README.md) — **Run** | **`aiedbg`** / **`resnet_binary_client.py`** as **TCP clients** to **`board_ip:5555`**. Requires the debug server already listening (after step **3**). |

**Summary:** **buildfromsrc** sections **1** (server ELF) and **2–3** (customer BOOT/ELF) produce the **binaries**; **2c** (optional customer-only) or **3** (full XSDB deploy) loads via **JTAG**; **4** is **TCP** into the server on **A72 #1** after a **full** deploy.

---

## Wire protocol (v1.2) and CLI mapping

Framing: length-prefixed messages, opcodes **`0x01`–`0x04`** — see **`binary_protocol.h`**.

| Opcode | Role | `resnet_binary_client.py` | `python3 -m aiedbg` |
|--------|------|---------------------------|---------------------|
| **0x01** | Device / tile geometry | `--info`, `--tile-list` | **`tile list`**, **`scan cores`** (uses 0x01 then 0x02) |
| **0x02** | Read reg / MMIO read | `--read-reg`, `--read` | **`reg read`**, **`read-mmio`** |
| **0x03** | Write reg / MMIO write | `--write-*` + **`--confirm-write`** | **`reg write`**, **`write-mmio`** |
| **0x04** | Tile memory read (≤256 words/req) | `--read-mem` | **`mem read`** |

**`scan cores`:** opcode **0x02** at tile offset **0x32004** on each AIE tile ([`aiedbg/core_status.py`](aiedbg/core_status.py)).

**Device info** does not carry a version field; **v1.2** names the **documented opcode set** in this repo.

**Binary on the wire vs JSON on the host:** Traffic on **TCP :5555** is **only** the length-prefixed **binary** protocol (`binary_protocol.h`). **`python3 -m aiedbg --json`** changes how results are printed on **stdout** (for scripts and agents); it does **not** switch the board link to JSON. JSON objects are **pretty-printed** (`indent=2`), include a **`command`** string (e.g. `"reg read-mmio"`, `"mem read"`), and add **`…_hex`** string fields alongside integer register values where helpful.

### Host commands (TCP clients)

**Same protocol, two programs:** [`clients/resnet_binary_client.py`](clients/resnet_binary_client.py) and **`python3 -m aiedbg`** both open **TCP** to **`host:5555`** and use **`binary_protocol.h`** framing. Deploy often copies the script to **`~/`** on the farm. Prefer **`aiedbg`** when installed; otherwise use the script (**`--help`**).

| Command / flag | What it does |
|----------------|--------------|
| **`resnet_binary_client.py HOST --info`** | Opcode **0x01** only; one-line device summary. |
| **`tile list`** | **0x01**, then host builds the tile table (shim / memtile / aie) from rows/cols. |
| **`scan cores`** | **0x01**, then **0x02** at offset **0x32004** on each AIE tile; decode in [`core_status.py`](aiedbg/core_status.py). |
| **`reg read` / `reg write`** | **0x02** / **0x03** with **tile-relative** address. |
| **`read-mmio` / `write-mmio`** | **0x02** / **0x03** with **full MMIO** address. |
| **`mem read`** | **0x04**; up to **256** words per request (server limit). |
| **`-t baremetal://HOST[:PORT]`** | **Connection:** default target for the subcommand (same as **`--host`** / **`--port`** on that subcommand). |
| **`--json`** (global) | **Output:** pretty-printed JSON on **stdout** only; wire protocol unchanged. |

Minimal copy-paste (one example per capability): [`README.md`](README.md) **Run**. Full flags: [`docs/aie-debug-framework/aiedbg-cli-spec.md`](docs/aie-debug-framework/aiedbg-cli-spec.md).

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

**Yes — `main.c` means [`example/resnet_debug_adapter/main.c`](example/resnet_debug_adapter/main.c)** (only that tree has a **`main()`** entry point).

| Directory | Role |
|-----------|------|
| **[`example/resnet_debug_adapter/`](example/resnet_debug_adapter)** | **Application** you build and load as **`resnet_debug_server_dual_apu.elf`**: **[`main.c`](example/resnet_debug_adapter/main.c)** — platform init, GEM clock/interrupt quirks, **lwIP** + **static IPv4** (default **10.10.70.10**), then **`start_debug_tcp_server()`**; **[`src/debug_server.c`](example/resnet_debug_adapter/src/debug_server.c)** + **[`binary_protocol.h`](example/resnet_debug_adapter/src/binary_protocol.h)** — **lwIP TCP** accept, length-prefixed frames, opcodes **0x01–0x04**, **`tcp_listen`** on **`AIE_DEBUG_PORT` (5555)**. **[`Makefile`](example/resnet_debug_adapter/Makefile)** links in the shared sources below. |
| **[`example/aie_lwip_debug_server/src/`](example/aie_lwip_debug_server/src)** | **Shared backend only** (no **`main`**, no TCP server): **`aie_debug_handler.c`** / **`.h`** — **`handle_get_device_info`**, **`handle_read_reg`**, etc.; **`xaie_integration.c`** / **`.h`** — XAie driver glue. **`debug_server.c`** calls these after parsing the binary protocol. Same files are intended to be reused if another front-end (different wire format) talked to the same AIE operations. |

**Build:** From **aiebaremetal**, **`example/resnet_debug_adapter/build.sh`** / **`Makefile`** compile **both** trees into one ELF ([`Makefile` line 11–16](example/resnet_debug_adapter/Makefile) **`AIELWIP_SRC := ../aie_lwip_debug_server/src`**).

## Code layout (today)

```
aiedbg/
├── aiedbg/              __main__.py, baremetal.py, tile_map.py, core_status.py, unified_deploy.py
├── scripts/
│   ├── lab_deploy_cli.py       # full deploy driver → aie_debug_attach.py
│   └── deploy_customer_lab.py # customer-only + optional COM0
├── clients/             aie_debug_attach.py, resnet_binary_client.py
├── release/             prebuilt server ELF(s) (not always in pip wheel — use clone)
└── example/
    ├── resnet_debug_adapter/   main.c, TCP_WITH_AI_AGENT.md, src/, Makefile, build.sh
    └── aie_lwip_debug_server/src/   aie_debug_handler.*, xaie_integration.* (linked by Makefile above)
```

---

## Knowledge and backend (today vs direction)

| Area | Today | Later |
|------|--------|--------|
| **CLI** | argparse subcommands; **`--json`** | Interactive REPL, tile context |
| **Decode** | **`tile_map.py`**, **`core_status.py`** | Locks, DMA, stream switch, stacks, ELF/symbols |
| **Transport** | TCP client in **`baremetal.py`** | Pluggable backend (same TCP + optional xsdb / agent) |

**On-board:** **`debug_server.c`**, lwIP, **5555**, XAie — not JSON-RPC on the wire.

**XSDB in attach** is only for **programming** the board; a future **xsdb backend** for tile MMIO from the host is **not** implemented.

---

## AIEML geometry (VEK280 lab — confirm on device)

| | Typical |
|--|--------|
| Columns | 38 |
| Rows | 11 |
| Row 0 | Shim |
| Rows 1–2 | MemTile |
| Rows 3–10 | AIE |

Authoritative: **`tile list`** / server **`--info`** on your running image.

---

## Future architecture (directional)

*Not implemented today; layout and names may change.* Optional local brainstorm files may live under **`docs/plans/`** (that path is **gitignored**).

**Goals:** formal **backend** abstraction; **knowledge layer** (locks, DMA, stream switch, core PC/SP, stacks, ELF/DWARF); **interactive** tile-scoped CLI; optional **MCP**; **xsdb** / **QEMU agent**-style transports **alongside** today’s **baremetal TCP**.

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

**Lab:** VEK280-class boards; farm hosts (e.g. muscaria17/18); board IPs often **`10.10.70.x`**. **Timeouts:** scaled for large **`scan cores`**.

**Last updated:** 2026-04-15
