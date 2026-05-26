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

# Next Feature: vek385 tile named register finding
```

## Building Debug Components

To build debug server ELF files or custom applications, see [buildfromsrc.md](buildfromsrc.md).

**Note**: Build system has been updated to use Vitis Python API (Vitis 2026.1+) for improved compatibility.

## Deploy Application

```bash
# VEK280
aiedbg-deploy --board vek280-5 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```

## Debug Setup

### Method 1: TCP Debug Server (Recommended)
```bash
# Debug server and proxy setup
aiedbg-setup --board vek280-4       # By board name

# Use commands
aiedbg scan cores                   # Core status survey
aiedbg scan dma                     # DMA status survey
aiedbg tile list                    # Device geometry
aiedbg reg read 0 3 0x32004         # Read register
aieshow cores                       # Live core status grid
aieshow dma                         # Live DMA status grid
```

### Method 2: XSDB/JTAG

board: hw_server -stcp:0.0.0.0:3121 &
remote xsdb: connect -url TCP:10.23.224.213:3121

```bash
# Start hw_server on farm host
ssh chanterelle19  # farm host for target board
/opt/systest/common/bin/systest-client
xsdb
xsdb% hw_server -stcp:0.0.0.0:3121 &
# Keep this session open

# Setup environment and connect
source /proj/xbuilds/2026.1_daily_latest/installs/lin64/2026.1/Vitis/settings64.sh
export AIEDBG_TARGET=xsdb://chanterelle19:3121
```

#### Commands
```bash

# Use commands with device type
aiedbg -d vek280 tile list           # Device geometry (38x11)
aiedbg -d vek280 scan cores          # Core status survey
aiedbg -d vek280 scan dma            # DMA status survey
aiedbg -d vek280 reg read 0 3 0x32004 # Register read by tile coordinates
aiedbg -d vek280 reg write 0 3 0x32000 1 # Register write by tile coordinates
aiedbg -d vek280 reg read-mmio 0x20000332004 # Register read by full MMIO address
aiedbg -d vek280 reg write-mmio 0x20000332000 1 # Register write by full MMIO address
aiedbg -d vek280 mem read 25 5 0x0 16 # Memory read (up to 256 words)

# Real-time visualization
aieshow -d vek280 cores              # Live core status grid
aieshow -d vek280 dma                # Live DMA status grid
aieshow -d vek280 cores -i 2         # Custom refresh interval (2 seconds)

# Other device types
aiedbg -d vck190 scan cores          # VCK190 support (50x9)
aiedbg -d vek385 scan cores          # VEK385 support (38x7)
aiedbg -d pal scan cores             # Palmyra board (12x7)

# Named register support (VEK385/PAL only - 2000+ registers with event decoding)
aiedbg -d vek385 reg read 0 3 eventstatus0    # Core event status with bit decoding
aiedbg -d vek385 reg read 0 3 coremem         # Core memory status with events
aiedbg -d vek385 reg read 0 3 corecontrol     # Core control register
aiedbg -d pal reg read 1 2 lockvalue          # Memory tile lock status
```
