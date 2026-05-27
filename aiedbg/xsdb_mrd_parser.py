"""Parse XSDB ``mrd`` command output into integer values.

XSDB ``mrd`` prints one line per word::

    0x20000C32004:   00000002

Multi-word reads produce multiple lines::

    0x20000C32004:   00000002
    0x20000C32008:   00000000

This module extracts the hex values from those lines.
"""

from __future__ import annotations

import re

_MRD_LINE = re.compile(r"^\s*(?:0x)?[0-9a-fA-F]+:\s+([0-9a-fA-F]+)", re.MULTILINE)


class MrdParseError(Exception):
    """Failed to parse mrd output."""


def parse_mrd_single(text: str) -> int:
    """Extract a single 32-bit value from ``mrd`` output.

    Raises ``MrdParseError`` if no value line is found.
    """
    m = _MRD_LINE.search(text)
    if not m:
        raise MrdParseError(f"no mrd value found in: {text!r}")
    return int(m.group(1), 16)


def parse_mrd_multi(text: str) -> list[int]:
    """Extract all 32-bit values from multi-word ``mrd`` output.

    Raises ``MrdParseError`` if no value lines are found.
    """
    matches = _MRD_LINE.findall(text)
    if not matches:
        raise MrdParseError(f"no mrd values found in: {text!r}")
    return [int(v, 16) for v in matches]
