# AIEdbg Architecture (Verified TCP Transport Only)

**Branch:** verified-tcp-flow
**Wire Protocol Version:** v1.2 (stable)
**Last Updated:** 2026-04-09

This document describes the VERIFIED WORKING architecture implemented in this branch.

## Verified Components

| Component | Status | Purpose | Verified On |
|-----------|---------|---------|-------------|
| debug_server.c | [VERIFIED] Hardware verified | TCP server on VEK280 A72 #1 | vek280-3, vek280-4 |
| binary_protocol.h | [VERIFIED] Wire spec stable | 4 opcodes: device_info, read_reg, write_reg, read_mem | Lab hardware |
| resnet_binary_client.py | [VERIFIED] Lab tested | Farm host client for SSH workflow | Lab workflow |
| aiedbg/baremetal.py | [VERIFIED] Transport working | Python TCP client library | Lab hardware |
| aiedbg/__main__.py | [VERIFIED] Basic CLI working | tile list, scan cores, reg/mem access | Lab hardware |

## Verified Workflow [VERIFIED]

1. **Deploy:** `aie_debug_attach.py` boots board + debug server
2. **Access:** SSH to farm host + TCP :5555 to board
3. **Debug:** Read registers, scan core status, access memory
4. **Proven:** Works reliably on lab hardware

## Wire Protocol v1.2 (Stable)

**Request Format:**
```
[opcode:1][payload_len:4][payload:payload_len]
```

**Opcodes:**
- 0x01: device_info (no payload)
- 0x02: read_reg (col:1, row:1, addr:4)
- 0x03: write_reg (col:1, row:1, addr:4, value:4)
- 0x04: read_mem (addr:8, len:4)

## Out of Scope

This branch does NOT include (see `extended-features` branch):
- Lock debugging (not verified)
- DMA analysis (not verified)
- Extended CLI commands (not verified)
- Python API classes (not verified)
- SSH proxy integration (not verified)

**Documentation Version:** verified-only-v1.0