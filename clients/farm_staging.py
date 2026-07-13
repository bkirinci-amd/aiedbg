# Copyright (C) 2026 Advanced Micro Devices, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Stage BOOT.BIN / ELF artifacts onto farm hosts for XSDB device program / dow.

XSDB runs on the farm host (via systest-client or remote systest). Build-machine
paths such as /scratch/staff/... are often not visible there; /home/$USER/ is.
SCP uses the same SSH key auth as the rest of aiedbg deploy (BatchMode).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Callable, Optional


def skip_staging() -> bool:
    return os.environ.get("AIEDBG_SKIP_STAGING", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def farm_ssh_target(farm_host: str, username: Optional[str] = None) -> str:
    user = (username or os.environ.get("USER", "") or "").strip()
    if user:
        return f"{user}@{farm_host}"
    return farm_host


def copy_to_local_home(local_path: str, dest_name: str) -> str:
    """Copy a file to local ~/ (legacy behavior when staging is skipped)."""
    home = os.path.expanduser("~")
    dest = os.path.join(home, dest_name)
    src = os.path.abspath(os.path.expanduser(local_path))
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.copy2(src, dest)
        print(f"[Setup] {os.path.basename(src)} -> {dest}")
    return dest


def resolve_remote_home(ssh_target: str, *, timeout: int = 20) -> str:
    result = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            f"ConnectTimeout={min(timeout, 30)}",
            ssh_target,
            "echo",
            "$HOME",
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    home = (result.stdout or "").strip()
    if result.returncode != 0 or not home:
        raise RuntimeError(
            f"Could not resolve $HOME on {ssh_target}: "
            f"{(result.stderr or result.stdout or '').strip()}"
        )
    return home


def remote_file_exists(ssh_target: str, remote_path: str, *, timeout: int = 20) -> bool:
    result = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            ssh_target,
            "test",
            "-f",
            remote_path,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return result.returncode == 0


def stage_file_for_xsdb(
    local_path: str,
    dest_name: str,
    farm_host: str,
    username: Optional[str] = None,
    *,
    ensure_auth: Optional[Callable[[str], None]] = None,
) -> str:
    """SCP artifact to farm host ~/dest_name; return absolute path for XSDB on farm."""
    src = os.path.abspath(os.path.expanduser(local_path))
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Artifact not found: {src}")

    name = dest_name or os.path.basename(src)
    ssh_target = farm_ssh_target(farm_host, username)

    if ensure_auth is not None:
        ensure_auth(ssh_target)

    remote_spec = f"{ssh_target}:~/{name}"
    print(f"[Setup] scp {src} -> {remote_spec}", flush=True)
    scp = subprocess.run(
        [
            "scp",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "ConnectTimeout=30",
            src,
            remote_spec,
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    if scp.returncode != 0:
        raise RuntimeError(
            f"scp to {ssh_target} failed (exit {scp.returncode}):\n"
            f"{(scp.stderr or scp.stdout or '').strip()}"
        )

    remote_home = resolve_remote_home(ssh_target)
    remote_path = os.path.join(remote_home, name)
    if not remote_file_exists(ssh_target, remote_path):
        raise RuntimeError(
            f"Staged file missing on {ssh_target}: {remote_path}"
        )

    print(f"[Setup] XSDB path on farm ({farm_host}): {remote_path}", flush=True)
    return remote_path


def prepare_xsdb_artifact(
    local_path: str,
    dest_name: str,
    farm_host: Optional[str],
    username: Optional[str] = None,
    *,
    ensure_auth: Optional[Callable[[str], None]] = None,
) -> str:
    """Return a path visible to XSDB: farm ~/ when farm_host set, else local ~."""
    if skip_staging() or not (farm_host or "").strip():
        return copy_to_local_home(local_path, dest_name)
    return stage_file_for_xsdb(
        local_path,
        dest_name,
        farm_host.strip(),
        username,
        ensure_auth=ensure_auth,
    )
