"""Every entry point must run two ways: as a module and as a plain script path.

The module form (``python3 -m aiedbg.cli.main``, or the installed console
script) is the normal one. The plain-script form
(``python3 src/aiedbg/cli/main.py``) is how these tools have always been invoked
from a checkout, and it only works because each entry point imports the
``_bootstrap`` shim sitting beside it. These tests fail if someone adds an entry
point without the shim, or reintroduces a relative import (which makes script
mode impossible outright).
"""

import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, "src")

#: Directories whose script-runnable entry points need a `_bootstrap.py` beside
#: them. The bare `import _bootstrap` can only find a file in the script's own
#: directory, which is why the file is replicated rather than shared.
BOOTSTRAP_DIRS = [
    "aiedbg/cli",
    "aiedbg/deploy",
    "aiedbg/mcp",
    "aiedbg/callstack",
    "aiedbg/debugui",
    "aiedbg/debugui/runners",
]

#: Entry points that implement `--help`, as (module path, relative file path).
#: Deliberately excludes schedule_view and core_trace_decode, which take bare
#: positional arguments and have never accepted --help.
ENTRY_POINTS = [
    "aiedbg/cli/main.py",
    "aiedbg/cli/config.py",
    "aiedbg/cli/show.py",
    "aiedbg/mcp/server.py",
    "aiedbg/deploy/unified.py",
    "aiedbg/deploy/board_setup.py",
    "aiedbg/deploy/lab_cli.py",
    "aiedbg/deploy/customer_lab.py",
    "aiedbg/deploy/attach.py",
    "aiedbg/deploy/binary_client.py",
    "aiedbg/debugui/schedule_debug_server.py",
    "aiedbg/debugui/aiegdb.py",
    "aiedbg/debugui/aiediag.py",
    "aiedbg/debugui/work2provenance.py",
    "aiedbg/debugui/xaiehost2provenance.py",
    "aiedbg/debugui/timeline.py",
    "aiedbg/debugui/flow_crossref.py",
    "aiedbg/debugui/streamswitch_crossref.py",
    "aiedbg/debugui/host_aie_timeline.py",
    "aiedbg/debugui/timeline_gui.py",
    "aiedbg/callstack/unified_cli.py",
    "aiedbg/callstack/simple_cli.py",
    "aiedbg/callstack/debug_cli.py",
]

IMPORT_ERRORS = ("ModuleNotFoundError", "ImportError",
                 "attempted relative import")


def _run(argv, env=None):
    return subprocess.run(argv, capture_output=True, text=True, timeout=120,
                          cwd="/", env=env)


def _clean_env(**extra):
    """Env without PYTHONPATH, so nothing but the shim can find the package."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(extra)
    return env


def test_bootstrap_copies_are_identical():
    """The replicated shim must not drift between directories."""
    contents = {}
    for d in BOOTSTRAP_DIRS:
        path = os.path.join(SRC, d, "_bootstrap.py")
        assert os.path.isfile(path), f"missing shim: {d}/_bootstrap.py"
        with open(path) as f:
            contents[d] = f.read()
    reference = contents[BOOTSTRAP_DIRS[0]]
    for d, text in contents.items():
        assert text == reference, (
            f"{d}/_bootstrap.py differs from {BOOTSTRAP_DIRS[0]}/_bootstrap.py")


def test_no_relative_imports_in_package():
    """Relative imports would break plain-script invocation everywhere."""
    offenders = []
    for root, _dirs, files in os.walk(os.path.join(SRC, "aiedbg")):
        if "__pycache__" in root:
            continue
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path) as f:
                for lineno, line in enumerate(f, 1):
                    stripped = line.lstrip()
                    if stripped.startswith("from .") or stripped.startswith("from .."):
                        rel = os.path.relpath(path, SRC)
                        offenders.append(f"{rel}:{lineno}: {stripped.rstrip()}")
    assert not offenders, "relative imports break script mode:\n" + "\n".join(offenders)


@pytest.mark.parametrize("rel", ENTRY_POINTS)
def test_runs_as_plain_script(rel):
    """`python3 <path>.py --help` with no PYTHONPATH at all."""
    r = _run([sys.executable, os.path.join(SRC, rel), "--help"], env=_clean_env())
    combined = r.stdout + r.stderr
    assert not any(e in combined for e in IMPORT_ERRORS), (
        f"{rel} failed to import in script mode:\n{combined[-1500:]}")
    assert r.returncode == 0, f"{rel} --help exited {r.returncode}:\n{combined[-1500:]}"


@pytest.mark.parametrize("rel", ENTRY_POINTS)
def test_runs_as_module(rel):
    """`python3 -m aiedbg.<...>` with PYTHONPATH=src."""
    module = rel[:-len(".py")].replace("/", ".")
    r = _run([sys.executable, "-m", module, "--help"],
             env=_clean_env(PYTHONPATH=SRC))
    combined = r.stdout + r.stderr
    assert not any(e in combined for e in IMPORT_ERRORS), (
        f"{module} failed to import in module mode:\n{combined[-1500:]}")
    assert r.returncode == 0, (
        f"{module} --help exited {r.returncode}:\n{combined[-1500:]}")


def test_python_m_aiedbg_works():
    """`python3 -m aiedbg` routes to the CLI via the thin __main__.py."""
    r = _run([sys.executable, "-m", "aiedbg", "--help"],
             env=_clean_env(PYTHONPATH=SRC))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "usage: aiedbg" in r.stdout


def test_script_mode_prefers_the_checkout_over_an_installed_copy():
    """The shim inserts at sys.path[0], so a stale install cannot shadow it.

    This matters in practice: a machine can carry an older pip-installed aiedbg,
    and running a script out of a checkout must exercise the checkout.
    """
    probe = (
        "import runpy, os;"
        f"runpy.run_path({os.path.join(SRC, 'aiedbg/cli/_bootstrap.py')!r});"
        "import aiedbg;"
        "print(os.path.dirname(os.path.dirname(os.path.abspath(aiedbg.__file__))))"
    )
    r = _run([sys.executable, "-c", probe], env=_clean_env())
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == SRC, (
        f"script mode resolved aiedbg to {r.stdout.strip()!r}, expected {SRC!r}")
