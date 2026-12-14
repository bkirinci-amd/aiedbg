/*
 * XAie Integration Layer Header
 *
 * Unified interface for AIE debug operations using the aie-rt driver.
 * Requires xaiengine.h and libxaienginea72.a (build from example/).
 */

#ifndef XAIE_INTEGRATION_H
#define XAIE_INTEGRATION_H

#include <stdint.h>
#include <stdbool.h>

#include "xaiengine.h"

int xaie_debug_init(void);
void xaie_debug_cleanup(void);

int xaie_debug_get_device_info(uint32_t *num_rows, uint32_t *num_cols);

int xaie_debug_read_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t *value);
int xaie_debug_write_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t value);

int xaie_debug_read_mem(uint32_t col, uint32_t row, uint32_t offset,
                       uint32_t *buffer, uint32_t size_words);

#endif /* XAIE_INTEGRATION_H */
