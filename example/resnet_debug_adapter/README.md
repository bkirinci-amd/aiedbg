# AIE Debug Framework — Remote TCP on VEK280

A baremetal TCP server on the VEK280 **Cortex-A72** uses the **XAie** driver for AIE register/memory access and exposes it over **lwIP** on **port 5555** (binary protocol). A Python client on the farm host (same L2 as the board) talks to it — usually via SSH from your workstation.

---

## Architecture

```text
Your workstation          Farm host (e.g. muscaria17)              VEK280 board
                          on 10.10.70.0/24                         static IP 10.10.70.10

┌────────────────┐        ┌──────────────────────┐              ┌────────────────────────┐
│ ssh / agent    │──SSH──►│ resnet_binary_       │──TCP :5555──►│ lwIP + debug_server.c  │
│                │        │ client.py            │   binary     │ → aie_debug_handler    │
└────────────────┘        └──────────────────────┘   frames      │ → xaie_integration     │
                                                                 └────────────────────────┘
```

**How it works:** the debug server ELF replaces the customer application on **A72 #0** after the app has run (or gotten stuck). The **AIE tile state** (core status, locks, DMA, memory) **persists** through this replacement, so you can still read exactly the state you want to debug.

---

## Binary protocol

Little-endian, length-prefixed frames. **5-byte header:** `uint32_t` length + `uint8_t` command.

| Opcode | Command | Payload | Response |
|--------|---------|---------|----------|
| `0x01` | `GET_DEVICE_INFO` | none | status, rows, cols, backend string |
| `0x02` | `READ_REG` | col, row, addr | status + 32-bit value |
| `0x03` | `WRITE_REG` | col, row, addr, value | status + echoed value (**WORK IN PROGRESS**) |
| `0x04` | `READ_MEMORY` | col, row, addr, size_words | status + data words |

**C:** `src/binary_protocol.h` · **Python:** `clients/resnet_binary_client.py`

---

## Quick start

### 1. Build the debug server ELF

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1

cd example
make clean
make ./build/libxaienginea72.a

cd resnet_debug_adapter
./build.sh 2
```

**Output:** `resnet_debug_server.elf`

### 2. Build the customer app (below is a testkernel example)

Short example: 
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

### 3. Copy the .BIN and .elf files to farm home (`~/`)

```bash
cp tutorial/deploydemo/dependency/testkernel.BIN  ~/testkernel.BIN
cp tutorial/deploydemo/main.elf                   ~/main.elf

cp example/resnet_debug_adapter/resnet_debug_server.elf ~/resnet_debug_server.elf
cp clients/resnet_binary_client.py                ~/resnet_binary_client.py
```

---

### 4. Deploy customer app on the board

Assume board farm box **vek280-3** (farm host **muscaria17**) and target 6 is APU.

**On systest host console:**

```bash
/proj/systest/bin/systest vek280-3
```

```text
[vek280-3] Systest# power 0
[vek280-3] Systest# power 1
[vek280-3] Systest# xsdb
xsdb% conn
xsdb% tar 11
xsdb% device program /home/<your username>/testkernel.BIN
```

**On second client console** (to see serial output):

```bash
ssh muscaria17
/opt/systest/common/bin/systest-client
```

```text
[vek280-3] Systest# connect com0
```

**Back on systest host console:**

```text
xsdb% tar 6
xsdb% rst -proc
xsdb% dow -force /home/<your username>/main.elf
xsdb% con
```

Wait for com0 to show **`Test Passed`** (or observe the app is stuck — that is the scenario you want to debug).

---

### 5. Attach the debug server

Once the customer app has run (or gotten stuck), load the debug server **on the same A72 #0 core**. The AIE tile state is preserved.

**On systest host console:**

```text
xsdb% tar 6
xsdb% stop
xsdb% rst -proc
xsdb% dow -force /home/<your username>/resnet_debug_server.elf
xsdb% con
```

Wait for com0 to show:

```
ResNet Debug Adapter ready. Binary protocol on port 5555.
```

---

### 6. Test TCP from the farm host

From the muscaria17 SSH session (or open a new one):

```bash
ping -c 2 10.10.70.10
python3 ~/resnet_binary_client.py 10.10.70.10 --info
```

Expected: `status=0x00 rows=11 cols=38 backend=resnet_binary`

More examples:

```bash
# Read core status for tile (0,3):
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004

# Read via full MMIO address:
python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004

# Read 16 words of tile data memory:
python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16

# Write to register (WORK IN PROGRESS):
# python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32000 0x01
```
---

## Debugging with an AI agent (Claude Code)

Claude Code can't open interactive SSH or XSDB sessions. The entire debug pipeline uses non-interactive, single-shot shell commands that return parseable output. See **`TCP_WITH_AI_AGENT.md`** for detailed agent instructions.

**Script 1: `aie_debug_attach.py`** — Claude runs this to deploy the debug server. It handles systest, XSDB, and power cycling internally via pexpect. The script stops the customer app on A72 #0, loads the debug server ELF, and verifies TCP. Claude doesn't interact with XSDB directly.

```bash
python3 REPO/clients/aie_debug_attach.py \
  --elf REPO/example/resnet_debug_adapter/resnet_debug_server.elf \
  --farm-host muscaria17 --board vek280-3
```

**Script 2: `resnet_binary_client.py`** — Claude runs this (via SSH) to read AIE registers. Output is a single parseable line.

```bash
ssh USER@muscaria17 "python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004"
# Output: 0x00000002
```

SSH keys are set up automatically by the attach script (one-time via `ensure_ssh_key_auth`).

**Example Claude debugging session** — each line is a separate Shell tool call:

```bash
# 1. Check if the debug server is already up:
python3 clients/aie_debug_attach.py --check-only --farm-host muscaria17 --board-ip 10.10.70.10

# 2. If not up, deploy it (replaces customer app on A72 #0):
python3 clients/aie_debug_attach.py \
  --elf example/resnet_debug_adapter/resnet_debug_server.elf \
  --farm-host muscaria17 --board vek280-3

# 3. Read core status for tile (0,3):
ssh USER@muscaria17 "python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004"

# 4. Read lock 0:
ssh USER@muscaria17 "python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x1F000"

# 5. Read tile data memory:
ssh USER@muscaria17 "python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16"
```

Claude interprets the register values, then traces into the application source code to find the specific file and line that caused the problem.

**How to trigger a Claude debug demo:**

1. Deploy the customer app and debug server (sections 4 and 5 above).
2. Open a new Claude Code chat and say:

> The AIE TCP debug server is deployed on vek280-3 (farm host: muscaria17, board IP: 10.10.70.10).
> The AIE app appears stuck. Use the debug channel to read AIE registers and find the root cause,
> then trace into the application source at PATH_TO_APP_SOURCE to find the specific line.
> Read `example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md` for how to use the debug tools.

---

## Networking

| Parameter | Typical value | Where |
|-----------|----------------|--------|
| Board IP | `10.10.70.10` | `src/networking_standalone.c` (`DEBUG_SERVER_*`) |
| Netmask | `255.255.255.0` | same |
| Gateway | `10.10.70.101` (farm `eth1`) | same |
| Server port | `5555` | `debug_server.c` |
| Farm host | e.g. `muscaria17` | `cluster-ping` / systest — not the board IP |

The board is reachable only from the farm segment. If `ping BOARD_IP` fails from muscaria, fix cabling / VLAN / same-L2 before the Python client will work.


## Known limitations

- **GIC interrupt routing:** The GEM Ethernet interrupt is routed to A72 #0 by the GIC. Running the debug server on A72 #1 (dual-core) does not work without firmware changes to reprogram `GICD_IROUTER`. The current approach replaces the customer app on A72 #0.
- **Write register** (`WRITE_REG` / `--write-reg`): work in progress.