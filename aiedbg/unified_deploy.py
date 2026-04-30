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

# Import enhanced session
_CLIENTS_PATH = Path(__file__).resolve().parents[1] / "clients"
if str(_CLIENTS_PATH) not in sys.path:
    sys.path.insert(0, str(_CLIENTS_PATH))

from aie_debug_attach import EnhancedAttachSession

def create_enhanced_deploy_session(output_stream=None):
    """Create enhanced deployment session with natural console logging"""
    return EnhancedAttachSession(output_stream=output_stream)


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
            "--board",
            board,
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
        ]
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
    # Create enhanced session for natural console output
    enhanced_session = create_enhanced_deploy_session()

    repo = _repo_root()
    lab_script = repo / "scripts" / "lab_deploy_cli.py"
    if not lab_script.is_file():
        enhanced_session.log_command(f"aiedbg-deploy: lab_deploy_cli.py not found at {lab_script}")
        return 2

    p = argparse.ArgumentParser(
        prog="aiedbg-deploy",
        description="Farm deploy: ``--boot-bin`` + ``--customer-elf`` = BOOT + customer only; "
        "``--board`` alone = attach TCP debug server on an idle APU. "
        "``--customer-only`` runs deploy_customer_lab.py (same BOOT + customer, no attach).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Farm host for verification SSH is resolved from --board (cluster-ping). "
        "After reproduce-only, run ``aiedbg-deploy --board BOARD`` again for :5555. "
        "Local ``aiedbg`` through a farm TCP proxy: docs/examples/farm-proxy-setup.md.",
    )
    p.add_argument("--board", required=True, help="Systest board name (e.g. vek280-4)")
    p.add_argument(
        "--boot-bin",
        type=Path,
        default=None,
        help="Boot image for device program (with --customer-elf for reproduce-only; omit both for attach-only).",
    )
    p.add_argument(
        "--customer-elf",
        type=Path,
        default=None,
        help="Customer ELF for A72 #0 (with --boot-bin; omit both for attach-only default debug ELF).",
    )
    p.add_argument(
        "--customer-only",
        action="store_true",
        help="Run deploy_customer_lab.py: BOOT + customer only (requires --boot-bin and --customer-elf).",
    )
    p.add_argument(
        "--farm-host",
        default=None,
        metavar="HOST",
        help="Override farm host for SSH verification (default: resolved from --board via cluster-ping).",
    )
    p.add_argument(
        "--board-type",
        default="vek280",
        help="Board type for cluster-ping when resolving farm host (default: vek280)",
    )
    p.add_argument(
        "--board-ip",
        default=None,
        help="Board L2 IP for TCP checks (debugger only; default 10.10.70.10 or AIEDBG_BOARD_IP)",
    )
    p.add_argument("--elf", type=Path, default=None, help="Debug server ELF (debugger only)")
    p.add_argument(
        "--then-cli",
        action="store_true",
        help="After debugger deploy, SSH to farm and run python3 -m aiedbg",
    )
    p.add_argument("--aiedbg-args", default=None, help="Args for --then-cli")
    p.add_argument(
        "--ssh-user",
        default=None,
        help="SSH user for farm (default: $USER)",
    )
    p.add_argument(
        "--com0-farm-host",
        default=None,
        metavar="HOST",
        help="Console 3 farm host for customer XSDB (with --boot-bin). If omitted, cluster-ping for "
        "--board supplies the default farm. Env: AIEDBG_SECOND_CLIENT_HOST or AIEDBG_COM0_HOST; "
        "AIEDBG_COM0_NO_CLUSTER_DEFAULT=1 skips that default.",
    )
    p.add_argument(
        "--uart-farm-host",
        default=None,
        metavar="HOST",
        help="Console 2 farm host for UART-only SSH (with --boot-bin and --com0-seconds > 0). "
        "Defaults to same host as --com0-farm-host. Env: AIEDBG_UART_HOST.",
    )
    p.add_argument(
        "--com0-seconds",
        type=float,
        default=20.0,
        metavar="SEC",
        help="With a console-3 host: if SEC > 0, console-2 COM0 reads UART after customer `tar`/`rst`/`dow`/`con` "
        "plus after `con` until UART idle for ``--com0-idle-seconds`` or SEC capture window (``--com0-idle-seconds 0`` "
        "= full SEC window with background reader only); SEC is 0 → one SSH for customer XSDB only (default 20).",
    )
    p.add_argument(
        "--com0-idle-seconds",
        type=float,
        default=0.0,
        metavar="SEC",
        help="After `con`, end COM0 capture when no bytes for SEC (0 = full ``--com0-seconds`` window). Default %(default)s.",
    )
    p.add_argument(
        "--com0-user",
        default=None,
        metavar="USER",
        help="SSH user for --com0-farm-host / --uart-farm-host (default: $USER).",
    )
    p.add_argument(
        "--com0-live",
        action="store_true",
        help="Stream console-3 XSDB (ssh session) to stdout during the customer load.",
    )
    p.add_argument(
        "--keep-alive",
        action="store_true",
        help="After reproduce or attach, wait for Enter before exiting systest (holds reservation; "
        "use when a second terminal will run attach-only).",
    )
    args = p.parse_args()

    if args.customer_only:
        if args.boot_bin is None or args.customer_elf is None:
            p.error("--customer-only requires --boot-bin and --customer-elf")
        return _run_customer_lab(
            repo,
            args.board.strip(),
            args.boot_bin,
            args.customer_elf,
            board_type=args.board_type,
            com0_farm_host=args.com0_farm_host,
            uart_farm_host=args.uart_farm_host,
            com0_seconds=args.com0_seconds,
            com0_idle_seconds=getattr(args, "com0_idle_seconds", 0.0),
            com0_user=args.com0_user,
            com0_live=args.com0_live,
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
        board=args.board.strip(),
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
