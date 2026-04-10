#!/usr/bin/env python3
"""Deploy the baremetal debug server via aie_debug_attach.py (farm + board).

Resolves the ELF in order: --elf, then release/resnet_debug_server_dual_apu.elf,
then example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf if present (e.g. local aiebaremetal build copy). Skips tiny/non-ELF files.

Example:
  python3 scripts/lab_deploy_cli.py --farm-host muscaria18 --board vek280-4
  python3 scripts/lab_deploy_cli.py --farm-host muscaria18 --board vek280-4 \\
      --then-cli --board-ip 10.10.70.10 --aiedbg-args "scan cores --host 10.10.70.10"
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def _repo_root() -> Path:
    """Root of the aiedbg tree containing release/, clients/, scripts/.

    After ``pip install .``, this script lives under site-packages; ``Path(__file__).parent.parent``
    would be site-packages, where ``release/*.elf`` is not shipped. If the user's cwd is inside
    a git clone (or they ran from the clone root), prefer that tree so ``release/`` resolves.
    """
    here = Path(__file__).resolve().parent.parent

    def is_aiedbg_repo(d: Path) -> bool:
        return (
            (d / "pyproject.toml").is_file()
            and (d / "scripts" / "lab_deploy_cli.py").is_file()
            and (d / "clients" / "aie_debug_attach.py").is_file()
        )

    start = Path.cwd().resolve()
    for d in [start, *start.parents]:
        if is_aiedbg_repo(d):
            return d
    return here


def _is_plausible_elf(path: Path) -> bool:
    try:
        st = path.stat()
    except OSError:
        return False
    if st.st_size < 4096:
        return False
    try:
        with path.open("rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def _default_elf(repo: Path) -> Path:
    candidates = [
        repo / "release" / "resnet_debug_server_dual_apu.elf",
        repo
        / "example"
        / "resnet_debug_adapter"
        / "resnet_debug_server_dual_apu.elf",
    ]
    for p in candidates:
        if _is_plausible_elf(p):
            return p
    raise FileNotFoundError(
        "No debug server ELF found. Add release/resnet_debug_server_dual_apu.elf (see README.md) "
        "or build in aiebaremetal example/resnet_debug_adapter/ (buildfromsrc.md), or pass --elf PATH."
    )


def main() -> int:
    repo = _repo_root()
    attach = repo / "clients" / "aie_debug_attach.py"
    if not attach.is_file():
        print("lab_deploy_cli: expected clients/aie_debug_attach.py next to scripts/", file=sys.stderr)
        return 2

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--farm-host", required=True, help="Farm host (e.g. muscaria18)")
    p.add_argument("--board", required=True, help="Systest board name (e.g. vek280-4)")
    p.add_argument("--elf", type=Path, default=None, help="Path to debug server ELF")
    p.add_argument(
        "--board-ip",
        default=os.environ.get("AIEDBG_BOARD_IP", "10.10.70.10"),
        help="Board IP for optional --then-cli (default: 10.10.70.10 or AIEDBG_BOARD_IP)",
    )
    p.add_argument(
        "--then-cli",
        action="store_true",
        help="After attach succeeds, SSH to farm and run: python3 -m aiedbg ARGS",
    )
    p.add_argument(
        "--aiedbg-args",
        default=None,
        help='Arguments after "python3 -m aiedbg" on the farm (quote the string). '
        "Default with --then-cli: scan cores --host <board-ip>. "
        "Override for other commands; include --host or -t unless AIEDBG_TARGET is set on the farm.",
    )
    p.add_argument(
        "--ssh-user",
        default=os.environ.get("USER", ""),
        help="SSH user for farm (default: $USER)",
    )
    args = p.parse_args()

    try:
        elf = Path(args.elf) if args.elf else _default_elf(repo)
    except FileNotFoundError as e:
        print(f"lab_deploy_cli: {e}", file=sys.stderr)
        return 2

    cmd = [
        sys.executable,
        str(attach),
        "--elf",
        str(elf.resolve()),
        "--farm-host",
        args.farm_host,
        "--board",
        args.board,
    ]

    print("[lab_deploy_cli] Running:", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=str(repo))
    if r.returncode != 0:
        return r.returncode

    if not args.then_cli:
        print(
            "\n[lab_deploy_cli] Attach finished. On the farm host run e.g.:\n"
            f"  python3 -m aiedbg scan cores --host {args.board_ip}\n"
            "or:  python3 ~/resnet_binary_client.py BOARD_IP --info",
            flush=True,
        )
        return 0

    aiedbg_args = args.aiedbg_args
    if not aiedbg_args:
        aiedbg_args = f"scan cores --host {args.board_ip}"

    user = args.ssh_user
    target = f"{user}@{args.farm_host}" if user else args.farm_host
    inner = f"python3 -m aiedbg {aiedbg_args}"
    ssh_cmd = ["ssh", target, inner]
    print("[lab_deploy_cli] Running:", " ".join(ssh_cmd), flush=True)
    r2 = subprocess.run(ssh_cmd)
    return r2.returncode


if __name__ == "__main__":
    raise SystemExit(main())
