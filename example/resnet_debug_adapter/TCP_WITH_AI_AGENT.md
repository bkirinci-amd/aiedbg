# AI Agent -- VEK280 TCP AIE debug

**Non-interactive Shell only:** one command per invocation. Do not open interactive SSH or XSDB.

---

## Before you start -- double-check these

- Can you reach the farm host? `ssh USER@FARM_HOST "echo ok"`
- Can the farm host reach the board? `ssh USER@FARM_HOST "ping -c 2 BOARD_IP"`
- If ping fails, check L2 (`ip neigh show BOARD_IP` on the farm -- **`FAILED`** means no ARP, not a Python bug).
- Is the client script in place? `ssh USER@FARM_HOST "ls ~/resnet_binary_client.py"`
- If `--info` hangs or times out, the TCP server is not reachable; confirm serial output (`connect com0`) and **README** networking.

---

## 1. Substitutions

| Name | Meaning |
|------|---------|
| `REPO` | Root of your **aiedbg** clone (contains **`clients/`**, **`release/`**) |
| `USER` | SSH user on the farm host |
| `FARM_HOST` | Farm / systest server (e.g. `muscaria17` -- use **`cluster-ping`** for your board) |
| `BOARD` | Systest board name (e.g. `vek280-3`) |
| `BOARD_IP` | Board IPv4 (must match firmware -- often `10.10.70.10` in `example/resnet_debug_adapter/main.c`) |

---

## 2. Deploy the debug server (if not already running)

**Script: `clients/aie_debug_attach.py`** -- automates **SSH -> systest -> XSDB**. The board must **already** be up with **customer BOOT + app** (typically **A72 #0** Running).

Two deployment modes:

- **Dual-core (recommended):** loads `resnet_debug_server_dual_apu.elf` on **A72 #1** alongside the running customer app. Customer app is not disturbed.
- **Single-core (fallback):** loads `resnet_debug_server.elf` on **A72 #0**, replacing the customer app. AIE tile state persists.

```bash
# Already responding on TCP?
python3 REPO/clients/aie_debug_attach.py --check-only --farm-host FARM_HOST --board-ip BOARD_IP

# Dual-core (default --apu-core 1): debug server on A72 #1:
python3 REPO/clients/aie_debug_attach.py \
  --username USER \
  --farm-host FARM_HOST \
  --board BOARD \
  --board-ip BOARD_IP \
  --elf REPO/release/resnet_debug_server_dual_apu.elf

# Single-core: replace customer on A72 #0 — must pass --apu-core 0:
python3 REPO/clients/aie_debug_attach.py \
  --username USER \
  --farm-host FARM_HOST \
  --board BOARD \
  --board-ip BOARD_IP \
  --elf REPO/example/resnet_debug_adapter/resnet_debug_server.elf \
  --apu-core 0
```

**Manual XSDB** (no script) for both flows is in **README.md** section 5.

---

## 3. Read AIE registers

**Script 2: `resnet_binary_client.py`** runs on the farm host and talks TCP to the board. Invoke via SSH:

```bash
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32004"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16"
```

**Write register:** `resnet_binary_client.py --write-reg` talks to the same `WRITE_REG` opcode as the firmware; use only when you understand the register side effects. **WORK IN PROGRESS.**

MMIO address formula: `0x20000000000 + (col << 25) + (row << 20) + offset`

---

## 4. After each register read -- find the root cause in code

Registers show symptoms. Your job is to trace from the hardware state to the specific source line that caused it:

1. **Form a hypothesis** from the register value (e.g. core status `0x02` = RESET means cores were never enabled).
2. **Search the repo** for the API call that should have driven that state (`gr.run`, `gr.init`, lock acquire, DMA config, etc.).
3. **Identify the file and line** where the expected call is missing, wrong, or never reached.
4. **Do not stop at "check the logs"** -- use grep/search tools to find the actual code path.
