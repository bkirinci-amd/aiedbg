/*
 * Binary-protocol AIE debug server — TCP :5555, length-prefixed frames.
 * Shares aie_debug_handler + xaie_integration with example/aie_lwip_debug_server/.
 */

#include "aie_debug_handler.h"
#include "binary_protocol.h"
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(__aarch64__) || defined(__arm__)
#include "xil_printf.h"
#define DEBUG_PRINT(fmt, ...) xil_printf(fmt, ##__VA_ARGS__)
#else
#define DEBUG_PRINT(fmt, ...) printf(fmt, ##__VA_ARGS__)
#endif

#include "lwip/tcp.h"
#include "lwip/def.h"
#include "lwip/mem.h"

#ifndef AIE_DEBUG_PORT
#define AIE_DEBUG_PORT 5555
#endif

#define STREAM_BUF_SIZE 8192
#define RESP_BUF_SIZE   4096

static uint32_t rd_le32(const uint8_t *p)
{
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int emit_error(const char *message, uint8_t *resp_buf, size_t resp_size)
{
	if (resp_size < sizeof(resp_error_t))
		return -1;
	resp_error_t *resp = (resp_error_t *)resp_buf;
	resp->length = sizeof(resp_error_t);
	resp->status = RESP_ERROR;
	strncpy(resp->message, message, sizeof(resp->message) - 1);
	resp->message[sizeof(resp->message) - 1] = '\0';
	return (int)sizeof(resp_error_t);
}

static int handle_binary_get_device_info(uint8_t *resp_buf, size_t resp_size)
{
	uint32_t num_rows = 0, num_cols = 0;

	if (resp_size < sizeof(resp_device_info_t))
		return emit_error("resp buffer small", resp_buf, resp_size);
	if (handle_get_device_info(&num_rows, &num_cols) != 0)
		return emit_error("get_device_info failed", resp_buf, resp_size);

	resp_device_info_t *resp = (resp_device_info_t *)resp_buf;
	resp->length = sizeof(resp_device_info_t);
	resp->status = RESP_SUCCESS;
	resp->reserved[0] = resp->reserved[1] = resp->reserved[2] = 0;
	resp->num_rows = num_rows;
	resp->num_cols = num_cols;
	strncpy(resp->backend, "resnet_binary", sizeof(resp->backend) - 1);
	resp->backend[sizeof(resp->backend) - 1] = '\0';
	return (int)sizeof(resp_device_info_t);
}

static int handle_binary_read_reg(const cmd_read_reg_t *cmd, uint8_t *resp_buf, size_t resp_size)
{
	uint32_t value = 0;

	if (resp_size < sizeof(resp_read_reg_t))
		return emit_error("resp buffer small", resp_buf, resp_size);
	if (handle_read_reg(cmd->col, cmd->row, cmd->addr, &value) != 0)
		return emit_error("read_reg failed", resp_buf, resp_size);

	resp_read_reg_t *resp = (resp_read_reg_t *)resp_buf;
	resp->length = sizeof(resp_read_reg_t);
	resp->status = RESP_SUCCESS;
	resp->value = value;
	return (int)sizeof(resp_read_reg_t);
}

static int handle_binary_write_reg(const cmd_write_reg_t *cmd, uint8_t *resp_buf, size_t resp_size)
{
	if (resp_size < sizeof(resp_read_reg_t))
		return emit_error("resp buffer small", resp_buf, resp_size);
	if (handle_write_reg(cmd->col, cmd->row, cmd->addr, cmd->value) != 0)
		return emit_error("write_reg failed", resp_buf, resp_size);

	resp_read_reg_t *resp = (resp_read_reg_t *)resp_buf;
	resp->length = sizeof(resp_read_reg_t);
	resp->status = RESP_SUCCESS;
	resp->value = cmd->value;
	return (int)sizeof(resp_read_reg_t);
}

static int handle_binary_read_mem(const cmd_read_mem_t *cmd, uint8_t *resp_buf, size_t resp_size)
{
	uint32_t n = cmd->size_words;
	static uint32_t tmp[BIN_PROTOCOL_MEM_MAX_WORDS];
	size_t need;

	if (n == 0 || n > BIN_PROTOCOL_MEM_MAX_WORDS)
		return emit_error("bad size_words", resp_buf, resp_size);
	need = offsetof(resp_read_mem_t, data) + (size_t)n * sizeof(uint32_t);
	if (resp_size < need)
		return emit_error("resp buffer small", resp_buf, resp_size);

	if (handle_read_mem(cmd->col, cmd->row, cmd->addr, tmp, n) != 0)
		return emit_error("read_mem failed", resp_buf, resp_size);

	resp_read_mem_t *resp = (resp_read_mem_t *)resp_buf;
	resp->length = (uint32_t)need;
	resp->status = RESP_SUCCESS;
	resp->reserved[0] = resp->reserved[1] = resp->reserved[2] = 0;
	resp->num_words = n;
	memcpy(resp->data, tmp, (size_t)n * sizeof(uint32_t));
	return (int)need;
}

static int parse_binary_command(const uint8_t *data, size_t len, uint8_t *resp_buf, size_t resp_size)
{
	if (len < sizeof(cmd_header_t))
		return emit_error("too short", resp_buf, resp_size);

	uint32_t msg_len = rd_le32(data);
	uint8_t cmd = data[4];

	if (msg_len < sizeof(cmd_header_t) || msg_len > STREAM_BUF_SIZE || msg_len != len)
		return emit_error("bad length", resp_buf, resp_size);

	switch (cmd) {
	case CMD_GET_DEVICE_INFO:
		if (msg_len != sizeof(cmd_get_device_info_t))
			return emit_error("bad get_info size", resp_buf, resp_size);
		return handle_binary_get_device_info(resp_buf, resp_size);
	case CMD_READ_REG:
		if (msg_len != sizeof(cmd_read_reg_t))
			return emit_error("bad read_reg size", resp_buf, resp_size);
		return handle_binary_read_reg((const cmd_read_reg_t *)data, resp_buf, resp_size);
	case CMD_WRITE_REG:
		if (msg_len != sizeof(cmd_write_reg_t))
			return emit_error("bad write_reg size", resp_buf, resp_size);
		return handle_binary_write_reg((const cmd_write_reg_t *)data, resp_buf, resp_size);
	case CMD_READ_MEMORY:
		if (msg_len != sizeof(cmd_read_mem_t))
			return emit_error("bad read_mem size", resp_buf, resp_size);
		return handle_binary_read_mem((const cmd_read_mem_t *)data, resp_buf, resp_size);
	default:
		return emit_error("unknown command", resp_buf, resp_size);
	}
}

typedef struct {
	uint8_t buf[STREAM_BUF_SIZE];
	size_t len;
} conn_state_t;

static err_t recv_callback(void *arg, struct tcp_pcb *tpcb, struct pbuf *p, err_t err)
{
	conn_state_t *st = (conn_state_t *)arg;
	uint8_t resp_buf[RESP_BUF_SIZE];
	int resp_len;

	if (!st || !tpcb)
		return ERR_ARG;
	if (!p) {
		tcp_recv(tpcb, NULL);
		if (st)
			mem_free(st);
		tcp_arg(tpcb, NULL);
		return ERR_OK;
	}

	tcp_recved(tpcb, p->len);

	/* Append to stream buffer */
	for (size_t i = 0; i < (size_t)p->len; i++) {
		if (st->len >= STREAM_BUF_SIZE) {
			DEBUG_PRINT("binary debug: buffer overflow, reset\n\r");
			st->len = 0;
		}
		st->buf[st->len++] = ((uint8_t *)p->payload)[i];
	}
	pbuf_free(p);

	/* Process complete frames (supports multiple per recv, leftover bytes kept) */
	while (st->len >= sizeof(cmd_header_t)) {
		uint32_t msg_len = rd_le32(st->buf);
		if (msg_len < sizeof(cmd_header_t) || msg_len > STREAM_BUF_SIZE) {
			DEBUG_PRINT("binary debug: invalid msg_len %u\n\r", (unsigned)msg_len);
			st->len = 0;
			break;
		}
		if (st->len < msg_len)
			break;

		DEBUG_PRINT("binary debug: frame len=%u\n\r", (unsigned)msg_len);
		resp_len = parse_binary_command(st->buf, msg_len, resp_buf, sizeof(resp_buf));
		if (resp_len > 0) {
			tcp_write(tpcb, resp_buf, (u16_t)resp_len, TCP_WRITE_FLAG_COPY);
			tcp_output(tpcb);
		}

		if (st->len > msg_len) {
			memmove(st->buf, st->buf + msg_len, st->len - msg_len);
			st->len -= msg_len;
		} else {
			st->len = 0;
		}
	}

	return ERR_OK;
}

static err_t accept_callback(void *arg, struct tcp_pcb *newpcb, err_t err)
{
	conn_state_t *st;
	(void)arg;
	if (err != ERR_OK || !newpcb)
		return ERR_VAL;

	DEBUG_PRINT("binary debug: connection accepted\n\r");

	st = (conn_state_t *)mem_malloc(sizeof(conn_state_t));
	if (!st) {
		tcp_abort(newpcb);
		return ERR_MEM;
	}
	memset(st, 0, sizeof(*st));
	tcp_arg(newpcb, st);
	tcp_recv(newpcb, recv_callback);
	return ERR_OK;
}

int start_debug_tcp_server(void)
{
	struct tcp_pcb *pcb;
	err_t err;
	unsigned port = AIE_DEBUG_PORT;

	if (aie_debug_handler_init() != 0) {
		DEBUG_PRINT("binary debug: handler init failed\n\r");
		return -1;
	}

	pcb = tcp_new_ip_type(IPADDR_TYPE_ANY);
	if (!pcb) {
		DEBUG_PRINT("binary debug: tcp_new failed\n\r");
		return -1;
	}

	err = tcp_bind(pcb, IP_ANY_TYPE, port);
	if (err != ERR_OK) {
		DEBUG_PRINT("binary debug: tcp_bind port %u failed: %d\n\r", port, err);
		return -2;
	}

	pcb = tcp_listen(pcb);
	if (!pcb) {
		DEBUG_PRINT("binary debug: tcp_listen failed\n\r");
		return -3;
	}

	tcp_arg(pcb, NULL);
	tcp_accept(pcb, accept_callback);

	DEBUG_PRINT("binary debug: listening on port %u\n\r", port);
	return 0;
}
