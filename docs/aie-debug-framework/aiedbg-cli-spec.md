# AIEdbg CLI specification (TCP :5555)

**Version:** 1.2 (April 2026)  
**Source of truth:** `aiedbg/__main__.py`  
**Wire protocol:** v1.2 opcodes — see [aiedbg-low-level-api.md](aiedbg-low-level-api.md)

## Scope

This document covers only **`aiedbg`** / **`python3 -m aiedbg`** (TCP **:5555** to the debug server).

**Farm XSDB deploy** (BOOT, customer ELF, loading the server ELF) is **not** part of this CLI. Use:

- **`aiedbg-deploy`** — **`--board`** alone: **attach-only** (default debug ELF, idle APU from `targets`, **:5555** check). **`--boot-bin`** + **`--customer-elf`**: **reproduce** (BOOT + customer; no debug ELF in that run). **`--customer-only`**: [buildfromsrc.md](../../buildfromsrc.md#22-deploy-application-to-board). Farm host for SSH checks: **`cluster-ping`** from **`--board`**. Second-console XSDB (reproduce / customer-only): **`--com0-*`** or env overrides; if unset, console 2 host defaults from the same **`cluster-ping`** row (see [README.md](../../README.md#deploy-debugger-working-testkernel-example), [architecture.md](../../architecture.md)).

`aiedbg --help` epilog points at [docs/examples/farm-proxy-setup.md](../examples/farm-proxy-setup.md) for farm TCP relay.

## Invocation

```bash
python3 -m aiedbg [global options] COMMAND ...
```

Help shows the program name **`aiedbg`**. After `pip install`, the **`aiedbg`** console script is also available if `~/.local/bin` is on `PATH`.

## Global options

| Option | Meaning |
|--------|---------|
| `--help` | Help |
| `--json` | Pretty-printed JSON on stdout (supported on all commands below; see **JSON on stdout**) |
| `-t`, `--target` | `baremetal://HOST[:PORT]` (default port 5555) — **connection** for the whole command |

**`-t` vs `--json`:** **`--target`** selects **where** to connect; **`--json`** selects **how** output is formatted. They are independent (you can use both).

Set **`--target`**, or **`AIEDBG_TARGET`**, or **`--host`** on the subcommand **unless** **`AIEDBG_PROXY_HOST`** (and usually **`AIEDBG_PROXY_PORT`**) is set — then the default endpoint is the **farm proxy** (see [farm-proxy-setup.md](../examples/farm-proxy-setup.md)). **`--host` wins** over proxy env (direct TCP to that host).

## Farm proxy (laptop → farm → board :5555)

**Automated Setup (Recommended):**
```bash
# Complete setup with troubleshooting capabilities
./setup_ai_agent_debugging.sh

# Test connections
./setup_ai_agent_debugging.sh --troubleshoot

# Recover from failures
./setup_ai_agent_debugging.sh --recover
```

**Manual Setup:**
1. On farm: Build and start persistent proxy with tmux
   ```bash
   ssh chanterelle19
   cd ~/aiedbg && gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c -pthread
   tmux new-session -d -s aiedbgproxy
   tmux send-keys -t aiedbgproxy "~/aiedbg-tcp-forward 15555 10.10.70.10 5555" Enter
   ```
2. On laptop: Configure VEK280 environment
   ```bash
   export AIEDBG_PROXY_HOST=chanterelle19
   export AIEDBG_PROXY_PORT=15555
   export AIEDBG_NO_TIMEOUT=1
   export BOARD_TYPE=VEK280
   export BOARD_IP=10.10.70.10
   export AIE_GEN=2
   ```
3. Run e.g. `python3 -m aiedbg --json tile list` (**no `--host`**).
4. To force the farm listener explicitly: `--host chanterelle19 --port 15555`. **`--host 10.10.70.10`** connects straight to VEK280 board (no proxy).

## JSON on stdout

When **`--json`** is set, **`aiedbg`** prints **one JSON object** per invocation to stdout, **`indent=2`**, with a **`command`** field identifying the subcommand (e.g. **`"tile list"`**, **`"scan cores"`**, **`"reg read"`**, **`"reg read-mmio"`**, **`"mem read"`**). Register and MMIO results include both integers and parallel **`…_hex`** strings (e.g. **`value_hex`**, **`mmio_hex`**, **`words_hex`** for **`mem read`**). **`mem read`** also includes **`words`** as a list of integers. This is **host-side only**; the TCP wire format stays binary per **`binary_protocol.h`**.

## Connection: `--host` / `--port` placement

`--host` and `--port` are **not** global flags on the root parser. They are attached to specific subcommand parsers:

| Command family | Valid examples |
|----------------|----------------|
| `tile`, `scan` | `aiedbg tile list --host IP` · `aiedbg scan cores --host IP` |
| `reg` | **`aiedbg reg --host IP read COL ROW ADDR`** ( **`--host` before `read`** ) |
| `mem` | **`aiedbg mem --host IP read COL ROW ADDR NWORDS`** |

Putting **`--host` after** `reg read …` or `mem read …` fails with `unrecognized arguments` (nested `argparse`).

**Alternative:** use **`-t baremetal://HOST[:PORT]`** once at the start, before any subcommand, e.g. `aiedbg -t baremetal://10.10.70.10 reg read 0 3 0x32004`.

## Commands (hardware-verified)

### `tile list`

```bash
# With proxy (recommended)
python3 -m aiedbg --json tile list

# Direct to VEK280 board
python3 -m aiedbg tile list --host 10.10.70.10
python3 -m aiedbg -t baremetal://10.10.70.10 tile list
```

### `scan cores`

```bash
# With proxy (recommended)
python3 -m aiedbg --json scan cores

# Direct to VEK280 board
python3 -m aiedbg scan cores --host 10.10.70.10
python3 -m aiedbg -t baremetal://10.10.70.10 scan cores
```

### `reg read` / `reg write` / `reg read-mmio` / `reg write-mmio`

```bash
# With proxy (recommended)
python3 -m aiedbg --json reg read COL ROW ADDR
python3 -m aiedbg --json reg read-mmio MMIO_ADDR

# Direct to VEK280 board
python3 -m aiedbg reg --host 10.10.70.10 read COL ROW ADDR
python3 -m aiedbg reg --host 10.10.70.10 write COL ROW ADDR VALUE
python3 -m aiedbg reg --host 10.10.70.10 read-mmio MMIO_ADDR
python3 -m aiedbg reg --host 10.10.70.10 write-mmio MMIO_ADDR VALUE
python3 -m aiedbg -t baremetal://10.10.70.10 reg read COL ROW ADDR
```

`ADDR` is **tile-relative** (see `binary_protocol.h`). `MMIO_ADDR` is the full 64-bit-style MMIO address used by `resnet_binary_client.py --read`.

### `mem read`

Reads **32-bit words** from VEK280 tile memory (server enforces max **256** words per request):

```bash
# With proxy (recommended)
python3 -m aiedbg --json mem read COL ROW ADDR NWORDS

# Direct to VEK280 board
python3 -m aiedbg mem --host 10.10.70.10 read COL ROW ADDR NWORDS
python3 -m aiedbg -t baremetal://10.10.70.10 mem read COL ROW ADDR NWORDS
```

## Not in this CLI

The following are **not** implemented as `aiedbg` subcommands here:

- `scan locks`, `scan dma`, `scan performance`
- High-level `AieDebugger` façade in a separate `api` module

## Documentation

Procedure: [PROCESS_CHANGES_AND_TESTING.md](../../PROCESS_CHANGES_AND_TESTING.md). Builds: [buildfromsrc.md](../../buildfromsrc.md). Opcode ↔ CLI: [architecture.md](../../architecture.md). Agents: [aiedbg/aiedbg_ai_agent.md](../../aiedbg/aiedbg_ai_agent.md). **Index:** [README.md in this folder](README.md).
