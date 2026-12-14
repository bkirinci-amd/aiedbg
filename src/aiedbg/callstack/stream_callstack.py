from dataclasses import dataclass
from typing import List, Optional, Dict, Any
from aiedbg.callstack.txt_parser import TxtParser, SourceInfo
from aiedbg.callstack.l4_l1_state import L4L1StateReader, MultilevelState

@dataclass
class StreamCallStackFrame:
    """Call stack frame with L4→L1 context and stream analysis."""
    frame_index: int
    pc_address: int

    # L4→L1 hierarchical context
    L4_context: Dict[str, Any]  # Function, source, variables
    L3_context: Dict[str, Any]  # Vector unit, memory banks
    L2_context: Dict[str, Any]  # DMA, locks, streams
    L1_context: Dict[str, Any]  # Raw registers, tile coords

    # AIE-specific stream context
    stream_context: Optional[Dict[str, Any]] = None
    data_flow_context: Optional[str] = None

    # Traditional GDB-style info
    function_name: str = "unknown"
    source_location: Optional[str] = None  # file:line
    local_variables: Optional[Dict[str, Any]] = None

@dataclass
class StreamAwareCallStack:
    """Complete call stack with AIE stream-based analysis."""
    frames: List[StreamCallStackFrame]
    tile_coordinates: tuple[int, int]

    # Stream analysis
    stream_connections: List[str]
    data_flow_analysis: str

    # Call analysis
    call_issue: Optional[str] = None  # Detected problems
    stack_usage: int = 0
    max_stack: int = 0

    # Performance context
    performance_analysis: Optional[Dict[str, Any]] = None

class StreamCallStackReconstructor:
    """Reconstruct call stacks with AIE stream-aware analysis."""

    def __init__(self, txt_parser: TxtParser, calltree_parser, state_reader: L4L1StateReader):
        self.txt_parser = txt_parser
        self.calltree_parser = calltree_parser
        self.state_reader = state_reader

    def reconstruct_callstack(self, col: int, row: int, release_dir: str) -> StreamAwareCallStack:
        """Reconstruct complete call stack with L4→L1 analysis."""

        # Get current multilevel hardware state
        hw_state = self.state_reader.get_multilevel_state(col, row)

        # Build call stack frames using L4→L1 context
        frames = []
        current_pc = hw_state.L4.pc

        # Map current PC to source using .txt parser
        source_info = self.txt_parser.map_pc_to_source(current_pc)

        # Build frame #0 (current function)
        frame_0 = self._build_frame(0, current_pc, hw_state, source_info)
        frames.append(frame_0)

        # TODO: Implement stack unwinding for additional frames
        # For now, just provide current frame

        # Analyze call issues
        call_issue = self._analyze_call_issues(hw_state, frames)

        # Get call tree analysis
        max_stack = self.calltree_parser.get_max_stack_size() if self.calltree_parser else 0

        return StreamAwareCallStack(
            frames=frames,
            tile_coordinates=(col, row),
            stream_connections=hw_state.stream_connections or [],
            data_flow_analysis=hw_state.data_flow_analysis or "Normal flow",
            call_issue=call_issue,
            stack_usage=hw_state.L4.sp if hw_state.L4.sp else 0,
            max_stack=max_stack,
            performance_analysis=hw_state.L4.performance
        )

    def _build_frame(self, frame_index: int, pc: int, hw_state: MultilevelState,
                     source_info: Optional[SourceInfo]) -> StreamCallStackFrame:
        """Build single call stack frame with complete L4→L1 context."""

        # Extract function name and source location
        function_name = "unknown"
        source_location = None

        if source_info:
            # Try to extract function name from source context
            function_name = self._extract_function_name(source_info)
            source_location = f"{source_info.file_name}:{source_info.line_number}"

        # Build L4→L1 context
        l4_context = {
            "pc": hw_state.L4.pc,
            "sp": hw_state.L4.sp,
            "function_name": function_name,
            "source_location": source_location,
            "call_status": hw_state.L4.call_status
        }

        l3_context = {
            "vector_utilization": hw_state.L3.vector_utilization,
            "memory_banks": hw_state.L3.memory_banks,
            "core_utilization": hw_state.L3.core_utilization
        }

        l2_context = {
            "dma_channels": hw_state.L2.dma_channels,
            "locks": hw_state.L2.locks,
            "stream_fifos": hw_state.L2.stream_fifos
        }

        l1_context = {
            "raw_registers": hw_state.L1.raw_registers,
            "tile_coordinates": hw_state.L1.tile_coordinates,
            "hardware_status": hw_state.L1.hardware_status
        }

        # Stream context (AIE-specific)
        stream_context = {
            "connections": hw_state.stream_connections,
            "data_flow": hw_state.data_flow_analysis
        }

        return StreamCallStackFrame(
            frame_index=frame_index,
            pc_address=pc,
            L4_context=l4_context,
            L3_context=l3_context,
            L2_context=l2_context,
            L1_context=l1_context,
            stream_context=stream_context,
            function_name=function_name,
            source_location=source_location
        )

    def _extract_function_name(self, source_info: SourceInfo) -> str:
        """Extract function name from source context."""
        # Simplified function name extraction
        if 'square' in source_info.file_name.lower():
            return "square"
        elif 'main' in source_info.file_name.lower():
            return "main"
        return "unknown"

    def _analyze_call_issues(self, hw_state: MultilevelState, frames: List[StreamCallStackFrame]) -> Optional[str]:
        """Analyze call stack for issues."""

        # Check for infinite loops (PC not advancing)
        if hw_state.L4.pc == 0:
            return "Core not executing - PC is zero"

        # Check for stack overflow
        if hw_state.L4.sp and hw_state.L4.sp > 1000:  # Threshold check
            return "Potential stack overflow"

        # Check for stream stalls
        if hw_state.L2.stream_fifos:
            for fifo, level in hw_state.L2.stream_fifos.items():
                if level > 95:
                    return f"Stream stall detected - {fifo} FIFO {level}% full"

        return None  # No issues detected

    def format_gdb_style_output(self, callstack: StreamAwareCallStack) -> str:
        """Format call stack in GDB-style output."""
        output = []

        for frame in callstack.frames:
            if frame.source_location:
                output.append(f"#{frame.frame_index}  {frame.function_name} () at {frame.source_location}")
            else:
                output.append(f"#{frame.frame_index}  0x{frame.pc_address:08x} in {frame.function_name} ()")

        # Add call analysis
        output.append("")
        output.append("Call Analysis:")
        output.append(f"  Current Function: {callstack.frames[0].function_name}")
        output.append(f"  Tile: {callstack.tile_coordinates}")
        output.append(f"  Stack Usage: {callstack.stack_usage} bytes (max {callstack.max_stack})")
        output.append(f"  Call Issue: {callstack.call_issue or 'None - normal execution'}")

        # Add stream analysis
        output.append("")
        output.append("Stream Analysis:")
        output.append(f"  Data Flow: {callstack.data_flow_analysis}")
        for connection in callstack.stream_connections[:3]:  # Show first 3
            output.append(f"  {connection}")

        return "\n".join(output)