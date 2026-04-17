# aiedbg

**aiedbg** is host-side Python tooling for AMD AIE (AI Engine) hardware on Versal. A baremetal TCP **:5555** debug server on the board and the `aiedbg` CLI you run from a farm host to inspect tiles, core status, and registers.

It helps debug lock stalls, DMA hangs, stream switch misconfigurations, and core faults through a host command interface: deterministic register I/O and hardware state decoding, for humans and agents.

---

## Install

**1.** Clone the repo:

```bash
git clone http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
```

**2.** Install the **`aiedbg`** package.

```bash
python3 -m pip install --user ".[attach]"
```

**3.** Check entry points:

```bash
aiedbg --help
aiedbg-deploy --help
```

---
## Setup Example Application (working testkernel example)

Go to: [buildfromsrc.md — section 2](buildfromsrc.md#2-example-application-testkernel-vek280) for build and customer-only / reproduce deploy steps; use [Deploy debugger](#deploy-debugger-working-testkernel-example) here for the full README flow (reproduce → attach → TCP).


## Deploy debugger (working testkernel example)

Run from your **aiedbg** clone on a host where `/proj/systest/bin/systest` works. Use any systest board name your site assigns (e.g. `vek280-3`, `vek280-4`, `vek280-5`). For **`cluster-ping`**, `aiedbg-deploy --board-type` defaults to **`vek280`** (first argument to `/proj/systest/bin/cluster-ping`); match your farm’s board family when it differs.

### Reproduce (BOOT + customer)

**Console 1** (where you run `aiedbg-deploy`): `systest` → power → `xsdb` → `conn` → `tar` (program target, default 11 from `AIEDBG_XSDB_PROGRAM_TAR`) → `device program` BOOT.BIN.

**Console 2** (two XSDB sessions): by default the script runs `cluster-ping BOARDTYPE` (same as `--board-type`, default `vek280`), finds the row for your `--board`, and uses that **farm hostname** for `ssh` → `systest-client` → `xsdb` → `conn` → `tar` (customer APU, default 6 from `AIEDBG_XSDB_CUSTOMER_TAR`) → `rst -proc` → `dow -force` customer ELF → `con`. You do **not** need `export AIEDBG_COM0_HOST=...` unless console 2 must be a *different* host than cluster-ping reports — then set `AIEDBG_COM0_HOST` / `AIEDBG_SECOND_CLIENT_HOST` or `--com0-farm-host`. To force a **single** XSDB session on console 1 only, set `AIEDBG_COM0_NO_CLUSTER_DEFAULT=1`. That console-2 session is only for the customer app and is closed afterward (no debug ELF in this command).

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-3 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
```

Customer-only boot (same board naming and cluster-ping default for console 2):

```bash
aiedbg-deploy --customer-only --board vek280-4 --boot-bin ~/Vek280BOOT.BIN --customer-elf ~/app.elf
```

`--com0-seconds` is the post–customer-`con` settle wait when console 2 is used.

### Attach debug server (idle APU)

After the board is up with the customer app, attach the TCP debug server (any `vek280-N` board name your site uses):

```bash
aiedbg-deploy --board vek280-3
```

The script picks an **idle** Cortex-A72 from `targets` (not a hardcoded `tar`). Override core with `--apu-core 0|1` if needed. Register traffic uses **TCP :5555** (`python3 -m aiedbg`, or `resnet_binary_client.py`), not XSDB for every peek.

---

## Run
Below is *current cli functionality* provided by aiedbg. You can run these commands, if you'd like to practice debugging a specific use case go to the next section.

Default board IP **10.10.70.10** and TCP **5555** match `example/resnet_debug_adapter/main.c` unless you change them.

```bash
ssh user@muscaria18
ping -c 2 10.10.70.10

# Device geometry + tile kinds
python3 -m aiedbg --json tile list --host 10.10.70.10

# Core status on every AIE tile
python3 -m aiedbg --json scan cores --host 10.10.70.10

# Tile-relative read (0x02): replace COL ROW ADDR.
python3 -m aiedbg --json reg --host 10.10.70.10 read COL ROW 0xADDR
# Example:
python3 -m aiedbg --json reg --host 10.10.70.10 read 0 3 0x32004

# Tile-relative write (0x03): replace COL ROW ADDR VALUE — use only when you intend to change HW.
python3 -m aiedbg --json reg --host 10.10.70.10 write COL ROW 0xADDR 0xVALUE

# MMIO read (0x02): replace FULLADDR.
python3 -m aiedbg --json reg --host 10.10.70.10 read-mmio 0xFULLADDR
# Example:
python3 -m aiedbg --json reg --host 10.10.70.10 read-mmio 0x20000332004

# MMIO write (0x03): replace FULLADDR VALUE — use only when you intend to change HW.
python3 -m aiedbg --json reg --host 10.10.70.10 write-mmio 0xFULLADDR 0xVALUE

# Tile memory read (0x04): replace COL ROW START NWORDS (≤256 words per request).
python3 -m aiedbg --json mem --host 10.10.70.10 read COL ROW 0xSTART NWORDS
# Example:
python3 -m aiedbg --json mem --host 10.10.70.10 read 0 3 0x0 16
```

---

## Setup Example Application (testkernel hang lab example)

Go to: [buildfromsrc.md — section 3](buildfromsrc.md#3-walkthrough-stuck-app-testkernel-hang-lab) for setup of use case.

### Hang lab reproduce then attach

This lab needs **two** `aiedbg-deploy` steps (BOOT + customer does **not** load the debug server anymore):

1. **Reproduce** — same as the **Reproduce (BOOT + customer)** subsection above: loads BOOT and customer ELF; optional console 2 uses **cluster-ping** for the SSH host unless you set `AIEDBG_COM0_HOST` / `--com0-farm-host`.
2. **Attach** — then run **Attach debug server (idle APU)** (`aiedbg-deploy --board vek280-4` with the default debug ELF from the clone) so TCP **:5555** comes up on an idle A72.

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
aiedbg-deploy --board vek280-4
```

### Quick connection check

```bash
ssh user@muscaria18
ping -c 2 10.10.70.10
python3 -m aiedbg --json tile list --host 10.10.70.10
```
Then follow [Debugging with AI agents](#debugging-with-ai-agents) (after the attach step has brought up **:5555**).

---

## Debugging with AI agents

**PROMPT** — open a new Claude Code chat and paste (edit host, board, IP as needed):

```text
Read aiedbg/aiedbg_ai_agent.md. The AIE app on vek280-4 is stuck after con. BOOT + customer were loaded with aiedbg-deploy reproduce; attach-only (aiedbg-deploy --board vek280-4) was run so the debug server is reachable at 10.10.70.10:5555 from the farm. cd to the aiedbg clone on the farm, then use python3 -m aiedbg to read AIE state and infer root cause from registers.
```

After the agent helps narrow the cause, apply fixes and rerun your board flow to confirm.

---

## Related docs

- [aiedbg/aiedbg_ai_agent.md](aiedbg/aiedbg_ai_agent.md) — farm SSH, **`aiedbg` flag order**, copy-paste reads (for humans and AI agents)
- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md) — CLI and wire-format index, end-to-end flow
- [buildfromsrc.md](buildfromsrc.md) — server ELF (section 1), testkernel build/deploy (section 2), stuck-app hang lab (section 3)
- [architecture.md](architecture.md) — design, wire protocol, opcodes, lab stack

Copyright © 2026 Advanced Micro Devices, Inc.
