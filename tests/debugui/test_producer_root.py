import os

import pytest

from aiedbg.debugui import schedule_debug_server as server


def _producer(root, marker="runsim.sh"):
    """A minimal producer repo: the marker is all the resolver looks for."""
    script = root / "script"
    script.mkdir(parents=True, exist_ok=True)
    (script / marker).write_text("#!/bin/sh\n")
    return root


def _bundle(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / "schedule_view.json").write_text("{}")
    return path


def test_producer_root_found_from_a_nested_app_path(tmp_path):
    repo = _producer(tmp_path / "aiehlc")
    bundle = _bundle(repo / "aout" / "worklocal")
    assert server._producer_root_for(str(bundle)) == str(repo)


def test_producer_root_of_the_root_itself_is_the_root(tmp_path):
    repo = _producer(tmp_path / "aiehlc")
    assert server._producer_root_for(str(repo)) == str(repo)


def test_producer_root_accepts_either_marker(tmp_path):
    repo = _producer(tmp_path / "baremetal", marker="runsim_ipc.sh")
    app = (repo / "example" / "testkernel")
    app.mkdir(parents=True)
    assert server._producer_root_for(str(app)) == str(repo)


def test_producer_root_resolves_from_a_file_path(tmp_path):
    repo = _producer(tmp_path / "aiehlc")
    f = repo / "aout" / "worklocal" / "schedule_view.json"
    f.parent.mkdir(parents=True)
    f.write_text("{}")
    assert server._producer_root_for(str(f)) == str(repo)


@pytest.mark.parametrize("path", [None, "", "/"])
def test_producer_root_of_a_rootless_path_is_none(path):
    assert server._producer_root_for(path) is None


def test_producer_root_is_none_outside_any_producer(tmp_path):
    d = tmp_path / "unrelated" / "deep"
    d.mkdir(parents=True)
    assert server._producer_root_for(str(d)) is None


def test_cwd_is_the_app_when_it_is_a_bundle(tmp_path, monkeypatch):
    repo = _producer(tmp_path / "aiehlc")
    bundle = _bundle(repo / "aout" / "worklocal")
    monkeypatch.chdir(bundle)
    assert server._cwd_app_dir() == str(bundle)


def test_cwd_is_the_app_when_a_bundle_sits_beside_it(tmp_path, monkeypatch):
    repo = _producer(tmp_path / "baremetal", marker="runsim_ipc.sh")
    app = repo / "example" / "testkernel"
    _bundle(app / "worklocal")
    monkeypatch.chdir(app)
    assert server._cwd_app_dir() == str(app)


def test_cwd_is_the_app_when_work_can_be_converted(tmp_path, monkeypatch):
    repo = _producer(tmp_path / "baremetal", marker="runsim_ipc.sh")
    app = repo / "example" / "testkernel"
    cfg = app / "Work" / "ps" / "c_rts" / "aie_control_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{}")
    monkeypatch.chdir(app)
    assert server._cwd_app_dir() == str(app)


def test_a_producer_root_is_not_an_app(tmp_path, monkeypatch):
    """aiehlc leaves a partial Work/ and worklocal/ at its root; the aout/ scan
    owns that case, so the root must not be claimed as the app."""
    repo = _producer(tmp_path / "aiehlc")
    (repo / "worklocal").mkdir()
    (repo / "Work" / "ps").mkdir(parents=True)
    _bundle(repo / "aout" / "worklocal")
    monkeypatch.chdir(repo)
    assert server._cwd_app_dir() is None


def test_a_half_built_work_tree_is_not_an_app(tmp_path, monkeypatch):
    """Work/ without aie_control_config.json is one conversion can only fail on,
    so a bare command falls back to the scan instead of erroring."""
    repo = _producer(tmp_path / "baremetal", marker="runsim_ipc.sh")
    app = repo / "example" / "half"
    (app / "Work" / "ps").mkdir(parents=True)
    monkeypatch.chdir(app)
    assert server._cwd_app_dir() is None


def test_an_unrelated_cwd_is_not_an_app(tmp_path, monkeypatch):
    d = tmp_path / "unrelated"
    d.mkdir()
    monkeypatch.chdir(d)
    assert server._cwd_app_dir() is None
