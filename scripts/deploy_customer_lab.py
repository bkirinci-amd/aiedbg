#!/usr/bin/env python3
"""Customer-only XSDB deploy (no debug-server ELF) — lab two-console style.

**Console 1 (this host):** ``systest`` → ``power 0`` / ``power 1`` (unless ``--no-power``) → ``xsdb`` →
``conn`` → ``tar <program>`` → ``device program`` BOOT.BIN.

**Console 2 (optional):** When ``--com0-farm-host`` or ``AIEDBG_SECOND_CLIENT_HOST`` or legacy
``AIEDBG_COM0_HOST`` is set: ``ssh <farm>`` → ``systest-client`` → ``xsdb`` → ``conn`` → ``tar <apu>`` →
``rst -proc`` → ``dow -force`` customer ELF → ``con`` (same sequence many labs use for a *second*
XSDB connection). After ``con``, waits ``--com0-seconds`` as a settle timer (UART is not on this path).

Without a second-client host, the script uses **one** XSDB session on console 1 for program + APU load.

Usage: Invoked via ``aiedbg-deploy --customer-only`` or ``python3 scripts/deploy_customer_lab.py``.
Requires ``pexpect`` (``pip install ".[attach]"``). Run where ``/proj/systest/bin/systest`` works;
copies inputs to ``~/`` for XSDB paths. Override ``--program-tar`` / ``--apu-tar`` if ``targets`` differs.

See: README.md, buildfromsrc.md, ``aiedbg/unified_deploy.py``.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time

def lookup_farm_host_for_board(board_type: str, boardname: str) -> str:
    """Return the farm hostname for ``boardname`` from ``cluster-ping BOARDTYPE`` (column 2), or ""."""
    if os.environ.get("AIEDBG_COM0_NO_CLUSTER_DEFAULT", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return ""
    bt = (board_type or "vek280").strip()
    bn = (boardname or "").strip()
    if not bn:
        return ""
    try:
        result = subprocess.run(
            ["/proj/systest/bin/cluster-ping", bt],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception:
        return ""
    for line in (result.stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0] == bn:
            return parts[1].strip()
    return ""


try:
    import pexpect
except ImportError:
    print("Error: pexpect not found. Install with: pip install pexpect", file=sys.stderr)
    print('  Or: python3 -m pip install --user "aiedbg[attach]"', file=sys.stderr)
    sys.exit(1)

SYSTEST_BIN = "/proj/systest/bin/systest"
XSDB_ALT_PATH = "/everest/set_vnc_bkup/vnc/t50/es1/tools/Labtools/9999.0/bin/xsdb"
SYSTEST_TIMEOUT = int(os.environ.get("SYSTEST_TIMEOUT", "180"))
DEFAULT_PROGRAM_TAR = 11
DEFAULT_APU_TAR = 6

# If XSDB echoes these after device program / dow, treat step as failed even if we saw xsdb%.
_XSDB_FAIL_MARKERS = (
    "failed to download",
    "failed to program",
    "axi ap transaction error",
    "dap status",
    "cannot reset",
    "memory read error",
    "ap transaction timeout",
    "error: ",
)


def _xsdb_output_failed(text: str) -> bool:
    t = (text or "").lower()
    return any(m in t for m in _XSDB_FAIL_MARKERS)


def _xsdb_tail_for_display(buf: str | None, max_chars: int = 12000) -> str:
    """Text XSDB printed for the last command (pexpect `before`) — same as manual xsdb console."""
    if not buf:
        return ""
    t = buf.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(t) <= max_chars:
        return t
    return "...[truncated — open interactive xsdb on farm for full text]\n" + t[-max_chars:]


def _append_xsdb_step(
    xsdb_log: list[str],
    label: str,
    before_buf: str | None,
    *,
    skip_if_empty: bool = False,
) -> None:
    """Buffer XSDB command output; flushed after `con` when COM0 is on, else at end."""
    text = _xsdb_tail_for_display(before_buf)
    if not text.strip():
        if skip_if_empty:
            return
        text = "(no text captured before next xsdb% prompt — same as typing the command by hand)"
    xsdb_log.append(f"\n=== XSDB: {label} ===\n{text}\n=== end {label} ===\n")


def _flush_xsdb_transcript(
    xsdb_log: list[str],
    *,
    subtitle: str = "conn through con (includes dow section map / progress)",
) -> None:
    """Print buffered XSDB steps (normally once at end; may run before COM0 so UART is not buried)."""
    print("\n" + "=" * 72, flush=True)
    print(f"XSDB verbatim — {subtitle}", flush=True)
    print("=" * 72, flush=True)
    if xsdb_log:
        sys.stdout.write("".join(xsdb_log))
    else:
        print("(no XSDB bodies buffered)\n", flush=True)
    print("=" * 72 + "\n", flush=True)


def _print_manual_farm_replay_2_3(
    board: str, program_tar: int, apu_tar: int, boot_path: str, elf_path: str
) -> None:
    """Manual two-console XSDB flow (console 1 = BOOT; console 2 = customer on second host)."""
    boot_home = os.path.join(os.path.expanduser("~"), os.path.basename(boot_path))
    elf_home = os.path.join(os.path.expanduser("~"), os.path.basename(elf_path))
    user = os.environ.get("USER", "<USERNAME>")
    elf_base = os.path.basename(elf_home)
    print("\n=== Manual replay — two-console XSDB (console 1 reproduce, console 2 customer) ===", flush=True)
    print("If the automated log above is unclear, run these steps yourself.", flush=True)

    print("\n--- Console 1 (systest host where you run device program) ---", flush=True)
    print("  /proj/systest/bin/systest <BOARD>", flush=True)
    print("  [<BOARD>] Systest# power 0", flush=True)
    print("  [<BOARD>] Systest# power 1", flush=True)
    print("  [<BOARD>] Systest# xsdb", flush=True)
    print("  xsdb% conn", flush=True)
    print(f"  xsdb% tar <PROGRAM-TAR>     # this run: {program_tar}", flush=True)
    print(f"  xsdb% device program /home/<USERNAME>/<boot>.BIN     # e.g. {boot_home}", flush=True)

    print("\n--- Console 2 (second machine: ssh → systest-client → xsdb) ---", flush=True)
    print("  ssh <SECOND-CLIENT-HOST>   # e.g. muscaria17; env AIEDBG_COM0_HOST / AIEDBG_SECOND_CLIENT_HOST", flush=True)
    print("  /opt/systest/common/bin/systest-client", flush=True)
    print(f"  [{board}] Systest# xsdb", flush=True)
    print("  xsdb% conn", flush=True)
    print(f"  xsdb% tar <APU-TAR>     # this run: {apu_tar}", flush=True)
    print("  xsdb% rst -proc", flush=True)
    print(f"  xsdb% dow -force /home/<USERNAME>/<customer>.elf     # e.g. {elf_home}", flush=True)
    print("  xsdb% con", flush=True)

    print("\n--- Single-console variant (no second host) ---", flush=True)
    print("  After device program, on the same xsdb% session:", flush=True)
    print(f"  xsdb% tar {apu_tar}", flush=True)
    print("  xsdb% rst -proc", flush=True)
    print(f"  xsdb% dow -force /home/{user}/{elf_base}", flush=True)
    print("  xsdb% con", flush=True)

    print(
        f"\n(Tar numbers match this run: --program-tar {program_tar}, --apu-tar {apu_tar}; "
        "override if your `targets` differ.)",
        flush=True,
    )
    print("=== end manual replay ===\n", flush=True)


def _print_outcome(
    ok: bool,
    board: str,
    boot_path: str,
    elf_path: str,
    detail: str,
    *,
    xsdb_snippet: str | None = None,
    program_tar: int | None = None,
    apu_tar: int | None = None,
    show_manual_xsdb_recovery: bool = False,
) -> None:
    bar = "=" * 60
    if ok:
        print(f"\n{bar}")
        print("Customer deploy completed (exit 0).")
        print(f"  board={board}  boot={boot_path}  elf={elf_path}")
        print(f"  {detail}")
        print(bar + "\n", flush=True)
    else:
        snip = _xsdb_tail_for_display(xsdb_snippet)
        if snip.strip():
            print("\n=== XSDB: FAILED STEP — verbatim outcome (same text as manual xsdb) ===", flush=True)
            print(snip, flush=True)
            print("=== end FAILED STEP ===\n", flush=True)
        elif show_manual_xsdb_recovery:
            print(
                "\n=== XSDB: no response buffer for this failure — use manual path below ===\n",
                flush=True,
            )
        print(f"\n{bar}", file=sys.stderr)
        print("FAIL: XSDB / systest customer sequence did not complete", file=sys.stderr)
        print(f"  Board        : {board}", file=sys.stderr)
        print(f"  Boot image   : {boot_path}", file=sys.stderr)
        print(f"  Customer ELF : {elf_path}", file=sys.stderr)
        print(f"  Reason       : {detail}", file=sys.stderr)
        print("  Exit code    : non-zero", file=sys.stderr)
        print(
            "  (Verbatim XSDB messages, if any, are printed above on stdout.)",
            file=sys.stderr,
        )
        if show_manual_xsdb_recovery and program_tar is not None and apu_tar is not None:
            _print_manual_farm_replay_2_3(board, program_tar, apu_tar, boot_path, elf_path)
        print(bar + "\n", file=sys.stderr)


def copy_to_home(local_path: str, dest_name: str) -> str:
    """Copy file to ~/ so XSDB on the systest host sees the same path."""
    home = os.path.expanduser("~")
    dest = os.path.join(home, dest_name)
    src = os.path.abspath(os.path.expanduser(local_path))
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.copy2(src, dest)
        print(f"[Setup] {os.path.basename(src)} -> {dest}")
    return dest


def cleanup_systest_session(child, board_prompt: str) -> None:
    if child is None:
        return
    try:
        # Avoid dumping buffered XSDB tail to stdout when leaving the session (was interleaving
        # with the deferred COM0 / outcome block).
        child.logfile_read = None
    except Exception:
        pass
    try:
        if child.isalive():
            child.sendline("exit")
            child.expect(board_prompt, timeout=10)
    except (pexpect.TIMEOUT, pexpect.EOF, Exception):
        pass
    try:
        child.close()
    except Exception:
        pass


def resolve_second_client_host(cli_host: str | None, farm_default: str | None = None) -> str:
    """Farm host for console 2 (second XSDB).

    Precedence: ``--com0-farm-host``, ``AIEDBG_SECOND_CLIENT_HOST``, ``AIEDBG_COM0_HOST``,
    then ``farm_default`` (typically cluster-ping for ``--board``). Set
    ``AIEDBG_COM0_NO_CLUSTER_DEFAULT=1`` to skip the cluster-ping default.
    """
    return (
        (cli_host or "").strip()
        or os.environ.get("AIEDBG_SECOND_CLIENT_HOST", "").strip()
        or os.environ.get("AIEDBG_COM0_HOST", "").strip()
        or (farm_default or "").strip()
    )


def spawn_ssh_systest_xsdb(boardname: str, farm_host: str, ssh_user: str) -> pexpect.spawn | None:
    """Console 2: SSH → systest-client → xsdb%. Returns None on failure."""
    board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
    user = (ssh_user or os.environ.get("USER", "")).strip()
    if not user:
        print("[Console 2] skipped: no SSH user (set --com0-user or $USER).", flush=True)
        return None
    target = f"{user}@{farm_host.strip()}"
    print(f"\n[Console 2] ssh {target} → systest-client → xsdb …", flush=True)
    try:
        c = pexpect.spawn(
            f"ssh -X -o StrictHostKeyChecking=no -o BatchMode=yes -o ConnectTimeout=30 {target}",
            encoding="utf-8",
            timeout=SYSTEST_TIMEOUT,
        )
        c.logfile_read = sys.stdout
        c.sendline("/opt/systest/common/bin/systest-client")
        idx = c.expect([board_prompt, pexpect.TIMEOUT, pexpect.EOF], timeout=SYSTEST_TIMEOUT)
        if idx != 0:
            print("[Console 2] systest-client did not reach board prompt.", flush=True)
            try:
                c.close()
            except Exception:
                pass
            return None
        c.sendline("xsdb")
        idx = c.expect([r"xsdb%", r"Unrecognized", pexpect.TIMEOUT], timeout=20)
        if idx != 0:
            c.sendline(XSDB_ALT_PATH)
            c.expect(r"xsdb%", timeout=30)
        time.sleep(1)
        c.logfile_read = None
        return c
    except Exception as e:
        print(f"[Console 2] setup failed: {e}", flush=True)
        return None


def cleanup_ssh_xsdb_session(c: pexpect.spawn | None, boardname: str) -> None:
    """Best-effort exit xsdb → systest-client → close SSH child."""
    if c is None:
        return
    board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
    try:
        c.logfile_read = None
    except Exception:
        pass
    if not c.isalive():
        try:
            c.close()
        except Exception:
            pass
        return
    try:
        c.sendline("exit")
        c.expect([board_prompt, r"xsdb%", pexpect.TIMEOUT], timeout=15)
    except Exception:
        pass
    try:
        if c.isalive():
            c.sendline("exit")
            c.expect([pexpect.EOF, board_prompt, pexpect.TIMEOUT], timeout=15)
    except Exception:
        pass
    try:
        c.close()
    except Exception:
        pass


def run_second_console_customer_xsdb(
    child: pexpect.spawn,
    apu_tar: int,
    elf_path: str,
    xsdb_log: list[str],
    *,
    mirror_stdout: bool,
) -> tuple[bool, str | None]:
    """Console 2 XSDB: conn → tar → rst → dow → con. Returns (ok, error_detail)."""
    try:
        child.logfile_read = sys.stdout if mirror_stdout else None
        child.sendline("conn")
        child.expect(r"xsdb%", timeout=30)
        _append_xsdb_step(xsdb_log, "console2 xsdb% conn", child.before, skip_if_empty=True)

        child.sendline(f"tar {apu_tar}")
        child.expect(r"xsdb%", timeout=30)
        _append_xsdb_step(xsdb_log, f"console2 xsdb% tar {apu_tar}", child.before, skip_if_empty=True)

        child.sendline("rst -proc")
        child.expect(r"xsdb%", timeout=30)
        if _xsdb_output_failed(child.before or ""):
            return False, "console2 rst -proc reported an XSDB error"
        _append_xsdb_step(xsdb_log, "console2 xsdb% rst -proc", child.before, skip_if_empty=True)

        child.sendline(f"dow -force {elf_path}")
        idx = child.expect([r"xsdb%", pexpect.TIMEOUT], timeout=120)
        if idx != 0:
            return False, "console2 dow timed out"
        if _xsdb_output_failed(child.before or ""):
            return False, "console2 dow reported an XSDB error"
        _append_xsdb_step(xsdb_log, "console2 xsdb% dow -force …", child.before, skip_if_empty=True)

        child.sendline("con")
        child.expect(r"xsdb%", timeout=30)
        _append_xsdb_step(xsdb_log, "console2 xsdb% con", child.before, skip_if_empty=True)
        return True, None
    except Exception as e:
        return False, f"console2 XSDB exception: {e}"
    finally:
        try:
            child.logfile_read = None
        except Exception:
            pass


def _open_xsdb(child) -> None:
    print("[XSDB] Opening XSDB...")
    child.sendline("xsdb")
    idx = child.expect([r"xsdb%", r"Unrecognized", pexpect.TIMEOUT], timeout=15)
    if idx != 0:
        child.sendline(XSDB_ALT_PATH)
        child.expect(r"xsdb%", timeout=30)
    time.sleep(1)


def main() -> int:
    p = argparse.ArgumentParser(
        description="Systest/XSDB: program boot .BIN + load customer ELF only (no debug server).",
    )
    p.add_argument("--board", required=True, help="Systest board name (e.g. vek280-4)")
    p.add_argument(
        "--board-type",
        default=os.environ.get("BOARDTYPE", "vek280"),
        help="Board type for cluster-ping when inferring console-2 farm host (default: %(default)s)",
    )
    p.add_argument(
        "--boot-bin",
        required=True,
        help="Boot/PDI image for device program (e.g. testkernel.BIN)",
    )
    p.add_argument(
        "--customer-elf",
        required=True,
        help="Customer application ELF for APU #0 (e.g. main.elf)",
    )
    p.add_argument(
        "--program-tar",
        type=int,
        default=DEFAULT_PROGRAM_TAR,
        metavar="N",
        help=f"XSDB target before device program (default: {DEFAULT_PROGRAM_TAR})",
    )
    p.add_argument(
        "--apu-tar",
        type=int,
        default=DEFAULT_APU_TAR,
        metavar="N",
        help=f"XSDB target for customer dow (default: {DEFAULT_APU_TAR}, A72 #0 on many VEK280 setups)",
    )
    p.add_argument(
        "--no-power",
        action="store_true",
        help="Skip power 0/1 (board already up; single XSDB session from systest)",
    )
    p.add_argument(
        "--keep-alive",
        action="store_true",
        help="After con, wait for Enter before exiting XSDB/systest",
    )
    p.add_argument(
        "--com0-farm-host",
        default=None,
        metavar="HOST",
        help="Console 2 farm host: SSH here → systest-client → xsdb → load customer ELF. "
        "If omitted, same host as ``/proj/systest/bin/cluster-ping --board-type`` for this board "
        "(override with AIEDBG_COM0_HOST / AIEDBG_SECOND_CLIENT_HOST, or AIEDBG_COM0_NO_CLUSTER_DEFAULT=1 "
        "to use a single XSDB session on console 1). Requires passwordless SSH.",
    )
    p.add_argument(
        "--com0-seconds",
        type=float,
        default=20.0,
        metavar="SEC",
        help="When console 2 is used: seconds to wait after customer `con` there (settle; no UART on this path). "
        "Default 20.",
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
        help="Stream console 2 XSDB (ssh session) to stdout during the second-console load.",
    )
    args = p.parse_args()

    boardname = args.board.strip()
    farm_from_ping = lookup_farm_host_for_board(args.board_type, boardname)
    boot_local = os.path.abspath(os.path.expanduser(args.boot_bin))
    elf_local = os.path.abspath(os.path.expanduser(args.customer_elf))
    if not os.path.isfile(boot_local):
        print(f"Error: boot image not found: {boot_local}", file=sys.stderr)
        _print_outcome(False, boardname, boot_local, elf_local, "boot image not found")
        return 2
    if not os.path.isfile(elf_local):
        print(f"Error: customer ELF not found: {elf_local}", file=sys.stderr)
        _print_outcome(False, boardname, boot_local, elf_local, "customer ELF not found")
        return 2

    boot_path = copy_to_home(boot_local, os.path.basename(boot_local))
    elf_path = copy_to_home(elf_local, os.path.basename(elf_local))

    xsdb_log: list[str] = []

    def _fail(
        detail: str,
        *,
        xsdb_snippet: str | None = None,
        show_manual: bool = False,
        child_obj: pexpect.spawn | None = None,
    ) -> None:
        if xsdb_log:
            _flush_xsdb_transcript(xsdb_log)
            xsdb_log.clear()
            xsdb_snippet = None
        if child_obj is not None:
            try:
                child_obj.logfile_read = sys.stdout
            except Exception:
                pass
        buf = xsdb_snippet
        if buf is None and child_obj is not None:
            try:
                buf = child_obj.before
            except Exception:
                buf = None
        _print_outcome(
            False,
            boardname,
            boot_path,
            elf_path,
            detail,
            xsdb_snippet=buf,
            program_tar=args.program_tar,
            apu_tar=args.apu_tar,
            show_manual_xsdb_recovery=show_manual,
        )

    board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
    print(f"[Step 1] Connecting to systest {boardname}...")
    child = pexpect.spawn(f"{SYSTEST_BIN} {boardname}", encoding="utf-8", timeout=SYSTEST_TIMEOUT)
    child.logfile_read = sys.stdout
    fail_re = r"(Systest server exiting|exception during initialization|ERROR: Systest)"
    try:
        idx = child.expect(
            [board_prompt, fail_re, r"<<Job has been requeued", pexpect.EOF],
            timeout=SYSTEST_TIMEOUT,
        )
    except pexpect.TIMEOUT:
        print("\n[ERROR] Timeout waiting for systest prompt.", file=sys.stderr)
        cleanup_systest_session(child, board_prompt)
        _fail(
            "timeout waiting for systest board prompt",
            show_manual=True,
            child_obj=child,
        )
        return 1
    if idx != 0:
        print("\n[ERROR] systest failed before board prompt.", file=sys.stderr)
        cleanup_systest_session(child, board_prompt)
        _fail("systest failed before board prompt", show_manual=True, child_obj=child)
        return 1

    second_host = resolve_second_client_host(args.com0_farm_host, farm_from_ping)
    if second_host == farm_from_ping and farm_from_ping and not (args.com0_farm_host or "").strip():
        if not os.environ.get("AIEDBG_SECOND_CLIENT_HOST", "").strip() and not os.environ.get(
            "AIEDBG_COM0_HOST", ""
        ).strip():
            print(
                f"[Console 2] cluster-ping ({args.board_type}) -> using farm host {second_host!r} "
                f"for second XSDB (override: --com0-farm-host or AIEDBG_COM0_HOST).",
                flush=True,
            )
    child2: pexpect.spawn | None = None
    xsdb_log2: list[str] = []

    try:
        if args.no_power:
            _open_xsdb(child)
        else:
            print("[Step 2] power 0 / power 1 at Systest#, then XSDB …", flush=True)
            child.sendline("power 0")
            child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
            time.sleep(2)
            child.sendline("power 1")
            child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
            time.sleep(3)
            _open_xsdb(child)

        if second_host:
            print(
                "[Step 3] Console 1: conn + device program (BOOT only); "
                "customer ELF loads on console 2.",
                flush=True,
            )
        else:
            print("[Step 3] Single XSDB session: conn, device program, then APU load.", flush=True)
        child.logfile_read = None

        child.sendline("conn")
        child.expect(r"xsdb%", timeout=30)
        _append_xsdb_step(xsdb_log, "xsdb% conn", child.before, skip_if_empty=True)

        child.sendline(f"tar {args.program_tar}")
        child.expect(r"xsdb%", timeout=30)
        _append_xsdb_step(xsdb_log, f"xsdb% tar {args.program_tar}", child.before, skip_if_empty=True)

        print(f"[Step 3] device program {boot_path}")
        child.sendline(f"device program {boot_path}")
        idx = child.expect([r"xsdb%", pexpect.TIMEOUT], timeout=120)
        if idx != 0:
            print("[ERROR] device program timed out.", file=sys.stderr)
            cleanup_systest_session(child, board_prompt)
            _fail("device program timed out", show_manual=True, child_obj=child)
            return 1
        if _xsdb_output_failed(child.before or ""):
            print("[ERROR] device program reported an XSDB error.", file=sys.stderr)
            cleanup_systest_session(child, board_prompt)
            _fail(
                "device program output contained an XSDB error",
                xsdb_snippet=child.before,
                show_manual=True,
            )
            return 1
        _append_xsdb_step(xsdb_log, "xsdb% device program …", child.before, skip_if_empty=True)
        print("  [OK] device program returned to xsdb%", flush=True)
        time.sleep(3)

        if second_host:
            ssh_u = (args.com0_user or os.environ.get("USER", "") or "").strip()
            child2 = spawn_ssh_systest_xsdb(boardname, second_host, ssh_u)
            if child2 is None:
                cleanup_systest_session(child, board_prompt)
                _fail(
                    "could not open console 2 (SSH → systest-client → xsdb)",
                    show_manual=True,
                    child_obj=child,
                )
                return 1
            ok_c2, err_c2 = run_second_console_customer_xsdb(
                child2,
                args.apu_tar,
                elf_path,
                xsdb_log2,
                mirror_stdout=bool(args.com0_live),
            )
            if not ok_c2:
                cleanup_ssh_xsdb_session(child2, boardname)
                child2 = None
                cleanup_systest_session(child, board_prompt)
                _fail(err_c2 or "console 2 customer load failed", show_manual=True, child_obj=child)
                return 1
            settle = max(0.5, float(args.com0_seconds))
            print(
                f"[Console 2] post-`con` settle wait {settle:.1f}s (--com0-seconds; use serial elsewhere for UART).",
                flush=True,
            )
            time.sleep(settle)
        else:
            child.sendline(f"tar {args.apu_tar}")
            child.expect(r"xsdb%", timeout=30)
            _append_xsdb_step(xsdb_log, f"xsdb% tar {args.apu_tar}", child.before, skip_if_empty=True)
            child.sendline("rst -proc")
            child.expect(r"xsdb%", timeout=30)
            if _xsdb_output_failed(child.before or ""):
                print("[ERROR] rst -proc reported an XSDB error.", file=sys.stderr)
                cleanup_systest_session(child, board_prompt)
                _fail(
                    "rst -proc failed (check --apu-tar / A72 #0)",
                    xsdb_snippet=child.before,
                    show_manual=True,
                )
                return 1
            _append_xsdb_step(xsdb_log, "xsdb% rst -proc", child.before, skip_if_empty=True)

            print(f"[Step 3] dow -force {elf_path}")
            child.sendline(f"dow -force {elf_path}")
            idx = child.expect([r"xsdb%", pexpect.TIMEOUT], timeout=120)
            if idx != 0:
                print("[ERROR] dow timed out.", file=sys.stderr)
                cleanup_systest_session(child, board_prompt)
                _fail("dow timed out", show_manual=True, child_obj=child)
                return 1
            if _xsdb_output_failed(child.before or ""):
                print("[ERROR] dow reported an XSDB error.", file=sys.stderr)
                cleanup_systest_session(child, board_prompt)
                _fail(
                    "dow failed (FPD isolation / wrong tar / A72 not up)",
                    xsdb_snippet=child.before,
                    show_manual=True,
                )
                return 1
            _append_xsdb_step(xsdb_log, "xsdb% dow -force …", child.before, skip_if_empty=True)
            print("  [OK] dow returned to xsdb%", flush=True)

            child.sendline("con")
            child.expect(r"xsdb%", timeout=30)
            _append_xsdb_step(xsdb_log, "xsdb% con", child.before, skip_if_empty=True)
            print("[Done] `con` issued (single-console path).", flush=True)
            time.sleep(3)

        print("\n" + "=" * 72, flush=True)
        print(
            "Full transcript — console 1 (XSDB)"
            + (" + console 2" if second_host else " (single session)"),
            flush=True,
        )
        print("=" * 72 + "\n", flush=True)
        _flush_xsdb_transcript(
            xsdb_log,
            subtitle="console1: conn through device program (BOOT)"
            if second_host
            else "conn through `con`",
        )
        xsdb_log.clear()
        if second_host and xsdb_log2:
            _flush_xsdb_transcript(xsdb_log2, subtitle="console2: conn through customer `con`")

        try:
            child.logfile_read = None
        except Exception:
            pass

        ok_detail = (
            "console1: device program OK; console2: customer dow+con OK (no XSDB error markers)"
            if second_host
            else "device program, rst -proc, dow, and con completed (no XSDB error markers in output)"
        )
        _print_outcome(True, boardname, boot_path, elf_path, ok_detail)

        if args.keep_alive:
            print(
                "\n[Keep-alive] Press Enter to close console 2 (if any), then XSDB/systest on console 1 "
                "(keeps jobs open until you press Enter).",
                flush=True,
            )
            try:
                input()
            except EOFError:
                pass

        if child2 is not None:
            cleanup_ssh_xsdb_session(child2, boardname)
            child2 = None

        cleanup_systest_session(child, board_prompt)
        return 0
    except (pexpect.TIMEOUT, pexpect.EOF, Exception) as e:
        print(f"\n[ERROR] {e}", file=sys.stderr)
        if child2 is not None:
            cleanup_ssh_xsdb_session(child2, boardname)
        cleanup_systest_session(child, board_prompt)
        _fail(f"exception or XSDB timeout: {e}", show_manual=True, child_obj=child)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
