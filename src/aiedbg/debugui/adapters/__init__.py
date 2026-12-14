"""Producer adapters for the AIE debug UI.

The debug UI consumes build artifacts from two producer repositories:

* ``aiehlc``        — the AIE high-level compiler (tilinglinalg + raw-XAie flows)
* ``aiebaremetal`` — the baremetal / aiecompiler ``Work/`` flow

A producer launches the daemon (AIEHLC from its in-tree ``tool/aiegdb``) with
cwd set to its own repo root and ``$AIEDBG_PRODUCER_ROOT`` exported. These
adapter modules are the single home for producer-specific
knowledge: which environment names carry the producer root, which artifact
files make up a servable bundle, and which markers gate sim/hw capability.

The heavy detection/serving logic still lives in ``schedule_debug_server`` and
resolves producer artifacts by walking up from each app path (so multi-app
roots like ``--app-root ../aiebaremetal/example`` keep working regardless of
where the daemon lives). What lives here is the contract, kept small and import
-light so it can be referenced without pulling in the daemon.
"""

import os

#: Environment variables, in priority order, that name the producer repo root.
PRODUCER_ROOT_ENV = ("AIEDBG_PRODUCER_ROOT", "AIEHLC_ROOT", "AIEHLC_DIR")


def producer_root():
    """Root of the producer repo whose build output the daemon serves.

    Honors :data:`PRODUCER_ROOT_ENV` first, then falls back to the current
    working directory (the launch hooks run the daemon from the producer repo
    root). This is the single resolver the daemon and adapters share so the two
    can never disagree.
    """
    for var in PRODUCER_ROOT_ENV:
        val = os.environ.get(var, "").strip()
        if val:
            return os.path.abspath(val)
    return os.getcwd()
