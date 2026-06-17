"""Host ARM CPU debugging functionality with GDB integration.

This module provides host-side debugging capabilities for AIE applications,
integrating with GDB to inspect ARM CPU processes that control AIE hardware.
"""

import os
import signal
import subprocess
import time
import psutil
import pexpect
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
import re


@dataclass
class ProcessInfo:
    """Information about a discovered AIE process."""
    pid: int
    name: str
    cmdline: List[str]
    cwd: str
    confidence: int  # 1-3, higher is more confident
    detection_reason: str


@dataclass
class HostCallFrame:
    """Single frame in host ARM CPU callstack."""
    frame_index: int
    address: int
    function_name: str
    source_location: Optional[str]  # "file.cpp:line"
    function_arguments: Optional[Dict[str, str]]
    local_variables: Optional[Dict[str, str]]
    thread_id: Optional[int]


@dataclass
class HostCallstack:
    """Complete host ARM CPU callstack information."""
    frames: List[HostCallFrame]
    process_info: ProcessInfo
    current_frame: Optional[HostCallFrame]
    timestamp: Optional[datetime]
    analysis_flags: Optional[List[str]]


@dataclass
class IssueInfo:
    """Information about a detected issue in the callstack."""
    issue_type: str
    description: str
    suggested_action: str
    confidence: int


@dataclass
class HostAnalysisResult:
    """Complete analysis result for host debugging."""
    callstack: HostCallstack
    issues: List[IssueInfo]
    analysis_summary: str


class HostProcessDetector:
    """Detects AIE-related processes on the host system."""

    def __init__(self, work_dir: str):
        self.work_dir = Path(work_dir).absolute()

    def discover_aie_processes(self) -> List[ProcessInfo]:
        """Discover AIE processes using 3-tier detection strategy."""
        processes = []

        # Strategy 1: Find processes with CWD = work_dir (highest confidence)
        processes.extend(self._find_by_cwd())

        # Strategy 2: Find processes with AIE executable names in work_dir path (medium confidence)
        processes.extend(self._find_by_executable_path())

        # Strategy 3: Find processes with AIE-related command line patterns (low confidence)
        processes.extend(self._find_by_cmdline_patterns())

        # Remove duplicates and sort by confidence
        seen_pids = set()
        unique_processes = []
        for proc in sorted(processes, key=lambda p: p.confidence, reverse=True):
            if proc.pid not in seen_pids:
                seen_pids.add(proc.pid)
                unique_processes.append(proc)

        return unique_processes

    def _find_by_cwd(self) -> List[ProcessInfo]:
        """Strategy 1: Find processes with CWD = work_dir."""
        processes = []

        for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'cwd']):
            try:
                if proc.info['cwd'] and Path(proc.info['cwd']).absolute() == self.work_dir:
                    processes.append(ProcessInfo(
                        pid=proc.info['pid'],
                        name=proc.info['name'],
                        cmdline=proc.info['cmdline'] or [],
                        cwd=proc.info['cwd'],
                        confidence=3,
                        detection_reason=f"CWD matches work directory: {self.work_dir}"
                    ))
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue

        return processes

    def _find_by_executable_path(self) -> List[ProcessInfo]:
        """Strategy 2: Find processes with AIE executable names in work_dir path."""
        processes = []

        # Look for common AIE executable names in the work directory
        aie_executables = []
        if self.work_dir.exists():
            for pattern in ['*.elf', '*aie*', '*graph*', 'app*']:
                aie_executables.extend(self.work_dir.rglob(pattern))

        executable_names = {exe.name for exe in aie_executables if exe.is_file()}

        for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'cwd']):
            try:
                proc_name = proc.info['name']
                if proc_name in executable_names:
                    processes.append(ProcessInfo(
                        pid=proc.info['pid'],
                        name=proc_name,
                        cmdline=proc.info['cmdline'] or [],
                        cwd=proc.info['cwd'] or '',
                        confidence=2,
                        detection_reason=f"Executable name '{proc_name}' found in work directory"
                    ))
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue

        return processes

    def _find_by_cmdline_patterns(self) -> List[ProcessInfo]:
        """Strategy 3: Find processes with AIE-related command line patterns."""
        processes = []

        aie_patterns = [
            r'aie.*graph',
            r'XAie.*Initialize',
            r'graph\.run',
            r'aie.*app',
            r'vek280',
            r'vek385'
        ]

        for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'cwd']):
            try:
                cmdline = ' '.join(proc.info['cmdline'] or [])
                for pattern in aie_patterns:
                    if re.search(pattern, cmdline, re.IGNORECASE):
                        processes.append(ProcessInfo(
                            pid=proc.info['pid'],
                            name=proc.info['name'],
                            cmdline=proc.info['cmdline'] or [],
                            cwd=proc.info['cwd'] or '',
                            confidence=1,
                            detection_reason=f"Command line matches pattern: {pattern}"
                        ))
                        break
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue

        return processes


class GdbBackend:
    """GDB integration backend for host process debugging."""

    def __init__(self, timeout: int = 30):
        self.gdb_process = None
        self.timeout = timeout
        self._attached_pid = None

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit with cleanup."""
        self._cleanup()

    def attach_to_process(self, pid: int) -> bool:
        """Attach GDB to the specified process."""
        try:
            # Check if process exists and is accessible
            if not psutil.pid_exists(pid):
                raise RuntimeError(f"Process {pid} does not exist")

            # Start GDB and attach to process
            cmd = f'gdb -p {pid} --batch --quiet'
            self.gdb_process = pexpect.spawn(cmd, timeout=self.timeout)

            # Wait for GDB to attach
            index = self.gdb_process.expect([
                r'Attaching to process \d+',
                r'ptrace: Operation not permitted',
                r'No such process',
                pexpect.TIMEOUT
            ], timeout=10)

            if index == 1:
                raise RuntimeError(
                    "GDB attach failed: Permission denied. "
                    "Try: sudo sysctl -w kernel.yama.ptrace_scope=0 "
                    "or run with sudo"
                )
            elif index == 2:
                raise RuntimeError(f"Process {pid} not found")
            elif index == 3:
                raise RuntimeError("GDB attach timeout")

            self._attached_pid = pid
            return True

        except Exception as e:
            self._cleanup()
            raise RuntimeError(f"Failed to attach GDB to process {pid}: {e}")

    def get_callstack(self) -> List[HostCallFrame]:
        """Get complete callstack with function arguments and local variables."""
        if not self.gdb_process:
            raise RuntimeError("GDB not attached to any process")

        frames = []

        try:
            # Get backtrace with full information
            self.gdb_process.sendline('bt full')
            self.gdb_process.expect(r'\(gdb\)')

            bt_output = self.gdb_process.before.decode('utf-8', errors='ignore')

            # Parse the backtrace output
            frame_blocks = self._parse_backtrace(bt_output)

            for i, block in enumerate(frame_blocks):
                frame = self._parse_frame_block(i, block)
                if frame:
                    frames.append(frame)

        except Exception as e:
            raise RuntimeError(f"Failed to get callstack: {e}")

        return frames

    def get_local_variables(self, frame_index: int) -> Dict[str, Any]:
        """Get local variables for specific frame."""
        if not self.gdb_process:
            raise RuntimeError("GDB not attached to any process")

        try:
            self.gdb_process.sendline(f'frame {frame_index}')
            self.gdb_process.expect(r'\(gdb\)')

            self.gdb_process.sendline('info locals')
            self.gdb_process.expect(r'\(gdb\)')

            locals_output = self.gdb_process.before.decode('utf-8', errors='ignore')
            return self._parse_variables(locals_output)

        except Exception as e:
            return {"error": str(e)}

    def get_function_arguments(self, frame_index: int) -> Dict[str, Any]:
        """Get function arguments for specific frame."""
        if not self.gdb_process:
            raise RuntimeError("GDB not attached to any process")

        try:
            self.gdb_process.sendline(f'frame {frame_index}')
            self.gdb_process.expect(r'\(gdb\)')

            self.gdb_process.sendline('info args')
            self.gdb_process.expect(r'\(gdb\)')

            args_output = self.gdb_process.before.decode('utf-8', errors='ignore')
            return self._parse_variables(args_output)

        except Exception as e:
            return {"error": str(e)}

    def evaluate_expression(self, expr: str) -> str:
        """Evaluate expression in current context."""
        if not self.gdb_process:
            raise RuntimeError("GDB not attached to any process")

        try:
            self.gdb_process.sendline(f'print {expr}')
            self.gdb_process.expect(r'\(gdb\)')

            output = self.gdb_process.before.decode('utf-8', errors='ignore')
            # Extract result from "$N = value" format
            match = re.search(r'\$\d+\s*=\s*(.+)', output)
            return match.group(1).strip() if match else output.strip()

        except Exception as e:
            return f"Error: {e}"

    def detach(self):
        """Detach from process and cleanup."""
        if self.gdb_process:
            try:
                self.gdb_process.sendline('detach')
                self.gdb_process.expect(r'\(gdb\)', timeout=5)
            except:
                pass  # Ignore detach errors
        self._cleanup()

    def _cleanup(self):
        """Clean up GDB process with robust error handling."""
        if self.gdb_process:
            try:
                # Try to gracefully quit GDB first
                if self.gdb_process.isalive():
                    self.gdb_process.sendline('quit')
                    self.gdb_process.expect(pexpect.EOF, timeout=2)
            except (pexpect.EOF, pexpect.TIMEOUT, OSError):
                # Graceful quit failed, force close
                pass

            try:
                self.gdb_process.close()
            except (OSError, AttributeError):
                # Process already closed or invalid
                pass

            self.gdb_process = None
        self._attached_pid = None

    def _parse_backtrace(self, bt_output: str) -> List[str]:
        """Parse backtrace output into frame blocks."""
        lines = bt_output.split('\n')
        frames = []
        current_frame = []

        for line in lines:
            line = line.strip()
            if re.match(r'^#\d+', line):  # New frame
                if current_frame:
                    frames.append('\n'.join(current_frame))
                current_frame = [line]
            elif current_frame and line:  # Continuation of current frame
                current_frame.append(line)

        # Add last frame
        if current_frame:
            frames.append('\n'.join(current_frame))

        return frames

    def _parse_frame_block(self, frame_index: int, block: str) -> Optional[HostCallFrame]:
        """Parse individual frame block."""
        lines = block.split('\n')
        if not lines:
            return None

        # Parse frame header: #0 0x... in function_name (...) at source:line
        header_match = re.match(
            r'^#(\d+)\s+0x([0-9a-fA-F]+)\s+in\s+([^\s(]+).*?at\s+([^:]+):(\d+)',
            lines[0]
        )

        # If the above fails, try without source location
        if not header_match:
            header_match = re.match(
                r'^#(\d+)\s+0x([0-9a-fA-F]+)\s+in\s+([^\s(]+)',
                lines[0]
            )

        if not header_match:
            return None

        groups = header_match.groups()
        frame_num, addr_hex, function_name = groups[:3]

        # Check if we have source location information
        source_location = None
        if len(groups) >= 5:  # Full match with source location
            source_file = groups[3]
            line_num = groups[4]
            if source_file and line_num:
                source_location = f"{source_file}:{line_num}"

        # Parse arguments and locals from remaining lines
        args = {}
        locals_vars = {}
        current_section = None

        for line in lines[1:]:
            line = line.strip()
            if 'No locals.' in line or 'No arguments.' in line:
                continue
            if '=' in line:
                var_match = re.match(r'(\w+)\s*=\s*(.+)', line)
                if var_match:
                    var_name, var_value = var_match.groups()
                    # Simple heuristic: if it looks like function args, put in args
                    if frame_index == 0 and len(args) < 5:  # First few vars in top frame likely args
                        args[var_name] = var_value.strip()
                    else:
                        locals_vars[var_name] = var_value.strip()

        return HostCallFrame(
            frame_index=int(frame_num),
            address=int(addr_hex, 16),
            function_name=function_name,
            source_location=source_location,
            function_arguments=args if args else None,
            local_variables=locals_vars if locals_vars else None,
            thread_id=None  # Would need thread info parsing for multi-threaded
        )

    def _parse_variables(self, output: str) -> Dict[str, str]:
        """Parse variable output from GDB."""
        variables = {}

        for line in output.split('\n'):
            line = line.strip()
            if '=' in line and not line.startswith('$'):
                var_match = re.match(r'(\w+)\s*=\s*(.+)', line)
                if var_match:
                    var_name, var_value = var_match.groups()
                    variables[var_name] = var_value.strip()

        return variables


class HostIssueAnalyzer:
    """Analyzes host callstacks for common AIE application issues."""

    # Common AIE function patterns and their issues
    ISSUE_PATTERNS = {
        'graph_init_hang': {
            'functions': ['XAie_GraphInitialize', 'graph_init', 'aie_graph_init'],
            'description': 'Application appears stuck in AIE graph initialization',
            'action': 'Check AIE hardware connectivity and graph configuration'
        },
        'graph_wait_hang': {
            'functions': ['XAie_GraphWait', 'graph_wait', 'poll', 'select', 'wait'],
            'description': 'Application waiting for AIE graph completion',
            'action': 'Check AIE tile status and graph execution state'
        },
        'graph_run_failure': {
            'functions': ['XAie_GraphRun', 'graph_run', 'aie_graph_run'],
            'description': 'AIE graph execution may have failed',
            'action': 'Check graph configuration and tile programming'
        },
        'memory_allocation': {
            'functions': ['malloc', 'calloc', 'realloc', 'free', 'buffer_alloc'],
            'description': 'Memory allocation issue detected',
            'action': 'Check system memory availability and buffer sizes'
        }
    }

    def analyze_callstack(self, callstack: HostCallstack) -> HostAnalysisResult:
        """Perform comprehensive analysis of host callstack."""
        issues = []

        # Analyze current frame
        if callstack.current_frame:
            current_issue = self._analyze_current_frame(callstack.current_frame)
            if current_issue:
                issues.append(current_issue)

        # Analyze call patterns
        pattern_issues = self._analyze_call_patterns(callstack.frames)
        issues.extend(pattern_issues)

        # Generate summary
        summary = self._generate_analysis_summary(callstack, issues)

        return HostAnalysisResult(
            callstack=callstack,
            issues=issues,
            analysis_summary=summary
        )

    def _analyze_current_frame(self, frame: HostCallFrame) -> Optional[IssueInfo]:
        """Analyze the current frame for issues."""
        function_name = frame.function_name.lower()

        for issue_type, pattern in self.ISSUE_PATTERNS.items():
            for func_pattern in pattern['functions']:
                if func_pattern.lower() in function_name:
                    return IssueInfo(
                        issue_type=issue_type,
                        description=f"Currently in {frame.function_name}: {pattern['description']}",
                        suggested_action=pattern['action'],
                        confidence=3  # High confidence for current frame
                    )

        return None

    def _analyze_call_patterns(self, frames: List[HostCallFrame]) -> List[IssueInfo]:
        """Analyze overall call patterns for issues."""
        issues = []

        # Check for repeated function calls (potential loops)
        function_counts = {}
        for frame in frames:
            func_name = frame.function_name
            function_counts[func_name] = function_counts.get(func_name, 0) + 1

        for func_name, count in function_counts.items():
            if count > 3:  # Same function appears multiple times
                issues.append(IssueInfo(
                    issue_type='potential_loop',
                    description=f"Function '{func_name}' appears {count} times in callstack",
                    suggested_action='Check for infinite loops or deep recursion',
                    confidence=2
                ))

        # Check for AIE-specific call sequences
        func_names = [frame.function_name.lower() for frame in frames]
        func_sequence = ' -> '.join(func_names[:5])  # Top 5 functions

        if 'xaie_graphwait' in func_sequence and 'main' in func_sequence:
            issues.append(IssueInfo(
                issue_type='graph_wait_in_main',
                description='Graph wait detected in main execution path',
                suggested_action='Check AIE graph execution and completion status',
                confidence=2
            ))

        return issues

    def _generate_analysis_summary(self, callstack: HostCallstack, issues: List[IssueInfo]) -> str:
        """Generate human-readable analysis summary."""
        summary_parts = []

        # Process information
        proc = callstack.process_info
        summary_parts.append(f"Process: {proc.name} (PID {proc.pid})")
        summary_parts.append(f"Detection: {proc.detection_reason}")

        # Current state
        if callstack.current_frame:
            frame = callstack.current_frame
            summary_parts.append(f"Current function: {frame.function_name}")
            if frame.source_location:
                summary_parts.append(f"Location: {frame.source_location}")

        # Issues summary
        if issues:
            summary_parts.append(f"\nIssues detected ({len(issues)}):")
            for issue in issues[:3]:  # Top 3 issues
                summary_parts.append(f"- {issue.description}")
        else:
            summary_parts.append("\nNo specific issues detected in callstack")

        return '\n'.join(summary_parts)


class HostBackendAdapter:
    """Backend adapter for host debugging operations."""

    def __init__(self, work_dir: str, timeout: int = 30):
        self.work_dir = work_dir
        self.timeout = timeout
        self.detector = HostProcessDetector(work_dir)
        self.gdb_backend = None

    def discover_target_process(self) -> Optional[ProcessInfo]:
        """Discover the most likely AIE target process."""
        processes = self.detector.discover_aie_processes()

        if not processes:
            return None

        # Return highest confidence process
        return processes[0]

    def build_host_callstack(self, process_info: Optional[ProcessInfo] = None) -> HostCallstack:
        """Build complete host callstack for the target process."""
        if not process_info:
            process_info = self.discover_target_process()
            if not process_info:
                raise RuntimeError("No AIE processes found")

        # Initialize GDB backend
        self.gdb_backend = GdbBackend(timeout=self.timeout)

        try:
            # Attach to process
            if not self.gdb_backend.attach_to_process(process_info.pid):
                raise RuntimeError(f"Failed to attach to process {process_info.pid}")

            # Get callstack
            frames = self.gdb_backend.get_callstack()

            # Build complete callstack object
            callstack = HostCallstack(
                frames=frames,
                process_info=process_info,
                current_frame=frames[0] if frames else None,
                timestamp=datetime.now(),
                analysis_flags=[]
            )

            return callstack

        finally:
            # Always cleanup GDB connection
            if self.gdb_backend:
                self.gdb_backend.detach()

    def cleanup(self):
        """Clean up any active debugging sessions."""
        if self.gdb_backend:
            self.gdb_backend.detach()