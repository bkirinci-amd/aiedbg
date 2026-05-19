"""DMA channel status via memory-module event_status registers.

Reads event_status0–3 from each AIE tile's memory module and decodes
DMA-related events using ``core_mem_module_events.json``.

Register offsets (aie2ps memory module):
    event_status0: 0x00014200  (events  0– 31)
    event_status1: 0x00014204  (events 32– 63)
    event_status2: 0x00014208  (events 64– 95)
    event_status3: 0x0001420C  (events 96–127)
"""

from __future__ import annotations

import json
import random
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Tuple

# ── Constants ────────────────────────────────────────────────────────────

# Channel states
DMA_STATES = ("idle", "started", "done", "error")

# Memory module event_status register offsets (4 regs × 32 bits = events 0–127)
MEM_EVENT_STATUS_OFFSETS = (0x00014200, 0x00014204, 0x00014208, 0x0001420C)

# DMA status offsets per channel (legacy, kept for reference)
DMA_STATUS_OFFSETS = (0x0001DF00, 0x0001DF04, 0x0001DF10, 0x0001DF14)

# DMA event IDs per channel, from core_mem_module_events.json
_DMA_EVENTS: Dict[str, Dict[str, int]] = {
    "s2mm_0": {
        "DMA_S2MM_0_START_TASK":          19,
        "DMA_S2MM_0_FINISHED_BD":         23,
        "DMA_S2MM_0_FINISHED_TASK":       27,
        "DMA_S2MM_0_STALLED_LOCK":        31,
        "DMA_S2MM_0_STREAM_STARVATION":   35,
        "DMA_S2MM_0_MEMORY_BACKPRESSURE": 39,
        "DMA_S2MM_0_ERROR":              107,
    },
    "s2mm_1": {
        "DMA_S2MM_1_START_TASK":          20,
        "DMA_S2MM_1_FINISHED_BD":         24,
        "DMA_S2MM_1_FINISHED_TASK":       28,
        "DMA_S2MM_1_STALLED_LOCK":        32,
        "DMA_S2MM_1_STREAM_STARVATION":   36,
        "DMA_S2MM_1_MEMORY_BACKPRESSURE": 40,
        "DMA_S2MM_1_ERROR":              108,
    },
    "mm2s_0": {
        "DMA_MM2S_0_START_TASK":          21,
        "DMA_MM2S_0_FINISHED_BD":         25,
        "DMA_MM2S_0_FINISHED_TASK":       29,
        "DMA_MM2S_0_STALLED_LOCK":        33,
        "DMA_MM2S_0_STREAM_BACKPRESSURE": 37,
        "DMA_MM2S_0_MEMORY_STARVATION":   41,
        "DMA_MM2S_0_ERROR":              109,
    },
    "mm2s_1": {
        "DMA_MM2S_1_START_TASK":          22,
        "DMA_MM2S_1_FINISHED_BD":         26,
        "DMA_MM2S_1_FINISHED_TASK":       30,
        "DMA_MM2S_1_STALLED_LOCK":        34,
        "DMA_MM2S_1_STREAM_BACKPRESSURE": 38,
        "DMA_MM2S_1_MEMORY_STARVATION":   42,
        "DMA_MM2S_1_ERROR":              110,
    },
}

# Ordered channel names matching the (s2mm0, s2mm1, mm2s0, mm2s1) tuple convention
CHANNEL_ORDER = ("s2mm_0", "s2mm_1", "mm2s_0", "mm2s_1")


# ── Event JSON loader ───────────────────────────────────────────────────

_DEVICE_ROOT = Path(__file__).resolve().parent.parent / "device"


@lru_cache(maxsize=4)
def load_mem_events(reg_dir: str = "aie2ps") -> Dict[int, str]:
    """Load core_mem_module_events.json → {event_id: event_name}."""
    path = _DEVICE_ROOT / reg_dir / "core_mem_module_events.json"
    with open(path) as f:
        data = json.load(f)
    return {int(k): v for k, v in data["events"].items()}


# ── Event decoding ──────────────────────────────────────────────────────

def _event_active(event_id: int, event_regs: Tuple[int, int, int, int]) -> bool:
    """Check if a specific event ID is active in the 4 event_status registers."""
    reg_idx = event_id // 32
    bit_idx = event_id % 32
    if reg_idx >= len(event_regs):
        return False
    return bool(event_regs[reg_idx] & (1 << bit_idx))


def decode_dma_events(
    event_regs: Tuple[int, int, int, int],
) -> Dict[str, Dict[str, bool]]:
    """Decode 4 event_status registers into per-channel DMA event flags.

    Returns ``{channel: {event_name: True/False, ...}, ...}``.
    """
    result: Dict[str, Dict[str, bool]] = {}
    for channel in CHANNEL_ORDER:
        events = _DMA_EVENTS[channel]
        result[channel] = {
            name: _event_active(eid, event_regs)
            for name, eid in events.items()
        }
    return result


def derive_channel_state(events: Dict[str, bool]) -> str:
    """Derive channel state string from its event flags.

    Priority: error > done > started > idle.
    """
    for name, active in events.items():
        if active and name.endswith("_ERROR"):
            return "error"
    for name, active in events.items():
        if active and ("FINISHED_BD" in name or "FINISHED_TASK" in name):
            return "done"
    for name, active in events.items():
        if active and "START_TASK" in name:
            return "started"
    return "idle"


def decode_tile_dma(
    event_regs: Tuple[int, int, int, int],
) -> Dict[str, dict]:
    """Full decode for one tile: per-channel state + active events.

    Returns::

        {
            "s2mm_0": {"state": "idle", "active_events": [...]},
            "s2mm_1": ...,
            "mm2s_0": ...,
            "mm2s_1": ...,
        }
    """
    all_events = decode_dma_events(event_regs)
    result: Dict[str, dict] = {}
    for channel in CHANNEL_ORDER:
        ch_events = all_events[channel]
        state = derive_channel_state(ch_events)
        active = [name for name, flag in ch_events.items() if flag]
        result[channel] = {"state": state, "active_events": active}
    return result


def states_tuple_from_events(
    event_regs: Tuple[int, int, int, int],
) -> Tuple[str, str, str, str]:
    """Return ``(s2mm0_state, s2mm1_state, mm2s0_state, mm2s1_state)``
    suitable for ``_render_dma_grid`` in aieshow."""
    all_events = decode_dma_events(event_regs)
    return tuple(  # type: ignore[return-value]
        derive_channel_state(all_events[ch]) for ch in CHANNEL_ORDER
    )


# ── Summarize (legacy compat) ──────────────────────────────────────────

def summarize_dma_status(reg: int) -> str:
    """Map a raw DMA status register to a state string.

    Status[1:0]: 0=idle, 1=started, 2=done/stalled, 3=error
    """
    code = reg & 0x3
    return DMA_STATES[code]


# ── Fake scan (for testing without hardware) ────────────────────────────

def fake_dma_scan(
    aie_tiles: List[dict],
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    """Return fake DMA status for all tiles.

    Returns dict mapping (col, row) -> (s2mm0, s2mm1, mm2s0, mm2s1)
    where each value is a state string.
    """
    out: Dict[Tuple[int, int], Tuple[str, str, str, str]] = {}
    for t in aie_tiles:
        col, row = int(t["col"]), int(t["row"])
        states: List[str] = []
        for _ in range(4):
            r = random.random()
            if r < 0.5:
                states.append("idle")
            elif r < 0.75:
                states.append("started")
            elif r < 0.95:
                states.append("done")
            else:
                states.append("error")
        out[(col, row)] = (states[0], states[1], states[2], states[3])
    return out
