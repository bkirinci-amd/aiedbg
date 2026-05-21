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

# Channel states (Status[1:0]: 00=IDLE, 01=STARTING, 10=RUNNING)
DMA_STATES = ("idle", "starting", "running")

# Memory module event_status register offsets (4 regs × 32 bits = events 0–127)
MEM_EVENT_STATUS_OFFSETS = (0x00014200, 0x00014204, 0x00014208, 0x0001420C)

# DMA status register offsets per channel (AIE tile memory module)
# Order: s2mm_0, s2mm_1, mm2s_0, mm2s_1
DMA_STATUS_OFFSETS = (0x0001DF00, 0x0001DF04, 0x0001DF10, 0x0001DF14)

# DMA status register offsets per channel (Shim tile NOC module)
SHIM_DMA_STATUS_OFFSETS = (0x00009320, 0x00009324, 0x00009328, 0x0000932C)

# Register name per channel index (matches offset tuple order)
_DMA_STATUS_REG_NAMES = (
    "dma_s2mm_status_0", "dma_s2mm_status_1",
    "dma_mm2s_status_0", "dma_mm2s_status_1",
)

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

# ── Shim tile constants ──────────────────────────────────────────────────

# Shim tile PL module event_status register offsets
SHIM_EVENT_STATUS_OFFSETS = (0x00034200, 0x00034204, 0x00034208, 0x0003420C)

# Shim DMA event IDs per channel, from shimtile_events.json
_SHIM_DMA_EVENTS: Dict[str, Dict[str, int]] = {
    "s2mm_0": {
        "DMA_S2MM_0_START_TASK":          14,
        "DMA_S2MM_0_FINISHED_TASK":       18,
        "DMA_S2MM_0_STALLED_LOCK":        22,
        "DMA_S2MM_0_STREAM_STARVATION":   26,
        "DMA_S2MM_0_MEMORY_BACKPRESSURE": 30,
    },
    "s2mm_1": {
        "DMA_S2MM_1_START_TASK":          15,
        "DMA_S2MM_1_FINISHED_TASK":       19,
        "DMA_S2MM_1_STALLED_LOCK":        23,
        "DMA_S2MM_1_STREAM_STARVATION":   27,
        "DMA_S2MM_1_MEMORY_BACKPRESSURE": 31,
    },
    "mm2s_0": {
        "DMA_MM2S_0_START_TASK":          16,
        "DMA_MM2S_0_FINISHED_TASK":       20,
        "DMA_MM2S_0_STALLED_LOCK":        24,
        "DMA_MM2S_0_STREAM_BACKPRESSURE": 28,
        "DMA_MM2S_0_MEMORY_STARVATION":   32,
    },
    "mm2s_1": {
        "DMA_MM2S_1_START_TASK":          17,
        "DMA_MM2S_1_FINISHED_TASK":       21,
        "DMA_MM2S_1_STALLED_LOCK":        25,
        "DMA_MM2S_1_STREAM_BACKPRESSURE": 29,
        "DMA_MM2S_1_MEMORY_STARVATION":   33,
    },
}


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

    Status[1:0]: 00=IDLE, 01=STARTING, 10=RUNNING
    """
    code = reg & 0x3
    if code < len(DMA_STATES):
        return DMA_STATES[code]
    return "idle"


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


# ── Shim tile DMA decoding ───────────────────────────────────────────────

# Shim channel states (Status[1:0]: 00=IDLE, 01=STARTING, 10=RUNNING)
SHIM_DMA_STATES = ("idle", "starting", "running")


def decode_shim_dma_events(
    event_regs: Tuple[int, int, int, int],
) -> Dict[str, Dict[str, bool]]:
    """Decode 4 PL event_status registers into per-channel shim DMA event flags."""
    result: Dict[str, Dict[str, bool]] = {}
    for channel in CHANNEL_ORDER:
        events = _SHIM_DMA_EVENTS[channel]
        result[channel] = {
            name: _event_active(eid, event_regs)
            for name, eid in events.items()
        }
    return result


def derive_shim_channel_state(events: Dict[str, bool]) -> str:
    """Derive shim channel state from event flags.

    Priority: stalled_lock/starvation/backpressure > done(FINISHED_TASK) > started > idle.
    No error event exists in shim tiles — stall events map to "stalled" state.
    """
    for name, active in events.items():
        if active and ("STALLED" in name or "STARVATION" in name or "BACKPRESSURE" in name):
            return "stalled"
    for name, active in events.items():
        if active and "FINISHED_TASK" in name:
            return "done"
    for name, active in events.items():
        if active and "START_TASK" in name:
            return "started"
    return "idle"


def decode_shim_tile_dma(
    event_regs: Tuple[int, int, int, int],
) -> Dict[str, dict]:
    """Full decode for one shim tile: per-channel state + active events."""
    all_events = decode_shim_dma_events(event_regs)
    result: Dict[str, dict] = {}
    for channel in CHANNEL_ORDER:
        ch_events = all_events[channel]
        state = derive_shim_channel_state(ch_events)
        active = [name for name, flag in ch_events.items() if flag]
        result[channel] = {"state": state, "active_events": active}
    return result


def shim_states_tuple_from_events(
    event_regs: Tuple[int, int, int, int],
) -> Tuple[str, str, str, str]:
    """Return ``(s2mm0_state, s2mm1_state, mm2s0_state, mm2s1_state)``
    for a shim tile, suitable for ``_render_dma_grid`` in aieshow."""
    all_events = decode_shim_dma_events(event_regs)
    return tuple(  # type: ignore[return-value]
        derive_shim_channel_state(all_events[ch]) for ch in CHANNEL_ORDER
    )


# ── DMA status register decoding ──────────────────────────────────────


@lru_cache(maxsize=4)
def load_dma_status_fields(json_filename: str) -> Dict[str, List[dict]]:
    """Load DMA status field definitions from a JSON spec file.

    Returns ``{channel_name: [field_defs, ...], ...}`` where each channel_name
    is one of ``CHANNEL_ORDER`` and field_defs come from the JSON registers list.
    """
    path = _DEVICE_ROOT / "aie2ps" / json_filename
    with open(path) as f:
        data = json.load(f)
    # Map register index (0–3) → channel name
    result: Dict[str, List[dict]] = {}
    for idx, reg_def in enumerate(data["registers"]):
        channel = CHANNEL_ORDER[idx]
        result[channel] = reg_def["fields"]
    return result


def _extract_bits(value: int, bit_spec: str) -> int:
    """Extract field value from a register given a bit spec like ``"27:24"`` or ``"19"``."""
    if ":" in bit_spec:
        hi_s, lo_s = bit_spec.split(":")
        hi, lo = int(hi_s), int(lo_s)
    else:
        hi = lo = int(bit_spec)
    mask = (1 << (hi - lo + 1)) - 1
    return (value >> lo) & mask


def decode_dma_status_register(value: int, fields: List[dict]) -> Dict[str, int]:
    """Decode a single DMA status register value using its field definitions.

    Returns ``{field_name: extracted_int, ...}``.
    """
    result: Dict[str, int] = {}
    for f in fields:
        result[f["field_name"]] = _extract_bits(value, f["bits"])
    return result


def decode_aie_channel_status(channel: str, value: int) -> dict:
    """Decode one AIE tile DMA channel status register.

    Returns dict with ``register``, ``value``, ``value_hex``, ``fields``.
    """
    all_fields = load_dma_status_fields("aie2pstiledmastatus.json")
    ch_idx = CHANNEL_ORDER.index(channel)
    fields = all_fields[channel]
    return {
        "register": _DMA_STATUS_REG_NAMES[ch_idx],
        "value": value,
        "value_hex": f"0x{value:08X}",
        "fields": decode_dma_status_register(value, fields),
    }


def decode_shim_channel_status(channel: str, value: int) -> dict:
    """Decode one shim tile DMA channel status register.

    Returns dict with ``register``, ``value``, ``value_hex``, ``fields``.
    """
    all_fields = load_dma_status_fields("aie2psshimdmastatus.json")
    ch_idx = CHANNEL_ORDER.index(channel)
    fields = all_fields[channel]
    return {
        "register": _DMA_STATUS_REG_NAMES[ch_idx],
        "value": value,
        "value_hex": f"0x{value:08X}",
        "fields": decode_dma_status_register(value, fields),
    }


def fake_shim_dma_scan(
    shim_tiles: List[dict],
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    """Return fake shim DMA status for all shim tiles."""
    out: Dict[Tuple[int, int], Tuple[str, str, str, str]] = {}
    for t in shim_tiles:
        col, row = int(t["col"]), int(t["row"])
        states: List[str] = []
        for _ in range(4):
            r = random.random()
            if r < 0.5:
                states.append("idle")
            elif r < 0.75:
                states.append("started")
            elif r < 0.90:
                states.append("done")
            else:
                states.append("stalled")
        out[(col, row)] = (states[0], states[1], states[2], states[3])
    return out


# ── DMA status register → state derivation (for aieshow dmastatus) ────


def derive_status_reg_state(fields: Dict[str, int]) -> str:
    """Derive a state string from decoded DMA status register fields.

    Priority: error > stalled > running > starting > idle.
    """
    # Check error bits
    for name, val in fields.items():
        if val and (name.startswith("Error_") or name.startswith("AXI_MM_")):
            return "error"
    # Check stall bits
    for name, val in fields.items():
        if val and name.startswith("Stalled_"):
            return "stalled"
    # Check Status field (00=idle, 01=starting, 10=running)
    status = fields.get("Status", 0)
    if status == 2:
        return "running"
    if status == 1:
        return "starting"
    return "idle"


def states_tuple_from_status_regs(
    status_regs: Tuple[int, int, int, int],
) -> Tuple[str, str, str, str]:
    """Return ``(s2mm0_state, s2mm1_state, mm2s0_state, mm2s1_state)``
    derived from 4 DMA status register values (AIE tile)."""
    all_fields = load_dma_status_fields("aie2pstiledmastatus.json")
    result: List[str] = []
    for ch in CHANNEL_ORDER:
        ch_fields = all_fields[ch]
        decoded = decode_dma_status_register(status_regs[CHANNEL_ORDER.index(ch)], ch_fields)
        result.append(derive_status_reg_state(decoded))
    return (result[0], result[1], result[2], result[3])


def shim_states_tuple_from_status_regs(
    status_regs: Tuple[int, int, int, int],
) -> Tuple[str, str, str, str]:
    """Return ``(s2mm0_state, s2mm1_state, mm2s0_state, mm2s1_state)``
    derived from 4 shim DMA status register values."""
    all_fields = load_dma_status_fields("aie2psshimdmastatus.json")
    result: List[str] = []
    for ch in CHANNEL_ORDER:
        ch_fields = all_fields[ch]
        decoded = decode_dma_status_register(status_regs[CHANNEL_ORDER.index(ch)], ch_fields)
        result.append(derive_status_reg_state(decoded))
    return (result[0], result[1], result[2], result[3])


def fake_dmastatus_scan(
    aie_tiles: List[dict],
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    """Return fake DMA status-register states for all AIE tiles."""
    _STATES = ("idle", "starting", "running", "error", "stalled")
    out: Dict[Tuple[int, int], Tuple[str, str, str, str]] = {}
    for t in aie_tiles:
        col, row = int(t["col"]), int(t["row"])
        states: List[str] = []
        for _ in range(4):
            r = random.random()
            if r < 0.5:
                states.append("idle")
            elif r < 0.7:
                states.append("running")
            elif r < 0.85:
                states.append("starting")
            elif r < 0.95:
                states.append("stalled")
            else:
                states.append("error")
        out[(col, row)] = (states[0], states[1], states[2], states[3])
    return out


def fake_shim_dmastatus_scan(
    shim_tiles: List[dict],
) -> Dict[Tuple[int, int], Tuple[str, str, str, str]]:
    """Return fake shim DMA status-register states for all shim tiles."""
    out: Dict[Tuple[int, int], Tuple[str, str, str, str]] = {}
    for t in shim_tiles:
        col, row = int(t["col"]), int(t["row"])
        states: List[str] = []
        for _ in range(4):
            r = random.random()
            if r < 0.5:
                states.append("idle")
            elif r < 0.7:
                states.append("running")
            elif r < 0.85:
                states.append("starting")
            elif r < 0.95:
                states.append("stalled")
            else:
                states.append("error")
        out[(col, row)] = (states[0], states[1], states[2], states[3])
    return out
