"""Compatibility shim: re-export full CLI and a small test helper.

The real implementation lives in :mod:`aiedbg.__main__` (``python -m aiedbg`` / ``aiedbg`` console script).
The Batch-1 stub that only implemented ``tile list`` was removed — it broke ``scan cores``, ``reg``, and ``mem``.
"""

from __future__ import annotations

from aie_debugger.__main__ import main

__all__ = ["main", "handle_tile_list"]


def handle_tile_list(args: dict) -> dict:
    """Test helper only: fake tile list when ``target`` starts with ``test://``.

    Used by ``tests/test_cli.py``. Production code uses ``aiedbg tile list`` with
    ``--host`` / ``--target`` / ``AIEDBG_TARGET``.
    """
    from aie_debugger.tile_map import enumerate_tiles

    target = args.get("target", "")
    if not str(target).startswith("test://"):
        raise ValueError("handle_tile_list is for unit tests with target=test://...")
    device_info = {"num_rows": 8, "num_cols": 10, "backend_id": "test"}
    tiles = enumerate_tiles(device_info["num_cols"], device_info["num_rows"])
    return {
        "command": "tile list",
        "backend": "baremetal",
        "device": device_info,
        "tiles": [
            {"col": t["col"], "row": t["row"], "kind": t["kind"]} for t in tiles
        ],
    }
