# aiedbg

**aiedbg** is host-side Python tooling for AMD AIE (AI Engine) hardware on Versal. A baremetal **TCP :5555** debug server on the board (typical layout: customer app on **A72 Core #0**, server on **A72 Core #1**) and a **`aiedbg` CLI** you run from a **farm host** to inspect tiles, core status, and registers.

Debug lock stalls, DMA hangs, stream switch misconfigurations, and core faults with a host command interface.

Pure software, for humans and AI agents alike. Deterministic register I/O and hardware state decoding.

---

## Install

**1.** Clone the repo:

```bash
git clone http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
```

**2.** Install the **`aiedbg`** package. Extra **`[attach]`** adds **pexpect** for **`clients/aie_debug_attach.py`**.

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

**`release/resnet_debug_server_dual_apu.elf`** is the prebuilt elf debugger. 

To **build** the server or deploydemo artifacts from source, see **[buildfromsrc.md](buildfromsrc.md)**.

---

## Deploy

Run from your **aiedbg** clone:

Replace **`muscaria18`**, **`vek280-4`**, and paths with your farm host, systest board, and **aiebaremetal** artifacts if needed.

**Full deploy of deploydemo tutorial + debug server** (BOOT + customer on **A72 #0**, debug server on **A72 #1**, **:5555** check):
```bash
cd /path/to/aiedbg
aiedbg-deploy --farm-host muscaria18 --board vek280-4 \
  --boot-bin /path/to/aiebaremetal/tutorial/deploydemo/dependency/testkernel.BIN \
  --customer-elf /path/to/aiebaremetal/tutorial/deploydemo/main.elf
```

---

## Run

**Check device info**: Using Board IP **10.10.70.10** and TCP **5555** as default set in example/resnet_debug_adapter/main.c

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

# Tile-relative write (0x03): replace COL ROW ADDR VALUE - CAREFUL WITH USAGE only when you intend to change HW.
python3 -m aiedbg --json reg --host 10.10.70.10 write COL ROW 0xADDR 0xVALUE

# MMIO read (0x02): replace FULLADDR.
python3 -m aiedbg --json reg --host 10.10.70.10 read-mmio 0xFULLADDR
# Example:
python3 -m aiedbg --json reg --host 10.10.70.10 read-mmio 0x20000332004

# MMIO write (0x03): replace FULLADDR VALUE - CAREFUL WITH USAGE only when you intend to change HW.
python3 -m aiedbg --json reg --host 10.10.70.10 write-mmio 0xFULLADDR 0xVALUE

# Tile memory read (0x04): replace COL ROW START NWORDS (≤256 words per request).
python3 -m aiedbg --json mem --host 10.10.70.10 read COL ROW 0xSTART NWORDS
# Example:
python3 -m aiedbg --json mem --host 10.10.70.10 read 0 3 0x0 16

```
---

## Debugging with AI agents

**PROMPT** — open a new Claude Code chat and paste (edit host / board / IP if needed):

```text
Read example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md. The AIE app on vek280-4 is stuck. The debug server is running on the board at 10.10.70.10. Farm host is muscaria18. Use the TCP debug tools to read AIE registers and find the root cause.
```

### Example flow: stuck testkernel → attach debug server → agent find root cause
**Break the app:** in **aiebaremetal** **`example/testkernel/src/graph.cpp`**, comment out **`gr.run(1);`**. The graph never starts, so later GMIO / **`gr.wait()`** can hang.

**Build testkernel** (from **aiebaremetal**):

```bash
cd example/testkernel
source ./build.sh 2 -bootgen
```
**Deploy** Customer image + debug server
**Prompt** Guide Claude to find root cause

**Reminder:** power off the board when finished; automation may leave the session open:

```bash
/proj/systest/bin/systest vek280-4
# wait for: [vek280-4] Systest#
power 0
```

---

## Related Docs

- **[buildfromsrc.md](buildfromsrc.md)** — build server ELF and deploydemo artifacts  
- **[architecture.md](architecture.md)** — design, wire protocol and full opcode details, end-to-end flow explained

Copyright © 2026 Advanced Micro Devices, Inc.
