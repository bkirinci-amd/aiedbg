# AIE Debug Framework — Remote TCP on VEK280

Remote AIE register and memory access over TCP for debugging baremetal AIE applications on VEK280 hardware. A debug server ELF runs on a spare Cortex-A72 core alongside the customer application and exposes the full AIE tile array over Ethernet.

## Architecture

```text
  ┌─────────────────┐         SSH        ┌──────────────────────┐      TCP :5555      ┌──────────────────┐
  │  Workstation    │  ───────────────►  │  Farm host           │  ───────────────►   │  VEK280          │
  │  (you or agent) │   shell / cmds     │  (e.g. muscaria17)   │  binary frames      │  IP 10.10.70.10  │
  └─────────────────┘                    └──────────────────────┘                     └──────────────────┘
                                                │                                              │
                                         Run Python here:                                 Ethernet (GEM)
                                         • python3 -m aiedbg (or resnet_binary_client.py)   lwIP + main.c
                                                                                          debug_server.c
                                                                                           → aie_debug_handler / XAie → AIE tiles
```
**Recommended:** **`resnet_debug_server_dual_apu.elf`** on **A72 #1**, customer on **A72 #0** (shared AIE, live reads).

## Binary protocol

Little-endian, length-prefixed frames. **Request header:** **`uint32_t` length** + **`uint8_t` command** (5 bytes), then payload.

| Opcode | Command | Payload | Response |
|--------|---------|---------|----------|
| `0x01` | `GET_DEVICE_INFO` | none | status, rows, cols, backend string |
| `0x02` | `READ_REG` | col, row, addr | status + 32-bit value |
| `0x03` | `WRITE_REG` | col, row, addr, value | status + echoed value |
| `0x04` | `READ_MEMORY` | col, row, addr, size_words | status + data words |

CLI Commands (implemented, must test)
- **`--tile-list`** — sends **`0x01`** (`GET_DEVICE_INFO`) once; the host enumerates `(col, row)` and labels **shim / memtile / AIE** from row rules plus rows/cols from the response.
- **`--scan-cores`** — sends **`0x01`** first (same connection), then one **`0x02`** (`READ_REG`) **per AIE tile** at core status **`0x32004`**; the host decodes each 32-bit value (see section 6.2).

**C:** `example/resnet_debug_adapter/src/binary_protocol.h`, `debug_server.c` · **Python:** `clients/resnet_binary_client.py` 