# aiedbg

Python tooling for AMD AIE hardware debugging on Versal platforms. Uses a TCP debug server on the board and the `aiedbg` CLI for inspecting tiles, cores, and registers.

## Install
```bash
git clone https://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
python3 -m pip install --user .
```

## Commands
```bash
aiedbg-deploy --help        # Board deployment: BOOT.BIN + customer ELF
aiedbg-setup --help         # Debug setup: proxy + debug server + network verification
aiedbg --help               # Hardware debugging: tile list, scan cores/dma, register/memory access, real-time visualization
aiedbg show --help          # Real-time visual AIE status grid in terminal
```

## Building Debug Components
To build debug server ELF files or example custom applications, see [buildfromsrc.md](buildfromsrc.md).

**Note**: Skip section 1, Use existing debugger elf in aiedbg/release folder

## Deploy Application (skip if application already on board)

```bash
# VEK280, reccomend using vek280-4 with aiedebug
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```
**Keep-alive: on (script will wait for Ctrl+C in terminal before exiting systest)**

## Debug Setup

### Method 1: TCP Debug Server (for vek280)
```bash
# Debug server and proxy setup
aiedbg-setup --board vek280-4   # By board name, reccomend using vek280-4 with aiedebug
# Keep terminal open

# To use commands manually, open new terminal cd aiedbg and:
aiedbg -d vek280 scan cores                   # Core status survey
aiedbg -d vek280 scan dma                     # DMA status survey
aiedbg -d vek280 tile list                    # Device geometry
aiedbg -d vek280 reg read 0 3 0x32004         # Read register
aiedbg -d vek280 show cores                   # Live core status grid (5s refresh)
aiedbg -d vek280 show dmaevent                # Live DMA event status grid (5s refresh)
aiedbg -d vek280 show dmastatus               # Live DMA register status grid (5s refresh)
```

#### Manual Debug Server Re-Deployment
If aiedbg commands timeout, can either manually deploy debug server on A72 core #1 or use Method 2 backup XSDB connection:

```bash
# Terminal 1: Board control and debug server deployment
/proj/systest/bin/systest vek280-4
power 0
power 1
xsdb
tar 7                               # Target A72 core #1
device program /path/to/debug/server.elf
```

### Method 2: XSDB/JTAG (use for VEK385, or if Method 1 elf has deployment timeout issues)
Direct JTAG access via hw_server. No debug server ELF needed.

Instead of conn, hw_server must be set up like: (done automatically with aiedbg-deploy)
```bash
hw_server -stcp:0.0.0.0:3121 & 
connect -url TCP:127.0.0.1:3121
```

# Setup local environment in new terminal
```bash
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
export AIEDBG_TARGET=xsdb://muscaria18:3121
```

#### CLI
```bash
# Basic operations (38x7 device geometry)
aiedbg -d vek385 tile list                    # Device geometry (38x7)
aiedbg -d vek385 scan cores                   # Core status survey
aiedbg -d vek385 scan dma                     # DMA status survey
aiedbg -d vek385 reg read 0 3 0x38004         # Register read by tile coordinates

# Named register support (2000+ registers with event decoding)
aiedbg -d vek385 reg read 0 3 eventstatus0    # Core event status with bit decoding
aiedbg -d vek385 reg read 0 3 coremem         # Core memory status with events
aiedbg -d vek385 reg read 0 3 corecontrol     # Core control register

# Real-time visualization
aiedbg -d vek385 show cores              # Live core status grid (5s refresh)
aiedbg -d vek385 show dmaevent           # Live DMA event grid (5s refresh)
aiedbg -d vek385 show dmastatus          # Live DMA status grid (5s refresh)
aiedbg -d vek385 show cores -i 10        # Custom refresh interval (10 seconds)

# MMIO and memory access
aiedbg -d vek385 reg read-mmio 0x20000338004  # Register read by full MMIO address
aiedbg -d vek385 mem read 25 5 0x0 16         # Memory read (up to 256 words)
```

## AI Agent Integration

Use aiedbg for systematic AIE debugging:

```bash
# Read aiedbg-vek280.md. The aiebaremetal testkernel application on vek280-4 seems to be stuck.
# Use aiedbg-vek280 to systematically debug my AIE application, analyze hardware state,
# and use it to determine the root cause.
```

**AI-Guided Debugging Workflow:**
- **Device discovery and setup** (Method 1: TCP vs Method 2: XSDB/JTAG)
- **Systematic register inspection** (core, memory, DMA, stream switch)
- **Event decoding strategies** (interpreting eventstatus0-3, coremem, etc.)
- **Performance analysis** (perfcounter usage, bottleneck identification)
- **DMA troubleshooting** (S2MM/MM2S channel analysis)
- **Memory access patterns** (identifying stuck/stalled states)
- **Multi-tile correlation** (comparing states across AIE array)
- **Root cause determination** (systematic elimination of failure modes)