# Copyright (C) 2026 Advanced Micro Devices, Inc.
# SPDX-License-Identifier: Apache-2.0
"""Stage BOOT.BIN / ELF artifacts onto farm hosts for XSDB device program / dow.

XSDB runs on the farm host (via systest-client or remote systest). Paths on the
build machine (e.g. /scratch/staff/...) are not visible there, so deploy SCPs
artifacts to a farm-local directory before ``device program`` / ``dow``.

Default remote staging order (no manual upload):
  1. ``/scratch/staff/$USER/aiedbg-stage`` (avoids small NFS home quotas)
  2. ``/tmp/aiedbg-$USER``
  3. ``$HOME`` (legacy fallback)

SCP uses the same SSH key auth as the rest of aiedbg deploy (``BatchMode``).
Override with ``AIEDBG_FARM_STAGE_DIR``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Callable, List, Optional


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


def remote_username(farm_host: str, username: Optional[str] = None) -> str:
    if username:
        return username.strip()
    if "@" in farm_host:
        return farm_host.split("@", 1)[0]
    return (os.environ.get("USER", "") or "user").strip()


def copy_to_local_home(local_path: str, dest_name: str) -> str:
    """Copy a file to a local staging dir (scratch preferred) when staging is skipped."""
    override = os.environ.get("AIEDBG_LOCAL_STAGE_DIR", "").strip()
    if override:
        stage_root = override.rstrip("/")
    else:
        user = os.environ.get("USER", "") or "user"
        scratch = f"/scratch/staff/{user}/aiedbg-stage"
        stage_root = scratch if os.path.isdir("/scratch/staff") else os.path.expanduser("~")
    os.makedirs(stage_root, exist_ok=True)
    dest = os.path.join(stage_root, dest_name)
    src = os.path.abspath(os.path.expanduser(local_path))
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.copy2(src, dest)
        print(f"[Setup] {os.path.basename(src)} -> {dest}")
    return dest


def _ssh_run(
    ssh_target: str,
    remote_cmd: List[str],
    *,
    timeout: int = 20,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            f"ConnectTimeout={min(timeout, 30)}",
            ssh_target,
            *remote_cmd,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def resolve_remote_home(ssh_target: str, *, timeout: int = 20) -> str:
    result = _ssh_run(ssh_target, ["echo", "$HOME"], timeout=timeout)
    home = (result.stdout or "").strip()
    if result.returncode != 0 or not home:
        raise RuntimeError(
            f"Could not resolve $HOME on {ssh_target}: "
            f"{(result.stderr or result.stdout or '').strip()}"
        )
    return home


def farm_stage_dir_candidates(
    ssh_target: str,
    username: Optional[str] = None,
    *,
    home: Optional[str] = None,
) -> List[str]:
    """Ordered remote directories to try for staged deploy artifacts."""
    override = os.environ.get("AIEDBG_FARM_STAGE_DIR", "").strip()
    if override:
        return [override.rstrip("/")]

    user = remote_username(ssh_target, username)
    if home is None:
        home = resolve_remote_home(ssh_target)

    seen: set[str] = set()
    candidates: List[str] = []
    for path in (
        f"/scratch/staff/{user}/aiedbg-stage",
        f"/tmp/aiedbg-{user}",
        home,
    ):
        norm = path.rstrip("/")
        if norm not in seen:
            seen.add(norm)
            candidates.append(norm)
    return candidates


def _ensure_remote_dir(ssh_target: str, remote_dir: str, *, timeout: int = 20) -> bool:
    """Create remote staging dir and confirm it exists and is writable."""
    remote_dir = remote_dir.rstrip("/")
    mkdir = _ssh_run(ssh_target, ["mkdir", "-p", remote_dir], timeout=timeout)
    if mkdir.returncode != 0:
        return False
    is_dir = _ssh_run(ssh_target, ["test", "-d", remote_dir], timeout=timeout)
    if is_dir.returncode != 0:
        return False
    writable = _ssh_run(ssh_target, ["test", "-w", remote_dir], timeout=timeout)
    return writable.returncode == 0


def remote_file_exists(ssh_target: str, remote_path: str, *, timeout: int = 20) -> bool:
    result = _ssh_run(ssh_target, ["test", "-f", remote_path], timeout=timeout)
    return result.returncode == 0


def _scp_to_remote(
    src: str,
    ssh_target: str,
    remote_dir: str,
    name: str,
) -> subprocess.CompletedProcess[str]:
    remote_spec = f"{ssh_target}:{remote_dir}/{name}"
    print(f"[Setup] scp {src} -> {remote_spec}", flush=True)
    return subprocess.run(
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



def _is_auth_failure(err_text: str) -> bool:
    lower = err_text.lower()
    return any(
        token in lower
        for token in (
            "permission denied (publickey",
            "host key verification failed",
            "connection refused",
            "connection timed out",
            "could not resolve hostname",
        )
    )


def stage_file_for_xsdb(
    local_path: str,
    dest_name: str,
    farm_host: str,
    username: Optional[str] = None,
    *,
    ensure_auth: Optional[Callable[[str], None]] = None,
) -> str:
    """SCP artifact to farm host; return absolute path for XSDB on the farm."""
    src = os.path.abspath(os.path.expanduser(local_path))
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Artifact not found: {src}")

    name = dest_name or os.path.basename(src)
    ssh_target = farm_ssh_target(farm_host, username)

    if ensure_auth is not None:
        ensure_auth(ssh_target)

    home = resolve_remote_home(ssh_target)
    errors: List[str] = []

    for remote_dir in farm_stage_dir_candidates(ssh_target, username, home=home):
        if not _ensure_remote_dir(ssh_target, remote_dir):
            errors.append(f"{remote_dir}: could not create or write remote directory")
            continue

        scp = _scp_to_remote(src, ssh_target, remote_dir, name)
        err_text = (scp.stderr or scp.stdout or "").strip()
        remote_path = os.path.join(remote_dir, name)

        if scp.returncode == 0 and remote_file_exists(ssh_target, remote_path):
            print(f"[Setup] XSDB path on farm ({farm_host}): {remote_path}", flush=True)
            return remote_path

        detail = err_text or f"exit {scp.returncode}"
        errors.append(f"{remote_dir}: {detail}")
        if _is_auth_failure(err_text):
            break
        # Otherwise try the next staging directory (/tmp, then $HOME).

    raise RuntimeError(
        f"Could not stage {name} on {ssh_target}. Tried:\n  "
        + "\n  ".join(errors)
    )


def prepare_xsdb_artifact(
    local_path: str,
    dest_name: str,
    farm_host: Optional[str],
    username: Optional[str] = None,
    *,
    ensure_auth: Optional[Callable[[str], None]] = None,
) -> str:
    """Return a path visible to XSDB (SCP to farm when farm_host is set)."""
    if skip_staging() or not (farm_host or "").strip():
        return copy_to_local_home(local_path, dest_name)
    return stage_file_for_xsdb(
        local_path,
        dest_name,
        farm_host.strip(),
        username,
        ensure_auth=ensure_auth,
    )


def fetch_from_farm(
    remote_path: str,
    local_path: str,
    farm_host: str,
    username: Optional[str] = None,
) -> None:
    """SCP a file from the farm host to the local machine."""
    ssh_target = farm_ssh_target(farm_host, username)
    os.makedirs(os.path.dirname(os.path.abspath(local_path)) or ".", exist_ok=True)
    result = subprocess.run(
        [
            "scp",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "ConnectTimeout=30",
            f"{ssh_target}:{remote_path}",
            local_path,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Could not fetch {remote_path} from {ssh_target}: "
            f"{(result.stderr or result.stdout or '').strip()}"
        )
