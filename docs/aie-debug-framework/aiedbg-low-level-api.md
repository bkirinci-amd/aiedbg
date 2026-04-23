# AIEdbg — low-level API specification (Baremetal / binary transport)

**Version:** 1.0 (April 2026)
**Scope:** Wire protocol and operation semantics for the **VEK280 baremetal debug server** on **TCP** (default port **5555**). Canonical host-to-APU contract for **BaremetalBackend** until a protocol version field is added.

**Normative implementation (read the code):** `example/resnet_debug_adapter/src/binary_protocol.h`, `example/resnet_debug_adapter/src/debug_server.c`, `example/aie_lwip_debug_server/src/aie_debug_handler.c`, `example/aie_lwip_debug_server/src/xaie_integration.c`.

**Host Python (same framing, same opcodes):**

- **`aiedbg/baremetal.py`** + **`python3 -m aiedbg`** — primary CLI and `--json` (see [aiedbg-cli-spec.md](aiedbg-cli-spec.md)).
- **`clients/resnet_binary_client.py`** — standalone client; copied to farm **`~/`** by deploy for probes; optional for agents if they use **`aiedbg`** instead.

**Quick index:** [PROCESS_CHANGES_AND_TESTING.md](../../PROCESS_CHANGES_AND_TESTING.md) · [README.md](../../README.md) · [buildfromsrc.md](../../buildfromsrc.md) · [architecture.md](../../architecture.md) · [README.md in this folder](README.md).

---

## 1. Transport

- **L4:** TCP byte stream, **one response per complete request frame** (server processes frames sequentially per connection).
- **Byte order:** **Little-endian** for all multi-byte fields.
- **Framing:** Each **request** and **response** is one message:
  - Bytes **0–3:** `uint32_t length` — total message size in bytes, **including** these four bytes.
  - Byte **4:** `uint8_t command` (request) or status discriminator (response; see section 4).
  - Bytes **5 .. length-1:** command-specific payload.

**Request `length` constraints (server — enforced in `debug_server.c`):**

- At least **5** (size of `cmd_header_t`).
- Must equal the **actual** bytes received for that frame.
- Must not exceed **8192** (`STREAM_BUF_SIZE`, defined in `debug_server.c`).

**Client obligation:** Send exactly `length` bytes per request; read one full response (parse `length` from first four bytes, then read the rest of the frame).

**Port:** Default **5555** (`AIE_DEBUG_PORT` in `debug_server.c`).

---

## 2. Protocol version

- **Current:** No explicit **version** field. Compatibility follows **opcode set** and **fixed struct sizes** in `binary_protocol.h`.
- **Future:** Add **magic + version** or **HELLO** opcode before breaking layouts. Hosts **SHOULD** treat unknown opcodes as errors.

---

## 3. Operations (opcodes)

All multi-byte fields `uint32_t` unless noted.

### 3.1 `GET_DEVICE_INFO` — opcode `0x01`

**Purpose:** Return device geometry and an implementation label.

**Request:** `length` = **5**, `command` = `0x01`, no payload.

**Success response** — `resp_device_info_t`:

- `length` = **48** bytes total.
- `status` = `0x00` (`RESP_SUCCESS`).
- `reserved[3]` — ignore on read.
- `num_rows`, `num_cols` — tile array extent (e.g. **11**, **38** on current VEK280 AIEML firmware).
- `backend` — NUL-terminated ASCII in **32** bytes (e.g. `"resnet_binary"`).

**Failure:** `resp_error_t` (section 4).

**Semantics:** Valid `(col, row)` satisfy `0 <= col < num_cols`, `0 <= row < num_rows` for `READ_REG`, `WRITE_REG`, `READ_MEMORY`.

---

### 3.2 `READ_REG` — opcode `0x02`

**Purpose:** Read one **32-bit** word for tile `(col, row)` at tile-relative `addr`.

**Request** — `cmd_read_reg_t`: `length` = **17**, `command` = `0x02`, then `col`, `row`, `addr`.

**`addr` semantics:** The handler forms `reg_addr = (col << COL_SHIFT) | (row << ROW_SHIFT) | offset` using shifts from `xaie_hw_config.h` (COL_SHIFT=25, ROW_SHIFT=20). `XAie_Read32` uses the initialized device base (`0x20000000000` on VEK280). **Full MMIO** for human math: `device_base + reg_addr`.

**Success response** — `resp_read_reg_t`: `length` = **9**, `status` = `0x00`, `value`.

**Failure:** `resp_error_t` (e.g. `"read_reg failed"`).

---

### 3.3 `WRITE_REG` — opcode `0x03`

**Request** — `cmd_write_reg_t`: `length` = **21**, `col`, `row`, `addr`, `value`.

**Success response** — same layout as `resp_read_reg_t`; `value` echoes written value.

**Failure:** `resp_error_t`.

**Safety:** No mask on wire — **destructive**; gate writes in higher layers.

**Status:** WORK IN PROGRESS. Opcode and server handler exist. Host-side `--write-reg` in `resnet_binary_client.py` works. Use with caution — no undo.

---

### 3.4 `READ_MEMORY` — opcode `0x04`

**Request** — `cmd_read_mem_t`: `length` = **21**, `col`, `row`, `addr`, `size_words`.

**`size_words`:** Protocol struct caps at **256** (`BIN_PROTOCOL_MEM_MAX_WORDS` in `binary_protocol.h`). The handler layer (`aie_debug_handler.c`) has a separate `MAX_MEM_READ_WORDS = 1024` guard, but the struct's `data[256]` array is the effective limit.

**Success response** — `resp_read_mem_t`: variable `length` = **12 + 4 * num_words**, `num_words` = requested count, `data[]` little-endian.

**Failure:** `resp_error_t`.

---

## 4. Errors

- **`0x00` (`RESP_SUCCESS`)** — parse operation-specific body.
- **`0xFF` (`RESP_ERROR`)** — `resp_error_t`: `length` = **69** bytes (`uint32_t length`, `uint8_t status`, `char message[64]`).

**Client behavior:** Surface `message` to the user; do not rely on English text for programmatic branching until error codes exist.

---

## 5. Handler vs server errors (informative)

- **TCP:** timeout, reset -> socket exception.
- **Framing:** bad `length` / unknown opcode -> `RESP_ERROR` + short message.
- **Handler / XAie:** bad tile, init failure -> often `RESP_ERROR` + `"read_reg failed"` etc.

---

## 6. Formal names (for bindings)

| Name | Opcode |
|------|--------|
| `get_device_info` | `0x01` |
| `read_reg` | `0x02` |
| `write_reg` | `0x03` |
| `read_memory` | `0x04` |

---

## 7. Extensions

- New opcodes documented here **and** in `binary_protocol.h` before firmware ships.
- Prefer **new opcodes** over overloading existing structs.
- Breaking sizes need a **version** or **capability** mechanism.

---

## 8. Host MMIO convenience

Full 64-bit-style MMIO addresses are decomposed to `(col, row, tile_offset)` using **`AIE_MMIO_BASE = 0x20000000000`**, **`COL_SHIFT = 25`**, **`ROW_SHIFT = 20`**, low **`0xFFFFF`** — same math in **`clients/resnet_binary_client.py`** (`decompose_mmio_addr`) and **`aiedbg/baremetal.py`**. Wire format remains **`(col, row, addr)`** triples. **`resnet_binary_client.py --read`** and **`python3 -m aiedbg reg read-mmio`** both map **`MMIO_ADDR` → READ_REG** this way before sending **`CMD_READ_REG`**.

---

## 9. Planned protocol changes (WIP)

Based on the **roadmap** in root [`architecture.md`](../../architecture.md) (*Future complete architecture* / README *Future implementation*), the following may affect the wire protocol:

**No new opcodes needed for:**
- Core decoder, lock decoder, DMA decoder — these are host-side Python that issue multiple `READ_REG` calls and interpret the results. No firmware changes.
- ELF symbol resolution — purely host-side.
- Scan commands (`scan locks`, `scan dma`) — batch `READ_REG` calls from the host.

**Possible new opcodes for:**
- **Performance counter configuration** (development plan step 4) — configuring DMA event counters requires writing specific registers. This depends on `WRITE_REG` (opcode `0x03`) working reliably, which it does today. If bulk counter setup becomes too slow over individual `WRITE_REG` calls, a batched write opcode could be added.
- **Bulk register read** — `scan cores` today issues one `READ_REG` per tile (up to ~418 tiles). A batch opcode that reads N registers in a single round-trip could reduce scan latency significantly. This would be a new opcode with a list of `(col, row, addr)` tuples in the request and a list of values in the response.

**Version field:** If either new opcode ships, a `HELLO` / capability exchange should be added first so hosts can detect whether the firmware supports the new opcodes before sending them.
