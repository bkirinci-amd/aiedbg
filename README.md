# aiedbg

A GDB-like debug tool for AMD AIE (AI Engine) hardware. Debug lock stalls, DMA hangs, stream switch misconfigurations, and core faults with a host command interface.

Pure software, for humans and AI agents alike. Deterministic register I/O and hardware state decoding.

## Quick Start Flow

1. **Boot board with customer app** (your normal BOOT.BIN + ELF flow)
2. **Build and Attach debug server** to A72 #1 (doesn't interfere with your app)
3. **Debug with commands** (two options: CLI package or direct script)
4. **AI agent integration** for automated debugging

## Step 1: Boot board with customer app
```bash
# Your normal flow - boot board with BOOT.BIN + customer ELF, or use the example I tested with below:
# Customer application runs on A72 #0, AIE application executing
# Example: VEK280 with your BOOT.BIN programmed
```

Use your normal BOOT.BIN + customer ELF flow. 

One example I tested with is `tutorial/deploydemo/` in the **aiebaremetal**:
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

## Step 2: Attach debug server

### 2a. Build the debug server ELF
```bash
bash -l
source /path/to/aiebaremetal/script/settings.sh 1
cd example/resnet_debug_adapter
./build.sh 2 --dual-apu
```

Output includes `resnet_debug_server_dual_apu.elf`.

**Important:** The board should be booted with your customer application (image programmed; ELF running your app on A72 #0) before you only load the debug server ELF on the other A72 (default: A72 #1) so TCP `:5555` comes up without reprogramming the device.

### 2b. Deploy 

For deploydemo example setting up `BOOT.BIN` + customer ELF:
```bash
python3 clients/aie_debug_attach.py --boot-bin tutorial/deploydemo/dependency/testkernel.BIN --customer-elf tutorial/deploydemo/main.elf --elf example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf --farm-host muscaria18 --board vek280-4
```

If you have already booted the board, then attach debug server only and deploy: 
```bash
python3 clients/aie_debug_attach.py --elf example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf --farm-host muscaria18 --board vek280-4
```

When **`--boot-bin`** and **`--customer-elf`** are provided, the script automates (same idea as `board_test_template.py`):

1. Connects to systest, power cycles the board (`power 0`, `power 1`)
2. Opens XSDB, `conn`, `tar 11`, `device program` **BOOT.BIN**
3. Loads customer ELF on A72 #0 (`tar 6`, `rst -proc`, `dow -force`, `con`)
4. Loads debug server ELF on A72 #1 (`tar 7`, `rst -proc`, `dow -force`, `con`)
5. Copies `resnet_binary_client.py` to `~/` on the farm host
6. Verifies TCP `:5555` connectivity

### 2c. Confirm TCP is up
```bash
python3 clients/aie_debug_attach.py --check-only --farm-host muscaria18
```

## Step 3: Debug with commands (Two Options)

The board is only reachable from the farm network, so from your workstation use `ssh muscaria18` and run the clients there.

**Option 1: CLI Package** (`pip install aiedbg`, Implemented still testing and verifying working)
- Professional subcommands: `scan cores`, `--json` output
- Shared library: `from aiedbg.baremetal import read_reg`
- Version management & testing
- Future features: `scan locks`, `scan dma`

**Option 2: Direct Script** (`resnet_binary_client.py`, Working)
- Zero setup - copy one file
- Works immediately on any farm host
- Perfect for AI agents and quick debugging
- No dependencies or installation needed

### Option 1: `aiedbg` CLI (professional package)

**Install once per farm host account:**

```bash
ssh muscaria18
# If ~/aiedbg does not exist yet (requires SSH to gitenterprise from this host):
#   cd ~ && git clone git@gitenterprise.xilinx.com:SSW-SIP/aiedbg.git && cd aiedbg
cd ~/aiedbg
python3 -m pip install --user .
python3 -c "import aiedbg; print('ok')"
```

**Run CLI commands (IMPORTANT: run from outside repo directory):**

```bash
# Move out of repo directory to avoid import conflicts
cd ~

# List all tiles (shim, memtile, AIE)
python3 -m aiedbg tile list --host 10.10.70.10

# Scan all AIE core status
python3 -m aiedbg scan cores --host 10.10.70.10

# Read/write registers (--host must be before read/write)
python3 -m aiedbg reg --host 10.10.70.10 read 0 3 0x32004
python3 -m aiedbg reg --host 10.10.70.10 write 0 3 0x32004 0xdeadbeef / Write command WIP

# Read tile memory
python3 -m aiedbg mem --host 10.10.70.10 read 0 3 0x0 16

# Alternative: global target syntax
python3 -m aiedbg -t baremetal://10.10.70.10 tile list
python3 -m aiedbg -t baremetal://10.10.70.10 reg read 0 3 0x32004

# JSON output for automation
python3 -m aiedbg --json scan cores --host 10.10.70.10
```

### Option 2: `resnet_binary_client.py` (zero-dependency script)

#### 2.1 Quick check (opcode `0x01` — `GET_DEVICE_INFO`)

```bash
ssh muscaria18
ping -c 2 10.10.70.10
python3 ~/resnet_binary_client.py 10.10.70.10 --info
```
**Expected** (typical VEK280 lab): `status=0x00 rows=11 cols=38 backend=resnet_binary`

#### 2.2 Tile list and scan cores (`0x01` / `0x02`)

Run after the debug server is up (**Binary protocol on port 5555**).

```bash
# 0x01-derived tile table (host classifies shim / memtile / AIE from geometry).
python3 ~/resnet_binary_client.py 10.10.70.10 --tile-list

# 0x01 then 0x02 @ 0x32004 per AIE tile → core status listing.
python3 ~/resnet_binary_client.py 10.10.70.10 --scan-cores
```

#### 2.3 Single register reads and memory read (`0x02` / `0x04`)

```bash
# 0x02 — tile-relative register (same class of access as scan-cores per tile).
python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004

# 0x02 — full MMIO address; host decomposes to (col, row, offset).
python3 ~/resnet_binary_client.py 10.10.70.10 --read 0x20000332004

# 0x04 — tile memory, 32-bit words (server caps at 256 words per request).
python3 ~/resnet_binary_client.py 10.10.70.10 --read-mem 0 3 0x0 16
```

#### 2.4 Register write (`0x03`)

**`--write-reg`** and **`--write`** require **`--confirm-write`**. Read first; a bad write can hang or corrupt a live graph.

```bash
python3 ~/resnet_binary_client.py 10.10.70.10 --write-reg 0 3 0x32000 0x01 --confirm-write
```

## Debugging with AI Agents

aiedbg is designed for both human debugging and AI agent automation. The deterministic output makes it ideal for AI-assisted debugging workflows.

PROMPT - Open a new Claude Code chat and tell it:

> Read `example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md`. The AIE app on vek280-4 is stuck. The debug server is running on the board at 10.10.70.10. Farm host is muscaria18. Use the TCP debug tools to read AIE registers and find the root cause.

The agent will SSH to the farm host, run `resnet_binary_client.py` to read core status / locks / DMA / memory, and trace register findings back to the specific source code line causing the issue.

The AI agent uses the same deterministic register interface that human engineers use, making debugging predictable and reproducible.

#### Example flow: testkernel stuck app → debug server → agent root-cause

1. **Break the app**: In **aiebaremetal** `example/testkernel/src/graph.cpp`, comment out `gr.run(1);`. The graph never starts, so later GMIO / `gr.wait()` can hang.

2. **Build testkernel**: From the aiebaremetal tree:
   ```bash
   cd example/testkernel
   source ./build.sh 2 -bootgen
   ```
   This runs `script/compile.sh` for that example and, with `-bootgen`, writes **`build/Vek280BOOT.BIN`** and leaves the APU ELF **`vek280.elf`** next to `build/` under `example/testkernel/`.

3. **Deploy customer image + debug server**: Build the debug server ELF (**Step 2a**)

4. **Prompt Claude Code to find root cause**

### Reminder: power off when you are done as script leaves the board connection open
```text
/proj/systest/bin/systest vek280-4
# wait for: [vek280-4] Systest#
power 0
```

## Future Implementation

These are not in the current CLI/tooling as full features; they are tracked for later work (see **Future complete architecture** in [`architecture.md`](architecture.md)):

- Call stack / backtrace (bt) with ELF symbol and source resolution
- Global scans for locks and DMA (scan locks, scan dma) across the array
- Lock debugging and DMA inspection decoders beyond raw register access
- Stream switch analysis
- Interactive REPL (GDB-like session with tile context)
- CLI SSH proxy so the workstation can run aiedbg without manual SSH
- aiedbg deploy wrapping attach automation
- QEMU / xsdb alternate backends (today: baremetal TCP only)
- MCP server package in-repo (optional future; see Agent and automation interfaces)

## Agent and automation interfaces

Today: the Python agent lab path is integrated (SSH to farm + `resnet_binary_client.py` / TCP). `aiedbg.mcp_server` and `aiedbg.api.AieDebugger` are not in the repo yet.

| Mode | Use case | Example | Status |
|------|----------|---------|---------|
| MCP Server | Cursor, Claude Code — native tool calls | `python -m aiedbg.mcp_server` | Not shipped (optional later) |
| CLI --json | Scripts, CI, agents parsing stdout | `python3 -m aiedbg --json -t baremetal://IP scan cores` or `… scan cores --host IP` | Works for tile list, scan cores, reg, mem; extend coverage & schema as we go |
| Python API | Import and call from your code | `from aiedbg.baremetal import read_reg, get_device_info, …` | Module API today (TCP helpers). A unified high-level façade is planned, not implemented on this branch |

### Optional later - Quick MCP setup (Cursor) — for when an MCP server exists:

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

Then an agent could call tools such as `aiedbg_scan_locks`, `aiedbg_core_status`, `aiedbg_backtrace`, etc., with structured JSON (subject to what we actually implement).

