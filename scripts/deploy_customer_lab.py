#!/usr/bin/env python3
"""Customer-only XSDB deploy (no debug-server ELF) — aiebaremetal deploydemo manual two-console style.

Purpose: ``device program`` boot image, ``dow`` customer ELF on APU #0, ``con``. Use when you
only need the app on the board, not TCP :5555. With ``--com0-farm-host`` / ``AIEDBG_COM0_HOST``,
PS UART (prints, errors, etc.) is streamed live to stdout like manual ``connect com0``.
Without COM0, use the tutorial second client by hand for serial. On failure, prints verbatim XSDB
+ full manual replay (systest + optional com0).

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
import threading
import time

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


# Heuristic for COM0 follow-up hint (avoid hardcoding one app’s log strings).
_UART_ERROR_HINT = re.compile(
    r"(?i)(\b(error|fatal|panic|assertion failed)\b|\[[^\]\n]{0,120}error[^\]\n]{0,120}\])"
)


def _com0_uart_suggests_failure(blob: str) -> bool:
    for line in (blob or "").splitlines():
        if _UART_ERROR_HINT.search(line):
            return True
    return False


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
    """Deploydemo manual two-console flow — generalized placeholders plus tutorial-style example lines."""
    boot_home = os.path.join(os.path.expanduser("~"), os.path.basename(boot_path))
    elf_home = os.path.join(os.path.expanduser("~"), os.path.basename(elf_path))
    user = os.environ.get("USER", "<USERNAME>")
    elf_base = os.path.basename(elf_home)
    print("\n=== Manual replay — deploydemo two-console flow ===", flush=True)
    print("If the automated log above is unclear, run these steps yourself.", flush=True)

    print("\n--- Generalized (replace <…> with your site; tar defaults are 11 / 6 on many VEK280 labs) ---", flush=True)
    print("\nSystest host (connection 1):", flush=True)
    print("  <you>@<systest-host>:~$ /proj/systest/bin/systest <BOARD>", flush=True)
    print("  [<BOARD>] Systest# power 0", flush=True)
    print("  [<BOARD>] Systest# power 1", flush=True)
    print("  [<BOARD>] Systest# xsdb", flush=True)
    print("  xsdb% conn", flush=True)
    print(f"  xsdb% tar <PROGRAM-TAR>     # this run: {program_tar}", flush=True)
    print(f"  xsdb% device program /home/<USERNAME>/<boot>.BIN     # this run: {boot_home}", flush=True)
    print("\nSecond client (connection 2) — after device program, before APU tar on systest host:", flush=True)
    print("  <you>@<second-client>:~$ ssh <COM0-FARM-HOST>", flush=True)
    print(
        "  <you>@<COM0-FARM-HOST>:~% /opt/systest/common/bin/systest-client   "
        "(prompt may be ~$ or ~% depending on shell)",
        flush=True,
    )
    print("  [<BOARD>] Systest# connect com0", flush=True)
    print("\nSystest host (connection 1, same XSDB session):", flush=True)
    print(f"  xsdb% tar <APU-TAR>     # this run: {apu_tar}", flush=True)
    print("  xsdb% rst -proc", flush=True)
    print(f"  xsdb% dow -force /home/<USERNAME>/<customer>.elf     # this run: {elf_home}", flush=True)
    print("  xsdb% con", flush=True)

    print("\n--- Tutorial-style transcript (example COM0 host; board/tar/elf from this run) ---", flush=True)
    print("\nOn second client console\n", flush=True)
    print("ssh muscaria18", flush=True)
    print("muscaria18:~% /opt/systest/common/bin/systest-client", flush=True)
    print(f"[{board}] Systest# connect com0", flush=True)
    print("\nOn systest host console:\n", flush=True)
    print("when i do:", flush=True)
    print(f"xsdb% tar {apu_tar}", flush=True)
    print("xsdb% rst -proc", flush=True)
    print(f"xsdb% dow -force /home/{user}/{elf_base}", flush=True)
    print("xsdb% con", flush=True)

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


def _com0_echo(chunks: list[str], s: str, *, mirror_stdout: bool) -> None:
    """Append COM0/setup text to transcript; optionally mirror to stdout (--com0-live)."""
    chunks.append(s)
    if mirror_stdout:
        sys.stdout.write(s)
        sys.stdout.flush()


def _com0_capture_worker(
    boardname: str,
    farm_host: str,
    ssh_user: str,
    chunks: list[str],
    stop_evt: threading.Event,
    *,
    mirror_stdout: bool,
) -> None:
    """Second-client flow: SSH → systest-client → connect com0; read UART until stop_evt.

    By default UART is only buffered (``chunks``) and printed once after ``con`` + wait so it does
    not interleave with XSDB. With ``mirror_stdout=True`` (--com0-live), also stream to stdout.
    """
    board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
    user = (ssh_user or os.environ.get("USER", "")).strip()
    if not user:
        _com0_echo(chunks, "\n[COM0] skipped: no SSH user (set --com0-user or $USER).\n", mirror_stdout=mirror_stdout)
        return
    target = f"{user}@{farm_host.strip()}"
    _com0_echo(chunks, f"\n[COM0] SSH {target} → systest-client → connect com0 …\n", mirror_stdout=mirror_stdout)
    try:
        c = pexpect.spawn(
            f"ssh -X -o StrictHostKeyChecking=no -o BatchMode=yes -o ConnectTimeout=20 {target}",
            encoding="utf-8",
            timeout=SYSTEST_TIMEOUT,
        )
        c.sendline("/opt/systest/common/bin/systest-client")
        idx = c.expect([board_prompt, pexpect.TIMEOUT, pexpect.EOF], timeout=SYSTEST_TIMEOUT)
        if idx != 0:
            _com0_echo(
                chunks,
                "\n[COM0] systest-client did not reach board prompt (timeout/EOF).\n",
                mirror_stdout=mirror_stdout,
            )
            try:
                c.close()
            except Exception:
                pass
            return
        c.sendline("connect com0")
        # Match board-test skill template (board_test_template.py): banner then UART stream.
        _com0_banner_patterns = [
            r"Connecting to device com0.*escape",
            r"Connecting to device com0",
            r"com0",
            pexpect.TIMEOUT,
        ]
        idx = c.expect(_com0_banner_patterns, timeout=SYSTEST_TIMEOUT)
        if idx == len(_com0_banner_patterns) - 1:
            _com0_echo(
                chunks,
                "\n[COM0] connect com0 timed out (still capture partial UART below).\n",
                mirror_stdout=mirror_stdout,
            )
        _com0_echo(
            chunks,
            "\n[COM0] — capturing UART (deferred print after `con` wait unless --com0-live) —\n",
            mirror_stdout=mirror_stdout,
        )
        while not stop_evt.is_set():
            try:
                piece = c.read_nonblocking(size=8192, timeout=1)
                if piece:
                    chunks.append(piece)
                    if mirror_stdout:
                        sys.stdout.write(piece)
                        sys.stdout.flush()
            except pexpect.TIMEOUT:
                continue
            except pexpect.EOF:
                _com0_echo(chunks, "\n[COM0] EOF\n", mirror_stdout=mirror_stdout)
                break
            except Exception as e:
                _com0_echo(chunks, f"\n[COM0] read error: {e}\n", mirror_stdout=mirror_stdout)
                break
        try:
            c.close()
        except Exception:
            pass
    except Exception as e:
        _com0_echo(chunks, f"\n[COM0] setup failed: {e}\n", mirror_stdout=mirror_stdout)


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
        help="SSH to this farm host in parallel for COM0 (deploydemo second client / COM0, e.g. muscaria18). "
        "UART capture (default: print with XSDB after --com0-seconds; use --com0-live to stream). "
        "Also set AIEDBG_COM0_HOST. Requires passwordless SSH.",
    )
    p.add_argument(
        "--com0-seconds",
        type=float,
        default=20.0,
        metavar="SEC",
        help="After `con`, keep reading COM0 for this many seconds (default 20). "
        "Default: COM0 is buffered and printed after this wait with XSDB; see --com0-live.",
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
        help="Stream COM0 bytes to stdout during capture (default: defer XSDB+COM0 to one block after wait).",
    )
    args = p.parse_args()

    boardname = args.board.strip()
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
    print(
        f"\n[Customer deploy] board={boardname} — XSDB is buffered during load. "
        "With COM0: UART is captured in parallel after `con` for --com0-seconds; XSDB + COM0 print "
        "together when that wait finishes (use --com0-live to stream UART during the wait). "
        "Without COM0: XSDB prints once at the end.\n",
        flush=True,
    )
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

    try:
        com0_thread: threading.Thread | None = None
        stop_com0 = threading.Event()
        com0_chunks: list[str] = []

        if args.no_power:
            _open_xsdb(child)
        else:
            _open_xsdb(child)
            print("[Step 2] Power cycling board...")
            child.sendline("exit")
            child.expect(board_prompt, timeout=30)
            child.sendline("power 0")
            child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
            time.sleep(2)
            child.sendline("power 1")
            child.expect(board_prompt, timeout=SYSTEST_TIMEOUT)
            time.sleep(3)
            _open_xsdb(child)

        print("[Step 3] conn, device program, load customer on APU (XSDB text at end of log).", flush=True)
        # Stop streaming here so we print each XSDB response once, clearly, not interleaved twice.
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

        com0_host = (args.com0_farm_host or "").strip() or os.environ.get(
            "AIEDBG_COM0_HOST", ""
        ).strip()
        if com0_host:
            print(
                f"[COM0] Parallel session: ssh → {com0_host} → systest-client → connect com0 "
                f"(deploydemo second client; UART for {args.com0_seconds:.0f}s after `con`).",
                flush=True,
            )
            stop_com0.clear()
            com0_thread = threading.Thread(
                target=_com0_capture_worker,
                args=(
                    boardname,
                    com0_host,
                    (args.com0_user or os.environ.get("USER", "") or ""),
                    com0_chunks,
                    stop_com0,
                ),
                kwargs={"mirror_stdout": args.com0_live},
                daemon=True,
            )
            com0_thread.start()
            time.sleep(2)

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

        print(
            "[Done] `con` issued — CPU left halted state. No debug-server ELF was loaded. "
            "Check COM0 / UART or TCP :5555 (after full deploy) for app progress or hangs.",
            flush=True,
        )
        if com0_thread is None:
            print(
                "[Note] Application UART / printf output does not appear in this log without COM0. "
                "XSDB dow section map / progress is not app stdout. Use --com0-farm-host or AIEDBG_COM0_HOST, "
                "or open a second terminal: systest-client → connect com0 (deploydemo two-console flow).",
                flush=True,
            )

        com0_blob = ""
        if com0_thread is not None:
            sec = max(0.5, float(args.com0_seconds))
            live = "streaming to stdout (--com0-live)" if args.com0_live else "buffered; full dump follows"
            print(
                f"\n[COM0] capturing UART in parallel for {sec:.1f}s after `con` ({live}) …",
                flush=True,
            )
            time.sleep(sec)
            stop_com0.set()
            com0_thread.join(timeout=25)
            com0_blob = "".join(com0_chunks)

        print("\n" + "=" * 72, flush=True)
        print(
            "Full transcript — XSDB (buffered during load) then COM0 (parallel capture; default print here)",
            flush=True,
        )
        print("=" * 72 + "\n", flush=True)
        _flush_xsdb_transcript(xsdb_log, subtitle="conn through `con`")
        xsdb_log.clear()

        if com0_thread is not None:
            print("--- COM0 / PS UART (same as manual: ssh → systest-client → connect com0) ---\n", flush=True)
            if com0_blob.strip():
                sys.stdout.write(com0_blob)
                if not com0_blob.endswith("\n"):
                    print()
            else:
                print("(no UART text captured — check SSH to com0 host, board name, or cable.)\n", flush=True)
            print("--- end COM0 ---\n", flush=True)
            if 0 < len(com0_blob.strip()) < 30:
                print(
                    "[COM0] Very little text after `con` — confirm COM0 host, board slot, and cable.\n",
                    flush=True,
                )
            if _com0_uart_suggests_failure(com0_blob):
                print(
                    "[COM0] UART includes lines that look like errors (e.g. ERROR/FATAL/PANIC or bracketed "
                    "[…error…] tags). Compare with a known-good log or the manual COM0 session.",
                    flush=True,
                )

        try:
            child.logfile_read = None
        except Exception:
            pass

        _print_outcome(
            True,
            boardname,
            boot_path,
            elf_path,
            "device program, rst -proc, dow, and con completed (no XSDB error markers in output)",
        )

        if args.keep_alive:
            print(
                "\n[Keep-alive] Press Enter to exit XSDB and systest "
                "(keeps this job open; then run attach from another shell only if your farm allows it, "
                "or use full debugger deploy in one job).",
                flush=True,
            )
            try:
                input()
            except EOFError:
                pass

        cleanup_systest_session(child, board_prompt)
        return 0
    except (pexpect.TIMEOUT, pexpect.EOF, Exception) as e:
        print(f"\n[ERROR] {e}", file=sys.stderr)
        cleanup_systest_session(child, board_prompt)
        _fail(f"exception or XSDB timeout: {e}", show_manual=True, child_obj=child)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
