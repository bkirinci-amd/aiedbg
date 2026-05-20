# aiedbg

Python tooling for AMD AIE hardware debugging on Versal platforms. Uses a TCP debug server on the board and the `aiedbg` CLI for inspecting tiles, cores, and registers.

---

## Install

```bash
git clone https://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
python3 -m pip install --user .
```

## Available Commands
```bash
aiedbg-deploy --help
# Board deployment: BOOT.BIN + customer ELF

aiedbg-setup --help
# Debug setup: proxy + debug server + network verification

aiedbg --help
# Hardware debugging: tile list, scan cores/dma, register/memory access with named register support and event decoding

aieshow --help
# Real-time visual AIE status grid in terminal (cores or DMA modes)
```

## Command Summary

### Core Debugging Commands
- `aiedbg tile list` - Get AIE device geometry and tile layout
- `aiedbg scan cores` - Survey core status on all AIE tiles (reads 0x32004)
- `aiedbg scan dma` - Survey DMA channel status on all AIE tiles (now works with baremetal!)
- `aiedbg reg read/write` - Register access via tile coordinates or MMIO addresses
- `aiedbg mem read` - Read tile memory (up to 256 words per request)

### Real-time Visualization
- `aieshow cores` - Real-time core status grid (default mode)
- `aieshow dma` - Real-time DMA status grid (now shows real hardware data for baremetal!)

### Connection Methods
- **Baremetal TCP**: `aiedbg -t baremetal://BOARD_IP:5555 [command]`
- **XSDB/JTAG**: `aiedbg -t xsdb://HOST:3121 [command]`
- **Environment**: `export AIEDBG_TARGET=baremetal://IP:5555`

## Deploy Application
**Manual Setup:** See [buildfromsrc.md](buildfromsrc.md) for step-by-step commands to setup application if needed.

### Platform-Specific Examples

#### VEK280 Board
```bash
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```

#### VEK385 Board
```bash
aiedbg-deploy --board vek385-13 \
  --boot-bin ~/vek385.BIN \
  --customer-elf ~/vek385.elf \
  --com0-seconds 30 \
  --keep-alive
```

You can also use `--host` instead of `--board` to target a farm host directly (skips cluster-ping lookup):

```bash
# Example: Direct host targeting (VEK280-4)
aiedbg-deploy --host muscaria18 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```

### File Naming Convention by Platform
- **VCK190** (AIE Gen 1): `Vck190BOOT.BIN` and `vck190.elf`
- **VEK280** (AIE Gen 2): `Vek280BOOT.BIN` and `vek280.elf`
- **VEK385** (AIE Gen 5): `vek385.BIN` and `vek385.elf`

## Debug Setup

There are two methods to setup debugging:

### Method 1: TCP Debug Server (Recommended)

```bash
# By board name
aiedbg-setup --board vek280-4

aiedbg-setup --board vek385-13

# By farm host directly
aiedbg-setup --host muscaria18
```

This deploys the debug ELF, builds and starts a TCP proxy on the farm host, and verifies the connection. Afterwards, use the baremetal backend:

```bash
# Core status survey (all AIE tiles)
aiedbg --json scan cores

# DMA status survey (all AIE tiles) 
aiedbg --json scan dma

# Device geometry
aiedbg --json tile list

# Read register from specific tile
aiedbg --json reg read 0 3 0x32004

# Real-time visualizations (set target first)
export AIEDBG_TARGET=baremetal://muscaria18:15555  # Use your proxy host:port
aieshow cores    # Live core status grid
aieshow dma      # Live DMA status grid - shows real hardware data!
```

### Method 2: XSDB Mode — JTAG via hw_server (no ELF needed)

```bash
# By board name
aiedbg-setup --board vek280-4 --mode xsdb

# By farm host directly (skips cluster-ping)
aiedbg-setup --host muscaria18 --mode xsdb
```

`--mode xsdb` does three things:
1. SSHs to the farm host, runs `systest-client` → `xsdb` → `conn` to initialise the JTAG chain
2. Finds the `hw_server` binary (via `which` or from the running systest process) and starts a new instance on `0.0.0.0:3121` — the systest-managed hw_server on port 3121 is left untouched
3. Verifies TCP connectivity to `<farm_host>:3121`

Once setup completes, it prints the exact `aiedbg` command to use. Source Vitis (for local `xsdb`) then run commands with `-t xsdb://`:

```bash
# Source Vitis so xsdb is on PATH
source /proj/xbuilds/<vitis_version>/installs/lin64/Vitis/<version>/settings64.sh

# Read a single register: tile (0,3) core status register
aiedbg -t xsdb://HOST:3121 --json reg read 0 3 0x32004

# Scan all AIE core statuses
aiedbg -t xsdb://HOST:3121 --json scan cores

# Scan all DMA channel statuses (works with both XSDB and baremetal)
aiedbg -t xsdb://HOST:3121 --json scan dma

# List device tile geometry
aiedbg -t xsdb://HOST:3121 --json tile list

# Read 16 words of tile memory at tile (25,5)
aiedbg -t xsdb://HOST:3121 --json mem read 25 5 0x0 16

# Write a register (reads back the value after writing)
aiedbg -t xsdb://HOST:3121 --json reg write 0 3 0x32004 0x0

# Use a different device geometry (default: vek280)
aiedbg -t xsdb://HOST:3121 --device-type vck190 --json scan cores
```

You can also set the target as an environment variable to avoid repeating it:
```bash
export AIEDBG_TARGET=xsdb://HOST:3121
aiedbg --json scan cores
```

palmyra board
```
aiedbg -d pal -t xsdb://muscaria18:3121 --json scan cores
```

## aieshow - Real-time AIE Status Visualization

`aieshow` provides real-time visualization of AIE tile status in a terminal grid. Two modes available:

### Core Status Mode (default)
```bash
# Baremetal TCP connection
aieshow cores -t baremetal://BOARD_IP:5555
aieshow cores                                    # Uses AIEDBG_TARGET if set

# XSDB/JTAG connection
aieshow cores -t xsdb://HOST:3121
aieshow -d pal -t xsdb://muscaria18:3121         # Palmyra board

# Faster refresh rate
aieshow cores -i 1                              # Update every 1 second
```

### DMA Status Mode (NEW: Real hardware data for baremetal!)
```bash
# Baremetal TCP connection (now shows real DMA states!)
aieshow dma -t baremetal://BOARD_IP:5555
aieshow dma                                      # Uses AIEDBG_TARGET if set

# XSDB/JTAG connection
aieshow dma -t xsdb://HOST:3121
aieshow dma -d vck190 -t xsdb://HOST:3121        # VCK190 board

# Custom refresh interval
aieshow dma -i 2                                 # Update every 2 seconds
```

### Environment Variable
```bash
export AIEDBG_TARGET=baremetal://BOARD_IP:5555
aieshow cores    # Uses environment target
aieshow dma      # Uses environment target
```

The XSDB backend automatically connects to hw_server, selects the first Cortex-A7x (APU) target in the JTAG chain, and issues `mrd`/`mwr` commands against the AIE MMIO space.

## AI Agent Integration

Use aiedbg for systematic AIE debugging:
```
Read aiedbg-vek280.md. The aiebarmetal teskternel application on vek280-4 seems to be stuck.
Use aiedbg-vek280 skill to systematically debug my AIE application, analyze hardware state, and use it to determine the root cause.
```

---

## HW_SERVER

if the set up not work on xsdb , user can manually run hw_server with network ip

```
hw_server -stcp:0.0.0.0:3121 &
connect -url TCP:10.23.224.213:3121
```