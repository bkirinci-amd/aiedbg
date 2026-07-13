"""Tests for clients/farm_staging.py (deploy artifact SCP staging)."""

from __future__ import annotations

import os
from unittest import mock

import pytest

from clients.farm_staging import (
    copy_to_local_home,
    farm_ssh_target,
    prepare_xsdb_artifact,
    skip_staging,
    stage_file_for_xsdb,
)


def test_farm_ssh_target_with_user():
    assert farm_ssh_target("muscaria18", "sdas") == "sdas@muscaria18"


def test_farm_ssh_target_without_user(monkeypatch):
    monkeypatch.delenv("USER", raising=False)
    assert farm_ssh_target("muscaria18", "") == "muscaria18"


def test_skip_staging_env(monkeypatch):
    monkeypatch.setenv("AIEDBG_SKIP_STAGING", "1")
    assert skip_staging() is True
    monkeypatch.setenv("AIEDBG_SKIP_STAGING", "0")
    assert skip_staging() is False


def test_prepare_xsdb_artifact_local_when_no_farm(tmp_path, monkeypatch):
    monkeypatch.delenv("AIEDBG_SKIP_STAGING", raising=False)
    src = tmp_path / "vek280.elf"
    src.write_bytes(b"elf")
    with mock.patch("clients.farm_staging.copy_to_local_home", return_value="/home/x/vek280.elf") as m:
        out = prepare_xsdb_artifact(str(src), "vek280.elf", None)
    assert out == "/home/x/vek280.elf"
    m.assert_called_once()


def test_prepare_xsdb_artifact_stages_when_farm_set(tmp_path, monkeypatch):
    monkeypatch.delenv("AIEDBG_SKIP_STAGING", raising=False)
    src = tmp_path / "Vek280BOOT.BIN"
    src.write_bytes(b"boot")
    with mock.patch(
        "clients.farm_staging.stage_file_for_xsdb",
        return_value="/home/sdas/Vek280BOOT.BIN",
    ) as m:
        out = prepare_xsdb_artifact(str(src), "Vek280BOOT.BIN", "muscaria18", "sdas")
    assert out == "/home/sdas/Vek280BOOT.BIN"
    m.assert_called_once()


def test_stage_file_for_xsdb_scp_and_verify(tmp_path):
    src = tmp_path / "test.bin"
    src.write_bytes(b"data")
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            returncode = 0
            stdout = "/home/sdas\n"
            stderr = ""

        if cmd[0] == "scp":
            return R()
        if cmd[0] == "ssh" and "echo" in cmd:
            return R()
        if cmd[0] == "ssh" and "test" in cmd:
            return R()
        return R()

    auth_targets: list[str] = []

    def fake_auth(target):
        auth_targets.append(target)

    with mock.patch("clients.farm_staging.subprocess.run", side_effect=fake_run):
        remote = stage_file_for_xsdb(
            str(src),
            "test.bin",
            "muscaria18",
            "sdas",
            ensure_auth=fake_auth,
        )
    assert remote == "/home/sdas/test.bin"
    assert auth_targets == ["sdas@muscaria18"]
    assert calls[0][0] == "scp"
    assert calls[0][-1] == "sdas@muscaria18:~/test.bin"


def test_copy_to_local_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    src = tmp_path / "a.bin"
    src.write_bytes(b"x")
    dest = copy_to_local_home(str(src), "a.bin")
    assert dest == str(home / "a.bin")
    assert (home / "a.bin").read_bytes() == b"x"
