"""Console entry ``aiedbg-deploy`` — one command for customer-only or full debugger farm deploy.

Purpose: ``--board``, ``--boot-bin``, and ``--customer-elf`` for reproduce-only, or ``--board`` alone
(default debug ELF) for attach-only. Farm host for SSH/TCP checks is resolved via ``cluster-ping`` from
``--board`` (same as ``clients/aie_debug_attach.py``).

Usage:
  aiedbg-deploy --board vek280-4 --boot-bin ~/b.BIN --customer-elf ~/app.elf
      → reproduce: BOOT + customer ELF only (then run ``aiedbg-deploy --board ...`` for TCP debug server).
  aiedbg-deploy --customer-only --board vek280-4 --boot-bin ... --customer-elf ...
      → same BOOT + customer path via deploy_customer_lab.py (no debug-server ELF).

See: README.md (full deploy), buildfromsrc.md (customer-only boot), ``scripts/lab_deploy_cli.py``,
``scripts/deploy_customer_lab.py``.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path



def _repo_root() -> Path:
    here = Path(__file__).resolve().parent.parent

    def is_aiedbg_repo(d: Path) -> bool:
        return (
            (d / "pyproject.toml").is_file()
            and (d / "scripts" / "lab_deploy_cli.py").is_file()
            and (d / "scripts" / "deploy_customer_lab.py").is_file()
        )

    start = Path.cwd().resolve()
    for d in [start, *start.parents]:
        if is_aiedbg_repo(d):
            return d
    return here


def _run_customer_lab(
    repo: Path,
    board: str,
    boot_bin: Path,
    customer_elf: Path,
    *,
    board_type: str = "vek280",
    com0_farm_host: str | None = None,
    uart_farm_host: str | None = None,
    com0_seconds: float = 20.0,
    com0_idle_seconds: float = 0.0,
    com0_user: str | None = None,
    com0_live: bool = False,
    host: str | None = None,
) -> int:
    script = repo / "scripts" / "deploy_customer_lab.py"
    if not script.is_file():
        print(f"aiedbg-deploy: deploy_customer_lab.py not found at {script}", file=sys.stderr)
        return 2
    spec = importlib.util.spec_from_file_location("deploy_customer_lab", script)
    if spec is None or spec.loader is None:
        print("aiedbg-deploy: could not load deploy_customer_lab.py", file=sys.stderr)
        return 2
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    old = sys.argv
    try:
        argv = [
            "deploy_customer_lab.py",
        ]
        if host:
            argv.extend(["--host", host.strip()])
        else:
            argv.extend(["--board", board])
        argv.extend([
            "--board-type",
            (board_type or "vek280").strip(),
            "--boot-bin",
            str(boot_bin.expanduser().resolve()),
            "--customer-elf",
            str(customer_elf.expanduser().resolve()),
            "--com0-seconds",
            str(com0_seconds),
            "--com0-idle-seconds",
            str(com0_idle_seconds),
        ])
        if com0_farm_host:
            argv.extend(["--com0-farm-host", com0_farm_host.strip()])
        if uart_farm_host:
            argv.extend(["--uart-farm-host", uart_farm_host.strip()])
        if com0_user:
            argv.extend(["--com0-user", com0_user.strip()])
        if com0_live:
            argv.append("--com0-live")
        sys.argv = argv
        return int(mod.main())
    finally:
        sys.argv = old


def main() -> int:
    repo = _repo_root()
    lab_script = repo / "scripts" / "lab_deploy_cli.py"
    if not lab_script.is_file():
        print(f"aiedbg-deploy: lab_deploy_cli.py not found at {lab_script}", file=sys.stderr)
        return 2

    p = argparse.ArgumentParser(
        prog="aiedbg-deploy",
        description="VEK280 farm deploy: SSH/XSDB from --board (and optional BOOT + customer).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Typical VEK280 flows:
  aiedbg-deploy --board vek280-4 --boot-bin ~/Vek280BOOT.BIN --customer-elf ~/vek280.elf --com0-seconds 30 --keep-alive
  aiedbg-deploy --board vek280-4
        """,
    )
    # Essential options (commonly used)
    essential = p.add_argument_group('Essential Options')
    essential.add_argument("--board", default=None, help="Systest name (e.g. vek280-4)")
    essential.add_argument(
        "--host",
        default=None,
        metavar="HOST",
        help="SSH host running systest-client (alternative to --board). Console 1 connects via "
             "ssh HOST then runs systest-client; board name is parsed from the Systest prompt. "
             "Mutually exclusive with --board.",
    )
    essential.add_argument(
        "--boot-bin",
        type=Path,
        default=None,
        help="BOOT.BIN (use with --customer-elf; omit both = attach debug server only)",
    )
    essential.add_argument(
        "--customer-elf",
        type=Path,
        default=None,
        help="Customer A72 ELF (with --boot-bin)",
    )
    essential.add_argument(
        "--com0-seconds",
        type=float,
        default=20.0,
        metavar="SEC",
        help="UART capture window after deploy (seconds; default 20)",
    )
    essential.add_argument(
        "--keep-alive",
        action="store_true",
        help="Wait for Enter before exit (keeps reservation)",
    )
    # Advanced options (rarely used)
    advanced = p.add_argument_group('Advanced Options')
    advanced.add_argument(
        "--customer-only",
        action="store_true",
        help="BOOT + customer path only (needs --boot-bin and --customer-elf)",
    )
    advanced.add_argument(
        "--farm-host",
        default=None,
        metavar="HOST",
        help="Farm SSH host (default: from --board lookup)",
    )
    advanced.add_argument(
        "--board-type",
        default="vek280",
        help="Lookup key for farm resolution (default %(default)s)",
    )
    advanced.add_argument(
        "--board-ip",
        default=None,
        help="Board IP for :5555 checks (default 10.10.70.10 or AIEDBG_BOARD_IP)",
    )
    advanced.add_argument("--elf", type=Path, default=None, help="Debug server ELF path")
    advanced.add_argument(
        "--then-cli",
        action="store_true",
        help="After attach, SSH to farm and run python3 -m aiedbg",
    )
    advanced.add_argument("--aiedbg-args", default=None, metavar="STR", help="Extra args for --then-cli")
    advanced.add_argument(
        "--ssh-user",
        default=None,
        metavar="USER",
        help="SSH user (default $USER)",
    )
    advanced.add_argument(
        "--com0-farm-host",
        default=None,
        metavar="HOST",
        help="Farm host for console-3 XSDB (default from board; env AIEDBG_COM0_HOST)",
    )
    advanced.add_argument(
        "--uart-farm-host",
        default=None,
        metavar="HOST",
        help="Farm host for UART SSH (default: com0 host; env AIEDBG_UART_HOST)",
    )
    advanced.add_argument(
        "--com0-idle-seconds",
        type=float,
        default=0.0,
        metavar="SEC",
        help="End COM0 early after SEC idle (0 = full --com0-seconds window; default 0)",
    )
    advanced.add_argument(
        "--com0-user",
        default=None,
        metavar="USER",
        help="SSH user for COM0/UART hosts (default $USER)",
    )
    advanced.add_argument(
        "--com0-live",
        action="store_true",
        help="Stream console-3 XSDB to stdout during customer load",
    )
    args = p.parse_args()

    if args.host and args.board:
        p.error("--host and --board are mutually exclusive.")
    if not args.host and not args.board:
        p.error("one of --board or --host is required.")

    if args.customer_only:
        if args.boot_bin is None or args.customer_elf is None:
            p.error("--customer-only requires --boot-bin and --customer-elf")
        return _run_customer_lab(
            repo,
            (args.board or "").strip(),
            args.boot_bin,
            args.customer_elf,
            board_type=args.board_type,
            com0_farm_host=args.com0_farm_host,
            uart_farm_host=args.uart_farm_host,
            com0_seconds=args.com0_seconds,
            com0_idle_seconds=getattr(args, "com0_idle_seconds", 0.0),
            com0_user=args.com0_user,
            com0_live=args.com0_live,
            host=args.host,
        )

    spec = importlib.util.spec_from_file_location("lab_deploy_cli", lab_script)
    if spec is None or spec.loader is None:
        print("aiedbg-deploy: could not load lab_deploy_cli.py", file=sys.stderr)
        return 2
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    import os

    board_ip = args.board_ip if args.board_ip is not None else os.environ.get(
        "AIEDBG_BOARD_IP", "10.10.70.10"
    )
    ssh_user = args.ssh_user if args.ssh_user is not None else os.environ.get("USER", "")

    ns = argparse.Namespace(
        farm_host=args.farm_host or "",
        board=(args.board or "").strip(),
        host=args.host,
        elf=args.elf,
        board_ip=board_ip,
        then_cli=args.then_cli,
        aiedbg_args=args.aiedbg_args,
        ssh_user=ssh_user,
        boot_bin=args.boot_bin,
        customer_elf=args.customer_elf,
        check_only=False,
        board_type=args.board_type,
        com0_farm_host=args.com0_farm_host,
        uart_farm_host=args.uart_farm_host,
        com0_seconds=args.com0_seconds,
        com0_idle_seconds=getattr(args, "com0_idle_seconds", 0.0),
        com0_user=args.com0_user,
        com0_live=args.com0_live,
        keep_alive=bool(getattr(args, "keep_alive", False)),
    )
    if (args.boot_bin is not None) ^ (args.customer_elf is not None):
        p.error("--boot-bin and --customer-elf must be given together, or omit both for attach-only.")
    return int(mod.run_deploy(ns))


if __name__ == "__main__":
    raise SystemExit(main())
