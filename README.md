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

Go to: [buildfromsrc.md — section 2](buildfromsrc.md#2-example-application-testkernel-vek280) for build and deploy steps.


## Deploy debugger (working testkernel example)

Run from your **aiedbg** clone. Replace `muscaria18`, `vek280-4`, and paths with your farm host, systest board, and aiebaremetal artifacts as needed.

### Reproduce (BOOT + customer)

**Console 1** (where you run `aiedbg-deploy`): `systest` → power → `xsdb` → `conn` → `tar` (program target, default 11 from `AIEDBG_XSDB_PROGRAM_TAR`) → `device program` BOOT.BIN.

**Console 2** (optional): set `export AIEDBG_COM0_HOST=muscaria17` or `AIEDBG_SECOND_CLIENT_HOST` so a second farm host runs `ssh` → `systest-client` → `xsdb` → `conn` → `tar` (customer APU, default 6 from `AIEDBG_XSDB_CUSTOMER_TAR`) → `rst -proc` → `dow -force` customer ELF → `con`. That session is **only** for the customer app — it is closed afterward; there is **no** debug-server ELF in this command.

```bash
cd /path/to/aiedbg
export AIEDBG_COM0_HOST=muscaria17
aiedbg-deploy --board vek280-3 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
```

Omit the env var to run BOOT and customer from the **same** XSDB session on console 1. `--com0-seconds` is the post–customer-`con` settle wait when console 2 is used.

### Attach debug server (idle APU)

After the board is up with the customer app, load the TCP debug server on an **idle** Cortex-A72 (the tool reads `targets` and picks a core that is not `Running` / `No Power`, so the `tar` index is whatever XSDB lists — e.g. 7, not hardcoded):

```bash
aiedbg-deploy --board vek280-3
```

Override core with `aiedbg-deploy --board vek280-3 --apu-core 1` if needed. Register traffic uses **TCP :5555** (`python3 -m aiedbg`, or `resnet_binary_client.py`), not XSDB for every peek.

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

Go to: [buildfromsrc.md — section 3](buildfromsrc.md#3-walkthrough-stuck-app-testkernel-hang-lab) for setup of use case

### Full deploy (`example/testkernel` with `gr.run(1)` commented out)

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25
```

### Quick connection check

```bash
ssh user@muscaria18
ping -c 2 10.10.70.10
python3 -m aiedbg --json tile list --host 10.10.70.10
```
Then follow next section to debug this issue with AI Agent.

---

## Debugging with AI agents

**PROMPT** — open a new Claude Code chat and paste (edit host, board, IP as needed):

```text
Read aiedbg/aiedbg_ai_agent.md. The AIE app on vek280-4 is stuck after con. The debug server is reachable at 10.10.70.10:5555 from the farm. Farm host is muscaria18. cd to the aiedbg clone on the farm, then use python3 -m aiedbg to read AIE state and infer root cause of issue from registers.
```

After the agent helps narrow the cause, apply fixes and rerun your board flow to confirm.

---

## Related docs

- [aiedbg/aiedbg_ai_agent.md](aiedbg/aiedbg_ai_agent.md) — farm SSH, **`aiedbg` flag order**, copy-paste reads (for humans and AI agents)
- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md) — CLI and wire-format index, end-to-end flow
- [buildfromsrc.md](buildfromsrc.md) — server ELF (section 1), testkernel build/deploy (section 2), stuck-app hang lab (section 3)
- [architecture.md](architecture.md) — design, wire protocol, opcodes, lab stack

Copyright © 2026 Advanced Micro Devices, Inc.
