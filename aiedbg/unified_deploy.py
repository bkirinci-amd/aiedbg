"""Console entry ``aiedbg-deploy`` — one command for customer-only or full debugger farm deploy.

Purpose: ``--board``, ``--boot-bin``, and ``--customer-elf`` for reproduce-only, or ``--board`` alone
(default debug ELF) for attach-only. Farm host for SSH/TCP checks is resolved via ``cluster-ping`` from
``--board`` (same as ``clients/aie_debug_attach.py``).

Usage:
  aiedbg-deploy --board DEVICE-N --boot-bin ~/b.BIN --customer-elf ~/app.elf
      → reproduce: BOOT + customer ELF only (then run ``aiedbg-deploy --board ...`` for TCP debug server).
  aiedbg-deploy --customer-only --board DEVICE-N --boot-bin ... --customer-elf ...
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
    board_type: str | None = None,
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
        def _extract_board_type_local(board_name: str) -> str:
            # Extract device type from board name (e.g., 'vek385-2' -> 'vek385')
            if not board_name:
                raise ValueError("Board name cannot be empty")
            return board_name.split('-')[0].lower()
        argv = [
            "deploy_customer_lab.py",
        ]
        if host:
            argv.extend(["--host", host.strip()])
        else:
            argv.extend(["--board", board])
        argv.extend([
            "--board-type",
            board_type or _extract_board_type_local(board),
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
        description="Board deployment: BOOT.BIN + customer ELF, or debug server only.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Common workflows:
  aiedbg-deploy --board DEVICE-N --boot-bin ~/DeviceBOOT.BIN --customer-elf ~/app.elf --com0-seconds 30 --keep-alive
  aiedbg-deploy --board DEVICE-N --boot-bin ~/SelfContainedBOOT.BIN --com0-seconds 30 --keep-alive
        """,
    )
    # Essential options (commonly used)
    essential = p.add_argument_group('Essential Options')
    essential.add_argument("--board", default=None, help="Systest board name (e.g. vek280-4, vek385-2)")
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
        help="BOOT.BIN (use with --customer-elf, or alone for self-contained BOOT.BIN)",
    )
    essential.add_argument(
        "--customer-elf",
        type=Path,
        default=None,
        help="Customer application A72 ELF",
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
    essential.add_argument(
        "--apu-core",
        type=int,
        choices=[0, 1],
        default=None,
        help="Force deployment on specific A72 core (0 or 1). Use 1 to avoid conflicts with user applications running on core 0.",
    )
    # Keep essential advanced options for functionality but don't show in help
    p.add_argument("--customer-only", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--farm-host", default=None, help=argparse.SUPPRESS)
    p.add_argument("--board-type", default=None, help=argparse.SUPPRESS)
    p.add_argument("--board-ip", default=None, help=argparse.SUPPRESS)
    p.add_argument("--elf", type=Path, default=None, help=argparse.SUPPRESS)
    p.add_argument("--then-cli", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--aiedbg-args", default=None, help=argparse.SUPPRESS)
    p.add_argument("--ssh-user", default=None, help=argparse.SUPPRESS)
    p.add_argument("--com0-farm-host", default=None, help=argparse.SUPPRESS)
    p.add_argument("--uart-farm-host", default=None, help=argparse.SUPPRESS)
    p.add_argument("--com0-idle-seconds", type=float, default=0.0, help=argparse.SUPPRESS)
    p.add_argument("--com0-user", default=None, help=argparse.SUPPRESS)
    p.add_argument("--com0-live", action="store_true", help=argparse.SUPPRESS)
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

    # Extract board type from board name if not provided
    board_type = args.board_type
    if board_type is None and args.board:
        from aiedbg.device_config import extract_device_type_from_board
        board_type = extract_device_type_from_board(args.board)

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
        board_type=board_type,
        com0_farm_host=args.com0_farm_host,
        uart_farm_host=args.uart_farm_host,
        com0_seconds=args.com0_seconds,
        com0_idle_seconds=getattr(args, "com0_idle_seconds", 0.0),
        com0_user=args.com0_user,
        com0_live=args.com0_live,
        keep_alive=bool(getattr(args, "keep_alive", False)),
        apu_core=getattr(args, "apu_core", None),
    )
    # Allow --boot-bin alone (self-contained BOOT.BIN) or both together, but not --customer-elf alone
    if args.customer_elf is not None and args.boot_bin is None:
        p.error("--customer-elf requires --boot-bin.")
    return int(mod.run_deploy(ns))


if __name__ == "__main__":
    raise SystemExit(main())
