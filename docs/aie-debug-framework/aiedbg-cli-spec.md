# AIEdbg CLI specification — `verified-tcp-flow`

**Version:** 1.1-verified (April 2026)  
**Branch:** `verified-tcp-flow`  
**Source of truth:** `aiedbg/__main__.py`  
**Wire protocol:** v1.2 opcodes — see [aiedbg-low-level-api.md](aiedbg-low-level-api.md)

## Invocation

```bash
python3 -m aiedbg [global options] COMMAND ...
```

Help shows the program name **`aiedbg`**. After `pip install`, the **`aiedbg`** console script is also available if `~/.local/bin` is on `PATH`.

## Global options

| Option | Meaning |
|--------|---------|
| `--help` | Help |
| `--json` | Machine-readable JSON on stdout (supported on all commands below) |
| `-t`, `--target` | `baremetal://HOST[:PORT]` (default port 5555) — applies to the whole command |

You must set **`--target`**, or environment **`AIEDBG_TARGET`**, or **`--host`** on the command (see below — placement differs by subcommand).

## Connection: `--host` / `--port` placement

`--host` and `--port` are **not** global flags on the root parser. They are attached to specific subcommand parsers:

| Command family | Valid examples |
|----------------|----------------|
| `tile`, `scan` | `aiedbg tile list --host IP` · `aiedbg scan cores --host IP` |
| `reg` | **`aiedbg reg --host IP read COL ROW ADDR`** ( **`--host` before `read`** ) |
| `mem` | **`aiedbg mem --host IP read COL ROW ADDR NWORDS`** |

Putting **`--host` after** `reg read …` or `mem read …` fails with `unrecognized arguments` (nested `argparse`).

**Alternative:** use **`-t baremetal://HOST[:PORT]`** once at the start, before any subcommand, e.g. `aiedbg -t baremetal://10.10.70.10 reg read 0 3 0x32004`.

## Commands (hardware-verified)

### `tile list`

```bash
python3 -m aiedbg tile list --host 10.10.70.10
python3 -m aiedbg -t baremetal://10.10.70.10 tile list
```

### `scan cores`

```bash
python3 -m aiedbg scan cores --host 10.10.70.10
python3 -m aiedbg -t baremetal://10.10.70.10 scan cores
```

### `reg read` / `reg write` / `reg read-mmio` / `reg write-mmio`

```bash
python3 -m aiedbg reg --host 10.10.70.10 read COL ROW ADDR
python3 -m aiedbg reg --host 10.10.70.10 write COL ROW ADDR VALUE
python3 -m aiedbg reg --host 10.10.70.10 read-mmio MMIO_ADDR
python3 -m aiedbg reg --host 10.10.70.10 write-mmio MMIO_ADDR VALUE
python3 -m aiedbg -t baremetal://10.10.70.10 reg read COL ROW ADDR
```

`ADDR` is **tile-relative** (see `binary_protocol.h`). `MMIO_ADDR` is the full 64-bit-style MMIO address used by `resnet_binary_client.py --read`.

### `mem read`

Reads **32-bit words** from tile memory (server enforces max **256** words per request):

```bash
python3 -m aiedbg mem --host 10.10.70.10 read COL ROW ADDR NWORDS
python3 -m aiedbg -t baremetal://10.10.70.10 mem read COL ROW ADDR NWORDS
```

## Not in this branch

The following are **not** CLI commands here (see **`extended-features`** for experiments):

- `scan locks`, `scan dma`, `scan performance`
- High-level `AieDebugger` façade in a separate `api` module

## Documentation

See root [README.md](../../README.md) **§ Run a command** for SSH + `python3 -m aiedbg` and **`resnet_binary_client.py`**. **§ Deploy** documents **`aiedbg-deploy`**, **`lab_deploy_cli`**, **`--then-cli`**, **`--board-ip`**, **`--aiedbg-args`**.
