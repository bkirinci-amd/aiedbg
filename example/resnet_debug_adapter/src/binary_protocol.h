#ifndef BINARY_PROTOCOL_H
#define BINARY_PROTOCOL_H

#include <stdint.h>

/* Little-endian length-prefixed binary RPC (port 5555). Host and APU are LE. */

#define CMD_GET_DEVICE_INFO  0x01
#define CMD_READ_REG         0x02
#define CMD_WRITE_REG        0x03
#define CMD_READ_MEMORY      0x04

#define RESP_SUCCESS         0x00
#define RESP_ERROR           0xFF

/* Max words returned by CMD_READ_MEMORY. */
#define BIN_PROTOCOL_MEM_MAX_WORDS 256

typedef struct {
	uint32_t length; /* total message size including this header */
	uint8_t command;
} __attribute__((packed)) cmd_header_t;

typedef struct {
	cmd_header_t header;
} __attribute__((packed)) cmd_get_device_info_t;

typedef struct {
	cmd_header_t header;
	uint32_t col;
	uint32_t row;
	uint32_t addr;
} __attribute__((packed)) cmd_read_reg_t;

typedef struct {
	cmd_header_t header;
	uint32_t col;
	uint32_t row;
	uint32_t addr;
	uint32_t value;
} __attribute__((packed)) cmd_write_reg_t;

typedef struct {
	cmd_header_t header;
	uint32_t col;
	uint32_t row;
	uint32_t addr;
	uint32_t size_words;
} __attribute__((packed)) cmd_read_mem_t;

typedef struct {
	uint32_t length;
	uint8_t status;
	uint8_t reserved[3]; /* align num_rows to 4 bytes */
	uint32_t num_rows;
	uint32_t num_cols;
	char backend[32];
} __attribute__((packed)) resp_device_info_t;

typedef struct {
	uint32_t length;
	uint8_t status;
	uint32_t value;
} __attribute__((packed)) resp_read_reg_t;

typedef struct {
	uint32_t length;
	uint8_t status;
	uint8_t reserved[3];
	uint32_t num_words;
	uint32_t data[BIN_PROTOCOL_MEM_MAX_WORDS];
} __attribute__((packed)) resp_read_mem_t;

typedef struct {
	uint32_t length;
	uint8_t status;
	char message[64];
} __attribute__((packed)) resp_error_t;

#endif /* BINARY_PROTOCOL_H */
