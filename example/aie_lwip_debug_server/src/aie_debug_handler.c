/*
 * AIE Debug Handler Implementation
 *
 * Handles AIE debug operations using the XAie integration layer.
 * Provides high-level debug functions that can work with both
 * mock and real XAie implementations.
 */

#include "aie_debug_handler.h"
#include "xaie_integration.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Debug handler state
static bool handler_initialized = false;

int aie_debug_handler_init(void)
{
    if (handler_initialized) {
        printf("AIE debug handler: already initialized\n");
        return 0;
    }

    printf("AIE debug handler: initializing...\n");

    // Initialize the XAie integration layer
    int status = xaie_debug_init();
    if (status != 0) {
        printf("AIE debug handler: XAie initialization failed\n");
        return -1;
    }

    handler_initialized = true;
    printf("AIE debug handler: initialization complete\n");
    return 0;
}

void aie_debug_handler_cleanup(void)
{
    if (!handler_initialized) {
        return;
    }

    printf("AIE debug handler: cleaning up...\n");
    xaie_debug_cleanup();
    handler_initialized = false;
    printf("AIE debug handler: cleanup complete\n");
}

int handle_read_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t *value)
{
    if (!handler_initialized || !value) {
        printf("AIE debug handler: not initialized or invalid parameters\n");
        return -1;
    }

    // Validate coordinates
    uint32_t max_rows, max_cols;
    if (xaie_debug_get_device_info(&max_rows, &max_cols) != 0) {
        printf("AIE debug handler: failed to get device info\n");
        return -1;
    }

    if (col >= max_cols || row >= max_rows) {
        printf("AIE debug handler: invalid coordinates (%u,%u), max is (%u,%u)\n",
               col, row, max_cols - 1, max_rows - 1);
        return -1;
    }

    // Use XAie integration layer
    return xaie_debug_read_reg(col, row, offset, value);
}

int handle_write_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t value)
{
    if (!handler_initialized) {
        printf("AIE debug handler: not initialized\n");
        return -1;
    }

    // Validate coordinates
    uint32_t max_rows, max_cols;
    if (xaie_debug_get_device_info(&max_rows, &max_cols) != 0) {
        printf("AIE debug handler: failed to get device info\n");
        return -1;
    }

    if (col >= max_cols || row >= max_rows) {
        printf("AIE debug handler: invalid coordinates (%u,%u), max is (%u,%u)\n",
               col, row, max_cols - 1, max_rows - 1);
        return -1;
    }

    // Use XAie integration layer
    return xaie_debug_write_reg(col, row, offset, value);
}

int handle_read_mem(uint32_t col, uint32_t row, uint32_t offset,
                   uint32_t *buffer, uint32_t size_words)
{
    if (!handler_initialized || !buffer || size_words == 0) {
        printf("AIE debug handler: not initialized or invalid parameters\n");
        return -1;
    }

    // Validate coordinates
    uint32_t max_rows, max_cols;
    if (xaie_debug_get_device_info(&max_rows, &max_cols) != 0) {
        printf("AIE debug handler: failed to get device info\n");
        return -1;
    }

    if (col >= max_cols || row >= max_rows) {
        printf("AIE debug handler: invalid coordinates (%u,%u), max is (%u,%u)\n",
               col, row, max_cols - 1, max_rows - 1);
        return -1;
    }

    // Limit memory read size for safety
    const uint32_t MAX_MEM_READ_WORDS = 1024;
    if (size_words > MAX_MEM_READ_WORDS) {
        printf("AIE debug handler: memory read size %u exceeds limit %u\n",
               size_words, MAX_MEM_READ_WORDS);
        return -1;
    }

    // Use XAie integration layer
    return xaie_debug_read_mem(col, row, offset, buffer, size_words);
}

int handle_get_device_info(uint32_t *num_rows, uint32_t *num_cols)
{
    if (!handler_initialized || !num_rows || !num_cols) {
        printf("AIE debug handler: not initialized or invalid parameters\n");
        return -1;
    }

    // Use XAie integration layer
    return xaie_debug_get_device_info(num_rows, num_cols);
}