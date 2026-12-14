"""Make this directory's entry points runnable as plain scripts, not just modules.

Every entry point in aiedbg supports two invocations:

    python3 -m aiedbg.debugui.schedule_debug_server ...   # or the console script
    python3 /path/to/src/aiedbg/debugui/schedule_debug_server.py ...

The second one is why this file exists. Run as a script, Python puts the
*script's own directory* on ``sys.path`` rather than the package root, so
``import aiedbg`` fails even when the checkout is right there. Importing this
module adds the package root, after which the ordinary absolute imports resolve.

Entry points guard it so it only happens in script mode::

    if not __package__:
        import _bootstrap  # noqa: F401

That bare name resolves precisely because script mode put this directory on
``sys.path`` — the same quirk that makes the shim necessary makes it reachable.
Imported as part of the package, ``__package__`` is set and this never runs.

An identical copy lives in every package directory that has script-runnable
entry points, because the bare import above can only find a file sitting beside
the script. ``tests/test_script_mode.py`` asserts the copies stay identical.

The root is found by walking up for the directory containing ``aiedbg``, rather
than counting ``..`` levels, so moving the package (as the src/ migration did)
cannot silently break it.
"""

import os
import sys


def package_root(start=None):
    """Directory containing the ``aiedbg`` package, or None if not found."""
    d = os.path.dirname(os.path.abspath(start or __file__))
    while True:
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
        if os.path.isfile(os.path.join(d, "aiedbg", "__init__.py")):
            return d


def install():
    """Put the package root on ``sys.path``. Returns the path, or None."""
    root = package_root()
    if root and root not in sys.path:
        sys.path.insert(0, root)
    return root


install()
