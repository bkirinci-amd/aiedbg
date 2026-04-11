# aiedbg

**aiedbg** is host-side Python tooling for **AMD AIE** on Versal: A GDB-like debug tool for AMD AIE (AI Engine) hardware:  a baremetal **TCP :5555** debug server on the board (typical lab layout: customer app on **A72 #0**, server on **A72 #1**) and a **`aiedbg` CLI** you run from a **farm host** or over **SSH** to inspect tiles, core status, and registers.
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

**`release/resnet_debug_server_dual_apu.elf`** is the committed board-side server binary. 

**Attach-only** assumes the board is already booted with **BOOT.BIN** + customer **ELF** on **A72 #0**. To **build** the server ELF, **deploydemo** **BOOT.BIN** / customer **ELF**, or refresh **`release/`**, see **[buildfromsrc.md](buildfromsrc.md)** §§**1–2**.

---

## Deploy

Replace **`muscaria18`**, **`vek280-4`**, and paths with your farm host, systest board, and real **aiebaremetal** artifacts. Run from your **aiedbg** clone. 

**Full deploy of deploydemo tutorial + debug server** (BOOT + customer on **A72 #0**, debug server on **A72 #1**, **:5555** check):
```bash
cd /path/to/aiedbg
aiedbg-deploy --farm-host muscaria18 --board vek280-4 \
  --boot-bin /path/to/aiebaremetal/tutorial/deploydemo/dependency/testkernel.BIN \
  --customer-elf /path/to/aiebaremetal/tutorial/deploydemo/main.elf
```

**Attaching debugger server only** (when board already booted with customer on **A72 #0**).
```bash
cd /path/to/aiedbg
aiedbg-deploy --farm-host muscaria18 --board vek280-4
```

---
## Run
Board IP example **10.10.70.10**; TCP port **5555** (**`--port`**). Put **`--host`** (or **`-t baremetal://HOST:PORT`**) **before** **`reg`** / **`mem`**. Opcode / **`get_device_info`** details: **[architecture.md](architecture.md)**.

**Check device info**:

```bash
ssh user@muscaria18
ping -c 2 10.10.70.10
python3 ~/resnet_binary_client.py 10.10.70.10 --info
python3 -m aiedbg tile list --host 10.10.70.10
```

**Core status** (all AIE tiles):

```bash
python3 -m aiedbg scan cores --host 10.10.70.10
```

**Tile register** (read / write — write only when you intend to change hardware):

```bash
python3 -m aiedbg reg --host 10.10.70.10 read 0 3 0x32004
python3 -m aiedbg reg --host 10.10.70.10 write COL ROW 0xADDR 0xVALUE
```

**MMIO** (full address):

```bash
python3 -m aiedbg reg --host 10.10.70.10 read-mmio 0x20000332004
python3 -m aiedbg reg --host 10.10.70.10 write-mmio 0xFULLADDR 0xVALUE
```

**Tile memory** (32-bit words):

```bash
python3 -m aiedbg mem --host 10.10.70.10 read 0 3 0x0 16
```

**Target shorthand** and **JSON**:

```bash
python3 -m aiedbg -t baremetal://10.10.70.10 scan cores
python3 -m aiedbg --json tile list --host 10.10.70.10
python3 -m aiedbg --json reg --host 10.10.70.10 read 0 3 0x32004
```

**`resnet_binary_client.py`** (copied to **`~/`** at deploy) can also drive **`--tile-list`**, **`--scan-cores`**, **`--read-reg`**, **`--read-mem`**, MMIO **`--read`** / **`--write`** (see **`python3 ~/resnet_binary_client.py --help`**). Prefer **`aiedbg`** when the package is installed.

---

## Debugging with AI agents

**PROMPT** — open a new Claude Code chat and paste:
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

**Deploy** customer image + debug server: follow **Deploy** above and **[buildfromsrc.md](buildfromsrc.md)** (debug-server ELF in **`release/`** or build per §1).

**Prompt** Claude Code to find root cause (use the **PROMPT** block above, adjusting host / board / IP).

**Reminder:** power off when finished; automation may leave the board session open:

```bash
/proj/systest/bin/systest vek280-4
# wait for: [vek280-4] Systest#
power 0
```

---
**[buildfromsrc.md](buildfromsrc.md)**
**[architecture.md](architecture.md)**
**[docs/aie-debug-framework/](docs/aie-debug-framework/)**

Copyright © 2026 Advanced Micro Devices, Inc.
