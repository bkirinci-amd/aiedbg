"""Host debugging CLI commands for AIE application debugging."""

import sys
import json
from pathlib import Path
from typing import Optional

from aiedbg.callstack.host_debugger import (
    HostBackendAdapter,
    HostIssueAnalyzer,
    ProcessInfo,
    HostCallstack,
    HostAnalysisResult
)


def format_host_callstack_output(analysis: HostAnalysisResult, json_output: bool = False) -> str:
    """Format host callstack analysis for display."""

    if json_output:
        return _format_json_output(analysis)
    else:
        return _format_text_output(analysis)


def _format_json_output(analysis: HostAnalysisResult) -> str:
    """Format host analysis as JSON."""
    callstack = analysis.callstack

    json_data = {
        "command": "callstack host",
        "process": {
            "pid": callstack.process_info.pid,
            "name": callstack.process_info.name,
            "cmdline": callstack.process_info.cmdline,
            "cwd": callstack.process_info.cwd,
            "detection_confidence": callstack.process_info.confidence,
            "detection_reason": callstack.process_info.detection_reason
        },
        "callstack": {
            "frames": [
                {
                    "frame_index": frame.frame_index,
                    "address": f"0x{frame.address:08x}",
                    "function_name": frame.function_name,
                    "source_location": frame.source_location,
                    "function_arguments": frame.function_arguments,
                    "local_variables": frame.local_variables,
                    "thread_id": frame.thread_id
                }
                for frame in callstack.frames
            ],
            "current_function": callstack.current_frame.function_name if callstack.current_frame else None,
            "timestamp": callstack.timestamp.isoformat() if callstack.timestamp else None,
            "frame_count": len(callstack.frames)
        },
        "analysis": {
            "issues": [
                {
                    "type": issue.issue_type,
                    "description": issue.description,
                    "suggested_action": issue.suggested_action,
                    "confidence": issue.confidence
                }
                for issue in analysis.issues
            ],
            "summary": analysis.analysis_summary,
            "issue_count": len(analysis.issues)
        }
    }

    return json.dumps(json_data, indent=2)


def _format_text_output(analysis: HostAnalysisResult) -> str:
    """Format host analysis as human-readable text."""
    lines = []
    callstack = analysis.callstack

    # Header
    lines.append("Host ARM CPU Callstack Analysis")
    lines.append("=" * 40)

    # Process information
    proc = callstack.process_info
    lines.append(f"\nProcess Information:")
    lines.append(f"  PID: {proc.pid}")
    lines.append(f"  Name: {proc.name}")
    lines.append(f"  Command: {' '.join(proc.cmdline) if proc.cmdline else 'N/A'}")
    lines.append(f"  Working Directory: {proc.cwd}")
    lines.append(f"  Detection: {proc.detection_reason} (confidence: {proc.confidence}/3)")

    # Callstack
    lines.append(f"\nCallstack ({len(callstack.frames)} frames):")
    for i, frame in enumerate(callstack.frames[:10]):  # Show top 10 frames
        prefix = "=>" if i == 0 else "  "
        lines.append(f"{prefix} #{frame.frame_index:2d}  0x{frame.address:08x}  {frame.function_name}")

        if frame.source_location:
            lines.append(f"     at {frame.source_location}")

        if frame.function_arguments and i < 3:  # Show args for top 3 frames
            lines.append("     Arguments:")
            for arg_name, arg_value in list(frame.function_arguments.items())[:5]:
                lines.append(f"       {arg_name} = {arg_value}")

        if frame.local_variables and i < 2:  # Show locals for top 2 frames
            lines.append("     Local variables:")
            for var_name, var_value in list(frame.local_variables.items())[:3]:
                lines.append(f"       {var_name} = {var_value}")

    if len(callstack.frames) > 10:
        lines.append(f"  ... ({len(callstack.frames) - 10} more frames)")

    # Analysis
    if analysis.issues:
        lines.append(f"\nIssue Analysis ({len(analysis.issues)} issues detected):")
        for i, issue in enumerate(analysis.issues, 1):
            confidence_str = "●" * issue.confidence + "○" * (3 - issue.confidence)
            lines.append(f"  {i}. [{confidence_str}] {issue.description}")
            lines.append(f"     Action: {issue.suggested_action}")
    else:
        lines.append("\nNo specific issues detected in callstack.")

    # Summary
    lines.append(f"\nSummary:")
    lines.append(analysis.analysis_summary)

    return "\n".join(lines)


def handle_host_debugging(work_dir: str, json_output: bool = False, pid: Optional[int] = None) -> int:
    """Handle host debugging command.

    Args:
        work_dir: Work directory to search for AIE processes
        json_output: Whether to output JSON format
        pid: Specific PID to debug (optional)

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        # Initialize backend adapter
        adapter = HostBackendAdapter(work_dir)

        # Handle specific PID or auto-discovery
        if pid:
            # Verify PID exists and create ProcessInfo
            try:
                import psutil
                proc = psutil.Process(pid)
                process_info = ProcessInfo(
                    pid=pid,
                    name=proc.name(),
                    cmdline=proc.cmdline(),
                    cwd=proc.cwd(),
                    confidence=3,  # User specified, so high confidence
                    detection_reason=f"Manually specified PID {pid}"
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
                print(f"Error: Cannot access process {pid}: {e}", file=sys.stderr)
                return 1
        else:
            # Auto-discover processes
            process_info = adapter.discover_target_process()
            if not process_info:
                print("Error: No AIE-related processes found", file=sys.stderr)
                print(f"Searched in work directory: {Path(work_dir).absolute()}", file=sys.stderr)
                print("\nTip: You can specify a PID manually with --pid <PID>", file=sys.stderr)
                print("Or ensure your AIE application is running in the correct directory", file=sys.stderr)
                return 1

        # Build callstack
        try:
            callstack = adapter.build_host_callstack(process_info)
        except RuntimeError as e:
            if "Permission denied" in str(e):
                print("Error: Permission denied attaching to process", file=sys.stderr)
                print("\nTo fix this, try one of:", file=sys.stderr)
                print("1. Run with sudo: sudo aiedbg callstack host", file=sys.stderr)
                print("2. Adjust ptrace scope: sudo sysctl -w kernel.yama.ptrace_scope=0", file=sys.stderr)
                print("3. Run as the same user that owns the process", file=sys.stderr)
                return 1
            else:
                raise

        # Analyze callstack
        analyzer = HostIssueAnalyzer()
        analysis = analyzer.analyze_callstack(callstack)

        # Format and output results
        output = format_host_callstack_output(analysis, json_output)
        print(output)

        # Return appropriate exit code
        return 1 if any(issue.confidence >= 2 for issue in analysis.issues) else 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    finally:
        # Cleanup
        try:
            adapter.cleanup()
        except:
            pass


def discover_processes_command(work_dir: str, json_output: bool = False) -> int:
    """Handle process discovery command.

    Args:
        work_dir: Work directory to search for AIE processes
        json_output: Whether to output JSON format

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        from aiedbg.callstack.host_debugger import HostProcessDetector

        detector = HostProcessDetector(work_dir)
        processes = detector.discover_aie_processes()

        if json_output:
            json_data = {
                "command": "callstack host discover",
                "work_dir": str(Path(work_dir).absolute()),
                "processes": [
                    {
                        "pid": proc.pid,
                        "name": proc.name,
                        "cmdline": proc.cmdline,
                        "cwd": proc.cwd,
                        "confidence": proc.confidence,
                        "detection_reason": proc.detection_reason
                    }
                    for proc in processes
                ],
                "process_count": len(processes)
            }
            print(json.dumps(json_data, indent=2))
        else:
            if not processes:
                print("No AIE-related processes found")
                print(f"Searched in work directory: {Path(work_dir).absolute()}")
                return 1

            print(f"Found {len(processes)} AIE-related process(es):")
            print()

            for proc in processes:
                confidence_str = "●" * proc.confidence + "○" * (3 - proc.confidence)
                print(f"PID {proc.pid:6d} [{confidence_str}] {proc.name}")
                print(f"           Command: {' '.join(proc.cmdline) if proc.cmdline else 'N/A'}")
                print(f"           CWD: {proc.cwd}")
                print(f"           Reason: {proc.detection_reason}")
                print()

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1