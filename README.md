# aiedbg (Verified TCP Transport)

A GDB-like debug tool for AMD AIE hardware - **verified working transport layer**.

**Branch:** `verified-tcp-flow`
**Version:** 1.0.0-verified
**Wire Protocol:** v1.2 (stable)
**Status:** Hardware verified on vek280-3, vek280-4

## What's Verified

This branch contains ONLY hardware-tested functionality:
- TCP binary protocol to VEK280 baremetal debug server
- Basic register and memory access
- Core status scanning
- Client deployment tools
- Proven working end-to-end on lab hardware

## Quick Start (Verified Flow)

### 1. Install
```bash
pip install --user .
```

### 2. Deploy debug server to board
```bash
python3 clients/aie_debug_attach.py \
    --boot-bin your_app.BIN \
    --elf example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf \
    --farm-host muscaria18 --board vek280-4
```

### 3. SSH farm workflow (verified)
```bash
# Device info
ssh muscaria18 "python3 ~/resnet_binary_client.py 10.10.70.10 --info"

# Register access
ssh muscaria18 "python3 ~/resnet_binary_client.py 10.10.70.10 --read-reg 0 3 0x32004"

# Core scanning
ssh muscaria18 "python3 ~/resnet_binary_client.py 10.10.70.10 --scan-cores"
```

### 4. Direct CLI usage (verified)
```bash
# From farm host with direct TCP access
python3 -m aiedbg tile list --host 10.10.70.10
python3 -m aiedbg scan cores --host 10.10.70.10
python3 -m aiedbg reg read 0 3 0x32004 --host 10.10.70.10
python3 -m aiedbg mem read 0x12345 16 --host 10.10.70.10
```

## What's NOT in This Branch

For extended features, use the `extended-features` branch:
- Lock debugging (`scan locks`)
- DMA analysis (`scan dma`)
- Performance bottlenecks (`scan performance`)
- Python API (`AieDebugger` class)
- JSON output (`--json` flag)
- SSH proxy integration

**This branch is for proven, tested, working functionality only.**

## Architecture (Verified Components)

```
Farm Host (x86)                           VEK280 APU (baremetal, A72 #1)
  resnet_binary_client.py  ──TCP:5555──►    debug_server.c
  python3 -m aiedbg                         ├── binary_protocol.h
                                            ├── aie_debug_handler.c
                                            └── xaie_integration.c ──► XAie_Read32() ──► AIE
```

Wire Protocol v1.2: 4 opcodes (device_info, read_reg, write_reg, read_mem)