/*
 * XAie Integration Layer — aie-rt driver backend.
 *
 * Calls XAie_Read32 / XAie_Write32 / XAie_DataMemBlockRead on VEK280 silicon.
 * Hardware geometry comes from xaie_hw_config.h.
 */

#include "xaie_integration.h"
#include "xaie_hw_config.h"
#include <stdio.h>
#include <string.h>

static bool xaie_initialized = false;
static XAie_DevInst aie_device_inst;

int xaie_debug_init(void)
{
    AieRC RC;

    if (xaie_initialized) {
        printf("XAie debug: already initialized\n");
        return 0;
    }

    printf("XAie debug: initializing (AIEML Gen%u, %ux%u, base 0x%llx)\n",
           (unsigned)XAIE_HW_AIE_GEN,
           (unsigned)XAIE_HW_NUM_COLS, (unsigned)XAIE_HW_NUM_ROWS,
           (unsigned long long)XAIE_HW_BASE_ADDR);

    XAie_SetupConfig(ConfigPtr,
        XAIE_HW_AIE_GEN, XAIE_HW_BASE_ADDR,
        XAIE_HW_COL_SHIFT, XAIE_HW_ROW_SHIFT,
        XAIE_HW_NUM_COLS, XAIE_HW_NUM_ROWS,
        XAIE_HW_SHIM_ROW,
        XAIE_HW_MEM_TILE_ROW_START, XAIE_HW_MEM_TILE_NUM_ROWS,
        XAIE_HW_AIE_TILE_ROW_START, XAIE_HW_AIE_TILE_NUM_ROWS);

    RC = XAie_CfgInitialize(&aie_device_inst, &ConfigPtr);
    if (RC != XAIE_OK) {
        printf("XAie debug: CfgInitialize failed: %d\n", (int)RC);
        return -1;
    }

    XAie_UpdateNpiAddr(&aie_device_inst, XAIE_HW_NPI_ADDR);

    RC = XAie_PmRequestTiles(&aie_device_inst, NULL, 0);
    if (RC != XAIE_OK)
        printf("XAie debug: PmRequestTiles returned %d (non-fatal)\n", (int)RC);

    xaie_initialized = true;
    printf("XAie debug: ready\n");
    return 0;
}

void xaie_debug_cleanup(void)
{
    if (!xaie_initialized)
        return;
    XAie_Finish(&aie_device_inst);
    xaie_initialized = false;
    printf("XAie debug: cleanup complete\n");
}

int xaie_debug_get_device_info(uint32_t *num_rows, uint32_t *num_cols)
{
    if (!xaie_initialized || !num_rows || !num_cols)
        return -1;
    *num_rows = XAIE_HW_NUM_ROWS;
    *num_cols = XAIE_HW_NUM_COLS;
    return 0;
}

int xaie_debug_read_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t *value)
{
    AieRC RC;
    uint64_t reg_addr;

    if (!xaie_initialized || !value)
        return -1;

    reg_addr = ((uint64_t)col << XAIE_HW_COL_SHIFT) |
               ((uint64_t)row << XAIE_HW_ROW_SHIFT) |
               (uint64_t)offset;

    RC = XAie_Read32(&aie_device_inst, reg_addr, value);
    if (RC != XAIE_OK) {
        printf("XAie debug: Read32 (%u,%u)+0x%x failed: %d\n",
               col, row, offset, (int)RC);
        return -1;
    }
    return 0;
}

int xaie_debug_write_reg(uint32_t col, uint32_t row, uint32_t offset, uint32_t value)
{
    AieRC RC;
    uint64_t reg_addr;

    if (!xaie_initialized)
        return -1;

    reg_addr = ((uint64_t)col << XAIE_HW_COL_SHIFT) |
               ((uint64_t)row << XAIE_HW_ROW_SHIFT) |
               (uint64_t)offset;

    RC = XAie_Write32(&aie_device_inst, reg_addr, value);
    if (RC != XAIE_OK) {
        printf("XAie debug: Write32 (%u,%u)+0x%x failed: %d\n",
               col, row, offset, (int)RC);
        return -1;
    }
    return 0;
}

int xaie_debug_read_mem(uint32_t col, uint32_t row, uint32_t offset,
                       uint32_t *buffer, uint32_t size_words)
{
    AieRC RC;

    if (!xaie_initialized || !buffer || size_words == 0)
        return -1;

    for (uint32_t i = 0; i < size_words; i++) {
        uint64_t addr = ((uint64_t)col << XAIE_HW_COL_SHIFT) |
                        ((uint64_t)row << XAIE_HW_ROW_SHIFT) |
                        (uint64_t)(offset + i * 4);
        RC = XAie_Read32(&aie_device_inst, addr, &buffer[i]);
        if (RC != XAIE_OK) {
            printf("XAie debug: mem read (%u,%u)+0x%x failed: %d\n",
                   col, row, offset + i * 4, (int)RC);
            return -1;
        }
    }
    return 0;
}
