# Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Locate or build aiebaremetal bootgen images next to an example ELF."""

import glob
import os
import subprocess
import sys

_PREFERRED_SUBDIRS = ("build", "")
_BIN_SUFFIXES = (".BIN", ".bin")
_CDO_FILES = (
    "aie_cdo_reset.bin",
    "aie_cdo_clock_gating.bin",
    "aie_cdo_error_handling.bin",
    "aie_cdo_elfs.bin",
    "aie_cdo_init.bin",
)

_BOOTGEN_ONLY_SH = r"""
set -euo pipefail
app_root=$1
aie_gen=$2
bif=$3
bootbin=$4
arch=$5
repo_root=$(cd "$app_root/../.." && pwd)
source "$repo_root/script/settings.sh" 1
cd "$app_root"
if [[ ! -d arch ]]; then
  cp -R "$BAREMETAL_DIR/thirdparty/arch" ./
fi
cp "$BAREMETAL_DIR/script/$bif" ./
bootgen -arch "$arch" -image "$bif" -o "$bootbin" -w
rm -rf ./build
mkdir ./build
mv "./$bootbin" ./build/
rm -f "$bif" || true
rm -rf arch
"""


def find_app_root(local_elf):
    """Walk up from *local_elf* to the directory that owns build.sh."""
    cur = os.path.dirname(os.path.abspath(local_elf))
    while True:
        if os.path.isfile(os.path.join(cur, "build.sh")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _collect_bin_files(app_root):
    """All *.BIN / *.bin files under *app_root*, sorted by path."""
    found = []
    for root, dirs, files in os.walk(app_root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if any(name.endswith(sfx) for sfx in _BIN_SUFFIXES):
                found.append(os.path.join(root, name))
    return sorted(found)


def _pick_preferred(all_bins, preferred_names):
    for name in preferred_names:
        for path in all_bins:
            if os.path.basename(path) == name:
                return path
    return None


def find_boot_bin(local_elf, preferred_names=(), app_root=None):
    """Return the bootgen image for the example that built *local_elf*, or None."""
    app_root = app_root or find_app_root(local_elf)
    if not app_root:
        return None

    for sub in _PREFERRED_SUBDIRS:
        for name in preferred_names:
            cand = (
                os.path.join(app_root, sub, name)
                if sub
                else os.path.join(app_root, name)
            )
            if os.path.isfile(cand):
                return cand

    build_bins = sorted(glob.glob(os.path.join(app_root, "build", "*.BIN")))
    build_bins += sorted(glob.glob(os.path.join(app_root, "build", "*.bin")))
    if len(build_bins) == 1:
        return build_bins[0]

    all_bins = _collect_bin_files(app_root)
    if not all_bins:
        return None
    if len(all_bins) == 1:
        return all_bins[0]

    picked = _pick_preferred(all_bins, preferred_names)
    if picked:
        return picked

    print(f">>> Multiple boot images under {app_root}; cannot choose:")
    for path in all_bins:
        print(f"    {path}")
    return None


def hw_build_ready(app_root):
    """True when aiecompiler CDO outputs exist for a bootgen-only rerun."""
    cdo_dir = os.path.join(app_root, "Work", "ps", "cdo")
    return all(os.path.isfile(os.path.join(cdo_dir, name)) for name in _CDO_FILES)


def _boot_image_spec(app_root, aie_gen):
    """Return (bif, bootbin, bootgen_arch) for an aiebaremetal example."""
    aie_gen = str(aie_gen)
    if os.path.isfile(os.path.join(app_root, "Palmyra.elf")):
        return "Palmyra.bif", "Palmyra.BIN", "versal_2ve_2vm"
    if aie_gen == "5":
        return "vek385.bif", "vek385.BIN", "versal_2ve_2vm"
    if aie_gen == "2":
        return "vek280_boot_image.bif", "Vek280BOOT.BIN", "versal"
    if aie_gen == "1":
        return "vck190_boot_image.bif", "Vck190BOOT.BIN", "versal"
    return None


def _full_build_command(aie_gen):
    return f"source ./build.sh {aie_gen} -bootgen"


def run_bootgen_only(app_root, aie_gen):
    """Pack existing Work/ CDOs into build/*.BIN without recompiling."""
    spec = _boot_image_spec(app_root, aie_gen)
    if spec is None:
        print(f">>> Unsupported AIE_GEN={aie_gen} for bootgen-only")
        return 1
    bif, bootbin, arch = spec
    print(f">>> Running bootgen-only in {app_root} (no recompile) ...")
    try:
        result = subprocess.run(
            ["bash", "-s", app_root, str(aie_gen), bif, bootbin, arch],
            input=_BOOTGEN_ONLY_SH,
            text=True,
            cwd=app_root,
        )
    except subprocess.TimeoutExpired:
        print("Error: bootgen timed out")
        return 1
    return result.returncode


def run_bootgen(app_root, aie_gen, auto_yes=False):
    """Create a boot image when *.BIN is missing. Returns exit code."""
    build_sh = os.path.join(app_root, "build.sh")
    if not os.path.isfile(build_sh):
        print(f">>> No build.sh under {app_root}")
        return 1

    aie_gen = os.environ.get("AIE_GEN", str(aie_gen)).strip()
    print(f"\n>>> No boot image (*.BIN) found under {app_root}")

    if hw_build_ready(app_root):
        cmd_hint = (
            f"bootgen-only from existing Work/ps/cdo "
            f"(AIE_GEN={aie_gen})"
        )
        print(f">>> {cmd_hint}")
        if not auto_yes:
            try:
                response = input("\nRun bootgen-only now? [y/N]: ").strip().lower()
            except EOFError:
                response = "n"
            if response not in ("y", "yes"):
                print("Skipped bootgen.")
                return 1
        return run_bootgen_only(app_root, aie_gen)

    full_cmd = _full_build_command(aie_gen)
    print(">>> Example was built without -bootgen. To create the image:")
    print(f"    cd {app_root} && {full_cmd}")
    print(">>> Note: build.sh -bootgen reruns the full compile (aiecompiler,")
    print(">>> make, host link) and adds bootgen at the end — not bootgen alone.")
    if auto_yes:
        print(">>> Skipping automatic full rebuild (-y). Use the command above,")
        print(">>> or rebuild locally first, then rerun this script.")
        return 1

    try:
        response = input(
            "\nRun full rebuild with -bootgen now? [y/N]: "
        ).strip().lower()
    except EOFError:
        response = "n"
    if response not in ("y", "yes"):
        print("Skipped full rebuild.")
        return 1

    print(f">>> Running full build in {app_root} ...")
    try:
        result = subprocess.run(
            ["bash", "-lc", full_cmd],
            cwd=app_root,
        )
    except subprocess.TimeoutExpired:
        print("Error: build timed out")
        return 1
    return result.returncode


def ensure_boot_bin(local_elf, default_aie_gen, preferred_names, auto_yes=False):
    """Find a boot image, optionally running bootgen when it is missing."""
    override = os.environ.get("APP_BOOT_BIN", "").strip()
    if override:
        if not os.path.isfile(override):
            print(f"Error: APP_BOOT_BIN not found: {override}")
            sys.exit(1)
        return override

    local_bin = find_boot_bin(local_elf, preferred_names=preferred_names)
    if local_bin:
        return local_bin

    app_root = find_app_root(local_elf)
    if not app_root:
        return None

    aie_gen = os.environ.get("AIE_GEN", str(default_aie_gen)).strip()
    if run_bootgen(app_root, aie_gen, auto_yes=auto_yes) != 0:
        return None

    local_bin = find_boot_bin(local_elf, preferred_names=preferred_names,
                               app_root=app_root)
    if local_bin:
        print(f">>> Boot image produced: {local_bin}")
    else:
        print(f">>> bootgen finished but no *.BIN found under {app_root}")
    return local_bin
