/*
 * AIE Debug Handler Header
 *
 * High-level AIE debug operations interface.
 * Provides validation and error checking on top of the XAie integration layer.
 */

#ifndef AIE_DEBUG_HANDLER_H
#define AIE_DEBUG_HANDLER_H

#include <stdint.h>

// Initialize and cleanup
int aie_debug_handler_init(void);
void aie_debug_handler_cleanup(void);

// Device information
int handle_get_device_info(uint32_t *num_rows, uint32_t *num_cols);

// Register operations with validation
int handle_read_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t *value);
int handle_write_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t value);

// Memory operations with validation
int handle_read_mem(uint32_t col, uint32_t row, uint32_t offset,
                   uint32_t *buffer, uint32_t size_words);

#endif /* AIE_DEBUG_HANDLER_H */