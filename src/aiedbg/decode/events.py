"""Event status register decoding functionality."""

import json
import os
from functools import lru_cache
from typing import List, Tuple, Optional

from aiedbg.device.regdata import data_dir

# Only aie2ps event definitions ship today; DEVICE_CONFIGS maps every device
# with event decoding (vek385, pal) to this generation.
DATA_DIR = str(data_dir("aie2ps", require=False))

@lru_cache(maxsize=10)
def load_events(module_type: str) -> List[Tuple[int, str]]:
    """Load event definitions for a module type.

    Args:
        module_type: Module type (core, coremem, mem, shim)

    Returns:
        List of (event_id, event_name) tuples
    """
    # Map module names to JSON files
    module_files = {
        "core": "core_events.json",
        "coremem": "core_mem_module_events.json",
        "mem": "memtile_events.json",
        "shim": "shimtile_events.json"
    }

    filename = module_files.get(module_type)
    if not filename:
        return []

    filepath = os.path.join(DATA_DIR, filename)
    if not os.path.exists(filepath):
        return []

    with open(filepath) as f:
        data = json.load(f)

    events = []
    # The JSON structure has events as a dict with string keys
    for event_id_str, event_name in data.get("events", {}).items():
        try:
            event_id = int(event_id_str)
            events.append((event_id, event_name))
        except ValueError:
            # Skip invalid event IDs
            continue

    return events

def decode_event_status(module_type: str, reg_value: int) -> List[Tuple[int, str]]:
    """Decode an event status register value.

    Args:
        module_type: Module type (core, coremem, mem, shim)
        reg_value: Register value to decode

    Returns:
        List of (bit_number, event_name) tuples for active events
    """
    events = load_events(module_type)
    result = []

    # Check each bit in the register value
    bit = 0
    val = reg_value
    while val > 0 and bit < 32:
        if val & 1:
            # Find event for this bit
            for event_id, event_name in events:
                if event_id == bit:
                    result.append((bit, event_name))
                    break
        val >>= 1
        bit += 1

    return result

def format_event_status(module_type: str, reg_value: int, events: List[Tuple[int, str]]) -> str:
    """Format event status output to match reference implementation.

    Args:
        module_type: Module type
        reg_value: Raw register value
        events: List of active events from decode_event_status

    Returns:
        Formatted string output
    """
    lines = []
    lines.append(f"[{module_type}] reg=0x{reg_value:08X}  ({len(events)} events active)")

    for bit_num, event_name in events:
        lines.append(f"  bit {bit_num:3d}  {event_name}")

    return "\n".join(lines)