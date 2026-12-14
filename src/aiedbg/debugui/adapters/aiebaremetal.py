"""aiebaremetal producer contract for the debug UI.

aiebaremetal builds an aiecompiler ``Work/`` tree per example; the canonical
``work2provenance`` converter turns it into the same ``worklocal`` bundle the
AIEHLC flow produces, which the daemon then serves. Sim and hardware runners
live in the aiebaremetal checkout and are discovered by walking up from each
example's app path (so they resolve regardless of where the daemon runs).
"""

import os

#: aiecompiler output tree that ``work2provenance`` converts into a bundle.
WORK_DIRNAME = "Work"

#: IPC simulator preconditions — both are runsim_ipc.sh's own first/last checks,
#: so detection can never advertise a sim that dies on launch.
IPC_SIM_MARKERS = (
    os.path.join("ipc", "build_sim.env"),
    os.path.join("Work", "ps", "c_rts", "systemC"),
)

#: IPC simulator launcher, found by walking up from the example dir.
SIM_RUNNER_RELPATH = os.path.join("script", "runsim_ipc.sh")

#: Hardware run inputs / runner, relative to the example dir and checkout.
HW_BOOT_BIN_RELPATH = os.path.join("build", "vek385.BIN")
HW_RUNNER_RELPATH = os.path.join("src", "tool", "test", "runhw_vek385.py")


def has_ipc_sim(example_dir):
    """True if ``example_dir`` satisfies both IPC-sim preconditions."""
    env = os.path.isfile(os.path.join(example_dir, IPC_SIM_MARKERS[0]))
    systemc = os.path.isdir(os.path.join(example_dir, IPC_SIM_MARKERS[1]))
    return env and systemc


def has_hw_boot(example_dir):
    """True if the example has a built ``build/vek385.BIN`` for a board run."""
    return os.path.isfile(os.path.join(example_dir, HW_BOOT_BIN_RELPATH))
