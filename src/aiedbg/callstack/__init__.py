# AIE Call Stack Debugging Module

# Export simple implementation by default
from aiedbg.callstack.simple_cli import handle_enhanced_callstack_print
from aiedbg.callstack.simple_callstack import SimpleCallstackBuilder, CallFrame, Callstack
from aiedbg.callstack.simple_txt_parser import SimpleTxtParser, SourceLocation
from aiedbg.callstack.coordinate_mapper import CoordinateMapper

# Host debugging exports (NEW)
from aiedbg.callstack.host_debugger import (
    HostBackendAdapter,
    HostIssueAnalyzer,
    HostProcessDetector,
    GdbBackend,
    ProcessInfo,
    HostCallFrame,
    HostCallstack,
    HostAnalysisResult,
    IssueInfo
)
from aiedbg.callstack.host_cli import handle_host_debugging, discover_processes_command

# Legacy/advanced exports (kept for compatibility)
from aiedbg.callstack.advanced_cli import advanced_callstack