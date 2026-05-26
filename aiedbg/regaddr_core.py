"""Core register address lookup functionality adapted from regaddr.py."""

import json
import os
import glob
import difflib
from functools import lru_cache
from typing import Dict, List, Tuple, Optional

# Get data directory relative to this file
DATA_DIR = os.path.join(os.path.dirname(__file__), "regaddr_data")

@lru_cache(maxsize=1)
def load_register_data() -> Tuple[Dict[str, List[str]], List[Tuple[str, str, str, int]]]:
    """Load all aie2ps*.json files.

    Returns:
        tile_type_map: {"tile": [module_names], "shim": [...], "mem": [...]}
        registry: [(tile_type, module_name, register_name, address), ...]
    """
    tile_type_map = {}
    registry = []

    for path in sorted(glob.glob(os.path.join(DATA_DIR, "aie2ps*.json"))):
        filename = os.path.basename(path)
        # Extract tile type from filename: aie2ps<TYPE>.json -> TYPE
        tile_type = filename.replace("aie2ps", "").replace(".json", "")

        with open(path) as f:
            data = json.load(f)

        module_names = []
        for module in data["modules"]:
            mod_name = module["module_name"]
            module_names.append(mod_name)

            for register in module["registers"]:
                reg_name = register["register_name"]
                # Convert hex address string to int
                address = int(register["register_address"], 16)
                registry.append((tile_type, mod_name, reg_name, address))

        tile_type_map[tile_type] = module_names

    return tile_type_map, registry


def find_register_matches(scope_query: str, register_query: str, max_results: int = 20) -> List[Tuple[str, str, str, int, float]]:
    """Find fuzzy matches for register names.

    Args:
        scope_query: Tile type ("tile", "shim", "mem") or module name
        register_query: Register name to search for
        max_results: Maximum number of results to return

    Returns:
        List of (tile_type, module_name, register_name, address, score) tuples
    """
    tile_map, registry = load_register_data()

    # Determine target tile types
    target_tile_types = []
    if scope_query in tile_map:
        target_tile_types = [scope_query]
    else:
        # Search for scope_query as module name across all tile types
        for tile_type, modules in tile_map.items():
            if any(scope_query.lower() in mod.lower() for mod in modules):
                target_tile_types.append(tile_type)

    if not target_tile_types:
        target_tile_types = list(tile_map.keys())  # Search all if no match

    # Find register matches
    candidates = []
    for tile_type, module_name, register_name, address in registry:
        if tile_type not in target_tile_types:
            continue

        # Score the register name match
        score = difflib.SequenceMatcher(None, register_query.lower(), register_name.lower()).ratio()
        if score > 0.5:  # Minimum threshold for meaningful matches
            candidates.append((tile_type, module_name, register_name, address, score))

    # Sort by score (descending) and limit results
    candidates.sort(key=lambda x: x[4], reverse=True)
    return candidates[:max_results]


def get_tile_type(row: int) -> str:
    """Determine tile type from row number.

    Args:
        row: Tile row (0-based)

    Returns:
        Tile type: "shim", "mem", or "tile"
    """
    if row == 0:
        return "shim"
    elif row in (1, 2):
        return "mem"
    else:
        return "tile"


def get_tile_register_address(col: int, row: int, register_query: str) -> Optional[Dict]:
    """Get the best matching register address for a tile.

    Args:
        col: Tile column
        row: Tile row
        register_query: Register name to search for

    Returns:
        Dict with register info or None if no match found
        {
            "tile_offset": int,
            "module_name": str,
            "register_name": str,
            "tile_type": str,
            "score": float
        }
    """
    tile_type = get_tile_type(row)
    matches = find_register_matches(tile_type, register_query, max_results=1)

    if not matches:
        return None

    tile_type, module_name, register_name, address, score = matches[0]

    return {
        "tile_offset": address,
        "module_name": module_name,
        "register_name": register_name,
        "tile_type": tile_type,
        "score": score
    }