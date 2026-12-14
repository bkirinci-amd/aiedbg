"""compute_flow_balance: one shim stream to several cores (multicast vs scatter)."""

from aiedbg.debugui import schedule_view as sv


def _flow(shim_len, core_lens, shim_reps=4):
    entries = [{"tile_col": 1, "tile_row": 0, "repeat_count": shim_reps,
                "channel": 0, "io_direction": "MM2S", "bd_len": shim_len}]
    for i, n in enumerate(core_lens):
        entries.append({"tile_col": 1, "tile_row": 3 + i, "repeat_count": 1,
                        "channel": 1, "io_direction": "S2MM", "bd_len": n})
    return {"flow_index": 0, "direction": "input", "entries": entries}


def test_multicast_each_core_reads_whole_fire_is_balanced():
    # 4x4 GEMM A/B input: switch fans each 4096B fire out to all four cores.
    (fb,) = sv.compute_flow_balance([_flow(4096, [4096] * 4)])
    assert fb["pattern"] == "broadcast"
    assert fb["balanced"] is True
    assert fb["supply_per_round"] == 4096 and fb["demand_per_round"] == 4096


def test_scatter_slices_summing_to_fire_is_balanced():
    (fb,) = sv.compute_flow_balance([_flow(4096, [1024] * 4)])
    assert fb["pattern"] == "scatter"
    assert fb["balanced"] is True
    assert fb["demand_per_round"] == 4096


def test_reads_neither_whole_nor_summing_is_a_mismatch():
    (fb,) = sv.compute_flow_balance([_flow(4096, [2048] * 4)])
    assert fb["pattern"] == "scatter"
    assert fb["balanced"] is False
    assert fb["demand_per_round"] == 8192


def test_gather_unchanged():
    entries = [{"tile_col": 4, "tile_row": 0, "repeat_count": 4, "channel": 0,
                "io_direction": "S2MM", "bd_len": 4096}]
    entries += [{"tile_col": c, "tile_row": 3, "repeat_count": 1, "channel": 0,
                 "io_direction": "MM2S", "bd_len": 4096} for c in range(1, 5)]
    (fb,) = sv.compute_flow_balance([{"flow_index": 5, "direction": "output",
                                      "entries": entries}])
    assert fb["pattern"] == "gather" and fb["balanced"] is True
