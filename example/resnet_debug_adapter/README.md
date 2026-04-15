# AIE Debug Framework — Remote TCP on VEK280

Remote AIE register and memory access over TCP for debugging baremetal AIE applications on VEK280 hardware. A debug server ELF runs on a spare Cortex-A72 core alongside the customer application and exposes the full AIE tile array over Ethernet.

## Architecture

```text
  ┌─────────────────┐         SSH        ┌──────────────────────┐      TCP :5555      ┌──────────────────┐
  │  Workstation    │  ───────────────►  │  Farm host           │  ───────────────►   │  VEK280          │
  │  (you or agent) │   shell / cmds     │  (e.g. muscaria17)   │  binary frames      │  IP 10.10.70.10  │
  └─────────────────┘                    └──────────────────────┘                     └──────────────────┘
                                                │                                              │
                                         Run Python here:                                 Ethernet (GEM)
                                         • python3 -m aiedbg (or resnet_binary_client.py)   lwIP + main.c
                                                                                          debug_server.c
                                                                                           → aie_debug_handler / XAie → AIE tiles
```
**Recommended:** **`resnet_debug_server_dual_apu.elf`** on **A72 #1**, customer on **A72 #0** (shared AIE, live reads).

## Binary protocol

Little-endian, length-prefixed frames. **Request header:** **`uint32_t` length** + **`uint8_t` command** (5 bytes), then payload.

| Opcode | Command | Payload | Response |
|--------|---------|---------|----------|
| `0x01` | `GET_DEVICE_INFO` | none | status, rows, cols, backend string |
| `0x02` | `READ_REG` | col, row, addr | status + 32-bit value |
| `0x03` | `WRITE_REG` | col, row, addr, value | status + echoed value |
| `0x04` | `READ_MEMORY` | col, row, addr, size_words | status + data words |

CLI Commands (implemented, must test)
- **`--tile-list`** — sends **`0x01`** (`GET_DEVICE_INFO`) once; the host enumerates `(col, row)` and labels **shim / memtile / AIE** from row rules plus rows/cols from the response.
- **`--scan-cores`** — sends **`0x01`** first (same connection), then one **`0x02`** (`READ_REG`) **per AIE tile** at core status **`0x32004`**; the host decodes each 32-bit value (see section 6.2).

**C:** `example/resnet_debug_adapter/src/binary_protocol.h`, `debug_server.c` · **Python:** `clients/resnet_binary_client.py` 

## Using Debugger Solution

### 1. Build the debug server ELF

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1

cd example
make clean
make ./build/libxaienginea72.a

cd resnet_debug_adapter
./build.sh 2 --dual-apu
```
Output: resnet_debug_server_dual_apu.elf

### 2. Build the customer app (testkernel example)

Use your normal **BOOT.BIN** + customer **ELF** flow. One worked example in-repo: `tutorial/deploydemo/` (generate BOOT, build `main.elf`, etc.). You need something running or stuck on the board before debugging.

```bash
source /path/to/aiebaremetal/script/settings.sh 1
pushd tutorial/deploydemo/dependency/aie
make compile
popd

pushd tutorial/deploydemo/dependency
source ./genmetacpp.sh
source ./genbootbin.sh
popd

cd tutorial/deploydemo
source ./build_baremetal.sh
source ./buildmeta.sh
source ./buildmain.sh
source ./buildlocalbspelf.sh
```

### 3. Copy the `.BIN` and `.elf` files to farm home (`~/`)

```bash
cp tutorial/deploydemo/dependency/testkernel.BIN  ~/testkernel.BIN
cp tutorial/deploydemo/main.elf                   ~/main.elf

cp example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf ~/resnet_debug_server_dual_apu.elf
cp example/resnet_debug_adapter/resnet_debug_server.elf         ~/resnet_debug_server.elf
cp clients/resnet_binary_client.py                              ~/resnet_binary_client.py
```

### 4. Deploy customer app on the board

Assume farm box **vek280-3**, farm host **muscaria17**, and **target 11** = flash / **target 6** = APU (your **`targets`** may differ — adjust **`tar`** indices as required to get A72 Core #0 and #1).

On systest host console:

```text
/proj/systest/bin/systest vek280-3
[vek280-3] Systest# power 0
[vek280-3] Systest# power 1
[vek280-3] Systest# xsdb
xsdb% conn
xsdb% tar 11
xsdb% device program /home/<your username>/testkernel.BIN
```

On second client console (serial):

```bash
ssh muscaria17
/opt/systest/common/bin/systest-client
```

```text
[vek280-3] Systest# connect com0
```

Back on systest host console:

```text
xsdb% tar 6
xsdb% rst -proc
xsdb% dow -force /home/<your username>/main.elf
xsdb% con
```

Wait for com0 **`Test Passed`** (or confirm the app is stuck — the scenario you want to debug).

### 5. Attach the debug server

**Path A — Dual-core (recommended):** customer stays on **A72 #0**; load **`resnet_debug_server_dual_apu.elf`** on **A72 #1** (example **`tar 7`** — confirm with **`targets`**):

```text
xsdb% tar 7
xsdb% rst -proc
xsdb% dow -force /home/<your username>/resnet_debug_server_dual_apu.elf
xsdb% con
```

Wait for com0:

`ResNet Debug Adapter ready. Binary protocol on port 5555.`

---

## 6. Test TCP from the farm host

SSH to the farm (ex. **muscaria17** for **vek280-3**). Use your board IP if not **`10.10.70.10`**.

### 6.1 Quick check (`0x01`)

```bash
ping -c 2 10.10.70.10
# GET_DEVICE_INFO (0x01) — rows, cols, backend string
python3 ~/resnet_binary_client.py 10.10.70.10 --info
```

Expected: `status=0x00 rows=11 cols=38 backend=resnet_binary`

### 6.2 Tile list and scan cores (`0x01` / `0x02`)

Run these after the debug server prints **`Binary protocol on port 5555`**

```bash
# 0x01 only → tile table (host classifies each tile).
python3 ~/resnet_binary_client.py 10.10.70.10 --tile-list

# 0x01 first, then 0x02 @ 0x32004 per AIE tile → core status listing.
python3 ~/resnet_binary_client.py 10.10.70.10 --scan-cores
```

### 6.3 Single reads and memory (`0x02` / `0x04`)

```bash
# 0x02 — one tile-relative register (same address scan-cores uses per tile).
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004
# 0x02 — full MMIO address decomposed to (col, row, offset) on the host.
python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004
# 0x04 — tile memory words (server cap: 256 words per request).
python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16
```

### 6.4 Write register (work in progress)

**Writes (`0x03`):** **`--write-reg`** and **`--write`** need **`--confirm-write`** — read the register first; a bad write can hang or corrupt a live graph.

```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32000 0x01 --confirm-write
```

---

## Debugging with an AI agent

**Setup:** Prefer **`python3 -m aiedbg`** from an **aiedbg** clone on the farm (after **`pip install --user ".[attach]"`**) so you can use **`--json`**. **`resnet_binary_client.py`** on **`~/`** remains a fallback when attach copied only that script.

**How to use:**
Open a new Claude Code chat (or AI agent) and tell it:
> Read **`example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`**. The AIE app on vek280-3 is stuck. The debug server is running on the board at 10.10.70.10. Farm host is muscaria17. Use **`aiedbg`** (TCP :5555) to read AIE registers and find the root cause.

The agent should follow that doc (and **[`architecture.md`](../../architecture.md)** / **[`docs/aie-debug-framework/`](../../docs/aie-debug-framework/README.md)** as needed), run **`aiedbg --json`** or **`resnet_binary_client.py`**, and trace register findings to the specific source line causing the issue.