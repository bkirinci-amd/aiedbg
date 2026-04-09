# AIEdbg CLI specification — `verified-tcp-flow`

**Version:** 1.1-verified (April 2026)  
**Branch:** `verified-tcp-flow`  
**Source of truth:** `aie_debugger/__main__.py`  
**Wire protocol:** v1.2 opcodes — see [aiedbg-low-level-api.md](aiedbg-low-level-api.md)

## Invocation

```bash
python3 -m aie_debugger [global options] COMMAND ...
```

Help shows the program name **`aiedbg`**. There is no separate `aiedbg` console script in this branch unless your environment adds one.

## Global options

| Option | Meaning |
|--------|---------|
| `--help` | Help |
| `--json` | Machine-readable JSON on stdout (supported on all commands below) |
| `-t`, `--target` | `baremetal://HOST[:PORT]` (default port 5555) |
| `--host` | Board IP (if not using `--target` or `AIEDBG_TARGET`) |
| `--port` | Port (default 5555) |

You must set **`--target`**, or **`AIEDBG_TARGET`**, or **`--host`** (with optional `--port`).

## Commands (hardware-verified)

### `tile list`

```bash
python3 -m aie_debugger tile list --host 10.10.70.10
python3 -m aie_debugger tile list --target baremetal://10.10.70.10
```

### `scan cores`

```bash
python3 -m aie_debugger scan cores --host 10.10.70.10
```

### `reg read` / `reg write` / `reg read-mmio` / `reg write-mmio`

```bash
python3 -m aie_debugger reg read COL ROW ADDR --host 10.10.70.10
python3 -m aie_debugger reg write COL ROW ADDR VALUE --host 10.10.70.10
python3 -m aie_debugger reg read-mmio MMIO_ADDR --host 10.10.70.10
python3 -m aie_debugger reg write-mmio MMIO_ADDR VALUE --host 10.10.70.10
```

`ADDR` is **tile-relative** (see `binary_protocol.h`). `MMIO_ADDR` is the full 64-bit-style MMIO address used by `resnet_binary_client.py --read`.

### `mem read`

Reads **32-bit words** from tile memory (server enforces max **256** words per request):

```bash
python3 -m aie_debugger mem read COL ROW ADDR NWORDS --host 10.10.70.10
```

## Not in this branch

The following are **not** CLI commands here (see **`extended-features`** for experiments):

- `scan locks`, `scan dma`, `scan performance`
- High-level `AieDebugger` façade in a separate `api` module

## Documentation

- [README.md](../../README.md) — install, deploy, lab workflow  
- [architecture.md](../../architecture.md) — full architecture (today + future)  
- [README.md](README.md) (this folder) — which framework docs we commit  

**Doc revision:** verified-cli-v1.2
