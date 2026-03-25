"""
Layout checks: Python struct sizes match example/resnet_debug_adapter/src/binary_protocol.h
(packed, little-endian). Run: pytest tests/test_binary_protocol_layout.py -v
"""

import struct


def test_command_sizes():
    assert struct.calcsize("<IB") == 5
    assert struct.calcsize("<IBIII") == 17  # read_reg
    assert struct.calcsize("<IBIIII") == 21  # write_reg, read_mem cmd


def test_response_sizes():
    assert struct.calcsize("<IBxxxII32s") == 48  # resp_device_info_t
    assert struct.calcsize("<IBI") == 9  # resp_read_reg_t
    assert struct.calcsize("<IB3xI") == 12  # resp_read_mem_t header through num_words


