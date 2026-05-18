"""Decode AIE core status (tile MMIO offset 0x32004) for human/JSON ``scan cores`` output.

Purpose: Turn raw 32-bit core status into short labels (stalls, halt, done) and bit flags.

Usage: Imported by ``aiedbg/__main__.py`` for ``aiedbg scan cores``; JSON adds ``flags``.

Source of truth for bit positions: ``XAIE_CORE_STATUS_*_BIT`` in aielib
(``xaie_util_status.h`` / xaiemlgbl).
"""

from __future__ import annotations

# xaiemlgbl_params.h — core module
CORE_STATUS_OFFSET = 0x00032004

# Bit positions (same numeric values as XAIE_CORE_STATUS_*_BIT enum)
_ENABLE = 0
_RESET = 1
_MEM_STALL_S, _MEM_STALL_W, _MEM_STALL_N, _MEM_STALL_E = 2, 3, 4, 5
_LOCK_STALL_S, _LOCK_STALL_W, _LOCK_STALL_N, _LOCK_STALL_E = 6, 7, 8, 9
_STREAM_SS0 = 10
_STREAM_MS0 = 12
_CASCADE_SCD, _CASCADE_MCD = 14, 15
_DEBUG_HALT = 16
_ECC_ERR_STALL = 17
_ECC_SCRUB_STALL = 18
_ERROR_HALT = 19
_DONE = 20
_PROC_BUS_STALL = 21

_FLAG_BITS = (
    (_ENABLE, "Enable"),
    (_RESET, "Reset"),
    (_MEM_STALL_S, "Memory_Stall_S"),
    (_MEM_STALL_W, "Memory_Stall_W"),
    (_MEM_STALL_N, "Memory_Stall_N"),
    (_MEM_STALL_E, "Memory_Stall_E"),
    (_LOCK_STALL_S, "Lock_Stall_S"),
    (_LOCK_STALL_W, "Lock_Stall_W"),
    (_LOCK_STALL_N, "Lock_Stall_N"),
    (_LOCK_STALL_E, "Lock_Stall_E"),
    (_STREAM_SS0, "Stream_Stall_SSO"),
    (_STREAM_MS0, "Stream_Stall_MSO"),
    (_CASCADE_SCD, "Cascade_Stall_SCD"),
    (_CASCADE_MCD, "Cascade_Stall_MCD"),
    (_DEBUG_HALT, "Debug_Halt"),
    (_ECC_ERR_STALL, "ECC_Error_Stall"),
    (_ECC_SCRUB_STALL, "ECC_Scrubbing_Stall"),
    (_ERROR_HALT, "Error_Halt"),
    (_DONE, "Core_Done"),
    (_PROC_BUS_STALL, "Core_Proc_Bus_Stall"),
)

_STALL_MASK = sum(1 << b for b, _ in _FLAG_BITS if "Stall" in _ or b in (_PROC_BUS_STALL,))


def flags_from_core_status(reg: int) -> list[str]:
    out: list[str] = []
    for bit, name in _FLAG_BITS:
        if reg & (1 << bit):
            out.append(name)
    return out


def summarize_core_status(reg: int) -> str:
    """Single-line coarse state for CLI (priority-ordered).

    Bits [1:0] encode base state: 0b00=disabled, 0b01=enabled, 0b10=reset.
    Bit 20 (Done) is checked first — hardware may clear Enable after completion.
    """
    if reg & (1 << _DONE):
        return "done"
    if reg & (1 << _ERROR_HALT):
        return "error_halt"
    if reg & (1 << _DEBUG_HALT):
        return "debug_halt"
    if reg & (1 << _RESET):
        return "reset"
    if (reg & (1 << _ENABLE)) == 0:
        return "disabled"
    if reg & _STALL_MASK:
        return "stalled"
    return "enabled"
