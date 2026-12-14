"""Locate the register/event JSON that ships with the package.

Every consumer of the register definitions goes through here. The canonical
runtime copy lives inside the package so installed wheels can resolve it. A
legacy top-level mirror may also exist in a source checkout, but runtime code
must not load from it.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


@lru_cache(maxsize=1)
def _root() -> Path:
    """Directory holding the per-generation register JSON subdirectories."""
    try:
        from importlib.resources import files
    except ImportError:  # Python 3.8
        return Path(__file__).resolve().parent / "data"
    # aiedbg ships as a plain directory (no zip import), so the traversable is
    # always a real filesystem path and callers can use pathlib/glob on it.
    return Path(str(files("aiedbg.device") / "data"))


def data_dir(reg_dir: str, *, require: bool = True) -> Path:
    """Return the JSON directory for a register generation, e.g. ``"aie2ps"``.

    Pass ``require=False`` to get the path without asserting it exists, for
    callers that resolve it at import time and degrade to an empty result later.
    """
    path = _root() / reg_dir
    if require and not path.is_dir():
        raise FileNotFoundError(
            f"register definitions for {reg_dir!r} are missing from the "
            f"installed package (looked in {path})"
        )
    return path


def load_json(reg_dir: str, filename: str) -> Any:
    """Parse one JSON file from a register generation's directory."""
    with open(data_dir(reg_dir) / filename) as f:
        return json.load(f)
