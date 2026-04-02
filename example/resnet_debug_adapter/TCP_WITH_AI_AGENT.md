# Claude Code — VEK280 TCP AIE debug

**Non-interactive Shell only:** one command per invocation. Do not open interactive SSH or XSDB.

---

## Before you start — double-check these

- Can you reach the farm host? `ssh USER@FARM_HOST "echo ok"`
- Can the farm host reach the board? `ssh USER@FARM_HOST "ping -c 2 BOARD_IP"`
- If ping fails, check L2 (`ip neigh show BOARD_IP` on the farm — **`FAILED`** means no ARP, not a Python bug).
- Is the client script in place? `ssh USER@FARM_HOST "ls ~/resnet_binary_client.py"`
- If `--info` hangs or times out, the TCP server is not reachable; confirm UART (**`connect com0`**) and **README** networking.

---

## 1. Substitutions

| Name | Meaning |
|------|---------|
| `REPO` | Root of your **aiebaremetal** clone |
| `USER` | SSH user on the farm host |
| `FARM_HOST` | Farm / systest server (e.g. `muscaria17` — use **`cluster-ping`** for your board) |
| `BOARD` | Systest board name (e.g. `vek280-3`) |
| `BOARD_IP` | Board IPv4 (must match firmware — often `10.10.70.10` in `src/networking_standalone.c`) |

---

## 2. Deploy the debug server (if not already running)

**Script: `clients/aie_debug_attach.py`** — automates **SSH → systest → XSDB**. It does **not** run **`device program`**. The board must **already** be up with **customer BOOT + app** (e.g. **A72 #0** **Running**).

It **`dow`s** **`resnet_debug_server_dual_apu.elf`** on **Cortex-A72 #1** when **`--apu-mode free`** (or use **`explicit --apu-core 1`**). **A72 #0** stays on the customer image.

There is **no** **`--boot-bin`** flag on this script.

```bash
# Already responding on TCP?
python3 REPO/clients/aie_debug_attach.py --check-only --farm-host FARM_HOST --board-ip BOARD_IP

# Attach debug ELF on A72 #1 (requires --elf and core selection):
python3 REPO/clients/aie_debug_attach.py \
  --username USER \
  --farm-host FARM_HOST \
  --board BOARD \
  --board-ip BOARD_IP \
  --elf REPO/example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf \
  --apu-mode free
```

Optional: **`--com0-live`**, **`--keep-alive`**, **`--xsdb-predow "configparams force-mem-accesses 1"`** (XSDB experiments).

**Single-A72 lab flow** (load debug server on **A72 #0**, replacing the app) is **manual XSDB** only — see **README.md** §5 if your setup requires it (e.g. GIC / GEM on **#0** only).

---

## 3. Read AIE registers

**Script 2: `resnet_binary_client.py`** runs on the farm host and talks TCP to the board. Invoke via SSH:

```bash
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32004"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16"
```

Write register support is **WORK IN PROGRESS**.

MMIO address formula: `0x20000000000 + (col << 25) + (row << 20) + offset`

---

## 4. After each register read — find the root cause in code

Registers show symptoms. Your job is to trace from the hardware state to the specific source line that caused it:

1. **Form a hypothesis** from the register value (e.g. core status `0x02` = RESET → cores were never enabled).
2. **Search the repo** for the API call that should have driven that state (`gr.run`, `gr.init`, lock acquire, DMA config, etc.).
3. **Identify the file and line** where the expected call is missing, wrong, or never reached.
4. **Do not stop at "check the logs"** — use grep/search tools to find the actual code path.
