"""Core status decode (no TCP)."""

from aiedbg.core_status import (
    CORE_STATUS_OFFSET,
    flags_from_core_status,
    summarize_core_status,
)


def test_core_status_offset():
    assert CORE_STATUS_OFFSET == 0x32004


def test_disabled_when_enable_clear():
    assert summarize_core_status(0x00000000) == "disabled"


def test_enabled_when_only_enable_set():
    assert summarize_core_status(0x1) == "enabled"


def test_done_priority():
    assert summarize_core_status((1 << 0) | (1 << 20)) == "done"


def test_error_halt_before_stalled():
    reg = (1 << 0) | (1 << 19) | (1 << 2)  # enable + error_halt + mem stall
    assert summarize_core_status(reg) == "error_halt"


def test_stalled_with_stall_bit():
    reg = (1 << 0) | (1 << 6)  # enable + lock stall S
    assert summarize_core_status(reg) == "stalled"


def test_flags_lists_set_bits():
    reg = (1 << 0) | (1 << 20)
    fs = flags_from_core_status(reg)
    assert "Enable" in fs and "Core_Done" in fs
