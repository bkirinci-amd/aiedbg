#!/usr/bin/env python3
"""Customer-only XSDB deploy (no debug-server ELF) — lab three-console style when ``--com0-seconds`` > 0.

**Console 1 (systest host):** ``/proj/systest/bin/systest <board>`` → ``power 0`` / ``power 1`` (unless
``--no-power``) → ``xsdb`` → ``conn`` → ``tar <program>`` (default 11) → ``device program`` BOOT.BIN.

**Console 2 (UART-only SSH, optional):** When ``--com0-seconds`` > 0 and a second farm host is used:
``ssh <uart-host>`` → ``systest-client`` → start ``uart_reader_loop`` → ``connect com0`` (so the connect banner
and all PS UART bytes are drained only by the reader; main thread does not ``expect`` on the PTY concurrently).
Then console 3 runs customer ``tar`` / ``rst`` / ``dow`` / ``con``, then
after ``con`` waits until UART is quiet for ``--com0-idle-seconds`` **or** ``--com0-seconds`` elapses
(whichever first; default **idle 0** = full ``--com0-seconds`` wall-clock window so slow PS UART after ``con`` is not cut off).
Default ``--uart-farm-host``
is the same host as console 3; set ``--uart-farm-host`` / ``AIEDBG_UART_HOST`` to a different machine if required.

**Console 3 (customer XSDB SSH):** ``--com0-farm-host`` / ``AIEDBG_SECOND_CLIENT_HOST`` /
``AIEDBG_COM0_HOST`` / cluster-ping → ``ssh`` → ``systest-client`` → ``xsdb`` → ``conn`` → ``tar <apu>``
→ ``rst -proc`` → ``dow -force`` → ``con``.

If ``--com0-seconds`` is 0, a single second SSH session runs customer XSDB only (no dedicated UART host).

Without any second farm host, the script uses **one** XSDB session on console 1 for program + APU load.

Usage: Invoked via ``aiedbg-deploy --customer-only`` or ``python3 -m aiedbg.deploy.customer_lab``.
Requires ``pexpect`` (a core dependency). Run where ``/proj/systest/bin/systest`` works;
copies inputs to ``~/`` for XSDB paths. Override ``--program-tar`` / ``--apu-tar`` if ``targets`` differs.

See: README.md, docs/deploy/build-from-source.md, ``aiedbg.deploy.unified``.
"""

from __future__ import annotations


# Runnable both as `python3 -m aiedbg.<pkg>.<mod>` (or the console script)
# and as a plain script path; see _bootstrap.py. No-op when imported.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from pathlib import Path

from aiedbg.deploy.farm_staging import prepare_xsdb_artifact

def lookup_farm_host_for_board(board_type: str, boardname: str) -> str:
    """Return the farm hostname for ``boardname`` from ``cluster-ping BOARDTYPE`` (column 2), or ""."""
    if os.environ.get("AIEDBG_COM0_NO_CLUSTER_DEFAULT", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        return ""
    bt = (board_type or "").strip()
    if not bt:
        return ""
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
    print('  Or: python3 -m pip install --user aiedbg', file=sys.stderr)
    sys.exit(1)

SYSTEST_BIN = "/proj/systest/bin/systest"
XSDB_ALT_PATH = "/everest/set_vnc_bkup/vnc/t50/es1/tools/Labtools/9999.0/bin/xsdb"
# Seconds: (1) wait for ``[board] Systest#`` after ``systest-client`` on SSH consoles 2–3,
# (2) several other systest/XSDB expects, (3) return to Systest# after ``exit`` from nested XSDB
# on the single-console COM0 path. COM0 *capture* duration is ``--com0-seconds``, not this value.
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


def _systest_leave_com0_to_prompt(child: pexpect.spawn, board_prompt: str) -> None:
    """Send Ctrl-C until Systest# returns (best-effort)."""
    for _ in range(3):
        try:
            try:
                child.sendcontrol("c")
            except AttributeError:
                child.send("\x03")
            idx = child.expect([board_prompt, pexpect.TIMEOUT], timeout=3)
            if idx == 0:
                return
        except (pexpect.TIMEOUT, pexpect.EOF, Exception):
            break


def _systest_connect_com0_stream(
    child: pexpect.spawn,
    board_prompt: str,
    seconds: float,
) -> bool:
    """At Systest#: ``connect com0``, print UART lines, then leave COM0 back to Systest#."""
    if seconds <= 0:
        return True
    try:
        child.logfile_read = None
    except Exception:
        pass
    _enter_com0_only(child, board_prompt, "2")

    deadline = time.time() + float(seconds)
    acc = ""
    while time.time() < deadline:
        wait = min(0.35, max(0.05, deadline - time.time()))
        if wait <= 0:
            break
        try:
            chunk = child.read_nonblocking(size=8192, timeout=wait)
        except pexpect.TIMEOUT:
            continue
        except pexpect.EOF:
            break
        if not chunk:
            continue
        acc += chunk
        while "\n" in acc:
            line, acc = acc.split("\n", 1)
            ln = line.rstrip("\r")
            if ln.strip():
                print(f"[COM0] {ln}", flush=True)
    tail = acc.rstrip("\r\n")
    if tail.strip():
        print(f"[COM0] {tail}", flush=True)

    _systest_leave_com0_to_prompt(child, board_prompt)
    try:
        child.expect(board_prompt, timeout=5)
    except Exception:
        return False
    return True


def _xsdb_squash_duplicate_lines(text: str) -> str:
    """Drop consecutive duplicate non-empty lines (rlwrap / echo often repeats the same line)."""
    if not text:
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    prev_key = None
    for line in lines:
        key = line.strip()
        if key and key == prev_key:
            continue
        out.append(line)
        if key:
            prev_key = key
    return "\n".join(out)


def _xsdb_tail_for_display(buf: str | None, max_chars: int = 12000) -> str:
    """Text XSDB printed for the last command (pexpect `before`) — same as manual xsdb console."""
    if not buf:
        return ""
    t = buf.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"\n{3,}", "\n", t)
    t = _xsdb_squash_duplicate_lines(t).strip()
    if len(t) <= max_chars:
        return t
    return "...[truncated — open interactive xsdb on farm for full text]\n" + t[-max_chars:]


def _xsdb_label_command_suffix(label: str) -> str:
    if "xsdb%" in label:
        return label.split("xsdb%", 1)[-1].strip()
    return label.strip()


def _strip_leading_xsdb_echo(text: str, label: str) -> str:
    """Drop first body line(s) when they repeat the command already implied by ``label`` (rlwrap echo)."""
    if not (text and text.strip() and label):
        return text
    suffix = _xsdb_label_command_suffix(label)
    if not suffix or suffix.endswith("…"):
        return text
    lines = text.strip().splitlines()
    while lines and lines[0].strip() == suffix:
        lines = lines[1:]
    return "\n".join(lines).strip()


def _append_xsdb_step(
    xsdb_log: list[str],
    label: str,
    before_buf: str | None,
    *,
    skip_if_empty: bool = False,
) -> None:
    """Buffer XSDB command output; flushed after `con` when COM0 is on, else at end."""
    text = _xsdb_tail_for_display(before_buf)
    text = _strip_leading_xsdb_echo(text, label)
    if not text.strip():
        if skip_if_empty:
            return
        text = "(no text captured before next xsdb% prompt — same as typing the command by hand)"
    xsdb_log.append(f"{label}\n{text}\n")


def polish_xsdb_transcript_text(s: str) -> str:
    """Remove rlwrap/pty noise and duplicate ``conn`` / ``tar N`` / ``rst -proc`` echoes in buffered XSDB logs."""
    if not s:
        return s
    t = s.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"\^J", "\n", t)
    t = re.sub(r"(?m)^onn\s*$", "", t)
    for _ in range(48):
        nt = re.sub(
            r"((?:console\d+\s+)?xsdb%\s+(conn|rst\s+-proc|tar\s+\d+))\s*\n+\2\s*(?=\n|$)",
            r"\1\n",
            t,
            flags=re.IGNORECASE | re.MULTILINE,
        )
        if nt == t:
            break
        t = nt
    for _ in range(48):
        nt = re.sub(
            r"(?m)^(conn|rst\s+-proc|tar\s+\d+)\s*\n+\1\s*$",
            r"\1\n",
            t,
            flags=re.IGNORECASE,
        )
        if nt == t:
            break
        t = nt
    t = _xsdb_squash_duplicate_lines(t)
    return t


def _flush_xsdb_transcript(
    xsdb_log: list[str],
    *,
    subtitle: str = "conn through con (includes dow section map / progress)",
) -> None:
    """Print buffered XSDB steps (normally once at end; may run before COM0 so UART is not buried)."""
    print(f"\n--- xsdb: {subtitle} ---", flush=True)
    if xsdb_log:
        joined = polish_xsdb_transcript_text("".join(xsdb_log))
        sys.stdout.write("\n" + joined)
        if joined and not joined.endswith("\n"):
            sys.stdout.write("\n")
    print("---", flush=True)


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

    print("\n--- Console 2 (UART-only machine; optional second SSH host) ---", flush=True)
    print("  ssh <UART-HOST>   # or same host as console 3; env AIEDBG_UART_HOST / --uart-farm-host", flush=True)
    print("  /opt/systest/common/bin/systest-client", flush=True)
    print(
        f"  [{board}] Systest# connect com0   # leave open; read UART from customer `tar` through `con` + "
        "`--com0-seconds` after `con`",
        flush=True,
    )

    print("\n--- Console 3 (customer XSDB; ssh → systest-client → xsdb) ---", flush=True)
    print("  ssh <CUSTOMER-XSDB-HOST>   # env AIEDBG_COM0_HOST / AIEDBG_SECOND_CLIENT_HOST / --com0-farm-host", flush=True)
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
    """Farm host for console 3 (customer XSDB over SSH).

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


def resolve_uart_farm_host(cli_uart: str | None, xsdb_farm: str) -> str:
    """Farm host for console 2 (UART-only SSH). Defaults to the same host as console 3 (``xsdb_farm``)."""
    return (
        (cli_uart or "").strip()
        or os.environ.get("AIEDBG_UART_HOST", "").strip()
        or (xsdb_farm or "").strip()
    )


def _print_systest_client_expect_pause(console_tag: str, boardname: str) -> None:
    """One-line hint before the quiet wait for the systest board shell."""
    tag = (console_tag or "?").strip() or "?"
    print(
        f"[Console {tag}] Waiting for systest-client / `{boardname}` Systest prompt (≤{SYSTEST_TIMEOUT}s)…",
        flush=True,
    )


def uart_reader_loop(
    child: pexpect.spawn,
    lines_out: list[str],
    lock: threading.Lock,
    stop_event: threading.Event,
    activity_ts: list[float] | None = None,
) -> None:
    """Background reader for console-2 COM0 (pexpect child must only be read here until stopped).

    If ``activity_ts`` is a one-element list ``[t]``, update ``activity_ts[0]`` to ``time.monotonic()`` under
    ``lock`` whenever raw bytes arrive (used for idle-based post-``con`` capture).
    """
    acc = ""
    while not stop_event.is_set():
        try:
            chunk = child.read_nonblocking(8192, timeout=0.35)
        except pexpect.TIMEOUT:
            continue
        except (pexpect.EOF, Exception):
            break
        if not chunk:
            continue
        if activity_ts is not None:
            with lock:
                activity_ts[0] = time.monotonic()
        # Many UART backends emit CR-only lines; normalize so we split into logical lines.
        acc += chunk.replace("\r\n", "\n").replace("\r", "\n")
        while "\n" in acc:
            line, acc = acc.split("\n", 1)
            ln = line.rstrip("\r").strip()
            if ln:
                with lock:
                    lines_out.append(ln)
    tail = acc.rstrip("\r\n").strip()
    if tail:
        with lock:
            lines_out.append(tail)
            if activity_ts is not None:
                activity_ts[0] = time.monotonic()


def wait_com0_wall_capture_window(max_wall_seconds: float, poll_interval: float = 0.2) -> None:
    """Hold the post-``con`` COM0 capture window open for up to ``max_wall_seconds`` wall-clock time.

    UART I/O happens only in ``uart_reader_loop`` (another thread). This call does **not** read the PTY here;
    it only waits so the reader can keep draining console 2 until the window ends.
    """
    deadline = time.monotonic() + max(0.0, float(max_wall_seconds))
    while True:
        now = time.monotonic()
        if now >= deadline:
            return
        time.sleep(min(float(poll_interval), max(0.0, deadline - now)))


def wait_com0_post_con_drain(
    *,
    activity_ts: list[float],
    lock: threading.Lock,
    max_wall_seconds: float,
    idle_quiet_seconds: float,
    poll_interval: float = 0.12,
) -> None:
    """After ``con``, return when COM0 has been idle ``idle_quiet_seconds`` or ``max_wall_seconds`` has elapsed.

    ``activity_ts[0]`` must be reset (under ``lock``) to ``time.monotonic()`` at the post-``con`` boundary before
    calling this so idle measures time since last byte **after** ``con``. UART reads run in ``uart_reader_loop``.
    """
    deadline = time.monotonic() + max(0.0, float(max_wall_seconds))
    idle_need = max(0.05, float(idle_quiet_seconds))
    while True:
        time.sleep(poll_interval)
        now = time.monotonic()
        if now >= deadline:
            return
        with lock:
            lr = activity_ts[0]
        if now - lr >= idle_need:
            return


def _enter_com0_only(
    child: pexpect.spawn,
    board_prompt: str,
    console_tag: str = "2",
    *,
    uart_reader_running: bool = False,
) -> None:
    """At ``Systest#``: send ``connect com0`` and (optionally) wait for connect banner.

    When ``uart_reader_running`` is True, a background ``uart_reader_loop`` is the **only** reader
    for this PTY — do **not** call ``expect()`` here (pexpect is not thread-safe for concurrent reads).
    Send ``connect com0`` and sleep so the reader captures the full systest banner and UART stream.
    """
    _ = board_prompt  # Parameter required for interface consistency but not used
    t = (console_tag or "2").strip() or "2"
    print(f"[Console {t}] connect com0", flush=True)
    child.sendline("connect com0")
    if uart_reader_running:
        time.sleep(1.2)
        return
    time.sleep(0.45)
    try:
        child.expect(
            [
                "(?i)connection established",
                "(?i)already connected",
                "(?i)connected to com",
                pexpect.TIMEOUT,
            ],
            timeout=2,
        )
    except (pexpect.TIMEOUT, pexpect.EOF, Exception):
        pass


def spawn_ssh_systest_uart_only(
    boardname: str,
    farm_host: str,
    ssh_user: str,
    *,
    defer_com0_connect: bool = False,
) -> pexpect.spawn | None:
    """Console 2: SSH → systest-client → optional ``connect com0`` (UART only; no ``xsdb``).

    When ``defer_com0_connect`` is True, return at ``Systest#`` **without** sending ``connect com0``.
    The caller must start ``uart_reader_loop`` on this child first, then call ``_enter_com0_only``
    so the connect banner and all UART bytes are drained only by the reader (demo / COM0 transcript).
    """
    board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
    user = (ssh_user or os.environ.get("USER", "")).strip()
    if not user:
        print("[Console 2] skipped: no SSH user (set --com0-user or $USER).", flush=True)
        return None
    target = f"{user}@{farm_host.strip()}"
    print(f"\n[Console 2] ssh {target} (SSH banners suppressed for readable logs)", flush=True)
    print("[Console 2] /opt/systest/common/bin/systest-client", flush=True)
    _print_systest_client_expect_pause("2", boardname)
    try:
        c = pexpect.spawn(
            f"ssh -X -o StrictHostKeyChecking=no -o BatchMode=yes -o ConnectTimeout=30 {target}",
            encoding="utf-8",
            codec_errors="replace",
            timeout=SYSTEST_TIMEOUT,
        )
        c.logfile_read = None
        c.sendline("/opt/systest/common/bin/systest-client")
        idx = c.expect([board_prompt, pexpect.TIMEOUT, pexpect.EOF], timeout=SYSTEST_TIMEOUT)
        if idx != 0:
            print("[Console 2] systest-client did not reach board prompt.", flush=True)
            try:
                c.close()
            except Exception:
                pass
            return None
        if not defer_com0_connect:
            _enter_com0_only(c, board_prompt, "2", uart_reader_running=False)
        return c
    except Exception as e:
        print(f"[Console 2] UART setup failed: {e}", flush=True)
        return None


def cleanup_ssh_uart_session(c: pexpect.spawn | None, boardname: str) -> None:
    """Leave COM0, exit systest-client, close SSH (console-2 UART-only session)."""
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
    _systest_leave_com0_to_prompt(c, board_prompt)
    try:
        c.sendline("exit")
        c.expect([pexpect.EOF, board_prompt, pexpect.TIMEOUT], timeout=15)
    except Exception:
        pass
    try:
        if c.isalive():
            c.sendline("exit")
            c.expect([pexpect.EOF, pexpect.TIMEOUT], timeout=10)
    except Exception:
        pass
    try:
        c.close()
    except Exception:
        pass


def spawn_ssh_systest_xsdb(
    boardname: str,
    farm_host: str,
    ssh_user: str,
    com0_seconds: float = 0.0,
    console_label: str = "2",
) -> pexpect.spawn | None:
    """SSH → systest-client → ``xsdb%`` (customer XSDB). ``com0_seconds`` kept for API compat (ignored)."""
    _ = com0_seconds
    tag = console_label.strip() or "2"
    board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
    user = (ssh_user or os.environ.get("USER", "")).strip()
    if not user:
        print(f"[Console {tag}] skipped: no SSH user (set --com0-user or $USER).", flush=True)
        return None
    target = f"{user}@{farm_host.strip()}"
    print(f"\n[Console {tag}] ssh {target} (SSH banners suppressed for readable logs)", flush=True)
    print(f"[Console {tag}] /opt/systest/common/bin/systest-client", flush=True)
    _print_systest_client_expect_pause(tag, boardname)
    try:
        c = pexpect.spawn(
            f"ssh -X -o StrictHostKeyChecking=no -o BatchMode=yes -o ConnectTimeout=30 {target}",
            encoding="utf-8",
            codec_errors="replace",
            timeout=SYSTEST_TIMEOUT,
        )
        c.logfile_read = None
        c.sendline("/opt/systest/common/bin/systest-client")
        idx = c.expect([board_prompt, pexpect.TIMEOUT, pexpect.EOF], timeout=SYSTEST_TIMEOUT)
        if idx != 0:
            print(f"[Console {tag}] systest-client did not reach board prompt.", flush=True)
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
        time.sleep(0.2)
        c.logfile_read = None
        return c
    except Exception as e:
        print(f"[Console {tag}] setup failed: {e}", flush=True)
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
    boardname: str,
    com0_seconds: float = 0.0,
    mirror_stdout: bool,
    transcript_tag: str = "console2",
) -> tuple[bool, str | None]:
    """Customer XSDB: ``connect to existing hw_server`` → ``tar`` → ``rst`` → ``dow`` → ``con``; optional COM0 after ``con`` on same PTY."""
    lab = (transcript_tag or "console2").strip() or "console2"
    board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
    try:
        child.logfile_read = sys.stdout if mirror_stdout else None

        # Connect to existing hw_server (started by Console 1)
        # Retry connection in case hw_server is still starting up
        connected = False
        for attempt in range(3):
            child.sendline("connect -url TCP:127.0.0.1:3121")
            index = child.expect([r"xsdb%", "Error", "Connection refused"], timeout=15)
            if index == 0:
                connected = True
                break
            if attempt < 2:  # Not last attempt
                time.sleep(2)  # Wait before retry

        if not connected:
            raise RuntimeError(f"XSDB connection to existing hw_server failed in {lab}")
        _append_xsdb_step(xsdb_log, f"{lab} xsdb% connect (to existing hw_server)", child.before, skip_if_empty=True)

        child.sendline(f"tar {apu_tar}")
        child.expect(r"xsdb%", timeout=30)
        _append_xsdb_step(xsdb_log, f"{lab} xsdb% tar {apu_tar}", child.before, skip_if_empty=True)

        child.sendline("rst -proc")
        child.expect(r"xsdb%", timeout=30)
        if _xsdb_output_failed(child.before or ""):
            return False, f"{lab} rst -proc reported an XSDB error"
        _append_xsdb_step(xsdb_log, f"{lab} xsdb% rst -proc", child.before, skip_if_empty=True)

        child.sendline(f"dow -force {elf_path}")
        idx = child.expect([r"xsdb%", pexpect.TIMEOUT], timeout=120)
        if idx != 0:
            return False, f"{lab} dow timed out"
        if _xsdb_output_failed(child.before or ""):
            return False, f"{lab} dow reported an XSDB error"
        _append_xsdb_step(xsdb_log, f"{lab} xsdb% dow -force …", child.before, skip_if_empty=True)

        child.sendline("con")
        child.expect(r"xsdb%", timeout=30)
        _append_xsdb_step(xsdb_log, f"{lab} xsdb% con", child.before, skip_if_empty=True)

        settle = max(0.5, float(com0_seconds))
        try:
            child.logfile_read = None
        except Exception:
            pass
        if com0_seconds > 0:
            child.sendline("exit")
            try:
                child.expect([board_prompt, pexpect.TIMEOUT], timeout=SYSTEST_TIMEOUT)
            except Exception as e:
                return False, f"{lab}: exit xsdb after con failed: {e}"
            _systest_connect_com0_stream(child, board_prompt, settle)
            child.sendline("xsdb")
            idx = child.expect([r"xsdb%", r"Unrecognized", pexpect.TIMEOUT], timeout=SYSTEST_TIMEOUT)
            if idx != 0:
                child.sendline(XSDB_ALT_PATH)
                child.expect(r"xsdb%", timeout=SYSTEST_TIMEOUT)
            time.sleep(0.2)
        else:
            time.sleep(settle)
        return True, None
    except Exception as e:
        return False, f"{lab} XSDB exception: {e}"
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
    p.add_argument("--board", default=None, help="Systest board name (e.g. vek280-4)")
    p.add_argument(
        "--host",
        default=None,
        metavar="HOST",
        help="SSH host running systest-client (alternative to --board). Console 1 connects via "
             "ssh HOST then runs systest-client; board name is parsed from the Systest prompt. "
             "Mutually exclusive with --board.",
    )
    p.add_argument(
        "--board-type",
        default=None,
        help="Board type for cluster-ping when inferring console-3 farm host (auto-detected from board name if not specified)",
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
        help="After deployment, exit script cleanly without powering off board (board stays running for manual control)",
    )
    p.add_argument(
        "--com0-farm-host",
        default=None,
        metavar="HOST",
        help="Console 3 farm host: SSH → systest-client → xsdb → customer `tar` / `rst` / `dow` / `con`. "
        "If omitted, same host as ``cluster-ping`` for this board (override: AIEDBG_COM0_HOST / "
        "AIEDBG_SECOND_CLIENT_HOST; disable default: AIEDBG_COM0_NO_CLUSTER_DEFAULT=1). "
        "Requires passwordless SSH.",
    )
    p.add_argument(
        "--uart-farm-host",
        default=None,
        metavar="HOST",
        help="Console 2 farm host: SSH → systest-client → `connect com0` only (UART capture). "
        "When ``--com0-seconds`` > 0, defaults to the same host as ``--com0-farm-host`` / cluster-ping "
        "(two SSH sessions). Override with ``AIEDBG_UART_HOST`` or this flag (e.g. a different lab PC).",
    )
    p.add_argument(
        "--com0-seconds",
        type=float,
        default=20.0,
        metavar="SEC",
        help="When a second farm host is used: if SEC > 0, open console-2 `connect com0` before console-3 "
        "XSDB; a background reader captures PS UART during the customer load and after `con` until UART is "
        "quiet for ``--com0-idle-seconds`` or SEC seconds of capture window elapse (whichever first; "
        "``--com0-idle-seconds 0`` = hold the window for SEC wall-clock only while the reader runs). "
        "If SEC is 0, one SSH for customer XSDB only (no UART host). Default 20.",
    )
    p.add_argument(
        "--com0-idle-seconds",
        type=float,
        default=0.0,
        metavar="SEC",
        help="After customer `con`, end COM0 capture when no bytes arrive for SEC (UART idle), unless "
        "`--com0-seconds` max capture window hits first. Default 0 = full ``--com0-seconds`` wall-clock window "
        "(recommended for demos; PS UART often stays quiet >2s after `con` before boot lines). "
        "Set >0 (e.g. 2) to stop early once UART goes quiet.",
    )
    p.add_argument(
        "--com0-user",
        default=None,
        metavar="USER",
        help="SSH user for --com0-farm-host and --uart-farm-host (default: $USER).",
    )
    p.add_argument(
        "--com0-live",
        action="store_true",
        help="Stream console-3 XSDB (ssh session) to stdout during the customer load.",
    )
    args = p.parse_args()

    # Extract device type from board name if not specified
    if args.board_type is None and args.board:
        # Extract device type from board name (e.g., 'vek385-2' -> 'vek385')
        args.board_type = args.board.split('-')[0].lower() if '-' in args.board else args.board.lower()

    if args.host and args.board:
        p.error("--host and --board are mutually exclusive.")
    if not args.host and not args.board:
        p.error("one of --board or --host is required.")

    host_mode = bool(args.host)
    if host_mode:
        boardname = ""  # will be parsed from systest-client prompt
        farm_from_ping = args.host.strip()
    else:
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

    com0_user = (getattr(args, "com0_user", None) or os.environ.get("USER", "") or "").strip()

    def _ensure_auth(target: str) -> None:
        from aiedbg.deploy.attach import ensure_ssh_key_auth

        ensure_ssh_key_auth(target)

    try:
        boot_path = prepare_xsdb_artifact(
            boot_local,
            os.path.basename(boot_local),
            farm_from_ping or None,
            com0_user or None,
            ensure_auth=_ensure_auth if farm_from_ping else None,
        )
        elf_path = prepare_xsdb_artifact(
            elf_local,
            os.path.basename(elf_local),
            farm_from_ping or None,
            com0_user or None,
            ensure_auth=_ensure_auth if farm_from_ping else None,
        )
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"Error: could not stage deploy artifacts: {exc}", file=sys.stderr)
        _print_outcome(False, boardname, boot_local, elf_local, str(exc))
        return 2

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

    if host_mode:
        # --host mode: SSH to host, run systest-client, parse board name from prompt
        ssh_user = (args.com0_user or os.environ.get("USER", "") or "").strip()
        ssh_target = f"{ssh_user}@{args.host.strip()}" if ssh_user else args.host.strip()
        print(f"[Step 1] ssh {ssh_target} → systest-client (--host mode)")
        child = pexpect.spawn(
            f"ssh -X -o StrictHostKeyChecking=no -o BatchMode=yes -o ConnectTimeout=30 {ssh_target}",
            encoding="utf-8",
            codec_errors="replace",
            timeout=SYSTEST_TIMEOUT,
        )
        child.logfile_read = sys.stdout
        child.sendline("/opt/systest/common/bin/systest-client")
        generic_prompt = r'\[([a-zA-Z0-9][a-zA-Z0-9._-]*)\]\s*Systest[#>]'
        fail_re = r"(Systest server exiting|exception during initialization|ERROR: Systest)"
        try:
            idx = child.expect(
                [generic_prompt, fail_re, pexpect.EOF],
                timeout=SYSTEST_TIMEOUT,
            )
        except pexpect.TIMEOUT:
            print("\n[ERROR] Timeout waiting for systest-client prompt (--host mode).", file=sys.stderr)
            try:
                child.close()
            except Exception:
                pass
            _fail("timeout waiting for systest-client board prompt (--host mode)", show_manual=True)
            return 1
        if idx != 0:
            print("\n[ERROR] systest-client did not reach board prompt (--host mode).", file=sys.stderr)
            try:
                child.close()
            except Exception:
                pass
            _fail("systest-client failed before board prompt (--host mode)", show_manual=True)
            return 1
        boardname = child.match.group(1).strip()
        board_prompt = rf"\[{re.escape(boardname)}\]\s*Systest[#>]"
        print(f"[Step 1] Parsed board name from systest-client prompt: {boardname}", flush=True)
    else:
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
                f"[Console 3] cluster-ping ({args.board_type}) -> using farm host {second_host!r} "
                f"for customer XSDB.",
                flush=True,
            )
    child2: pexpect.spawn | None = None
    uart_child: pexpect.spawn | None = None
    uart_stop_ev: threading.Event | None = None
    uart_thread: threading.Thread | None = None
    uart_lines_buf: list[str] = []
    uart_lock = threading.Lock()
    xsdb_log2: list[str] = []
    uart_split_mode = bool(second_host and float(args.com0_seconds) > 0)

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
            if uart_split_mode:
                print(
                    "[Step 3] Console 1: conn + device program (BOOT only); "
                    "console 2 = UART (SSH); console 3 = customer XSDB (SSH).",
                    flush=True,
                )
            else:
                print(
                    "[Step 3] Console 1: conn + device program (BOOT only); "
                    "customer ELF on one second-client XSDB (console 3).",
                    flush=True,
                )
        else:
            print("[Step 3] Single XSDB session: connect to existing hw_server, device program, then APU load.", flush=True)
        child.logfile_read = None

        # Connect to existing hw_server (started by Console 1)
        # Retry connection in case hw_server is still starting up
        connected = False
        for attempt in range(3):
            child.sendline("connect -url TCP:127.0.0.1:3121")
            index = child.expect([r"xsdb%", "Error", "Connection refused"], timeout=15)
            if index == 0:
                connected = True
                break
            if attempt < 2:  # Not last attempt
                time.sleep(2)  # Wait before retry

        if not connected:
            raise RuntimeError("XSDB connection to existing hw_server failed")
        _append_xsdb_step(xsdb_log, "xsdb% connect (to existing hw_server)", child.before, skip_if_empty=True)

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
            if uart_split_mode:
                cs = float(args.com0_seconds)
                idle_s = float(getattr(args, "com0_idle_seconds", 0.0) or 0.0)
                uart_host = resolve_uart_farm_host(getattr(args, "uart_farm_host", None), second_host)
                if uart_host != second_host:
                    print(
                        f"[Console 2] UART SSH host: {uart_host!r}  |  "
                        f"[Console 3] customer XSDB SSH host: {second_host!r}",
                        flush=True,
                    )
                print(
                    "[Step 3] Console 2: ssh → systest-client → `connect com0` (before console 3 XSDB).",
                    flush=True,
                )
                uart_child = spawn_ssh_systest_uart_only(
                    boardname, uart_host, ssh_u, defer_com0_connect=True
                )
                if uart_child is None:
                    cleanup_systest_session(child, board_prompt)
                    _fail(
                        "could not open console 2 (UART: SSH → systest-client → connect com0)",
                        show_manual=True,
                        child_obj=child,
                    )
                    return 1
                uart_stop_ev = threading.Event()
                uart_activity_ts: list[float] = [time.monotonic()]
                uart_thread = threading.Thread(
                    target=uart_reader_loop,
                    args=(uart_child, uart_lines_buf, uart_lock, uart_stop_ev, uart_activity_ts),
                    daemon=True,
                    name="aiedbg-uart-com0",
                )
                uart_thread.start()
                _enter_com0_only(uart_child, board_prompt, "2", uart_reader_running=True)
                print(
                    f"[Step 3] Console 3: ssh → {second_host} → systest-client → xsdb → customer load …",
                    flush=True,
                )
                child2 = spawn_ssh_systest_xsdb(
                    boardname, second_host, ssh_u, 0.0, console_label="3"
                )
                if child2 is None:
                    uart_stop_ev.set()
                    try:
                        uart_thread.join(timeout=5)
                    except Exception:
                        pass
                    uart_thread = None
                    uart_stop_ev = None
                    cleanup_ssh_uart_session(uart_child, boardname)
                    uart_child = None
                    cleanup_systest_session(child, board_prompt)
                    _fail(
                        "could not open console 3 (SSH → systest-client → xsdb)",
                        show_manual=True,
                        child_obj=child,
                    )
                    return 1
                ok_c2, err_c2 = run_second_console_customer_xsdb(
                    child2,
                    args.apu_tar,
                    elf_path,
                    xsdb_log2,
                    boardname=boardname,
                    com0_seconds=0.0,
                    mirror_stdout=bool(args.com0_live),
                    transcript_tag="console3",
                )
                if not ok_c2:
                    uart_stop_ev.set()
                    try:
                        uart_thread.join(timeout=5)
                    except Exception:
                        pass
                    uart_thread = None
                    uart_stop_ev = None
                    cleanup_ssh_xsdb_session(child2, boardname)
                    child2 = None
                    try:
                        cleanup_ssh_uart_session(uart_child, boardname)
                    except Exception:
                        pass
                    uart_child = None
                    cleanup_systest_session(child, board_prompt)
                    _fail(err_c2 or "console 3 customer load failed", show_manual=True, child_obj=child)
                    return 1
                with uart_lock:
                    uart_activity_ts[0] = time.monotonic()
                if idle_s > 0:
                    wait_com0_post_con_drain(
                        activity_ts=uart_activity_ts,
                        lock=uart_lock,
                        max_wall_seconds=cs,
                        idle_quiet_seconds=idle_s,
                    )
                else:
                    wait_com0_wall_capture_window(cs)
                uart_stop_ev.set()
                try:
                    uart_thread.join(timeout=max(45.0, float(cs) + 15.0))
                except Exception:
                    pass
                uart_thread = None
                uart_stop_ev = None
                try:
                    cleanup_ssh_uart_session(uart_child, boardname)
                except Exception:
                    pass
                uart_child = None
            else:
                child2 = spawn_ssh_systest_xsdb(boardname, second_host, ssh_u, 0.0, console_label="3")
                if child2 is None:
                    cleanup_systest_session(child, board_prompt)
                    _fail(
                        "could not open console 3 (SSH → systest-client → xsdb)",
                        show_manual=True,
                        child_obj=child,
                    )
                    return 1
                ok_c2, err_c2 = run_second_console_customer_xsdb(
                    child2,
                    args.apu_tar,
                    elf_path,
                    xsdb_log2,
                    boardname=boardname,
                    com0_seconds=0.0,
                    mirror_stdout=bool(args.com0_live),
                    transcript_tag="console3",
                )
                if not ok_c2:
                    cleanup_ssh_xsdb_session(child2, boardname)
                    child2 = None
                    cleanup_systest_session(child, board_prompt)
                    _fail(err_c2 or "console 3 customer load failed", show_manual=True, child_obj=child)
                    return 1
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
        if second_host and uart_split_mode:
            ttail = " + console 2 (UART) + console 3 (customer XSDB)"
        elif second_host:
            ttail = " + console 3 (customer XSDB)"
        else:
            ttail = " (single session)"
        print(f"Full transcript — console 1 (XSDB){ttail}", flush=True)
        print("=" * 72 + "\n", flush=True)
        _flush_xsdb_transcript(
            xsdb_log,
            subtitle="console1: conn through device program (BOOT)"
            if second_host
            else "conn through `con`",
        )
        xsdb_log.clear()
        if second_host and xsdb_log2:
            _flush_xsdb_transcript(
                xsdb_log2,
                subtitle="console 3: conn through customer `con`",
            )

        try:
            child.logfile_read = None
        except Exception:
            pass

        if second_host and uart_split_mode:
            ok_detail = (
                "console1: device program OK; console2: UART OK; console3: customer dow+con OK "
                "(no XSDB error markers)"
            )
        elif second_host:
            ok_detail = (
                "console1: device program OK; console3: customer dow+con OK (no XSDB error markers)"
            )
        else:
            ok_detail = (
                "device program, rst -proc, dow, and con completed (no XSDB error markers in output)"
            )
        _print_outcome(True, boardname, boot_path, elf_path, ok_detail)

        if second_host and uart_split_mode:
            with uart_lock:
                blob = "\n".join(uart_lines_buf)
            print(
                "\n[COM0] console 2 — PS UART",
                flush=True,
            )
            print("---", flush=True)
            if blob.strip():
                sys.stdout.write(blob)
                if not blob.endswith("\n"):
                    sys.stdout.write("\n")
                sys.stdout.flush()
            else:
                print(
                    "(no bytes on COM0 — often normal: customer ELF may not print to PS UART; deploy can still succeed. "
                    "Try longer `--com0-seconds`, UART prints in the app, `--com0-live` for console-3 XSDB, or `--com0-seconds 0` to skip.)",
                    flush=True,
                )
            print("---", flush=True)

        if args.keep_alive:
            print(
                "\n[Keep-alive] Board deployment complete! Debug server running on port 5555."
                "\nIMPORTANT: Board will stay powered - session remains active indefinitely."
                "\nTo keep board running: Leave this terminal open (do NOT close it)"
                "\nTo manually release board later: Use 'systest -k <jobid>' (see 'systest -h' for options)"
                "\n[Press Ctrl+C when done - board stays powered, use 'systest -k <jobid>' to release]\n",
                flush=True,
            )
            # Keep the session alive indefinitely - do NOT exit automatically
            try:
                print("[Keep-alive] Session active - board will remain powered...")
                while True:
                    time.sleep(60)  # Sleep in 1-minute intervals
                    print(".", end="", flush=True)  # Show activity every minute
            except (KeyboardInterrupt, EOFError):
                print("\n[Keep-alive] Session interrupted by user.")
                print("IMPORTANT: Board will remain powered - no automatic power-off.")
                print(f"Board {boardname} is still running. Use 'systest -k <jobid>' to release when ready.")

            # Exit immediately when keep-alive is used - DO NOT call cleanup functions
            # This prevents automatic power-off and leaves board running
            print("\n[Keep-alive] Exiting script - board remains powered for manual control.")
            return 0

        if child2 is not None:
            cleanup_ssh_xsdb_session(child2, boardname)
            child2 = None

        # Only cleanup systest session if NOT in keep-alive mode
        if not getattr(args, 'keep_alive', False):
            cleanup_systest_session(child, board_prompt)
        else:
            print(f"[Keep-alive] Board {boardname} remains powered - systest session left active.")

        return 0
    except (pexpect.TIMEOUT, pexpect.EOF, Exception) as e:
        # If this is a KeyboardInterrupt during keep-alive mode, don't run cleanup
        if isinstance(e, KeyboardInterrupt) and getattr(args, 'keep_alive', False):
            print(f"\n[Keep-alive] KeyboardInterrupt during keep-alive mode - board remains powered.")
            print(f"Board {boardname} is still running. Use 'systest -k <jobid>' to release when ready.")
            return 0

        print(f"\n[ERROR] {e}", file=sys.stderr)
        if uart_stop_ev is not None:
            uart_stop_ev.set()
        if uart_thread is not None:
            try:
                uart_thread.join(timeout=5)
            except Exception:
                pass
        if uart_child is not None:
            cleanup_ssh_uart_session(uart_child, boardname)
            uart_child = None
        if child2 is not None:
            cleanup_ssh_xsdb_session(child2, boardname)

        # Only cleanup systest session if NOT in keep-alive mode
        if not getattr(args, 'keep_alive', False):
            cleanup_systest_session(child, board_prompt)
        else:
            print(f"[Keep-alive] Exception occurred but board {boardname} remains powered.")

        _fail(f"exception or XSDB timeout: {e}", show_manual=True, child_obj=child)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
