# AIE Debug Framework — Remote TCP on VEK280

A baremetal TCP server on the VEK280's Cortex-A72 uses the XAie driver to access AIE registers and memory, and serves them over TCP via lwIP. A Python client on x86 connects to it.

Deploy is **automated** with `clients/aie_debug_attach.py` (systest + XSDB). After that, humans and agents use the same **`resnet_binary_client.py`** commands (usually via SSH to the farm host).

## Architecture
**Deploy — Program the board (automated, runs on your workstation):**
```
aie_debug_attach.py  ──►  systest + XSDB (device program BOOT.BIN)  ──►  VEK280 (using pexpect; no SSH to board IP for this step)
```

**Debug — Read/write AIE while the server is running:**

```
Your workstation          Farm host (muscaria18)                   VEK280 board
                          on 10.10.70.0/24                        10.10.70.10

┌────────────────┐        ┌──────────────────────┐              ┌────────────────────────┐
│ ssh / Claude   │──SSH──►│ resnet_binary_       │──TCP :5555──►│ [1] main.c (lwIP)      │
│ Shell          │        │ client.py            │   binary     │ [2] debug_server.c     │
└────────────────┘        └──────────────────────┘   frames     │ [3] aie_debug_handler  │
                                                                │ [4] xaie_integration   │
                                                                │     └─ XAie_Read32     │
                                                                │     └─ AIE (38×11)     │
                                                                └────────────────────────┘
```

## Binary Protocol

Little-endian, length-prefixed frames. 5-byte header: `uint32_t length` + `uint8_t command`.

| Opcode | Command | Payload | Response |
|--------|---------|---------|----------|
| `0x01` | `GET_DEVICE_INFO` | none | status, rows, cols, backend string |
| `0x02` | `READ_REG` | col, row, addr | status + 32-bit value |
| `0x03` | `WRITE_REG` | col, row, addr, value | status + echoed value | // WORK IN PROGRESS
| `0x04` | `READ_MEMORY` | col, row, addr, size_words | status + data[] |

C definitions: `src/binary_protocol.h`. Python client: `clients/resnet_binary_client.py`.

## Quick Start

### 1. Build

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1

cd example
make clean
make ./build/libxaienginea72.a

cd resnet_debug_adapter
./build.sh 2 --bootgen
```

Output: `resnet_debug_server.elf` + `Vek280BOOT.BIN` (~2.7 MB). The BOOT.BIN bundles the PDI and ELF into one image — the PLM initializes all peripherals and starts the application automatically. The TCP debug path (`:5555`) is included in the image, not a separate install.

### 2. Deploy to VEK280 (automated)

```bash
cd REPO

python3 clients/aie_debug_attach.py --username USER --farm-host muscaria18 \
  --boot-bin example/resnet_debug_adapter/Vek280BOOT.BIN --board BOARD --board-ip BOARD_IP
```
Substitute `REPO`, `USER`, `BOARD`, and `BOARD_IP` (see [TCP_WITH_AI_AGENT.md](TCP_WITH_AI_AGENT.md)). This handles board discovery, power cycling, XSDB programming (`device program`), target listing, and TCP verification. SSH key setup uses `SSH_PASSWORD` once if needed.

### 3. Verify on serial console

```bash
ssh USER@muscaria18
/opt/systest/common/bin/systest-client
connect com0
```

You should see (example when `BOARD_IP` is `10.10.70.10`):
```
Board IP: 10.10.70.10
XAie debug: initializing (AIEML Gen2, 38x11, base 0x20000000000)
XAie debug: ready
ResNet Debug Adapter ready. Binary protocol on port 5555.
```

### 4. Connect and debug (without AI agent)

SSH into the farm host once, then run client commands directly:

```bash
ssh USER@muscaria18
python3 ~/resnet_binary_client.py BOARD_IP --info                       # device info
python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32004      # core status, tile (0,3)
python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004        # same register via full MMIO address
python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x1F000     # lock values
python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x1DE00     # DMA status
python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16      # tile data memory
python3 ~/resnet_binary_client.py BOARD_IP --write-reg 0 3 0x32008 0x1 # write register (WORK IN PROGRESS)
```

The client is copied to `~/` automatically by the deploy script. If missing: `cp clients/resnet_binary_client.py ~/`

From your workstation (no SSH needed):

```bash
python3 clients/aie_debug_attach.py --check-only --farm-host muscaria18  # quick TCP probe
python3 clients/aie_debug_attach.py --board vek280-4                     # list APU/RPU core states
```
---

## Debugging with AI agent (Claude Code)

Claude Code can't open interactive SSH or XSDB sessions. The entire debug pipeline is designed around non-interactive, single-shot shell commands that return parseable output.

### How Claude accesses the hardware

**Script 1: `aie_debug_attach.py`** — Claude runs this to deploy the debug server:

```bash
python3 REPO/clients/aie_debug_attach.py \
  --boot-bin REPO/example/resnet_debug_adapter/Vek280BOOT.BIN \
  --board BOARD
```

This runs pexpect internally (systest, XSDB, power cycling). Claude doesn't interact with those tools. The script outputs pass/fail.

**Script 2: `resnet_binary_client.py`** — Claude runs this (via SSH) to read/write registers:

```bash
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
```

Output: `0x00000002` — a single hex value that Claude parses directly.

SSH keys are set up automatically by the attach script (one-time via `ensure_ssh_key_auth`). No passwords needed after first run.

### Example Claude debugging session

Each line is a separate Shell tool call:

```bash
# 1. Check if the debug server is already up:
python3 clients/aie_debug_attach.py --check-only --farm-host muscaria18

# 2. If not up, deploy it:
python3 clients/aie_debug_attach.py \
  --boot-bin example/resnet_debug_adapter/Vek280BOOT.BIN \
  --board BOARD

# 3. Read core status — is the core running?
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
# → 0x00000000 means core is disabled

# 4. Read lock 0 — is a lock stuck?
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x1F000"

# 5. Read DMA status:
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x1DE00"

# 6. Read tile data memory:
ssh USER@muscaria18 "python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16"
```

Claude interprets the register values, then traces into the application source code to find the specific file and line that caused the problem.

### How to trigger a Claude debug demo

1. Deploy the debug server
2. Open a new Claude Code chat and say:

> "The AIE TCP debug server is deployed on BOARD (farm host: muscaria18, board IP: BOARD_IP, username: USER). **Describe the issue here** Use the debug channel to read AIE registers and find the root cause, then trace into the application source to find the specific line. Read `example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md` for how to use the debug tools."

Substitute the bold section with the actual issue and point Claude to the application source file (e.g. `example/testkernel/src/graph.cpp`).

## Networking

| Parameter | Value | Where |
|-----------|-------|-------|
| Board IP | `10.10.70.10` | `main.c` |
| Netmask | `255.255.255.0` | `main.c` |
| Gateway | `10.10.70.101` | `main.c` |
| Server port | `5555` | `debug_server.c` |
| Farm host | `muscaria18` (from cluster-ping / systest) | SSH target for the board server; not `BOARD_IP` |

The board is only reachable from the farm host (same L2 segment). Access from your workstation via SSH.

## Key rules

- **Always deploy as BOOT.BIN** via `device program`, not bare ELF via `dow -force`. The bare ELF path skips PLM initialization — lwIP networking will not work.
- **XSDB target for `device program`**: use `tar 11` (confirmed on VEK280 farm boards).
- **`/scratch/` is not mounted on farm hosts**. Copy BOOT.BIN and client scripts to `~/` (NFS home).
- **`device program` resets the whole chip**. AIE tile state may persist (separate power domain), but the A72 app is replaced