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
aiedbg --help               # Hardware debugging: tile list, scan cores/dma, register/memory access
aieshow --help              # Real-time visual AIE status grid in terminal

```

## Building Debug Components

To build debug server ELF files or custom applications, see [buildfromsrc.md](buildfromsrc.md).

**Note**: Build system has been updated to use Vitis Python API (Vitis 2026.1+) for improved compatibility.

## Deploy Application (skip if application already on board)

```bash
# VEK280
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```
Keep terminal open, once finished debugging and wish to release Control C

## Debug Setup

### Method 1: TCP Debug Server (for vek280)
```bash
# Debug server and proxy setup
aiedbg-setup --board vek280-4   # By board name
# Keep terminal open

# To force redeploy on A72 core 1 (Make sure on correct core to avoid conflicts with user app):
aiedbg-setup --board vek280-4 --apu-core 1

# To use commands manually, open new terminal cd aiedbg and:
aiedbg scan cores                   # Core status survey
aiedbg scan dma                     # DMA status survey
aiedbg tile list                    # Device geometry
aiedbg reg read 0 3 0x32004         # Read register
aieshow cores                       # Live core status grid
aieshow dmaevent                    # Live DMA event status grid
aieshow dmastatus                   # Live DMA register status grid
```

### Method 2: XSDB/JTAG (VEK385, or if Method 1 has connection issues)

Direct JTAG access via hw_server. No debug server ELF needed.

```bash
# Deploy application if needed (ex. example_external_buffer)
aiedbg-deploy --board vek385-12 \
  --boot-bin ~/Vek385BOOT.BIN \
  --customer-elf ~/vek385.elf \
  --com0-seconds 30 \
  --keep-alive

# Start hw_server on Board farm host (keep terminal open)
ssh crimini2
/opt/systest/common/bin/systest-client
xsdb
pkill -f hw_server                 # Kill deployment hw_server (bound to localhost only)
hw_server -stcp:0.0.0.0:3121 &     # Start new hw_server accessible from external machines, keep terminal open

# Setup environment (from your machine)
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
export AIEDBG_TARGET=xsdb://crimini2:3121
```

#### VEK385 Commands
```bash
# Basic operations (38x7 device geometry)
aiedbg -d vek385 tile list           # Device geometry (38x7)
aiedbg -d vek385 scan cores          # Core status survey
aiedbg -d vek385 scan dma            # DMA status survey
aiedbg -d vek385 reg read 0 3 0x38004 # Register read by tile coordinates

# Named register support (2000+ registers with event decoding)
aiedbg -d vek385 reg read 0 3 eventstatus0    # Core event status with bit decoding
aiedbg -d vek385 reg read 0 3 coremem         # Core memory status with events
aiedbg -d vek385 reg read 0 3 corecontrol     # Core control register

# Real-time visualization
aieshow -d vek385 cores              # Live core status grid
aieshow -d vek385 dmaevent           # Live DMA event grid
aieshow -d vek385 dmastatus          # Live DMA status grid
aieshow -d vek385 cores -i 10         # Custom refresh interval (10 seconds)

# MMIO and memory access
aiedbg -d vek385 reg read-mmio 0x20000338004  # Register read by full MMIO address
aiedbg -d vek385 mem read 25 5 0x0 16 # Memory read (up to 256 words)
```

**Note**: Method 2 requires manual `-d vek385` or `-d vek280` specification (no auto-discovery for XSDB method yet).

## AI Agent Integration

Use aiedbg for systematic AIE debugging:

```bash
# Read aiedbg-vek280.md. The aiebaremetal testkernel application on vek280-4 seems to be stuck.
# Use aiedbg-vek280 skill to systematically debug my AIE application, analyze hardware state,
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