# aiedbg

**aiedbg** is host-side Python tooling for AMD AIE (AI Engine) hardware on Versal. A baremetal TCP **:5555** debug server on the board (typical layout: customer app on A72 core #0, server on A72 core #1) and the `aiedbg` CLI you run from a farm host to inspect tiles, core status, and registers.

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

## Prebuilt debug server

The prebuilt debug server ELF is `release/resnet_debug_server_dual_apu.elf`.

To build the server or aiebaremetal example artifacts from source, see [buildfromsrc.md](buildfromsrc.md).

---

## Deploy debugger

Run from your **aiedbg** clone. Replace `muscaria18`, `vek280-4`, and paths with your farm host, systest board, and aiebaremetal artifacts as needed.

### Full deploy

Deploydemo-style layout: BOOT + customer on A72 #0, TCP debug server on A72 #1.

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin /path/to/aiebaremetal/tutorial/deploydemo/dependency/testkernel.BIN \
  --customer-elf /path/to/aiebaremetal/tutorial/deploydemo/main.elf
```

---

## Run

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

## Example: testkernel hang lab

Uses `example/testkernel` with `gr.run(1)` commented out. Walkthrough: [buildfromsrc.md — section 3](buildfromsrc.md#3-example-break-and-debug-testkernel-hang-walkthrough).

### Full deploy with debugger

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin /path/to/aiebaremetal/example/testkernel/build/Vek280BOOT.BIN \
  --customer-elf /path/to/aiebaremetal/example/testkernel/vek280.elf
```

Optional UART-first pass: `aiedbg-deploy --customer-only` with `AIEDBG_COM0_HOST` and `--com0-seconds` per [buildfromsrc.md — section 3.3](buildfromsrc.md#33-automated-customer-app-deploy), then run the full deploy command above.

### Quick check

```bash
ssh user@muscaria18
ping -c 2 10.10.70.10
python3 -m aiedbg --json tile list --host 10.10.70.10
```

Then use `aiedbg` against the board as needed.

---

## Debugging with AI agents

**PROMPT** — open a new Claude Code chat and paste (edit host, board, IP as needed):

```text
Read example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md. The AIE app on vek280-4 is stuck after con. The debug server is reachable at 10.10.70.10:5555 from the farm. Farm host is muscaria18. Use python3 -m aiedbg per its --help to read AIE state and infer root cause from registers.
```

After the agent helps narrow the cause, apply fixes and rerun your board flow to confirm.

**Power off when done:** automation may leave the session open. From systest:

```bash
/proj/systest/bin/systest vek280-4
# wait for: [vek280-4] Systest#
power 0
```

---

## Related docs

- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md) — CLI and wire-format index, end-to-end flow
- [buildfromsrc.md](buildfromsrc.md) — server ELF, deploydemo (section 2), testkernel hang (section 3)
- [architecture.md](architecture.md) — design, wire protocol, opcodes, lab stack

Copyright © 2026 Advanced Micro Devices, Inc.
