import os

from aiedbg.debugui.runners.boot_bin import (
    ensure_boot_bin,
    find_app_root,
    find_boot_bin,
    hw_build_ready,
    run_bootgen,
)


def test_find_app_root_walks_up_from_aout(tmp_path):
    example = tmp_path / "example"
    example.mkdir()
    (example / "build.sh").write_text("#!/bin/bash\n")
    elf = example / "aout" / "main.elf"
    elf.parent.mkdir(parents=True)
    elf.write_bytes(b"\x7fELF")

    assert find_app_root(str(elf)) == str(example)


def test_find_boot_bin_recursive(tmp_path):
    example = tmp_path / "example"
    example.mkdir()
    (example / "build.sh").write_text("#!/bin/bash\n")
    nested = example / "out" / "release"
    nested.mkdir(parents=True)
    boot = nested / "custom.BIN"
    boot.write_bytes(b"BOOT")
    elf = example / "main.elf"
    elf.write_bytes(b"\x7fELF")

    assert find_boot_bin(str(elf), preferred_names=("custom.BIN",)) == str(boot)


def _write_cdo_tree(example):
    cdo = example / "Work" / "ps" / "cdo"
    cdo.mkdir(parents=True)
    for name in (
        "aie_cdo_reset.bin",
        "aie_cdo_clock_gating.bin",
        "aie_cdo_error_handling.bin",
        "aie_cdo_elfs.bin",
        "aie_cdo_init.bin",
    ):
        (cdo / name).write_bytes(b"cdo")


def test_hw_build_ready(tmp_path):
    example = tmp_path / "example"
    example.mkdir()
    assert not hw_build_ready(str(example))
    _write_cdo_tree(example)
    assert hw_build_ready(str(example))


def test_ensure_boot_bin_bootgen_only(tmp_path, monkeypatch):
    example = tmp_path / "example"
    example.mkdir()
    (example / "build.sh").write_text("#!/bin/bash\n")
    _write_cdo_tree(example)
    elf = example / "main.elf"
    elf.write_bytes(b"\x7fELF")

    def fake_only(app_root, aie_gen):
        assert app_root == str(example)
        (example / "build").mkdir()
        (example / "build" / "vek385.BIN").write_bytes(b"BIN")
        return 0

    monkeypatch.setattr(
        "aiedbg.debugui.runners.boot_bin.run_bootgen_only", fake_only)

    got = ensure_boot_bin(
        str(elf), default_aie_gen=5,
        preferred_names=("vek385.BIN",), auto_yes=True,
    )
    assert got == str(example / "build" / "vek385.BIN")


def test_run_bootgen_skips_full_rebuild_when_no_work(tmp_path, monkeypatch):
    example = tmp_path / "example"
    example.mkdir()
    (example / "build.sh").write_text("#!/bin/bash\n")

    ran = {"full": False, "only": False}

    def fake_full(*args, **kwargs):
        ran["full"] = True
        return 0

    def fake_only(*args, **kwargs):
        ran["only"] = True
        return 0

    monkeypatch.setattr("aiedbg.debugui.runners.boot_bin.subprocess.run", fake_full)
    monkeypatch.setattr(
        "aiedbg.debugui.runners.boot_bin.run_bootgen_only", fake_only)

    assert run_bootgen(str(example), 5, auto_yes=True) == 1
    assert ran["full"] is False
    assert ran["only"] is False
