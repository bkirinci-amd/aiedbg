# aiedbg — extended manual

**Start here for the short path:** **[README.md](README.md)** (what it is, **pip install from Git** with **`aiedbg[attach]`**, **`release/`** prebuilt ELF, **`aiedbg-deploy`** / **`lab_deploy_cli`**, **`--then-cli`** / **`--board-ip`**, run a command, Claude Code prompt).

This file is the **long-form** guide: extra lab detail, both TCP clients, futures, MCP notes.

---

# aiedbg

A GDB-like interactive debug tool for **AMD AIE** (AI Engine) hardware.

Debug lock stalls, DMA hangs, stream switch misconfigurations, and core faults — with a host command interface. Today the supported path is **baremetal TCP** to a debug server on **VEK280** lab hardware.

**Pure software, for humans and AI agents alike.** aiedbg is a deterministic software tool with no AI or agent features internally. It reads registers, decodes hardware state, and produces structured output. Human engineers use it interactively (like GDB). AI agents (Cursor, Claude Code, Copilot) use it via MCP server, JSON mode, or Python API for automated debugging. Same core tool, different interfaces.

## Current working features (hardware verified)

- TCP binary protocol to VEK280 baremetal debug server
- Basic register and memory access
- Core status scanning
- Client deployment tools

---

## Step 1: Install

From the **aiedbg** repository root (directory that contains `pyproject.toml` and the `aiedbg/` Python package):

```bash
python3 -m pip install --user ".[attach]"
```

This installs the **`aiedbg`** package (extra **`[attach]`** pulls **pexpect** for **`clients/aie_debug_attach.py`**). You get **`aiedbg`**, **`aiedbg-deploy`**, and **`python3 -m aiedbg`**.

**From Git** (pin a branch with e.g. `@verified-tcp-flow`):

```bash
python3 -m pip install --user "aiedbg[attach] @ git+http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git@verified-tcp-flow"
```

Check:

```bash
aiedbg --help
aiedbg-deploy --help
```

**Also see:** main **[README.md](README.md)** · **[buildfromsrc.md](buildfromsrc.md)** · **[architecture.md](architecture.md)** · **[docs/aie-debug-framework/](docs/aie-debug-framework/)**

---

## Step 2: Build and deploy debug server

### 2a. Build the debug server ELF

From the **aiebaremetal** repository root (after sourcing Vitis settings, `cd example/resnet_debug_adapter` is relative to that tree):

```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2 --dual-apu
```

Output includes **`resnet_debug_server_dual_apu.elf`**.

**Prebuilt / deploy resolution:** **`aiedbg-deploy`** and **`scripts/lab_deploy_cli.py`** use **`release/resnet_debug_server_dual_apu.elf`** first, then **`example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf`** if you copied a local build (see main **[README.md](README.md) §2**). Optional **`release/example_boot.bin`** + **`release/example_customer.elf`** for a full try-it attach. Use **`--elf PATH`** for any other **`.elf`**.

### 2b. Typical debugger attach (board already booted — no BOOT.BIN for attach)

**Important:** The board should be booted with your **customer application** (image programmed; ELF running your app on **A72 #0**) before you only load the debug server ELF on the other A72 (default: **A72 #1**) so TCP **:5555** comes up without reprogramming the device.

### 2c. Build a customer app (testkernel example)

Use your normal BOOT.BIN + customer ELF flow.

One example tested with is **`tutorial/deploydemo/`** in **aiebaremetal**:

```bash
source /path/to/aiebaremetal/script/settings.sh 1
pushd tutorial/deploydemo/dependency/aie && make compile && popd
pushd tutorial/deploydemo/dependency && source ./genmetacpp.sh && source ./genbootbin.sh && popd
cd tutorial/deploydemo
source ./build_baremetal.sh
source ./buildmeta.sh
source ./buildmain.sh
source ./buildlocalbspelf.sh
```

### 2d. Deploy — full lab automation

Using **prebuilts committed under `release/`**:

```bash
python3 clients/aie_debug_attach.py --boot-bin release/example_boot.bin --customer-elf release/example_customer.elf --elf release/resnet_debug_server_dual_apu.elf --farm-host muscaria18 --board vek280-4
```

From **aiebaremetal** **deploydemo** outputs instead:

```bash
python3 clients/aie_debug_attach.py --boot-bin tutorial/deploydemo/dependency/testkernel.BIN --customer-elf tutorial/deploydemo/main.elf --elf release/resnet_debug_server_dual_apu.elf --farm-host muscaria18 --board vek280-4
```

If **aiedbg** and **aiebaremetal** are separate clones, use absolute paths for **`--boot-bin`**, **`--customer-elf`**, and **`--elf`**.

Generalized path usage:

```bash
python3 clients/aie_debug_attach.py --boot-bin /path/to/your/application.BIN --customer-elf /path/to/your/customer.elf --elf release/resnet_debug_server_dual_apu.elf --farm-host muscaria18 --board vek280-4
```

### 2e. If you have already booted the board — attach debug server only

```bash
python3 clients/aie_debug_attach.py --elf release/resnet_debug_server_dual_apu.elf --farm-host muscaria18 --board vek280-4
```

**Shortcut:** **`aiedbg-deploy --farm-host muscaria18 --board vek280-4`** resolves **`release/resnet_debug_server_dual_apu.elf`** then **`example/...`** (see **`--help`**).

When **`--boot-bin`** and **`--customer-elf`** are provided, the script automates (same idea as **`board_test_template.py`**):

1. Connects to systest, power cycles the board (`power 0`, `power 1`)
2. Opens XSDB, `conn`, `tar 11`, `device program` BOOT.BIN
3. Loads customer ELF on A72 #0 (`tar 6`, `rst -proc`, `dow -force`, `con`)
4. Loads debug server ELF on A72 #1 (`tar 7`, `rst -proc`, `dow -force`, `con`)
5. Copies **`resnet_binary_client.py`** to **`~/`** on the farm host
6. Verifies TCP **:5555** connectivity

### 2f. Confirm TCP is up

```bash
python3 clients/aie_debug_attach.py --check-only --farm-host muscaria18
```

---

## Step 3: Read and write to registers

The board is only reachable from the farm network, so from your workstation use **`ssh muscaria18`** and run the clients there (or wrap them in **`ssh muscaria18 "…"`**).

### Option 1: aiedbg CLI on the farm host (work in progress — use option 2 for now)

Install on the farm host (once per your account / venv), then run commands:

```bash
ssh muscaria18
cd ~/aiedbg
python3 -m pip install --user ".[attach]"
python3 -c "import aiedbg; print('ok', aiedbg.__file__)"

python3 -m aiedbg tile list --host 10.10.70.10
python3 -m aiedbg scan cores --host 10.10.70.10
python3 -m aiedbg reg --host 10.10.70.10 read 0 3 0x32004
python3 -m aiedbg reg --host 10.10.70.10 write 0 3 0x32004 0xdeadbeef
python3 -m aiedbg mem --host 10.10.70.10 read 0 3 0x0 16
```

On **`reg`** / **`mem`**, put **`--host`** before **`read`** / **`write`**. Put **`--json`** right after **`python3 -m aiedbg`** for machine-readable output.

### Option 2: resnet_binary_client.py (farm host TCP client)

**Setup:** Python 3 on the farm host and the script on that machine (often **`~/resnet_binary_client.py`** after **`aie_debug_attach.py`** copies it). No pip install of **aiedbg** required.

#### 3.1 Quick check (opcode 0x01 — GET_DEVICE_INFO)

```bash
ssh muscaria18
ping -c 2 10.10.70.10
python3 ~/resnet_binary_client.py 10.10.70.10 --info
```

**Expected** (typical VEK280 lab): `status=0x00 rows=11 cols=38 backend=resnet_binary`

#### 3.2 Tile list and scan cores (0x01 / 0x02)

Run after the debug server is up (binary protocol on port 5555).

```bash
# 0x01-derived tile table (host classifies shim / memtile / AIE from geometry).
python3 ~/resnet_binary_client.py 10.10.70.10 --tile-list

# 0x01 then 0x02 @ 0x32004 per AIE tile → core status listing.
python3 ~/resnet_binary_client.py 10.10.70.10 --scan-cores
```

#### 3.3 Single register reads and memory read (0x02 / 0x04)

```bash
# 0x02 — tile-relative register (same class of access as scan-cores per tile).
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004

# 0x02 — full MMIO address; host decomposes to (col, row, offset).
python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004

# 0x04 — tile memory, 32-bit words (server caps at 256 words per request).
python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16
```

#### 3.4 Register write (work in progress)

Writes (0x03): **`--write-reg`** and **`--write`** need **`--confirm-write`** — read the register first; a bad write can hang or corrupt a live graph.

```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32000 0x01 --confirm-write
```

---

## Debugging with AI agents

aiedbg is designed for both human debugging and AI agent automation. The deterministic output makes it ideal for AI-assisted debugging workflows.

**PROMPT** — Open a new Claude Code chat and tell it:

> Read **`example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`**. The AIE app on vek280-4 is stuck. The debug server is running on the board at 10.10.70.10. Farm host is muscaria18. Use the TCP debug tools to read AIE registers and find the root cause.

The agent will SSH to the farm host, run **`resnet_binary_client.py`** to read core status / locks / DMA / memory, and trace register findings back to the specific source code line causing the issue.

The AI agent uses the same deterministic register interface that human engineers use, making debugging predictable and reproducible.

### Example flow: testkernel stuck app → debug server → agent root-cause

1. **Break the app** — In **aiebaremetal** **`example/testkernel/src/graph.cpp`**, comment out **`gr.run(1);`**. The graph never starts, so later GMIO / **`gr.wait()`** can hang.

2. **Build testkernel (VEK280 / Gen2)** — From the aiebaremetal tree:

   ```bash
   cd example/testkernel
   source ./build.sh 2 -bootgen
   ```

   This runs **`script/compile.sh`** for that example and, with **`-bootgen`**, writes **`build/Vek280BOOT.BIN`** and leaves the APU ELF **`vek280.elf`** next to **`build/`** under **`example/testkernel/`**.

3. **Deploy customer image + debug server** — Build the debug server ELF (**Step 2a**).

4. **Prompt Claude Code to find root cause**

### Reminder: power off when you are done (script leaves the board connection open)

```text
/proj/systest/bin/systest vek280-4
# wait for: [vek280-4] Systest#
power 0
```

---

## Future implementation

These are not in the current CLI/tooling as full features; they are tracked for later work (see **Future complete architecture** in **[architecture.md](architecture.md)**):

- Call stack / backtrace (bt) with ELF symbol and source resolution
- Global scans for locks and DMA (`scan locks`, `scan dma`) across the array
- Lock debugging and DMA inspection decoders beyond raw register access
- Stream switch analysis
- Interactive REPL (GDB-like session with tile context)
- CLI SSH proxy so the workstation can run aiedbg without manual SSH
- aiedbg deploy wrapping attach automation
- QEMU / XSDB alternate backends (today: baremetal TCP only)
- MCP server package in-repo (optional future; see **Agent and automation interfaces**)

---

## Agent and automation interfaces

**Today:** the Python agent lab path is integrated (SSH to farm + **`resnet_binary_client.py`** / TCP). **`aiedbg.mcp_server`** and **`aiedbg.api.AieDebugger`** are not in the repo yet.

| Mode | Use case | Example | Status |
|------|----------|---------|--------|
| MCP Server | Cursor, Claude Code — native tool calls | `python -m aiedbg.mcp_server` | Not shipped (optional later) |
| CLI `--json` | Scripts, CI, agents parsing stdout | `python3 -m aiedbg --json -t baremetal://IP scan cores` or `… scan cores --host IP` | Works for tile list, scan cores, reg, mem; extend coverage & schema as we go |
| Python API | Import and call from your code | `from aiedbg.baremetal import read_reg, get_device_info, …` | Module API today (TCP helpers). A unified high-level façade is planned, not implemented on this branch |

### Optional later — quick MCP setup (Cursor), for when an MCP server exists

```json
{
  "mcpServers": {
    "aiedbg": {
      "command": "python",
      "args": ["-m", "aiedbg.mcp_server"],
      "env": {"AIEDBG_BACKEND": "qemu", "AIEDBG_HOST": "localhost", "AIEDBG_PORT": "5555"}
    }
  }
}
```

Then an agent could call tools such as **`aiedbg_scan_locks`**, **`aiedbg_core_status`**, **`aiedbg_backtrace`**, etc., with structured JSON (subject to what we actually implement).

---

## Current focus

**Working now**

- Python agent integration (SSH path): agents use SSH + **`resnet_binary_client.py`** on the farm host against the baremetal debug server — see **Debugging with AI agents** above.
- Python module API: **`from aiedbg.baremetal import …`** (same protocol as the CLI; use when you import the package on a machine with TCP to the board).

**In progress / near term**

- Long-run CLI — easier to start and use day to day.
- CLI **`--json`** — machine-readable output for scripts and agents; align CLI and aiedbg on a JSON-shaped request/response story for commands (tile list, scan cores, reg/mem, etc.).
- Launch debug core — streamline bringing up the debug server + attaching (related: **`aie_debug_attach.py`**, **`aiedbg-deploy`**).

---

## More documentation

- **[README.md](README.md)** — streamlined install / deploy / run / Claude Code
- **[README.full.md](README.full.md)** — older snapshot; CLI tips (global target, **`cd ~`**)
- **[buildfromsrc.md](buildfromsrc.md)** — Vitis builds, **`publish_release_elf.sh`**, editable install
- **[README.md](README.md) §2** — **`release/`** prebuilt ELF and optional images; wheel vs sdist

---

Copyright © 2026 Advanced Micro Devices, Inc.
