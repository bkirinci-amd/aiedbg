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

aiedbg tile list            # Get AIE device geometry and tile layout
aiedbg scan cores           # Survey core status on all AIE tiles
aiedbg scan dma             # Survey DMA channel status on all AIE tiles
aiedbg reg read COL ROW ADDR    # Register read
aiedbg reg write COL ROW ADDR VAL   # Register write
aiedbg mem read COL ROW ADDR SIZE   # Read tile memory

aieshow cores               # Real-time core status grid
aieshow dma                 # Real-time DMA status grid

# tile named register finding feature for vek385 next
```


## Platform Files

| Platform | BOOT.BIN | ELF |
|----------|----------|-----|
| VCK190 | `Vck190BOOT.BIN` | `vck190.elf` |
| VEK280 | `Vek280BOOT.BIN` | `vek280.elf` |
| VEK385 | `vek385.BIN` | `vek385.elf` |

## Deploy Application

```bash
# VEK280
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive

# Direct host targeting (skip cluster-ping lookup)
aiedbg-deploy --host muscaria18 \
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
aiedbg-setup --host muscaria18      # By farm host directly

# Use commands (work automatically)
aiedbg scan cores                   # Core status survey
aiedbg scan dma                     # DMA status survey
aiedbg tile list                    # Device geometry
aiedbg reg read 0 3 0x32004         # Read register
aieshow cores                       # Live core status grid
aieshow dma                         # Live DMA status grid
```

### Method 2: XSDB/JTAG

```bash
aiedbg-setup --board vek280-4 --mode xsdb     # Setup XSDB mode

# Source Vitis and set target
source /proj/xbuilds/<vitis_version>/installs/lin64/Vitis/<version>/settings64.sh
export AIEDBG_TARGET=xsdb://HOST:3121

# Use commands
aiedbg scan cores                   # Core status survey
aiedbg scan dma                     # DMA status survey
aiedbg tile list                    # Device geometry
aiedbg reg read 0 3 0x32004         # Register read
aiedbg mem read 25 5 0x0 16         # Memory read
aiedbg --device-type vck190 scan cores  # Different device
aiedbg -d pal scan cores            # Palmyra board
```

## Target Options

```bash
# Environment variable
export AIEDBG_TARGET=baremetal://HOST:5555
export AIEDBG_TARGET=xsdb://HOST:3121

# Direct specification
aiedbg -t baremetal://HOST:5555 scan cores
aieshow -t xsdb://HOST:3121 dma
```

## JSON Output

```bash
aiedbg --json scan cores            # JSON core survey
aiedbg --json scan dma              # JSON DMA survey
aiedbg --json tile list             # JSON device geometry
```

## HW_SERVER and XSDB

- board
```
hw_server -stcp:0.0.0.0:3121 &
```
- remote xsdb
```
connect -url TCP:10.23.224.213:3121
```