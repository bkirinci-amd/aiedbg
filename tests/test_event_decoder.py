"""Test event decoder functionality."""

import pytest
from aiedbg.event_decoder import decode_event_status

def test_decode_event_status():
    """Test decoding event status register values."""
    # Test coremem module with known bit pattern
    result = decode_event_status("coremem", 0x00080004)
    assert isinstance(result, list)
    assert len(result) > 0
    # Should contain tuples of (bit_number, event_name)
    assert all(isinstance(item, tuple) and len(item) == 2 for item in result)

def test_event_status_formatting():
    """Test formatting event status output."""
    from aiedbg.event_decoder import format_event_status
    events = [(2, 'GROUP_0'), (19, 'DMA_S2MM_0_START_TASK')]
    output = format_event_status("coremem", 0x00080004, events)
    assert "[coremem]" in output
    assert "reg=0x00080004" in output
    assert "2 events active" in output
    assert "bit   2  GROUP_0" in output
    assert "bit  19  DMA_S2MM_0_START_TASK" in output