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

python3 -m aiedbg.setup_debug --help
# Debug setup: proxy + debug server + network verification

python3 -m aiedbg --help
# Hardware debugging: tile list, scan cores, register/memory access with named register support and event decoding
```

## Deploy Application
**Manual Setup:** See [buildfromsrc.md](buildfromsrc.md) for step-by-step commands to setup application if needed.

Using vek280-4 and testknernel for example below:

```bash
aiedbg-deploy --board vek280-4 \
  --boot-bin ~/Vek280BOOT.BIN \
  --customer-elf ~/vek280.elf \
  --com0-seconds 30 \
  --keep-alive
```

## Debug Setup

**Automated Setup**
```bash
aiedbg-setup --board vek280-4
# Complete automation: proxy + debug server + network verification
```

**Test Debug Connection**
```bash
python3 -m aiedbg --json scan cores
```

## AI Agent Integration

Use aiedbg for systematic AIE debugging:
```
Read aiedbg-vek280.md. The aiebarmetal teskternel application on vek280-4 seems to be stuck.
Use aiedbg-vek280 skill to systematically debug my AIE application, analyze hardware state, and use it to determine the root cause.
```

---