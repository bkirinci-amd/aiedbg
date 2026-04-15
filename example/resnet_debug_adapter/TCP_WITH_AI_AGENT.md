# AI agent — VEK280 TCP AIE debug (baremetal :5555)

**Branch / track:** `verified-tcp-flow` — binary TCP to the lwIP debug server is the **reference** transport; host tooling is **`python3 -m aiedbg`** (plus optional **`resnet_binary_client.py`** on the farm).

**Non-interactive shell only:** one shell command per step. Do **not** open interactive SSH sessions, interactive XSDB, or blocking prompts.

---

## Documentation map (read these for context)

| Document | Use |
|----------|-----|
| **[`README.md`](../../README.md)** (repo root) | Install (`pip install --user ".[attach]"`), **`aiedbg-deploy`**, **Run** examples with **`--json`**. |
| **[`architecture.md`](../../architecture.md)** | **JTAG vs TCP**, lab stack, **opcode ↔ CLI** table, **`-t` vs `--json`**, end-to-end workflow. |
| **[`docs/aie-debug-framework/aiedbg-cli-spec.md`](../../docs/aie-debug-framework/aiedbg-cli-spec.md)** | Exact **`aiedbg`** invocation rules (`--host` placement, **JSON on stdout**). |
| **[`docs/aie-debug-framework/aiedbg-low-level-api.md`](../../docs/aie-debug-framework/aiedbg-low-level-api.md)** | Wire format v1.2 (`binary_protocol.h` semantics). |
| **[`README.md`](README.md)** (this folder) | On-board stack, **section 6** farm TCP smoke tests with **`resnet_binary_client.py`**. |

**Wire vs JSON:** Traffic on **TCP :5555** is **always** the length-prefixed **binary** protocol. **`--json`** only changes **stdout** on the host (pretty-printed objects for agents/scripts); it does **not** change the board link.

---

## Before you start — verify connectivity

- Farm reachable? `ssh USER@FARM_HOST "echo ok"`
- Farm → board L2? `ssh USER@FARM_HOST "ping -c 2 BOARD_IP"`
- If ping fails: `ssh USER@FARM_HOST "ip neigh show BOARD_IP"` — **`FAILED`** means no ARP / routing, not a Python bug.
- **`aiedbg` on the farm:** after **`pip install --user ".[attach]"`** in the clone, `ssh USER@FARM_HOST "python3 -m aiedbg --help"` should work from **`REPO`** (use **`cd REPO && …`** in the same command).
- **Fallback:** deploy copies **`resnet_binary_client.py`** to **`~/`** — `ssh USER@FARM_HOST "test -f ~/resnet_binary_client.py && echo ok"`
- If **`--info`** / **`tile list`** hangs, the TCP server is not up or the IP/port is wrong; check serial (**`connect com0`**) and static IP in **[`main.c`](main.c)**.

---

## 1. Substitutions

| Name | Meaning |
|------|---------|
| `REPO` | Root of your **aiedbg** clone (`clients/`, `release/`, `example/`, `docs/`) |
| `USER` | SSH user on the farm host |
| `FARM_HOST` | Farm / systest server (e.g. `muscaria17`; use **`cluster-ping`** for your board) |
| `BOARD` | Systest board name (e.g. `vek280-3`) |
| `BOARD_IP` | Board IPv4 (must match firmware — often **`10.10.70.10`** in **`main.c`**) |

---

## 2. Deploy the debug server (if not already running)

**Primary lab path:** **[`clients/aie_debug_attach.py`](../../clients/aie_debug_attach.py)** — automates **SSH → systest → XSDB**. The board should already run **customer BOOT + app** on **A72 #0** when using dual-APU load.

**One-shot from your clone (see root README):** **`aiedbg-deploy`** (**`--board`**, **`--boot-bin`**, **`--customer-elf`**) — BOOT + customer + server ELF, with **post-deploy ping / TCP** checks (farm host for SSH resolved from **`--board`** via cluster-ping).

**Dual-core (recommended):** load **`release/resnet_debug_server_dual_apu.elf`** on **A72 #1**; customer on **A72 #0** stays running.

**Single-core (fallback):** load server on **A72 #0**, replacing the customer — only when dual-APU is unavailable.

```bash
# Already responding on TCP? (farm host resolved from --board)
python3 REPO/clients/aie_debug_attach.py --check-only --board BOARD --board-ip BOARD_IP

# Dual-core (default --apu-core 1):
python3 REPO/clients/aie_debug_attach.py \
  --username USER \
  --board BOARD \
  --board-ip BOARD_IP \
  --elf REPO/release/resnet_debug_server_dual_apu.elf

# Single-core — must pass --apu-core 0:
python3 REPO/clients/aie_debug_attach.py \
  --username USER \
  --board BOARD \
  --board-ip BOARD_IP \
  --elf REPO/example/resnet_debug_adapter/resnet_debug_server.elf \
  --apu-core 0
```

Manual XSDB flows (without the script) are described alongside the stack in **[`README.md`](README.md)** in this folder.

---

## 3. Read AIE state — prefer `aiedbg` and `--json`

Run from **`REPO`** on the farm host so **`python3 -m aiedbg`** resolves the package (editable install) or use the **`aiedbg`** entry point if **`~/.local/bin`** is on **`PATH`**.

**Tile list / core scan / register / memory** (same opcodes as **`binary_protocol.h`** — see **[`architecture.md`](../../architecture.md)**):

```bash
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json tile list --host BOARD_IP"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json scan cores --host BOARD_IP"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x32004"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read-mmio 0x20000332004"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json mem --host BOARD_IP read 0 3 0x0 16"
```

**Connection shorthand:** **`python3 -m aiedbg --json -t baremetal://BOARD_IP tile list`** (same as **`--host BOARD_IP`** on each subcommand — see **cli-spec**).

**Legacy farm script** (if only **`~/resnet_binary_client.py`** is available):

```bash
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read 0x20000332004"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32004"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-mem 0 3 0x0 16"
```

**MMIO address (human math):** `0x20000000000 + (col << 25) + (row << 20) + offset` — wire format remains **`(col, row, tile_offset)`**; see **`aiedbg/baremetal.py`** / **[low-level API section 8](../../docs/aie-debug-framework/aiedbg-low-level-api.md#8-host-mmio-convenience)**.

**Writes (`0x03`):** **`reg write`**, **`write-mmio`**, and **`resnet_binary_client.py --write-reg`** can **hang or corrupt** a live graph. Read first, understand the register, and avoid writes unless the user explicitly asked for a known-safe poke.

---

## 4. After each read — find the root cause in code

Registers show **symptoms**. Trace from hardware state to the **specific source line**:

1. **Hypothesis** from the value (e.g. core status / **`0x32004`** decode in **`aiedbg/core_status.py`**).
2. **Search** the application repo for APIs that should have driven that state (`gr.run`, `gr.init`, locks, DMA, GMIO, etc.).
3. **Cite file + line** where the path is missing, wrong, or unreachable.
4. **Do not stop at “check the logs”** — use search/grep to follow the real code path.
