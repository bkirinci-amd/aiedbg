"""VEK280 AIEML tile row → kind (shim / memtile / aie) for ``tile list`` and ``scan cores``.

Purpose: Label each (col, row) for device geometry from GET_DEVICE_INFO.

Usage: ``enumerate_tiles`` / ``aie_tiles_only`` from ``aiedbg/__main__.py``.

Matches default row layout assumptions in ``xaie_hw_config.h`` (shim row 0, mem rows 1–2, AIE from 3).
"""

from __future__ import annotations

# xaie_hw_config.h: SHIM 0, MEM rows 1–2, AIE rows 3–10 (8 rows)
SHIM_ROW = 0
MEM_TILE_ROWS = frozenset((1, 2))
AIE_ROW_MIN = 3


def tile_kind_for_row(row: int) -> str:
    """Return kind string: shim | memtile | aie | unknown."""
    if row == SHIM_ROW:
        return "shim"
    if row in MEM_TILE_ROWS:
        return "memtile"
    if row >= AIE_ROW_MIN:
        return "aie"
    return "unknown"


def enumerate_tiles(num_cols: int, num_rows: int) -> list[dict[str, int | str]]:
    """Row-major: (row, col) iteration; each tile dict has col, row, kind."""
    out: list[dict[str, int | str]] = []
    for row in range(num_rows):
        kind = tile_kind_for_row(row)
        for col in range(num_cols):
            out.append({"col": col, "row": row, "kind": kind})
    return out


def aie_tiles_only(num_cols: int, num_rows: int) -> list[dict[str, int | str]]:
    """Tiles with kind aie (for scan cores)."""
    return [t for t in enumerate_tiles(num_cols, num_rows) if t["kind"] == "aie"]
