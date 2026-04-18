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

## 2. Setup Example Application

Go through: [buildfromsrc.md — section 2](buildfromsrc.md#2-example-application-testkernel-vek280) to build the application and view manual flow.

---

### 2.1 Deploy application to board

OPTION A:
**Terminal 1** (reproduce + hold the job until you attach debugger):
```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 25 \
  --keep-alive
```
Leave this process running at the “Press Enter” prompt until after you finish in terminal 2.

**Terminal 2** (attach debug server only):
```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4
```

OPTION B: **load the application and debug server in the same command**:

```bash
cd /path/to/aiedbg
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --elf release/resnet_debug_server_dual_apu.elf \
  --com0-seconds 25
```

## 3. Walkthrough: stuck app (testkernel hang lab)

Test Case: We will change the app so the graph never starts, then rebuild and use the same deploy paths as in [section 2.1](#21-deploy-application-to-board).
Purpose: Practice integrating aiedbg tool with ai agent

### 3.1 Break the application

In `example/testkernel/src/graph.cpp`, comment out `gr.run(1);`

### 3.2 Rebuild

From the **aiebaremetal** repository root, follow [buildfromsrc.md — section 2.1 Build](buildfromsrc.md#21-build).

### 3.3 Deploy application to board

Use the same **customer-only** flow as in [section 2.1](#21-deploy-application-to-board).
**Expected outcome:** The ELF runs but the graph never starts because `gr.run(1)` is commented out; `gr.wait()` may hang after `con` and you may not see "Test Passed" on UART until you attach a serial console.


### 3.4 Quick connection check

Default board IP **10.10.70.10** and TCP **5555** match `example/resnet_debug_adapter/main.c` unless you change them.

```bash
ssh muscaria18
ping -c 2 10.10.70.10
python3 -m aiedbg --json tile list --host 10.10.70.10
```
Then follow [Debugging with AI agents](#debugging-with-ai-agents) to debug this issue with AI Agent.

---

## Debugging with AI agents

**PROMPT** — open a new Claude Code chat and paste (edit host, board, IP as needed):

```text
Read aiedbg/aiedbg_ai_agent.md. The AIE app on vek280-4 is stuck after con. The debug server is reachable at 10.10.70.10:5555 from the farm. Farm host is muscaria18. cd to the aiedbg clone on the farm, then use python3 -m aiedbg to read AIE state and infer root cause of issue from registers.
```

After the agent helps narrow the cause, apply fixes and rerun your board flow to confirm.

---

## 4. Run

Below is *current cli functionality* provided by aiedbg.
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

## Related docs

- [aiedbg/aiedbg_ai_agent.md](aiedbg/aiedbg_ai_agent.md) — farm SSH, **`aiedbg` flag order**, copy-paste reads (for humans and AI agents)
- [docs/aie-debug-framework/README.md](docs/aie-debug-framework/README.md) — CLI and wire-format index, end-to-end flow
- [buildfromsrc.md](buildfromsrc.md#2-example-application-testkernel-vek280) — server ELF (section 1), testkernel build ([section 2.1](buildfromsrc.md#21-build)), working manual flow ([section 2.2](buildfromsrc.md#22-working-manual-flow))
- [architecture.md](architecture.md) — design, wire protocol, opcodes, lab stack

Copyright © 2026 Advanced Micro Devices, Inc.
