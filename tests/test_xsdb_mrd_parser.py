"""Unit tests for aiedbg.xsdb_mrd_parser."""

import pytest

from aiedbg.xsdb_mrd_parser import MrdParseError, parse_mrd_multi, parse_mrd_single


class TestParseMrdSingle:
    def test_basic(self):
        assert parse_mrd_single("0x20000C32004:   00000002") == 0x00000002

    def test_with_surrounding_whitespace(self):
        text = "  \n  0x20000C32004:   DEADBEEF  \n  "
        assert parse_mrd_single(text) == 0xDEADBEEF

    def test_zero_value(self):
        assert parse_mrd_single("0x20000C32004:   00000000") == 0

    def test_max_32bit(self):
        assert parse_mrd_single("0x20000C32004:   FFFFFFFF") == 0xFFFFFFFF

    def test_lowercase_hex(self):
        assert parse_mrd_single("0x20000c32004:   abcdef01") == 0xABCDEF01

    def test_with_xsdb_prompt_before(self):
        text = "xsdb% mrd -force 0x20000C32004\n0x20000C32004:   00000002"
        assert parse_mrd_single(text) == 0x00000002

    def test_empty_raises(self):
        with pytest.raises(MrdParseError):
            parse_mrd_single("")

    def test_garbage_raises(self):
        with pytest.raises(MrdParseError):
            parse_mrd_single("no match here")

    def test_first_value_when_multiple(self):
        text = "0x20000C32004:   00000002\n0x20000C32008:   00000003"
        assert parse_mrd_single(text) == 0x00000002


class TestParseMrdMulti:
    def test_single_line(self):
        assert parse_mrd_multi("0x20000C32004:   00000002") == [0x00000002]

    def test_multiple_lines(self):
        text = (
            "0x20000C32004:   00000002\n"
            "0x20000C32008:   00000000\n"
            "0x20000C3200C:   DEADBEEF\n"
        )
        assert parse_mrd_multi(text) == [0x00000002, 0x00000000, 0xDEADBEEF]

    def test_with_prompt_noise(self):
        text = (
            "xsdb% mrd -force 0x20000C32004 4\n"
            "0x20000C32004:   00000001\n"
            "0x20000C32008:   00000002\n"
            "0x20000C3200C:   00000003\n"
            "0x20000C32010:   00000004\n"
        )
        assert parse_mrd_multi(text) == [1, 2, 3, 4]

    def test_empty_raises(self):
        with pytest.raises(MrdParseError):
            parse_mrd_multi("")

    def test_16_words(self):
        lines = [f"0x{0x20000C32000 + i*4:013X}:   {i:08X}" for i in range(16)]
        text = "\n".join(lines)
        assert parse_mrd_multi(text) == list(range(16))
