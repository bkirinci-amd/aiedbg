"""AIEHLC producer contract for the debug UI.

Two AIEHLC flows produce a servable ``worklocal`` bundle:

* tilinglinalg — MLIR provenance passes emit the JSON maps directly
* raw-XAie     — ``xaiehost2provenance.py`` reconstructs them from ``host.cc``

The daemon discovers and serves these bundles; this module only names the
contract so the pieces are documented in one importable place.
"""

import os

#: Bundle files a tilinglinalg/raw-XAie ``worklocal/`` may contain. The daemon
#: degrades gracefully when optional ones are absent.
BUNDLE_FILES = {
    "dfscheduleprovenancemap.json": "per-tile DMA/BD + flow_summary (required)",
    "dmaphopprovenacemap.json": "end-to-end comm paths (note the historical typo)",
    "routingprovenancemap.json": "stream-switch routing groups (absent for raw-XAie)",
    "routingresourcemap.json": "tiling-only; consumed by AIEHLC's build step",
    "host.cc": "generated host program (line-attribution source)",
    "kernel.cc": "generated kernel program",
    "routing.cc": "generated routing program",
    "app_source.txt": "original --runtime-source-file path, written by aiehlc.sh",
    "schedule_view.json": "UI data model (written by schedule_view.py)",
    "host_schedule.html": "static schedule page (written by schedule_view.py)",
}

#: Simulator marker: aiehlc.sh --platform sim drops this beside the build.
SIM_CONFIG = "sim_config.sh"

SIM_DBG_DIR = "dbg"
SIM_DBG_SOCKET_SUFFIX = ".sock.dbg"
SIM_DBG_INFO = "dbg_info.json"

#: The aiehlc simulator launcher, relative to the producer root.
SIM_RUNNER_RELPATH = os.path.join("script", "runsim.sh")


SIM_RUNNER_ARGS = ()

SIM_RUNNER_ARGS_ENV = "AIEDBG_AIEHLC_SIM_ARGS"


def sim_runner(producer_root):
    """Absolute path to AIEHLC's ``script/runsim.sh`` under ``producer_root``."""
    return os.path.join(producer_root, SIM_RUNNER_RELPATH)


def sim_runner_args():
    """Extra ``runsim.sh`` flags for a UI-launched aiesim run."""
    override = os.environ.get(SIM_RUNNER_ARGS_ENV)
    if override is not None:
        return override.split()
    return list(SIM_RUNNER_ARGS)


def has_sim_config(bundle_or_parent):
    """True if a ``sim_config.sh`` sits in this dir (bundle or its parent)."""
    return os.path.isfile(os.path.join(bundle_or_parent, SIM_CONFIG))
