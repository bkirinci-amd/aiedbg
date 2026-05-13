/**
 * @file binary_protocol.h
 * @brief AIE Debug Binary Protocol Specification v1.2
 *
 * PURPOSE:
 *   Defines the length-prefixed binary RPC protocol for AIE debug communication
 *   between host-side Python clients (aiedbg module) and on-board debug server
 *   running on A72 APU. Protocol operates over TCP port 5555.
 *
 * PROTOCOL OVERVIEW:
 *   - Little-endian byte order (VEK280 A72 and x86_64 hosts are both LE)
 *   - Length-prefixed framing: [4-byte length][1-byte command][payload...]
 *   - Request-response pattern: client sends command, server sends response
 *   - Error handling: RESP_ERROR status with 64-byte message
 *
 * SUPPORTED OPERATIONS:
 *   0x01 GET_DEVICE_INFO - Query AIE device geometry and backend information
 *   0x02 READ_REG        - Read 32-bit register from specified (col,row,addr)
 *   0x03 WRITE_REG       - Write 32-bit register and return readback value
 *   0x04 READ_MEMORY     - Read up to 256 words from tile memory space
 *
 * INTEGRATION:
 *   Must remain synchronized with:
 *   - aiedbg/baremetal.py (Python client implementation)
 *   - debug_server.c (C server implementation)
 *   - clients/resnet_binary_client.py (standalone verification tool)
 *
 * VERSION: 1.2 (supports memory read operations)
 */

#ifndef BINARY_PROTOCOL_H
#define BINARY_PROTOCOL_H

#include <stdint.h>

/*
 * ============================================================================
 * PROTOCOL COMMAND OPCODES
 * ============================================================================
 */

/** @brief Query device geometry and backend information */
#define CMD_GET_DEVICE_INFO  0x01

/** @brief Read 32-bit register from tile at (col,row,addr) */
#define CMD_READ_REG         0x02

/** @brief Write 32-bit register and return readback value */
#define CMD_WRITE_REG        0x03

/** @brief Read up to 256 words from tile memory space */
#define CMD_READ_MEMORY      0x04

/*
 * ============================================================================
 * RESPONSE STATUS CODES
 * ============================================================================
 */

/** @brief Operation completed successfully */
#define RESP_SUCCESS         0x00

/** @brief Operation failed - see error message in response */
#define RESP_ERROR           0xFF

/*
 * ============================================================================
 * PROTOCOL LIMITS AND CONSTANTS
 * ============================================================================
 */

/** @brief Maximum words returned by CMD_READ_MEMORY (hardware limit) */
#define BIN_PROTOCOL_MEM_MAX_WORDS 256

/** @brief Backend identifier string length (includes null terminator) */
#define BIN_PROTOCOL_BACKEND_NAME_LEN 32

/** @brief Error message string length (includes null terminator) */
#define BIN_PROTOCOL_ERROR_MSG_LEN 64

/*
 * ============================================================================
 * COMMAND STRUCTURES (CLIENT -> SERVER)
 * ============================================================================
 */

/**
 * @brief Common header for all protocol commands
 *
 * Wire format: [4-byte length LE][1-byte command]
 *
 * @field length  Total message size in bytes (header + payload)
 * @field command Command opcode (CMD_*)
 */
typedef struct {
	uint32_t length; ///< Total message size including this header
	uint8_t command; ///< Command opcode (CMD_GET_DEVICE_INFO, etc.)
} __attribute__((packed)) cmd_header_t;

/**
 * @brief CMD_GET_DEVICE_INFO request (0x01)
 *
 * Query AIE device geometry and backend identification.
 * Response: resp_device_info_t
 *
 * Wire size: 5 bytes
 */
typedef struct {
	cmd_header_t header; ///< length=5, command=CMD_GET_DEVICE_INFO
} __attribute__((packed)) cmd_get_device_info_t;

/**
 * @brief CMD_READ_REG request (0x02)
 *
 * Read 32-bit register from specified tile coordinate and offset.
 * Response: resp_read_reg_t with register value
 *
 * Wire size: 17 bytes
 *
 * @field col  Tile column coordinate (0-based)
 * @field row  Tile row coordinate (0-based, shim=0, memtile=1-2, aie=3+)
 * @field addr Tile-relative register offset (see aie_debug_handler.h)
 */
typedef struct {
	cmd_header_t header; ///< length=17, command=CMD_READ_REG
	uint32_t col;        ///< Tile column coordinate
	uint32_t row;        ///< Tile row coordinate
	uint32_t addr;       ///< Tile-relative register offset
} __attribute__((packed)) cmd_read_reg_t;

/**
 * @brief CMD_WRITE_REG request (0x03)
 *
 * Write 32-bit register and return readback value for verification.
 * Response: resp_read_reg_t with readback value
 *
 * Wire size: 21 bytes
 *
 * @field col   Tile column coordinate (0-based)
 * @field row   Tile row coordinate (0-based)
 * @field addr  Tile-relative register offset
 * @field value Value to write to register
 */
typedef struct {
	cmd_header_t header; ///< length=21, command=CMD_WRITE_REG
	uint32_t col;        ///< Tile column coordinate
	uint32_t row;        ///< Tile row coordinate
	uint32_t addr;       ///< Tile-relative register offset
	uint32_t value;      ///< Value to write
} __attribute__((packed)) cmd_write_reg_t;

/**
 * @brief CMD_READ_MEMORY request (0x04)
 *
 * Read up to 256 words from tile memory space.
 * Response: resp_read_mem_t with data array
 *
 * Wire size: 21 bytes
 *
 * @field col        Tile column coordinate (0-based)
 * @field row        Tile row coordinate (0-based)
 * @field addr       Tile-relative memory address (word-aligned)
 * @field size_words Number of 32-bit words to read (max 256)
 */
typedef struct {
	cmd_header_t header;  ///< length=21, command=CMD_READ_MEMORY
	uint32_t col;         ///< Tile column coordinate
	uint32_t row;         ///< Tile row coordinate
	uint32_t addr;        ///< Tile-relative memory address
	uint32_t size_words;  ///< Number of words to read (≤256)
} __attribute__((packed)) cmd_read_mem_t;

/*
 * ============================================================================
 * RESPONSE STRUCTURES (SERVER -> CLIENT)
 * ============================================================================
 */

/**
 * @brief Response to CMD_GET_DEVICE_INFO (0x01)
 *
 * Returns AIE device geometry and backend identification string.
 * Used by client to determine tile enumeration and addressing.
 *
 * Wire size: 48 bytes
 *
 * @field length   Response message length (48)
 * @field status   RESP_SUCCESS or RESP_ERROR
 * @field reserved Padding for 4-byte alignment
 * @field num_rows Total device rows (VEK280: 11, includes shim/mem/aie)
 * @field num_cols Total device columns (VEK280: 38)
 * @field backend  Debug server identification (null-terminated string)
 */
typedef struct {
	uint32_t length;              ///< Response length (48 bytes)
	uint8_t status;               ///< RESP_SUCCESS or RESP_ERROR
	uint8_t reserved[3];          ///< Padding for alignment
	uint32_t num_rows;            ///< Total device rows
	uint32_t num_cols;            ///< Total device columns
	char backend[BIN_PROTOCOL_BACKEND_NAME_LEN]; ///< Server identification
} __attribute__((packed)) resp_device_info_t;

/**
 * @brief Response to CMD_READ_REG (0x02) and CMD_WRITE_REG (0x03)
 *
 * Returns 32-bit register value. For writes, this is the readback value
 * which may differ from written value due to hardware behavior.
 *
 * Wire size: 9 bytes
 *
 * @field length Response message length (9)
 * @field status RESP_SUCCESS or RESP_ERROR
 * @field value  Register value (for reads) or readback value (for writes)
 */
typedef struct {
	uint32_t length; ///< Response length (9 bytes)
	uint8_t status;  ///< RESP_SUCCESS or RESP_ERROR
	uint32_t value;  ///< Register/readback value
} __attribute__((packed)) resp_read_reg_t;

/**
 * @brief Response to CMD_READ_MEMORY (0x04)
 *
 * Returns array of 32-bit words from tile memory space.
 * Actual number of words may be less than requested due to boundaries.
 *
 * Wire size: Variable (12 + 4*num_words bytes, max 1036 bytes)
 *
 * @field length    Response message length
 * @field status    RESP_SUCCESS or RESP_ERROR
 * @field reserved  Padding for alignment
 * @field num_words Actual number of words returned (≤size_words requested)
 * @field data      Array of 32-bit memory values
 */
typedef struct {
	uint32_t length;                                  ///< Variable response length
	uint8_t status;                                   ///< RESP_SUCCESS or RESP_ERROR
	uint8_t reserved[3];                              ///< Padding for alignment
	uint32_t num_words;                               ///< Actual words returned
	uint32_t data[BIN_PROTOCOL_MEM_MAX_WORDS];        ///< Memory data array
} __attribute__((packed)) resp_read_mem_t;

/**
 * @brief Error response for any failed command
 *
 * Returned when status=RESP_ERROR for any command type.
 * Contains human-readable error description for debugging.
 *
 * Wire size: 69 bytes
 *
 * @field length  Response message length (69)
 * @field status  Always RESP_ERROR (0xFF)
 * @field message Null-terminated error description (max 63 chars + null)
 */
typedef struct {
	uint32_t length;                                ///< Response length (69 bytes)
	uint8_t status;                                 ///< Always RESP_ERROR
	char message[BIN_PROTOCOL_ERROR_MSG_LEN];       ///< Error description
} __attribute__((packed)) resp_error_t;

#endif /* BINARY_PROTOCOL_H */
