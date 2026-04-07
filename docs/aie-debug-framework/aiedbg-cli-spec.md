# AIEdbg — CLI specification (v0)

**Version:** 0.1 (March 2026)  
**Scope:** Command-line and machine-readable interfaces for the **aiedbg** host tool. **Milestone 1** covers **connect**, **tile listing / core scan**, and **plumbing** for future tile-scoped commands.

**Normative product narrative:** [SSW-SIP/aiedbg `architecture.md`](https://gitenterprise.xilinx.com/SSW-SIP/aiedbg/blob/main/architecture.md) (tile navigation, `tile list`, `scan cores`, etc.).

**Wire contract for Baremetal:** [aiedbg-low-level-api.md](aiedbg-low-level-api.md).

**Related:** [AIEDBG_TASK_AND_STATUS.md](../aie-debug-framework/AIEDBG_TASK_AND_STATUS.md) · [aiedbg-architecture.md](../aie-debug-framework/aiedbg-architecture.md).

---

## 1. Design principles

- **Deterministic output** — same command + same target state → same structured result (modulo timestamps if ever added).
- **Two consumers** — **humans** (readable text, optional colors later) and **agents** (**`--json`** with stable keys).
- **One core** — parsing, backends, and knowledge decoders are shared; only the **emitter** differs (text vs JSON).
- **Backend-first on silicon** — default path for **VEK280** lab is **BaremetalBackend** (binary **:5555**), not XSDB per register ([task doc §8–§9](../aie-debug-framework/AIEDBG_TASK_AND_STATUS.md)).

---

## 2. Invocation

```text
aiedbg [global-options] <subcommand> [subcommand-args]
```

**Global options (normative for v0):**

- **`--json`** — All stdout that represents **command result data** is **one JSON object per line** (JSON Lines for streaming later) or a **single JSON object** for simple commands (see §8; **Milestone 1** uses **single object** per process exit).
- **`--no-color`** — Disable ANSI (default: auto when stdout is TTY).
- **`--help`**, **`-h`** — Help.

**Entrypoint (implementation note):** Until packaged, may be `python -m aiedbg` or `python3 clients/aiedbg/...`; the **subcommand vocabulary** below is stable.

---

## 3. Subcommands — v0.1 (Milestone 1)

### 3.1 `connect`

Attach the CLI session to a **backend**.

```text
aiedbg connect baremetal <host> [--port <n>]
aiedbg connect baremetal <host>:<port>
```

- **`baremetal`** — Use [low-level API](aiedbg-low-level-api.md) over TCP (default port **5555**).
- **Future:** `aiedbg connect xsdb <host> <port>` (TCL server) — **out of scope** for Milestone 1 code path.

**Interactive mode:** `connect` stores **session state** (host, port, backend id) for subsequent commands (REPL).

**Non-interactive / one-shot:** Implementations **MAY** require env var **`AIEDBG_TARGET=baremetal://HOST:PORT`** or repeat `connect` per invocation; **recommended** for scripts:

```text
aiedbg --json -t baremetal://10.10.70.10:5555 tile list
```

`-t` / `--target` is **optional syntax** for batch mode if we want to avoid a REPL-only `connect`.

---

### 3.2 `tile list`

List all tiles with **kind** (Shim / MemTile / AIE) for the connected device.

```text
aiedbg tile list
```

**Data source (Milestone 1):**

- **`GET_DEVICE_INFO`** (`0x01`) for `num_rows`, `num_cols`, `backend` string.
- **Tile kind** from **host-side knowledge** — static **AIEML** row rules aligned with upstream aiedbg doc (row **0** Shim, rows **1–2** MemTile, rows **3+** AIE) until firmware exports a per-tile map.

**Human output (example):**

```text
device: rows=11 cols=38 backend=resnet_binary
tile(0,0)  Shim
tile(1,0)  Shim
...
```

**JSON output (`--json`) — single object:**

```json
{
  "command": "tile list",
  "backend": "baremetal",
  "device": {
    "num_rows": 11,
    "num_cols": 38,
    "backend_id": "resnet_binary"
  },
  "tiles": [
    {"col": 0, "row": 0, "kind": "shim"},
    {"col": 1, "row": 0, "kind": "shim"}
  ]
}
```

**Keys (stable for agents):**

- `command`, `backend`, `device.num_rows`, `device.num_cols`, `device.backend_id`, `tiles[]` with `col`, `row`, `kind` (`shim` | `memtile` | `aie`).

---

### 3.3 `scan cores` (alias optional)

Global scan of **AIE core** presence / coarse state **without** selecting a tile first.

**Milestone 1 minimal definition:**

- Restrict to tiles where `kind == aie`.
- For each **AIE tile**, optionally issue **one or more `READ_REG`** ops at **documented** status offsets when those offsets are frozen in a follow-up doc; **if not yet implemented**, `scan cores` **MAY** degenerate to listing AIE tiles only with placeholder `state: "unknown"` and **document** that limitation.

```text
aiedbg scan cores
```

**JSON (illustrative when reads exist):**

```json
{
  "command": "scan cores",
  "cores": [
    {"col": 0, "row": 3, "state": "unknown"}
  ]
}
```

**Note:** Full **RUNNING / STALLED / …** decoding belongs to **core_decoder** in the product architecture; v0.1 may ship **tile enumeration** as **first** deliverable and promote to true **scan** in a minor revision.

**Recommendation for Task 5:** Implement **`tile list`** first; add **`scan cores`** as alias or second subcommand once **one** status register read is specified in `aiedbg-low-level-api.md` annex or `AIE_DEBUG_DESIGN.md`.

---

## 4. Interactive REPL (future normative)

Aligned with upstream examples:

```text
aiedbg> connect baremetal 10.10.70.10
aiedbg> tile list
aiedbg> tile 0,3
tile(0,3) AIE> core status
```

**Milestone 1:** REPL **optional**; **batch** `aiedbg tile list --target ...` is enough to pass certification **Task 5** if agreed with stakeholders.

**Prompt format (when REPL exists):** `tile(col,row) KIND>` or `aiedbg>` when no tile selected.

---

## 5. Tile context commands (reserved names — not Milestone 1)

These **names** are reserved for parity with [SSW-SIP/aiedbg](https://gitenterprise.xilinx.com/SSW-SIP/aiedbg/blob/main/architecture.md); behavior specified in later revisions:

- `core status`, `locks`, `lock <id>`, `dma`, `dma bd <n>`, `ss`, `reg`, `mem`, `bt`
- Global: `scan locks`, `scan dma`, `disconnect`, `help`

---

## 6. Exit codes

- **0** — Success.
- **1** — Command failed (connection, `RESP_ERROR`, bad args).
- **2** — Usage error (missing args, unknown subcommand).

**JSON mode:** On failure, **SHOULD** still print a JSON object to stderr or stdout with `"ok": false` and `"error": { "code": "...", "message": "..." }` where practical (Milestone 1 **MAY** print only human text on stderr).

---

## 7. Environment variables (optional)

- **`AIEDBG_TARGET`** — `baremetal://HOST:PORT` for non-interactive runs.
- **`AIEDBG_JSON=1`** — Equivalent to `--json` if we want shell-friendly defaults.

---

## 8. JSON conventions

- **UTF-8** encoding.
- **Integers** for addresses and register values in hex strings **or** JSON numbers — **Milestone 1** uses **numbers** for `col`/`row` and **strings** for hex addresses where ambiguity exists (document per field in future commands).
- **Stable keys** — additive only within minor versions; renames require deprecation cycle.

---

## 9. Compatibility with `resnet_binary_client.py`

Today’s client flags (`--info`, `--read-reg`, …) remain **supported** for lab and CI. **aiedbg** **SHOULD** reuse the same socket/framing code internally (shared module) so behavior matches [aiedbg-low-level-api.md](aiedbg-low-level-api.md).

---

## 10. Revision history

- **0.1** — `connect baremetal`, `tile list`, placeholder `scan cores`, `--json`, exit codes, REPL reserved.

---

*Next: implement Task 5 against this spec; extend §3.3 when core status register offsets are pinned.*
