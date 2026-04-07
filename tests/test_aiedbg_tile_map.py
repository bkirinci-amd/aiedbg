"""Unit tests for aiedbg tile_map (no hardware)."""

from aiedbg.tile_map import enumerate_tiles, tile_kind_for_row


def test_tile_kind_rows():
    assert tile_kind_for_row(0) == "shim"
    assert tile_kind_for_row(1) == "memtile"
    assert tile_kind_for_row(2) == "memtile"
    assert tile_kind_for_row(3) == "aie"
    assert tile_kind_for_row(10) == "aie"


def test_enumerate_38x11():
    tiles = enumerate_tiles(38, 11)
    assert len(tiles) == 38 * 11
    assert tiles[0] == {"col": 0, "row": 0, "kind": "shim"}
    # first AIE row 3 col 0
    t03 = next(t for t in tiles if t["row"] == 3 and t["col"] == 0)
    assert t03["kind"] == "aie"
