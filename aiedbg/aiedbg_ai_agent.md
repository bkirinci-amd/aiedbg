# AI agent — VEK280 TCP AIE debug (baremetal :5555)

**Goal:** From the **farm** (non-interactive SSH one-liners), reach **TCP :5555** on the board and use **`python3 -m aiedbg`** or **`~/resnet_binary_client.py`** to inspect AIE state, then map registers to code, discover root cause of issue.

**Where this file lives:** Python package directory **`aiedbg/`** next to **`__main__.py`** — path from clone root: **`aiedbg/aiedbg_ai_agent.md`**. Open it from the **same tree** you will `cd` into on the farm (usually `~/aiedbg` after clone).

---

## 0. Mandatory setup (read before any command)

1. **Read sections 1–2 first** every session: **`aiedbg` flag order** and **farm vs laptop paths**. Skipping them causes the common parser and `cd` failures.
2. **Always `cd` into the `aiedbg` clone on the host that runs the command.**
   - For **farm one-liners**, wrap as: `ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg …"` where **`REPO`** is the clone **on the farm** (default in examples: **`~/aiedbg`**).
   - **Do not** assume a path from the user’s laptop (e.g. `/scratch/staff/...`) exists on the farm. If **`REPO`** is unknown, run the discovery command in section 2 once, then use **that** path for **all** subsequent `ssh … "cd REPO && …"` lines.
3. **Non-interactive only:** one compound shell command per step (typically one `ssh` string). No interactive SSH, XSDB repl, or blocking prompts unless the user explicitly asks for that mode.
4. Prefer **`python3 -m aiedbg --json`** for structured stdout. Place flags exactly as in section 1.
5. After you have hardware evidence, **continue through section 7** — registers and memory are symptoms; you must tie them to **code or config**, not stop at “check the logs.”

**Goal:** Reach **TCP :5555** on the board from the farm, read AIE / tile state with **`aiedbg`** or **`~/resnet_binary_client.py`**, then explain **what in software** most likely produced that state.

---

## 1. `aiedbg` syntax (read before any command)

**`--json`** and **`-t`** / **`--target`** go on the **root** parser **before** the subcommand (`tile`, `scan`, `reg`, `mem`). **`--host`** is **not** global: it belongs on **`tile` / `scan`** after the subcommand, or on **`reg` / `mem`** immediately after **`reg`** / **`mem`** (before **`read`** / **`write`** / **`read-mmio`**).

| Wrong | Why it fails |
|-------|----------------|
| `python3 -m aiedbg --json --host BOARD_IP tile list` | `--host` is not a **root** flag; the root parser does not consume it, so **`BOARD_IP`** is parsed as the `{tile,scan,reg,mem}` choice (`invalid choice: '…'`). |
| `python3 -m aiedbg tile list --json --host IP` | `--json` is **root**-only; after `tile` it is an **unrecognized argument** (`error: unrecognized arguments: --json`). |

| Right |
|-------|
| `python3 -m aiedbg --json tile list --host BOARD_IP` |
| `python3 -m aiedbg --json scan cores --host BOARD_IP` |
| `python3 -m aiedbg --json -t baremetal://BOARD_IP tile list` |
| `python3 -m aiedbg --json reg --host BOARD_IP read COL ROW ADDR` |
| `python3 -m aiedbg --json mem --host BOARD_IP read COL ROW ADDR NWORDS` |

Full rules: **[`docs/aie-debug-framework/aiedbg-cli-spec.md`](../docs/aie-debug-framework/aiedbg-cli-spec.md)**.

---

## 2. Paths: farm vs laptop

Commands run **on the machine in the shell**. Inside **`ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg …"`**, **`REPO`** must exist **on the farm** (commonly **`~/aiedbg`** after `git clone` + `pip install --user ".[attach]"` there).

**Do not** assume a laptop path exists on the farm. Discover once:

```bash
ssh USER@FARM_HOST "test -d ~/aiedbg && echo ~/aiedbg || ls -d ~/*/aiedbg 2>/dev/null | head -1"
```

Use **that printed directory** as **`REPO`** in every following **`cd REPO && python3 -m aiedbg`** command. This doc uses **`~/aiedbg`** only as a placeholder when **`REPO`** is already known to be that path.

---

## 3. Substitutions

| Name | Meaning |
|------|---------|
| `REPO` | **`aiedbg` clone root on the host running the command** (for **`ssh`**, that host is the farm — use the path from section 2, not a laptop-only path). |
| `USER` | SSH user on the farm |
| `FARM_HOST` | Farm host (e.g. `muscaria18`; match board with **cluster-ping** / site practice) |
| `BOARD` | Systest board name (e.g. `vek280-4`) — for **`aie_debug_attach.py`** / **`aiedbg-deploy`** |
| `BOARD_IP` | Board L2 IPv4 (must match firmware — often **`10.10.70.10`** in **`main.c`**) |

---

## 4. Connectivity (then TCP reads)

```bash
ssh USER@FARM_HOST "echo ok"
ssh USER@FARM_HOST "ping -c 2 BOARD_IP"
# ARP check if ping fails:
ssh USER@FARM_HOST "ip neigh show BOARD_IP"
```

- **`aiedbg` on farm:** `ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --help"` (set **`REPO`** per section 2).
- **Fallback:** `ssh USER@FARM_HOST "test -f ~/resnet_binary_client.py && echo ok"` (attach copies this to **`~/`**)
- **`tile list` / `scan cores` hang:** no listener on **:5555** or wrong IP — COM0 / **`main.c`** networking

---

## 5. Deploy debug server (if needed)

**Attach:** **[`clients/aie_debug_attach.py`](../clients/aie_debug_attach.py)** — systest + XSDB; board already has **customer** on **A72 #0** for dual-APU server load.

**Farm deploy:** **`aiedbg-deploy`** — **reproduce** (`--boot-bin` + `--customer-elf`) then **attach-only** (`--board` only) for **:5555**; see **[`README.md`](../README.md)** and **`aiedbg-deploy --help`**. Second XSDB host defaults from **`cluster-ping`** unless overridden — **[`architecture.md`](../architecture.md)**.

After a **successful** full attach, **`aie_debug_attach.py`** prints **Step 5b** (`targets`) for **A72 #0 / #1**.

```bash
# REPO = clone root on the machine running this command (often same ~/aiedbg on the farm).
# TCP probe (farm host resolved from --board):
python3 REPO/clients/aie_debug_attach.py --check-only --board BOARD --board-ip BOARD_IP

# Dual-core server (default A72 #1); needs systest on this host:
python3 REPO/clients/aie_debug_attach.py --username USER --board BOARD --board-ip BOARD_IP \
  --elf REPO/release/resnet_debug_server_dual_apu.elf
```

---

## 6. Read AIE state (`aiedbg` — copy-paste safe)

**Requirement:** Replace **`REPO`** with the farm clone path from section 2 (examples use **`~/aiedbg`** when that is correct).

```bash
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json tile list --host BOARD_IP"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json scan cores --host BOARD_IP"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read 0 3 0x32004"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json reg --host BOARD_IP read-mmio 0x20000332004"
ssh USER@FARM_HOST "cd REPO && python3 -m aiedbg --json mem --host BOARD_IP read 0 3 0x0 16"
```

**`resnet_binary_client.py`** (no `cd` into **`REPO`** needed if the script is in **`~/`**):

```bash
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --info"
ssh USER@FARM_HOST "python3 ~/resnet_binary_client.py BOARD_IP --read-reg 0 3 0x32004"
```

**MMIO:** `0x20000000000 + (col << 25) + (row << 20) + offset` — see **[low-level API section 8](../docs/aie-debug-framework/aiedbg-low-level-api.md#8-host-mmio-convenience)**.

**Writes (`0x03`):** avoid unless the user explicitly requests a write — can hang or corrupt a live graph.

---

## 7. After each hardware read — trace to root cause (general)

Registers, core summaries, and memory dumps are **symptoms**. After every meaningful read, you must connect observation to **software**:

1. **Decode** the observation using this repository (for example **`aiedbg/core_status.py`**, **`docs/aie-debug-framework/aiedbg-low-level-api.md`** (from clone root), opcode tables in **`architecture.md`**, or headers the user’s app uses). State what the bits or values mean in plain language.
2. **Hypothesize** what upstream behavior would produce that state: ordering (init before run), missing enable, stalled DMA, lock contention, bad addressing, reset held, error path taken, etc. Keep hypotheses falsifiable.
3. **Search** the relevant trees (host runtime, AIE graph sources, firmware if TCP path is involved) for the calls, tables, or config that should have established a different state.
4. **Conclude** with the **most likely** file and region (line numbers when the repo is available) where logic diverges from what the hardware shows — or list what evidence is still missing. Do not answer with only “check logs” or “verify connectivity” once you already have register-level data.

---

## 8. More context

| Doc | Use |
|-----|-----|
| **[`README.md`](../README.md)** | Install, **`aiedbg-deploy`**, farm deploy flow, quick checks |
| **[`buildfromsrc.md`](../buildfromsrc.md)** | Build server ELF and testkernel; **customer-only** boot; lab flows from source |
| **[`architecture.md`](../architecture.md)** | Lab stack, JTAG vs TCP, **opcodes ↔ host tools**, two-console XSDB vs attach-only |
| **[`docs/aie-debug-framework/README.md`](../docs/aie-debug-framework/README.md)** | Index of the supplements below; keep **cli-spec** / **low-level-api** aligned with code changes |
| **[`docs/aie-debug-framework/aiedbg-cli-spec.md`](../docs/aie-debug-framework/aiedbg-cli-spec.md)** | Normative **`python3 -m aiedbg`** invocation (same rules as section 1) |
| **[`docs/aie-debug-framework/aiedbg-low-level-api.md`](../docs/aie-debug-framework/aiedbg-low-level-api.md)** | Binary framing on **:5555**, opcodes, request/response shapes |
| **[`docs/aie-debug-framework/aiedbg-existing-solutions-analysis.md`](../docs/aie-debug-framework/aiedbg-existing-solutions-analysis.md)** | How this stack compares to other AIE debug approaches |

On-board firmware and **`resnet_binary_client`** smoke tests: **[`example/resnet_debug_adapter/README.md`](../example/resnet_debug_adapter/README.md)**.
