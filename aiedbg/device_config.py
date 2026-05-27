"""Per-device geometry and register directory registry.

Each entry maps a device name to its grid dimensions (cols x rows) and
an optional ``reg_dir`` that names a subdirectory under ``device/``
containing the JSON register definitions (``aie2ps*.json``).

When ``reg_dir`` is ``None`` the device has no register JSON shipped with
the package (the legacy devices use hardcoded offsets only).
"""

from __future__ import annotations

DEVICE_CONFIGS: dict[str, dict] = {
    "vek280": {"cols": 38, "rows": 11, "reg_dir": None,     "core_status_offset": 0x00032004},
    "vck190": {"cols": 50, "rows": 9,  "reg_dir": None,     "core_status_offset": 0x00032004},
    "vek385": {"cols": 38, "rows": 7,  "reg_dir": "aie2ps", "core_status_offset": 0x00038004},
    "pal":    {"cols": 12, "rows": 7,  "reg_dir": "aie2ps", "core_status_offset": 0x00038004},
}


def get_core_status_offset(device: str) -> int:
    """Return the core_status tile-relative register offset for *device*."""
    return DEVICE_CONFIGS[device]["core_status_offset"]


def extract_device_type_from_board(board_name: str) -> str:
    """Extract device type from board name (e.g., 'vek385-2' -> 'vek385')."""
    if not board_name:
        raise ValueError("Board name cannot be empty")

    # Extract the device type prefix (everything before the first dash)
    device_type = board_name.split('-')[0].lower()

    if device_type not in DEVICE_CONFIGS:
        supported = ", ".join(sorted(DEVICE_CONFIGS.keys()))
        raise ValueError(f"Unsupported device type '{device_type}' from board '{board_name}'. Supported: {supported}")

    return device_type
