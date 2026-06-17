# AIE Call Stack Debugging Module

# Export simple implementation by default
from .simple_cli import handle_enhanced_callstack_print
from .simple_callstack import SimpleCallstackBuilder, CallFrame, Callstack
from .simple_txt_parser import SimpleTxtParser, SourceLocation
from .coordinate_mapper import CoordinateMapper

# Host debugging exports (NEW)
from .host_debugger import (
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
from .host_cli import handle_host_debugging, discover_processes_command

# Legacy/advanced exports (kept for compatibility)
from .advanced_cli import advanced_callstack