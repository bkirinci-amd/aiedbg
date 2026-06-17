#!/usr/bin/env python3
"""Farm full deploy driver — subprocess to ``clients/aie_debug_attach.py``.

Purpose: Wrap XSDB/systest automation so users run ``aiedbg-deploy`` (pip) or this
script directly. Resolves default debug-server ``--elf`` from ``release/`` or the clone.

Usage: Requires ``/proj/systest/bin/systest`` on *this* host (usually ssh to farm). Ping/TCP
verification after deploy uses the farm host resolved from ``--board`` via cluster-ping (same as
``aie_debug_attach.py``). ``aie_debug_attach.py`` drives systest here; SSH is for checks/hints, not XSDB.

See: README.md **Deploy debugger**, ``aiedbg/unified_deploy.py``, architecture.md (lab stack).
"""

from __future__ import annotations

# Shown at top of --help only; plain text (argparse does not render markdown).
_ARGPARSE_DESCRIPTION = """\
Runs clients/aie_debug_attach.py: systest + XSDB.

Attach-only: default debug ELF + --board → load TCP debug server on an **idle** APU (see aie_debug_attach --help).
Reproduce: --boot-bin + --customer-elf → BOOT on console 1; with --com0-seconds > 0, UART on console 2
and customer XSDB on console 3 (or one SSH if SEC is 0). Add **--elf PATH** to the same command for one-shot
BOOT + customer + debug server (same job, no second BOOT). Without --elf, run attach-only afterward
(optionally use --keep-alive on the first job to hold the board between two invocations).
Self-contained: --boot-bin alone → BOOT.BIN containing complete application (no separate customer ELF needed).

Farm host for SSH ping/TCP checks is resolved from --board via cluster-ping (same as aie_debug_attach.py).

Examples:
  aiedbg-deploy --board BOARD --boot-bin PATH.BIN --customer-elf PATH.elf
  aiedbg-deploy --board BOARD --boot-bin PATH.BIN --customer-elf PATH.elf --elf PATH/debug_server.elf
  aiedbg-deploy --board BOARD --boot-bin PATH.BIN
  aiedbg-deploy --board BOARD
  aiedbg-deploy --board BOARD --then-cli --board-ip IP
"""

import argparse
import importlib.util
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


def _lookup_farm_host(repo: Path, board: str, board_type: str) -> str:
    """Resolve farm hostname for a systest board name (cluster-ping)."""
    attach = repo / "clients" / "aie_debug_attach.py"
    if not attach.is_file():
        return ""
    try:
        spec = importlib.util.spec_from_file_location("_lab_aie_attach", attach)
        if spec is None or spec.loader is None:
            return ""
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        found = mod.lookup_farm_host(board_type, board)
        return found or ""
    except Exception:
        return ""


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


def run_deploy(args: argparse.Namespace) -> int:
    """Run deploy using a populated argparse.Namespace (used by ``aiedbg-deploy``)."""
    repo = _repo_root()
    attach = repo / "clients" / "aie_debug_attach.py"
    if not attach.is_file():
        print("lab_deploy_cli: expected clients/aie_debug_attach.py next to scripts/", file=sys.stderr)
        return 2

    if not hasattr(args, "board_type") or not str(getattr(args, "board_type", "")).strip():
        # Extract device type from board name (e.g., vek280-5 -> vek280)
        if args.board and "-" in args.board:
            args.board_type = args.board.split("-")[0].lower()
        else:
            args.board_type = "vek280"  # fallback only

    host_mode = bool(getattr(args, "host", None))
    if host_mode and args.board.strip():
        print("lab_deploy_cli: --host and --board are mutually exclusive.", file=sys.stderr)
        return 2

    if not args.check_only and not args.board.strip() and not host_mode:
        print(
            "lab_deploy_cli: --board or --host is required unless using --check-only.",
            file=sys.stderr,
        )
        return 2

    # Allow --boot-bin alone (self-contained BOOT.BIN) or both together, but not --customer-elf alone
    if args.customer_elf is not None and args.boot_bin is None:
        print(
            "lab_deploy_cli: --customer-elf requires --boot-bin.",
            file=sys.stderr,
        )
        return 2

    if args.check_only and (args.boot_bin is not None or args.customer_elf is not None):
        print(
            "lab_deploy_cli: --check-only cannot be combined with --boot-bin / --customer-elf.",
            file=sys.stderr,
        )
        return 2

    if args.check_only and args.then_cli:
        print("lab_deploy_cli: --check-only cannot be combined with --then-cli.", file=sys.stderr)
        return 2

    farm_host = (args.farm_host or "").strip()
    if host_mode and not farm_host:
        farm_host = args.host.strip()
        print(f"[lab_deploy_cli] Using --host as farm host: {farm_host}", flush=True)
    elif not farm_host and args.board.strip():
        farm_host = _lookup_farm_host(repo, args.board.strip(), args.board_type)
        if farm_host:
            print(f"[lab_deploy_cli] Resolved farm host from board: {farm_host}", flush=True)

    cmd = [sys.executable, str(attach)]
    if farm_host:
        cmd.extend(["--farm-host", farm_host])
    cmd.extend(["--board-type", args.board_type])

    if args.check_only:
        cmd.append("--check-only")
        if args.board.strip():
            cmd.extend(["--board", args.board.strip()])
        cmd.extend(["--board-ip", args.board_ip])
    else:
        if host_mode:
            cmd.extend(["--host", args.host.strip()])
        else:
            cmd.extend(["--board", args.board.strip()])
        if args.boot_bin is not None:
            cmd.extend(
                [
                    "--boot-bin",
                    str(Path(args.boot_bin).expanduser().resolve()),
                ]
            )
            if args.customer_elf is not None:
                cmd.extend(
                    [
                        "--customer-elf",
                        str(Path(args.customer_elf).expanduser().resolve()),
                    ]
                )
            if args.elf is not None:
                cmd.extend(["--elf", str(Path(args.elf).expanduser().resolve())])
        else:
            try:
                elf = Path(args.elf) if args.elf else _default_elf(repo)
            except FileNotFoundError as e:
                print(f"lab_deploy_cli: {e}", file=sys.stderr)
                return 2
            cmd.extend(["--elf", str(elf.resolve())])
        ch = (getattr(args, "com0_farm_host", None) or "").strip()
        if ch:
            cmd.extend(["--com0-farm-host", ch])
        uh = (getattr(args, "uart_farm_host", None) or "").strip()
        if uh:
            cmd.extend(["--uart-farm-host", uh])
        if args.boot_bin is not None:
            cmd.extend(["--com0-seconds", str(float(getattr(args, "com0_seconds", 20.0)))])
            cmd.extend(
                ["--com0-idle-seconds", str(float(getattr(args, "com0_idle_seconds", 0.0)))]
            )
        cu = (getattr(args, "com0_user", None) or "").strip()
        if cu:
            cmd.extend(["--com0-user", cu])
        if getattr(args, "com0_live", False):
            cmd.append("--com0-live")
        cmd.extend(["--board-ip", args.board_ip])
        if getattr(args, "keep_alive", False):
            cmd.append("--keep-alive")


    print("[lab_deploy_cli] Running:", " ".join(cmd), flush=True)

    # Handle Ctrl+C gracefully for --keep-alive mode
    if getattr(args, "keep_alive", False):
        try:
            # Start process with proper Ctrl+C handling
            process = subprocess.Popen(cmd, cwd=str(repo))
            print(f"[lab_deploy_cli] Deployment started with PID {process.pid}")
            print("[lab_deploy_cli] Press Ctrl+C to stop deployment and power off board.")

            # Wait for process but handle interruption gracefully
            try:
                returncode = process.wait()
                if returncode != 0:
                    return returncode
            except KeyboardInterrupt:
                print("\n[lab_deploy_cli] Script interrupted by user.")
                # Terminate the deployment process
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                return 0
        except Exception as e:
            print(f"[lab_deploy_cli] Error starting deployment: {e}")
            return 1
    else:
        # Normal mode - interruption stops everything
        r = subprocess.run(cmd, cwd=str(repo))
        if r.returncode != 0:
            return r.returncode

    if not args.then_cli:
        return 0

    aiedbg_args = args.aiedbg_args
    if not aiedbg_args:
        aiedbg_args = f"scan cores --host {args.board_ip}"

    user = args.ssh_user
    target_host = farm_host or _lookup_farm_host(repo, args.board.strip(), args.board_type)
    if not target_host:
        print(
            "lab_deploy_cli: need a resolvable --board (cluster-ping) for --then-cli (SSH).",
            file=sys.stderr,
        )
        return 2
    target = f"{user}@{target_host}" if user else target_host
    inner = f"python3 -m aiedbg {aiedbg_args}"
    ssh_cmd = ["ssh", target, inner]
    print("[lab_deploy_cli] Running:", " ".join(ssh_cmd), flush=True)
    r2 = subprocess.run(ssh_cmd)
    return r2.returncode


def main() -> int:
    repo = _repo_root()
    attach = repo / "clients" / "aie_debug_attach.py"
    if not attach.is_file():
        print("lab_deploy_cli: expected clients/aie_debug_attach.py next to scripts/", file=sys.stderr)
        return 2

    p = argparse.ArgumentParser(
        description=_ARGPARSE_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--farm-host",
        default="",
        metavar="HOST",
        help="Override farm host for SSH/TCP verification (default: resolved from --board via cluster-ping)",
    )
    p.add_argument(
        "--board-type",
        default=None,
        help="Board type for cluster-ping when resolving farm host (auto-detected from board name)",
    )
    p.add_argument(
        "--board",
        default="",
        help="Systest board name (e.g. vek280-4, vek385-12). Used to resolve farm host for SSH checks when not passed explicitly.",
    )
    p.add_argument(
        "--host",
        default=None,
        metavar="HOST",
        help="SSH host running systest-client (alternative to --board). Console 1 connects via "
             "ssh HOST then runs systest-client; board name is parsed from the Systest prompt. "
             "Mutually exclusive with --board.",
    )
    p.add_argument(
        "--elf",
        type=Path,
        default=None,
        help="Debug server ELF. With --boot-bin + --customer-elf: same-run attach after customer load "
        "(omit for customer deployment only, then run attach-only separately).",
    )
    p.add_argument(
        "--board-ip",
        default=os.environ.get("AIEDBG_BOARD_IP", "10.10.70.10"),
        help="Board L2 IP for TCP checks and --then-cli (default: 10.10.70.10 or AIEDBG_BOARD_IP)",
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
    p.add_argument(
        "--boot-bin",
        type=Path,
        default=None,
        help="BOOT.BIN to program (full lab). Use with --customer-elf, or alone for self-contained BOOT.BIN.",
    )
    p.add_argument(
        "--customer-elf",
        type=Path,
        default=None,
        help="Customer ELF for A72 #0 (full lab). Optional with --boot-bin for self-contained BOOT.BIN.",
    )
    p.add_argument(
        "--check-only",
        action="store_true",
        help="Probe TCP :5555 via the farm; no XSDB attach or ELF load.",
    )
    p.add_argument(
        "--com0-farm-host",
        default=None,
        metavar="HOST",
        help="With --boot-bin: console-3 farm host for customer XSDB (SSH → systest-client → xsdb); "
        "forwarded to aie_debug_attach. If unset, defaults from cluster-ping for --board.",
    )
    p.add_argument(
        "--uart-farm-host",
        default=None,
        metavar="HOST",
        help="With --boot-bin and --com0-seconds > 0: console-2 UART-only SSH host. "
        "Forwarded to aie_debug_attach. Default: same as --com0-farm-host.",
    )
    p.add_argument(
        "--com0-seconds",
        type=float,
        default=20.0,
        metavar="SEC",
        help="With --boot-bin: if SEC > 0, console-2 COM0 after customer `tar`/`rst`/`dow`/`con` + SEC s "
        "after `con`, print when non-empty; SEC is 0 → one SSH for customer XSDB only (default %(default)s).",
    )
    p.add_argument(
        "--com0-user",
        default=None,
        metavar="USER",
        help="SSH user for --com0-farm-host (default: $USER).",
    )
    p.add_argument(
        "--com0-live",
        action="store_true",
        help="Stream console-2 XSDB over SSH during second-console load (passed to aie_debug_attach).",
    )
    p.add_argument(
        "--keep-alive",
        action="store_true",
        help="After deploy, wait for Enter before exiting systest (passed to aie_debug_attach; "
        "holds board between a reproduce run and a second attach-only run).",
    )
    args = p.parse_args()
    return run_deploy(args)


if __name__ == "__main__":
    raise SystemExit(main())
