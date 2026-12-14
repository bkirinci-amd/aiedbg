/*
 * Static AIE hardware geometry for baremetal XAie driver init.
 *
 * Defaults align with tutorial/deploydemo .../buildexample/aie.cc (AIE_GEN==2, AIEML).
 * Adjust for your platform if rows/cols/base differ.
 */
#ifndef XAIE_HW_CONFIG_H
#define XAIE_HW_CONFIG_H

#include <stdint.h>

/* 2 = XAIE_DEV_GEN_AIEML in xaiegbl_defs.h */
#define XAIE_HW_AIE_GEN       2U

#define XAIE_HW_BASE_ADDR     0x20000000000ULL

#define XAIE_HW_COL_SHIFT     25U
#define XAIE_HW_ROW_SHIFT     20U

#define XAIE_HW_NUM_ROWS      11U
#define XAIE_HW_NUM_COLS      38U
#define XAIE_HW_SHIM_ROW      0U

#define XAIE_HW_MEM_TILE_ROW_START  1U
#define XAIE_HW_MEM_TILE_NUM_ROWS   2U
#define XAIE_HW_AIE_TILE_ROW_START  3U
#define XAIE_HW_AIE_TILE_NUM_ROWS   8U

#define XAIE_HW_NPI_ADDR      0xF6D10000U

#endif /* XAIE_HW_CONFIG_H */
