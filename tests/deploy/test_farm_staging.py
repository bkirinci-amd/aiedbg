"""Tests for aiedbg/deploy/farm_staging.py (deploy artifact SCP staging)."""

from __future__ import annotations

import os
from unittest import mock

from aiedbg.deploy.farm_staging import (
    copy_to_local_home,
    farm_ssh_target,
    farm_stage_dir_candidates,
    prepare_xsdb_artifact,
    skip_staging,
    stage_file_for_xsdb,
)


def test_farm_ssh_target_with_user():
    assert farm_ssh_target("farmhost1", "alice") == "alice@farmhost1"


def test_farm_ssh_target_without_user(monkeypatch):
    monkeypatch.delenv("USER", raising=False)
    assert farm_ssh_target("farmhost1", "") == "farmhost1"


def test_skip_staging_env(monkeypatch):
    monkeypatch.setenv("AIEDBG_SKIP_STAGING", "1")
    assert skip_staging() is True
    monkeypatch.setenv("AIEDBG_SKIP_STAGING", "0")
    assert skip_staging() is False


def test_farm_stage_dir_candidates_prefers_scratch(monkeypatch):
    monkeypatch.delenv("AIEDBG_FARM_STAGE_DIR", raising=False)
    dirs = farm_stage_dir_candidates("alice@farmhost1", "alice", home="/home/alice")
    assert dirs[0] == "/scratch/staff/alice/aiedbg-stage"
    assert dirs[1] == "/tmp/aiedbg-alice"
    assert dirs[2] == "/home/alice"


def test_farm_stage_dir_candidates_env_override(monkeypatch):
    monkeypatch.setenv("AIEDBG_FARM_STAGE_DIR", "/proj/deploy/stage")
    dirs = farm_stage_dir_candidates("alice@farmhost1", "alice", home="/home/alice")
    assert dirs == ["/proj/deploy/stage"]


def test_prepare_xsdb_artifact_local_when_no_farm(tmp_path, monkeypatch):
    monkeypatch.delenv("AIEDBG_SKIP_STAGING", raising=False)
    src = tmp_path / "vek280.elf"
    src.write_bytes(b"elf")
    with mock.patch("aiedbg.deploy.farm_staging.copy_to_local_home", return_value="/scratch/staff/x/vek280.elf") as m:
        out = prepare_xsdb_artifact(str(src), "vek280.elf", None)
    assert out == "/scratch/staff/x/vek280.elf"
    m.assert_called_once()


def test_prepare_xsdb_artifact_stages_when_farm_set(tmp_path, monkeypatch):
    monkeypatch.delenv("AIEDBG_SKIP_STAGING", raising=False)
    src = tmp_path / "Vek280BOOT.BIN"
    src.write_bytes(b"boot")
    with mock.patch(
        "aiedbg.deploy.farm_staging.stage_file_for_xsdb",
        return_value="/scratch/staff/alice/aiedbg-stage/Vek280BOOT.BIN",
    ) as m:
        out = prepare_xsdb_artifact(str(src), "Vek280BOOT.BIN", "farmhost1", "alice")
    assert out == "/scratch/staff/alice/aiedbg-stage/Vek280BOOT.BIN"
    m.assert_called_once()


def test_stage_file_for_xsdb_uses_scratch_first(tmp_path, monkeypatch):
    monkeypatch.delenv("AIEDBG_FARM_STAGE_DIR", raising=False)
    src = tmp_path / "test.bin"
    src.write_bytes(b"data")
    scp_dests: list[str] = []

    def fake_run(cmd, **kwargs):
        class R:
            returncode = 0
            stdout = "/home/alice\n"
            stderr = ""

        if cmd[0] == "scp":
            scp_dests.append(cmd[-1])
            return R()
        if cmd[0] == "ssh":
            return R()
        return R()

    with mock.patch("aiedbg.deploy.farm_staging.subprocess.run", side_effect=fake_run):
        remote = stage_file_for_xsdb(
            str(src),
            "test.bin",
            "farmhost1",
            "alice",
        )
    assert remote == "/scratch/staff/alice/aiedbg-stage/test.bin"
    assert scp_dests[0].endswith("/scratch/staff/alice/aiedbg-stage/test.bin")


def test_stage_file_for_xsdb_quota_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("AIEDBG_FARM_STAGE_DIR", raising=False)
    src = tmp_path / "vek280.elf"
    src.write_bytes(b"elf")
    scp_calls: list[str] = []

    def fake_run(cmd, **kwargs):
        class R:
            returncode = 0
            stdout = "/home/alice\n"
            stderr = ""

        if cmd[0] == "scp":
            dest = cmd[-1]
            scp_calls.append(dest)
            if "/scratch/staff/alice/aiedbg-stage/vek280.elf" in dest:
                r = R()
                r.returncode = 1
                r.stderr = "Disk quota exceeded"
                return r
            return R()
        if cmd[0] == "ssh":
            return R()
        return R()

    with mock.patch("aiedbg.deploy.farm_staging.subprocess.run", side_effect=fake_run):
        remote = stage_file_for_xsdb(
            str(src), "vek280.elf", "farmhost1", "alice"
        )
    assert remote == "/tmp/aiedbg-alice/vek280.elf"
    assert len(scp_calls) >= 2


def test_stage_file_for_xsdb_missing_scratch_falls_back(tmp_path, monkeypatch):
    """When farm has no /scratch/staff/$USER, fall back to /tmp then $HOME."""
    monkeypatch.delenv("AIEDBG_FARM_STAGE_DIR", raising=False)
    src = tmp_path / "vek280.elf"
    src.write_bytes(b"elf")
    scp_calls: list[str] = []

    def fake_run(cmd, **kwargs):
        class R:
            returncode = 0
            stdout = "/home/alice\n"
            stderr = ""

        if cmd[0] == "scp":
            dest = cmd[-1]
            scp_calls.append(dest)
            if "/scratch/staff/alice/aiedbg-stage/" in dest:
                r = R()
                r.returncode = 1
                r.stderr = (
                    "scp: /scratch/staff/alice/aiedbg-stage/vek280.elf: "
                    "No such file or directory"
                )
                return r
            return R()
        if cmd[0] == "ssh":
            # mkdir -p /scratch/staff/alice/aiedbg-stage (three-arg form)
            if len(cmd) >= 4 and cmd[2:4] == ["-p", "/scratch/staff/alice/aiedbg-stage"]:
                r = R()
                r.returncode = 1
                return r
            return R()
        return R()

    with mock.patch("aiedbg.deploy.farm_staging.subprocess.run", side_effect=fake_run):
        remote = stage_file_for_xsdb(
            str(src), "vek280.elf", "farmhost1", "alice"
        )
    assert remote == "/tmp/aiedbg-alice/vek280.elf"
    assert any("/tmp/aiedbg-alice/" in c for c in scp_calls)


def test_copy_to_local_home_uses_scratch(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch" / "staff" / "alice" / "aiedbg-stage"
    monkeypatch.setenv("USER", "alice")
    with mock.patch("aiedbg.deploy.farm_staging.os.path.isdir", return_value=True):
        with mock.patch("aiedbg.deploy.farm_staging.os.makedirs"):
            src = tmp_path / "a.bin"
            src.write_bytes(b"x")
            with mock.patch(
                "aiedbg.deploy.farm_staging.shutil.copy2",
            ) as copy_mock:
                dest = copy_to_local_home(str(src), "a.bin")
    assert dest == "/scratch/staff/alice/aiedbg-stage/a.bin"
    copy_mock.assert_called_once()
