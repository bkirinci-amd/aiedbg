"""DMA status register decoding.

Every function here loads its field definitions from the packaged register JSON,
and none of them had a test — so a stale hand-built path to that JSON survived
the move to the src layout and reached users as a NameError from `scan dma`.
These cover each of the four entry points that load a JSON, which is the part a
data-location change breaks.
"""

import pytest

from aiedbg.decode.dma_status import (
    CHANNEL_ORDER,
    decode_aie_channel_status,
    decode_dma_status_register,
    decode_shim_channel_status,
    load_dma_status_fields,
    shim_states_tuple_from_status_regs,
    states_tuple_from_status_regs,
)

TILE_JSON = "aie2pstiledmastatus.json"
SHIM_JSON = "aie2psshimdmastatus.json"


@pytest.mark.parametrize("json_filename", [TILE_JSON, SHIM_JSON])
def test_the_packaged_json_is_findable(json_filename):
    """Resolved through aiedbg.device.regdata, so it works from a wheel too."""
    fields = load_dma_status_fields(json_filename)
    assert set(fields) == set(CHANNEL_ORDER)
    assert all(fields[ch] for ch in CHANNEL_ORDER)


@pytest.mark.parametrize("channel", CHANNEL_ORDER)
def test_decoding_an_aie_channel(channel):
    got = decode_aie_channel_status(channel, 0x0102A001)
    assert got["value"] == 0x0102A001
    assert got["value_hex"] == "0x0102A001"
    assert got["fields"], "no fields decoded"


@pytest.mark.parametrize("channel", CHANNEL_ORDER)
def test_decoding_a_shim_channel(channel):
    got = decode_shim_channel_status(channel, 0x00001234)
    assert got["value_hex"] == "0x00001234"
    assert got["fields"], "no fields decoded"


def test_the_register_name_matches_the_channel():
    assert decode_aie_channel_status("s2mm_0", 0)["register"] == "dma_s2mm_status_0"
    assert decode_aie_channel_status("mm2s_1", 0)["register"] == "dma_mm2s_status_1"


def test_bit_extraction():
    """Status is bits 1:0 by the aie2ps spec, so 2 means running."""
    fields = [{"field_name": "Status", "bits": "1:0"},
              {"field_name": "Cur_BD", "bits": "27:24"}]
    assert decode_dma_status_register(0x0A000002, fields) == \
        {"Status": 2, "Cur_BD": 0xA}


def test_an_all_zero_register_is_idle():
    assert states_tuple_from_status_regs((0, 0, 0, 0)) == ("idle",) * 4
    assert shim_states_tuple_from_status_regs((0, 0, 0, 0)) == ("idle",) * 4


def test_a_running_channel_is_reported_running():
    """Status == 2 on the first channel only, so the tuple has to be positional
    rather than all-or-nothing."""
    states = states_tuple_from_status_regs((2, 0, 0, 0))
    assert states[0] == "running"
    assert states[1:] == ("idle", "idle", "idle")


def test_states_are_returned_for_every_channel():
    for fn in (states_tuple_from_status_regs, shim_states_tuple_from_status_regs):
        states = fn((2, 1, 0, 2))
        assert len(states) == len(CHANNEL_ORDER)
        assert all(isinstance(s, str) and s for s in states)


def test_an_unknown_channel_is_rejected():
    with pytest.raises(ValueError):
        decode_aie_channel_status("not_a_channel", 0)
