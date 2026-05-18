# aiedbg

Python tooling for AMD AIE hardware debugging on Versal platforms. Uses a TCP debug server on the board and the `aiedbg` CLI for inspecting tiles, cores, and registers.

---

## Install

```bash
git clone https://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git
cd aiedbg
sudo python3 -m pip install `pwd`  

## Available Commands
```bash
aiedbg-deploy --help
# Board deployment: BOOT.BIN + customer ELF

python3 -m aiedbg.setup_debug --help
# Debug setup: proxy + debug server + network verification

python3 -m aiedbg --help
# Hardware debugging: tile list, scan cores, register/memory access with named register support and event decoding
```

=======

## Deploy Application
**Manual Setup:** See [buildfromsrc.md](buildfromsrc.md) for step-by-step commands to setup application if needed.

Using vek280-4 and testkernel for example below:

```bash
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```

You can also use `--host` instead of `--board` to target a farm host directly (skips cluster-ping lookup):

```bash
aiedbg-deploy --host muscaria18 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```

## Debug Setup

`aiedbg-setup` has two modes selected with `--mode`:

| Mode | Flag | What it does |
|------|------|-------------|
| **ELF** (default) | `--mode elf` or omitted | Deploys debug ELF + TCP proxy to the board, sets up COM0 monitoring, verifies connection. Use with `aiedbg -t baremetal://...` |
| **XSDB** | `--mode xsdb` | Initialises JTAG chain, starts hw_server on `0.0.0.0:3121`. No ELF needed. Use with `aiedbg -t xsdb://...` |

Both modes accept `--board` (looks up farm host via cluster-ping) or `--host` (targets a farm host directly).

### ELF Mode (default) — TCP debug server

```bash
# By board name
aiedbg-setup --board vek280-4

# By farm host directly (skips cluster-ping)
aiedbg-setup --host 10.23.224.213

# With XSDB mode (by board name)
aiedbg-setup --board vek280-4 --mode xsdb

# With XSDB mode (by farm host directly)
aiedbg-setup --host 10.23.224.213 --mode xsdb
```

Without `--mode xsdb`, this deploys the debug ELF, builds and starts a TCP proxy on the farm host, and verifies the connection. Afterwards, use the baremetal backend:

```bash
python3 -m aiedbg --json scan cores
```

### XSDB Mode — JTAG via hw_server (no ELF needed)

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
aiedbg -d pal -t xsdb://10.23.224.213:3121 --json scan cores
```

## aieshow

```bash
aieshow -d pal -t xsdb://10.23.224.213:3121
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