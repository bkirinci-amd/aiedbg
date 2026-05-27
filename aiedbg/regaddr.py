"""Register address lookup for devices with JSON register definitions.

Fuzzy-matches module and register names from ``aie2ps*.json`` files stored
under ``device/<reg_dir>/``.

The public API accepts a *device* name (e.g. ``"pal"``) which is resolved
via :data:`aiedbg.device_config.DEVICE_CONFIGS` to locate the JSON directory.

Usage::

    from aiedbg.regaddr import addr, reg, faddr

    addr("pal", "shim", "dmabd90")
    reg("pal", "core", "corestatus")
    faddr("pal", 0, 3, "corestatus")
"""

from __future__ import annotations

import difflib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from aiedbg.device_config import DEVICE_CONFIGS

# Root of the ``device/`` tree shipped alongside the package.
_DEVICE_ROOT = Path(__file__).resolve().parent.parent / "device"


# ── Data loading ─────────────────────────────────────────────────────────────

def _json_dir_for_device(device: str) -> Path:
    """Return the directory containing register JSON for *device*."""
    cfg = DEVICE_CONFIGS.get(device)
    if cfg is None:
        raise ValueError(f"unknown device {device!r}")
    reg_dir = cfg.get("reg_dir")
    if reg_dir is None:
        raise ValueError(
            f"device {device!r} has no register definitions (reg_dir is None)"
        )
    return _DEVICE_ROOT / reg_dir


@lru_cache(maxsize=8)
def _load_all_json(json_dir: str) -> tuple[dict[str, list[str]], list[tuple[str, str, str, str]]]:
    """Load all ``aie2ps*.json`` files from *json_dir*.

    Returns:
        tile_type_map: ``{"tile": [module_names], "shim": [...], "mem": [...]}``
        registry: ``[(tile_type, module_name, register_name, address_hex), ...]``
    """
    tile_type_map: dict[str, list[str]] = {}
    registry: list[tuple[str, str, str, str]] = []

    import glob as _glob

    for path in sorted(_glob.glob(os.path.join(json_dir, "aie2ps*.json"))):
        filename = os.path.basename(path)
        # Skip event files and DMA status files - they have different structure
        if "events" in filename or "dmastatus" in filename:
            continue
        # aie2ps<TYPE>.json -> TYPE   e.g. aie2pstile.json -> tile
        tile_type = filename.replace("aie2ps", "").replace(".json", "")

        with open(path) as f:
            data = json.load(f)

        module_names: list[str] = []
        for module in data["modules"]:
            mod_name: str = module["module_name"]
            module_names.append(mod_name)
            for r in module["registers"]:
                registry.append((
                    tile_type,
                    mod_name,
                    r["register_name"],
                    r["register_address"],
                ))

        tile_type_map[tile_type] = module_names

    return tile_type_map, registry


def load_registers(device: str) -> tuple[dict[str, list[str]], list[tuple[str, str, str, str]]]:
    """Public wrapper: load register data for *device*."""
    json_dir = _json_dir_for_device(device)
    return _load_all_json(str(json_dir))


# ── Normalization ────────────────────────────────────────────────────────────

def _normalize(s: str) -> str:
    return s.lower().replace("_", "")


# ── Scope matching ───────────────────────────────────────────────────────────

def _match_scope(
    query: str,
    tile_type_map: dict[str, list[str]],
) -> list[tuple[str, str]]:
    """Resolve *query* to ``[(tile_type, module_name), ...]``."""
    nq = _normalize(query)

    # 1) Exact tile-type match
    for tt in tile_type_map:
        if _normalize(tt) == nq:
            return [(tt, m) for m in tile_type_map[tt]]

    # 2) Module-name substring match
    matched_tt: set[str] = set()
    for tt, modules in tile_type_map.items():
        for mod in modules:
            if nq in _normalize(mod):
                matched_tt.add(tt)
    if matched_tt:
        return [(tt, m) for tt in matched_tt for m in tile_type_map[tt]]

    # 3) Fuzzy fallback
    best_score = 0.0
    best: list[tuple[str, str]] = []

    for tt in tile_type_map:
        score = difflib.SequenceMatcher(None, nq, _normalize(tt)).ratio()
        if score > best_score:
            best_score = score
            best = [(tt, m) for m in tile_type_map[tt]]
        elif score == best_score and score > 0:
            best.extend([(tt, m) for m in tile_type_map[tt]])

    for tt, modules in tile_type_map.items():
        for mod in modules:
            score = difflib.SequenceMatcher(None, nq, _normalize(mod)).ratio()
            if score > best_score:
                best_score = score
                best = [(tt, mod)]
            elif score == best_score and score > 0:
                best.append((tt, mod))

    if best and best_score > 0.3:
        return best

    # Fallback: everything
    return [(tt, m) for tt, modules in tile_type_map.items() for m in modules]


# ── Register matching ────────────────────────────────────────────────────────

def _match_register(
    query: str,
    candidates: list[tuple[str, str]],
) -> list[tuple[str, str, float]]:
    """Match *query* against ``(reg_name, address)`` pairs.

    Returns ``[(register_name, address, score), ...]`` sorted by score desc.
    """
    nq = _normalize(query)
    results: list[tuple[str, str, float]] = []

    # 1) Exact
    for reg_name, address in candidates:
        if _normalize(reg_name) == nq:
            results.append((reg_name, address, 1.0))
    if results:
        return results

    # 2) Substring
    for reg_name, address in candidates:
        nr = _normalize(reg_name)
        if nq in nr or nr in nq:
            score = len(nq) / max(len(nr), len(nq)) if nq in nr else len(nr) / max(len(nr), len(nq))
            results.append((reg_name, address, round(0.8 + 0.2 * score, 4)))
    if results:
        results.sort(key=lambda x: (-x[2], x[0]))
        return results

    # 3) Fuzzy
    for reg_name, address in candidates:
        score = difflib.SequenceMatcher(None, nq, _normalize(reg_name)).ratio()
        if score > 0.4:
            results.append((reg_name, address, round(score, 4)))

    results.sort(key=lambda x: (-x[2], x[0]))
    return results[:10]


# ── Public API ───────────────────────────────────────────────────────────────

def addr(device: str, scope_query: str, register_query: str) -> dict[str, Any] | None:
    """Best-match register address lookup.

    Returns a dict with ``module``, ``register``, ``offset``, ``score``
    or ``None`` if nothing matched.
    """
    tile_type_map, registry = load_registers(device)

    scope_matches = _match_scope(scope_query, tile_type_map)
    matched_modules = {m for _, m in scope_matches}

    # Collect candidates per module
    cands: dict[str, list[tuple[str, str]]] = {}
    for _tt, mod_name, reg_name, reg_addr in registry:
        if mod_name in matched_modules:
            cands.setdefault(mod_name, []).append((reg_name, reg_addr))

    all_results: list[tuple[str, str, str, float]] = []
    for mod_name in sorted(cands):
        for reg_name, reg_addr, score in _match_register(register_query, cands[mod_name]):
            all_results.append((mod_name, reg_name, reg_addr, score))

    if not all_results:
        return None

    all_results.sort(key=lambda x: (-x[3], x[0], x[1]))
    best = all_results[0]
    return {
        "module": best[0],
        "register": best[1],
        "offset": best[2],
        "score": best[3],
        "all_matches": [
            {"module": m, "register": r, "offset": a, "score": s}
            for m, r, a, s in all_results
        ],
    }


def reg(device: str, scope_query: str, register_query: str) -> list[dict[str, str]]:
    """List registers matching a substring within a scope.

    Returns list of ``{"module", "register", "offset"}`` dicts.
    """
    tile_type_map, registry = load_registers(device)
    nq = _normalize(register_query)

    scope_matches = _match_scope(scope_query, tile_type_map)
    matched_modules = {m for _, m in scope_matches}

    results: list[dict[str, str]] = []
    for _tt, mod_name, reg_name, reg_addr in registry:
        if mod_name in matched_modules and nq in _normalize(reg_name):
            results.append({"module": mod_name, "register": reg_name, "offset": reg_addr})

    return results


def row_to_tile_type(row: int) -> str:
    """Map row number to tile type: 0 → shim, 1-2 → mem, 3+ → tile."""
    if row == 0:
        return "shim"
    elif row <= 2:
        return "mem"
    else:
        return "tile"


_BASE_ADDR = 0x20000000000


def faddr(device: str, col: int, row: int, register_query: str) -> dict[str, Any] | None:
    """Full MMIO address for a register in a specific tile.

    Auto-determines tile type from *row*, fuzzy-matches *register_query*,
    and computes ``0x20000000000 + (col << 25) + (row << 20) + offset``.

    Returns dict with ``module``, ``register``, ``offset``, ``full_addr``,
    ``full_addr_hex`` or ``None``.
    """
    tile_type = row_to_tile_type(row)
    tile_base = _BASE_ADDR + (col << 25) + (row << 20)

    result = addr(device, tile_type, register_query)
    if result is None:
        return None

    offset_int = int(result["offset"], 16)
    full = tile_base + offset_int
    return {
        "module": result["module"],
        "register": result["register"],
        "offset": result["offset"],
        "full_addr": full,
        "full_addr_hex": f"0x{full:011X}",
        "tile_type": tile_type,
        "col": col,
        "row": row,
    }
