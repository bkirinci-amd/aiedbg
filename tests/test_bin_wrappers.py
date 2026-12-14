"""bin/ must expose every [project.scripts] entry, so PATH=bin works uninstalled."""

import importlib
import os
import runpy
import subprocess
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin")


def _entry():
    ns = runpy.run_path(os.path.join(BIN, "aiedbg-entry"), run_name="aiedbg_entry")
    return types.SimpleNamespace(**ns)


def test_every_script_has_a_wrapper():
    scripts = _entry().scripts()
    assert "aiedbg" in scripts and "aiedbg-ui" in scripts
    for name in scripts:
        link = os.path.join(BIN, name)
        assert os.path.islink(link), "bin/%s missing" % name
        assert os.readlink(link) == "aiedbg-entry"


def test_no_stale_wrappers():
    scripts = _entry().scripts()
    for name in os.listdir(BIN):
        if name != "aiedbg-entry":
            assert name in scripts, "bin/%s has no [project.scripts] entry" % name


def test_entry_points_resolve():
    for name, target in _entry().scripts().items():
        module, func = target.split(":")
        mod = importlib.import_module(module)
        assert callable(getattr(mod, func)), name


# aiedbg-mcp is a stdio MCP server with no command line.
_NO_HELP = {"aiedbg-mcp"}


def test_every_script_answers_help():
    env = dict(os.environ, AIEDBG_NO_ENV_FILE="1")
    for name in sorted(set(_entry().scripts()) - _NO_HELP):
        r = subprocess.run([os.path.join(BIN, name), "--help"], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=60)
        assert r.returncode == 0 and "usage:" in r.stdout, (name, r.stdout[-400:])
