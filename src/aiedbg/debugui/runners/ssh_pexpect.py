#!/usr/bin/env python3
"""Pexpect helpers for ssh sessions to farm/board hosts."""

import time

try:
    import pexpect
except ImportError:
    pexpect = None

# OpenSSH host-key confirmation (yes/no/[fingerprint] variants).
_SSH_HOSTKEY = (
    r"(?i)(?:"
    r"are you sure you want to continue connecting "
    r"\(yes/no(?:/\[fingerprint\])?\)\?"
    r"|please type 'yes', 'no' or the fingerprint:"
    r")"
)
# "%" is the tcsh prompt on the farm hosts.
_SHELL = [r"\$\s*$", r"#\s*$", r">\s*$", r"%\s*$"]

SSH_OPTS = "-o StrictHostKeyChecking=accept-new"


def ssh_command(target, x11=True):
    """ssh argv prefix shared by farm/board spawn sites.

    X forwarding is on by default because the xsdb/hw_server flow expects a
    forwarded display; console-only sessions pass ``x11=False``.
    """
    return f"ssh {'-X ' if x11 else ''}{SSH_OPTS} {target}"


def expect_shell_after_ssh(child, timeout=60):
    """Wait for a remote shell prompt; auto-answer yes to host-key prompts."""
    if pexpect is None:
        raise RuntimeError("pexpect not installed")
    patterns = [_SSH_HOSTKEY] + _SHELL
    deadline = time.time() + timeout
    while True:
        left = deadline - time.time()
        if left <= 0:
            raise pexpect.TIMEOUT(
                "timed out waiting for shell prompt after ssh")
        idx = child.expect(
            patterns + [pexpect.TIMEOUT], timeout=min(left, 15))
        if idx == 0:
            child.sendline("yes")
            continue
        if idx <= len(_SHELL):
            return
