# aiedbg Binary Protocol Specification

**Version:** 1.2
**Purpose:** TCP binary protocol for AIE debug server communication

---

## Overview

This document defines the binary wire protocol used between aiedbg host clients and the debug server running on Versal boards. The debug server listens on TCP port 5555 and implements a length-prefixed binary protocol with 4 core operations.

**Implementation files:**
- **Server:** `example/resnet_debug_adapter/src/binary_protocol.h` and `debug_server.c`
- **Client:** `aiedbg/transport/baremetal.py` and `aiedbg/deploy/binary_client.py`

---

## Transport Protocol

### Connection
- **Protocol:** TCP
- **Port:** 5555 (default `AIE_DEBUG_PORT`)
- **Processing:** Sequential request-response per connection
- **Byte order:** Little-endian for all multi-byte fields

### Frame Format

Each message (request and response) uses length-prefixed framing:

```
┌─────────────────┬──────────────┬─────────────────────┐
│     Length      │   Command    │      Payload        │
│   (4 bytes)     │  (1 byte)    │   (length-5 bytes)  │
│   uint32_t      │   uint8_t    │                     │
└─────────────────┴──────────────┴─────────────────────┘
```

**Frame constraints:**
- Minimum length: 5 bytes (header only)
- Maximum length: 8192 bytes (`STREAM_BUF_SIZE`)
- Length includes the 4-byte length field itself

---

## Protocol Operations

### Opcode 0x01: Device Information

**Purpose:** Get AIE device geometry and backend identification

**Request:** `cmd_get_device_info_t`
```c
struct {
    uint32_t length;    // 5
    uint8_t  command;   // 0x01
    // No payload
};
```

**Success Response:** `resp_device_info_t`
```c
struct {
    uint32_t length;        // 48
    uint8_t  status;        // 0x00 (RESP_SUCCESS)
    uint8_t  reserved[3];   // Padding
    uint32_t num_rows;      // e.g., 11 for VEK280
    uint32_t num_cols;      // e.g., 38 for VEK280
    char     backend[32];   // NUL-terminated, e.g., "resnet_binary"
};
```

### Opcode 0x02: Register Read

**Purpose:** Read 32-bit register from specified tile coordinate

**Request:** `cmd_read_reg_t`
```c
struct {
    uint32_t length;    // 17
    uint8_t  command;   // 0x02
    uint32_t col;       // Tile column (0-based)
    uint32_t row;       // Tile row (0-based)
    uint32_t addr;      // Tile-relative register offset
};
```

**Success Response:** `resp_read_reg_t`
```c
struct {
    uint32_t length;    // 9
    uint8_t  status;    // 0x00 (RESP_SUCCESS)
    uint32_t value;     // Register value
};
```

**Address calculation:** Server computes full MMIO address as:
```
reg_addr = (col << 25) | (row << 20) | addr
full_mmio = 0x20000000000 + reg_addr  // VEK280 device base
```

### Opcode 0x03: Register Write

**Purpose:** Write 32-bit value to specified tile register

**Request:** `cmd_write_reg_t`
```c
struct {
    uint32_t length;    // 21
    uint8_t  command;   // 0x03
    uint32_t col;       // Tile column
    uint32_t row;       // Tile row
    uint32_t addr;      // Tile-relative register offset
    uint32_t value;     // Value to write
};
```

**Success Response:** Same as register read, echoing written value

**Warning:** Register writes are destructive and immediate. Use with caution.

### Opcode 0x04: Memory Read

**Purpose:** Read tile memory content (up to 256 words per request)

**Request:** `cmd_read_mem_t`
```c
struct {
    uint32_t length;        // 21
    uint8_t  command;       // 0x04
    uint32_t col;           // Tile column
    uint32_t row;           // Tile row
    uint32_t addr;          // Memory start address (word offset)
    uint32_t size_words;    // Number of 32-bit words (1-256)
};
```

**Success Response:** `resp_read_mem_t`
```c
struct {
    uint32_t length;            // 12 + 4*size_words
    uint8_t  status;            // 0x00 (RESP_SUCCESS)
    uint8_t  reserved[3];       // Padding
    uint32_t num_words;         // Actual words returned
    uint32_t data[num_words];   // Memory content
};
```

---

## Error Handling

### Error Response Format

All operations can return error responses:

```c
struct resp_error_t {
    uint32_t length;        // 69
    uint8_t  status;        // 0xFF (RESP_ERROR)
    char     message[64];   // Human-readable error description
};
```

### Status Codes

| Code | Name | Meaning |
|------|------|---------|
| 0x00 | `RESP_SUCCESS` | Operation completed successfully |
| 0xFF | `RESP_ERROR` | Operation failed, see message field |

### Common Error Conditions

**Client errors:**
- Invalid frame length
- Unknown opcode
- Coordinate out of bounds

**Hardware errors:**
- XAie driver failure
- Invalid register address
- Memory access violation

---

## Address Mapping

### Tile Coordinates

**Valid ranges (VEK280 example):**
- Columns: 0-37 (38 total)
- Rows: 0-10 (11 total)
- Tile types by row:
  - Row 0: Shim tiles
  - Rows 1-2: MemTiles
  - Rows 3-10: AIE compute cores

### MMIO Address Conversion

Host tools can use full 64-bit MMIO addresses which are converted to tile coordinates:

```
MMIO = 0x20000000000 + (col << 25) + (row << 20) + offset

Example:
0x20000332004 → col=0, row=3, offset=0x32004 (core status register)
```

---

## Client Implementation Notes

### Connection Management
- Establish new TCP connection for each operation sequence
- Handle connection timeouts and retries gracefully
- Close connections promptly to avoid resource exhaustion

### Frame Processing
```python
# Send request
request = struct.pack('<IB...', length, opcode, ...)
sock.sendall(request)

# Receive response
header = recv_exact(sock, 5)  # Read length + status
length, status = struct.unpack('<IB', header)
payload = recv_exact(sock, length - 5) if length > 5 else b''
```

### Error Handling
- Always check response status byte
- Parse error message for debugging
- Implement exponential backoff for transient failures

---

## Future Protocol Extensions

### Planned Additions

**Bulk operations:**
- Bulk register read for efficiency during large scans
- Batched register writes for configuration sequences

**Capability negotiation:**
- Version exchange handshake
- Feature detection mechanism

**Performance optimizations:**
- Compression for large memory transfers
- Keep-alive connections for repeated operations

### Extension Guidelines

- New opcodes require coordination between server and client
- Maintain backward compatibility until explicit versioning
- Document all changes in both protocol spec and implementation
- Add capability detection before using new features

---

## Implementation Status

**Fully implemented and tested:**
- Device info query (0x01)
- Register read/write (0x02/0x03)
- Memory read (0x04)
- Error response handling

**Testing recommendations:**
- Verify with actual VEK280 hardware
- Test boundary conditions (max memory size, invalid coordinates)
- Validate error paths and recovery
- Performance testing with large tile arrays
