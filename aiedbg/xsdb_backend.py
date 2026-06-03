"""XSDB/hw_server backend for AIE register access via JTAG.

Alternative to the baremetal TCP debug server.  Drives XSDB as a subprocess
via ``subprocess.run`` and issues ``mrd``/``mwr`` commands against the AIE MMIO
space through hw_server — no ELF needed.

Each operation spawns a self-contained XSDB process that connects, selects the
APU target, runs the requested commands, and exits.

Usage::

    aiedbg -t xsdb://HOST[:PORT] scan cores
"""

from __future__ import annotations

import shutil
import subprocess
from typing import List, Tuple

from aiedbg.baremetal import AIE_MMIO_BASE, DeviceInfo
from aiedbg.device_config import DEVICE_CONFIGS
from aiedbg.xsdb_mrd_parser import MrdParseError, parse_mrd_multi, parse_mrd_single

_COL_SHIFT = 25
_ROW_SHIFT = 20

_SUBPROCESS_TIMEOUT = 60

# Tcl snippet: simply select target 1.
_TCL_SELECT_DEFAULT = r"""
ta 1
"""

# Tcl snippet: select a Cortex-A* (APU) target, preferring one that is Running.
_TCL_SELECT_APU = r"""
# Select Cortex-A* (APU) target — prefer one marked (Running)
if {[catch {targets} tgt_output]} {
    puts "TARGETS_ERROR: $tgt_output"
    disconnect
    exit 1
}
set lines [split $tgt_output "\n"]
set running_tid ""
set any_tid ""
foreach line $lines {
    if {[regexp {^\s*(\d+)\*?\s+.*Cortex-A\S*.*\(Running\)} $line _ tid]} {
        set running_tid $tid
    }
    if {$any_tid eq "" && [regexp {^\s*(\d+)\*?\s+.*Cortex-A} $line _ tid]} {
        set any_tid $tid
    }
}
if {$running_tid ne ""} {
    ta $running_tid
} elseif {$any_tid ne ""} {
    ta $any_tid
} else {
    puts "TARGET_ERROR: no Cortex-A* (APU) target found"
    puts "targets output:"
    puts $tgt_output
    disconnect
    exit 1
}
"""


class XsdbError(Exception):
    """Error communicating with XSDB or hw_server."""


class XsdbBackend:
    """XSDB backend that spawns a subprocess per operation."""

    def __init__(
        self,
        host: str,
        port: int = 3121,
        *,
        device_type: str = "vek280",
        auto_detect_target: bool = False,
    ) -> None:
        self._host = host
        self._port = port
        self._device_type = device_type.lower()
        self._auto_detect_target = auto_detect_target

        if self._device_type not in DEVICE_CONFIGS:
            supported = ", ".join(sorted(DEVICE_CONFIGS))
            raise ValueError(
                f"unknown device type {device_type!r}; supported: {supported}"
            )

        xsdb_path = shutil.which("xsdb")
        if xsdb_path is None:
            raise XsdbError(
                "xsdb not found in PATH. Source Vitis settings before using the XSDB backend."
            )
        self._xsdb_path = xsdb_path

    @property
    def _tcl_select_target(self) -> str:
        """Return the Tcl snippet for target selection."""
        return _TCL_SELECT_APU if self._auto_detect_target else _TCL_SELECT_DEFAULT

    def _run_tcl(self, tcl_body: str) -> str:
        """Build a complete Tcl script, run it via ``xsdb -eval``, return stdout.

        The script connects to hw_server, selects the APU target, runs
        *tcl_body*, then disconnects and exits.

        Raises ``XsdbError`` on connection failure, target-selection failure,
        or non-zero exit code.
        """
        script = f"""\
set url TCP:{self._host}:{self._port}
if {{[catch {{connect -url $url}} result]}} {{
    puts "CONNECT_ERROR: $result"
    exit 1
}}
{self._tcl_select_target}
# --- user commands ---
{tcl_body}

disconnect
exit
"""
        try:
            result = subprocess.run(
                [self._xsdb_path, "-eval", script],
                capture_output=True,
                text=True,
                timeout=_SUBPROCESS_TIMEOUT,
            )
        except subprocess.TimeoutExpired as e:
            raise XsdbError(
                f"xsdb timed out after {_SUBPROCESS_TIMEOUT}s"
            ) from e

        stdout = result.stdout
        stderr = result.stderr.strip()

        if "CONNECT_ERROR:" in stdout:
            msg = _extract_line(stdout, "CONNECT_ERROR:")
            raise XsdbError(f"failed to connect to hw_server at {self._host}:{self._port}: {msg}")
        if "TARGETS_ERROR:" in stdout:
            msg = _extract_line(stdout, "TARGETS_ERROR:")
            raise XsdbError(f"failed to list targets: {msg}")
        if "TARGET_ERROR:" in stdout:
            msg = _extract_line(stdout, "TARGET_ERROR:")
            raise XsdbError(msg)

        if result.returncode != 0:
            # Handle Ctrl-C gracefully (exit code -2)
            if result.returncode == -2:
                raise KeyboardInterrupt("XSDB operation interrupted by user")
            raise XsdbError(
                f"xsdb exited with code {result.returncode}\n"
                f"stdout: {stdout}\n"
                f"stderr: {stderr}"
            )

        return stdout

    @staticmethod
    def _tile_to_mmio(col: int, row: int, offset: int) -> int:
        """Convert tile coordinates + offset to a 64-bit MMIO address."""
        return AIE_MMIO_BASE + (col << _COL_SHIFT) + (row << _ROW_SHIFT) + offset

    def read_reg(self, col: int, row: int, addr: int) -> int:
        """Read a single 32-bit tile register via ``mrd -force``."""
        mmio = self._tile_to_mmio(col, row, addr)
        tcl = f'puts "MRD_RESULT:[mrd -force 0x{mmio:X}]"'
        output = self._run_tcl(tcl)
        mrd_text = _extract_line(output, "MRD_RESULT:")
        if not mrd_text:
            raise XsdbError(
                f"no MRD_RESULT in xsdb output for tile({col},{row}) addr=0x{addr:X}\n"
                f"output: {output}"
            )
        try:
            return parse_mrd_single(mrd_text)
        except MrdParseError as e:
            raise XsdbError(
                f"mrd parse failed for tile({col},{row}) addr=0x{addr:X}: {e}"
            ) from e

    def write_reg(self, col: int, row: int, addr: int, value: int) -> int:
        """Write a 32-bit tile register via ``mwr -force``, then read back."""
        mmio = self._tile_to_mmio(col, row, addr)
        tcl = (
            f"catch {{stop}}\n"
            f"mwr -force 0x{mmio:X} 0x{value:X}\n"
            f'puts "MRD_RESULT:[mrd -force 0x{mmio:X}]"'
        )
        output = self._run_tcl(tcl)
        mrd_text = _extract_line(output, "MRD_RESULT:")
        if not mrd_text:
            raise XsdbError(
                f"no MRD_RESULT in xsdb output for tile({col},{row}) addr=0x{addr:X}\n"
                f"output: {output}"
            )
        try:
            return parse_mrd_single(mrd_text)
        except MrdParseError as e:
            raise XsdbError(
                f"mrd parse failed for tile({col},{row}) addr=0x{addr:X}: {e}"
            ) from e

    def read_mem(self, col: int, row: int, addr: int, nwords: int) -> List[int]:
        """Read *nwords* consecutive 32-bit words from tile memory."""
        mmio = self._tile_to_mmio(col, row, addr)
        tcl = (
            f"set result [mrd -force 0x{mmio:X} {nwords}]\n"
            f'puts "MRD_RESULT_BEGIN"\n'
            f"puts $result\n"
            f'puts "MRD_RESULT_END"'
        )
        output = self._run_tcl(tcl)
        mrd_text = _between(output, "MRD_RESULT_BEGIN", "MRD_RESULT_END")
        if mrd_text is None:
            raise XsdbError(
                f"no MRD_RESULT markers in xsdb output for tile({col},{row}) "
                f"addr=0x{addr:X} nwords={nwords}\noutput: {output}"
            )
        try:
            return parse_mrd_multi(mrd_text)
        except MrdParseError as e:
            raise XsdbError(
                f"mrd parse failed for tile({col},{row}) addr=0x{addr:X} "
                f"nwords={nwords}: {e}"
            ) from e

    def get_device_info(self) -> DeviceInfo:
        """Return device geometry for the configured device type."""
        cfg = DEVICE_CONFIGS[self._device_type]
        return DeviceInfo(
            num_rows=cfg["rows"],
            num_cols=cfg["cols"],
            backend_id=f"xsdb-{self._device_type}",
        )

    def read_regs_sequence(
        self, reqs: List[Tuple[int, int, int]]
    ) -> List[int]:
        """Read a batch of registers in a single XSDB subprocess call."""
        if not reqs:
            return []

        # Build one Tcl script with all mrd commands
        lines: list[str] = []
        for col, row, addr in reqs:
            mmio = self._tile_to_mmio(col, row, addr)
            lines.append(f'puts "MRD_RESULT:[mrd -force 0x{mmio:X}]"')
        tcl_body = "\n".join(lines)

        # Use a longer timeout proportional to the number of registers
        timeout = max(_SUBPROCESS_TIMEOUT, 0.25 * len(reqs) + 30)

        script = f"""\
set url TCP:{self._host}:{self._port}
if {{[catch {{connect -url $url}} result]}} {{
    puts "CONNECT_ERROR: $result"
    exit 1
}}
{self._tcl_select_target}
{tcl_body}

disconnect
exit
"""
        try:
            result = subprocess.run(
                [self._xsdb_path, "-eval", script],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            raise XsdbError(
                f"xsdb timed out after {timeout}s reading {len(reqs)} registers"
            ) from e

        stdout = result.stdout
        stderr = result.stderr.strip()

        if "CONNECT_ERROR:" in stdout:
            msg = _extract_line(stdout, "CONNECT_ERROR:")
            raise XsdbError(
                f"failed to connect to hw_server at {self._host}:{self._port}: {msg}"
            )
        if "TARGETS_ERROR:" in stdout:
            msg = _extract_line(stdout, "TARGETS_ERROR:")
            raise XsdbError(f"failed to list targets: {msg}")
        if "TARGET_ERROR:" in stdout:
            msg = _extract_line(stdout, "TARGET_ERROR:")
            raise XsdbError(msg)

        if result.returncode != 0:
            # Handle Ctrl-C gracefully (exit code -2)
            if result.returncode == -2:
                raise KeyboardInterrupt("XSDB operation interrupted by user")
            raise XsdbError(
                f"xsdb exited with code {result.returncode}\n"
                f"stdout: {stdout}\n"
                f"stderr: {stderr}"
            )

        # Parse all MRD_RESULT lines from the output
        values: list[int] = []
        for line in stdout.splitlines():
            prefix = "MRD_RESULT:"
            idx = line.find(prefix)
            if idx != -1:
                mrd_text = line[idx + len(prefix):]
                try:
                    values.append(parse_mrd_single(mrd_text))
                except MrdParseError as e:
                    raise XsdbError(f"mrd parse failed in batch read: {e}") from e

        if len(values) != len(reqs):
            raise XsdbError(
                f"expected {len(reqs)} MRD results, got {len(values)}\n"
                f"stdout: {stdout}"
            )
        return values

    def close(self) -> None:
        """No-op: no persistent session to close."""

    def __enter__(self) -> "XsdbBackend":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ── module-level helpers ──────────────────────────────────────────────────


def _extract_line(text: str, prefix: str) -> str:
    """Extract the rest of the line after *prefix*."""
    for line in text.splitlines():
        idx = line.find(prefix)
        if idx != -1:
            return line[idx + len(prefix):].strip()
    return ""


def _between(text: str, begin_marker: str, end_marker: str) -> str | None:
    """Return text between two marker lines (exclusive)."""
    lines = text.splitlines()
    start = end = None
    for i, line in enumerate(lines):
        if begin_marker in line:
            start = i + 1
        elif end_marker in line and start is not None:
            end = i
            break
    if start is not None and end is not None:
        return "\n".join(lines[start:end])
    return None
