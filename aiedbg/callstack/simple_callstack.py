from dataclasses import dataclass
from typing import List, Optional, Tuple
from .simple_txt_parser import SimpleTxtParser, SourceLocation


@dataclass
class CallFrame:
    """Single call stack frame."""
    frame_index: int
    pc_address: int
    function_name: str
    source_location: Optional[str] = None  # "file.cc:line"


@dataclass
class Callstack:
    """Complete call stack for a tile."""
    frames: List[CallFrame]
    tile_coordinates: Tuple[int, int]


class SimpleCallstackBuilder:
    """Build simple call stacks using PC and .txt file mapping."""

    def __init__(self, baremetal_client, device: str):
        self.client = baremetal_client
        self.device = device

        # Device-specific register addresses
        if device in ["vek385", "pal"]:
            self.pc_reg = 0x38000  # VEK385/PAL PC register
        else:
            self.pc_reg = 0x32000  # VEK280/VCK190 PC register

    def build_callstack(self, col: int, row: int, txt_file_path: str) -> Callstack:
        """Build callstack for specified tile using .txt file mapping."""

        # Read current PC from hardware
        try:
            current_pc = self.client.read_register(col, row, self.pc_reg)
        except Exception:
            current_pc = 0  # Fallback if read fails

        # Parse .txt file for PC mapping
        txt_parser = SimpleTxtParser(txt_file_path)
        source_location = txt_parser.get_source_location(current_pc)

        # Build frame #0 (current execution point)
        frame_0 = self._build_frame(0, current_pc, source_location)

        return Callstack(
            frames=[frame_0],
            tile_coordinates=(col, row)
        )

    def _build_frame(self, frame_index: int, pc: int,
                     source_location: Optional[SourceLocation]) -> CallFrame:
        """Build single call frame."""

        function_name = "unknown"
        source_str = None

        if source_location:
            function_name = self._extract_function_name(source_location)
            source_str = f"{source_location.file_name}:{source_location.line_number}"

        return CallFrame(
            frame_index=frame_index,
            pc_address=pc,
            function_name=function_name,
            source_location=source_str
        )

    def _extract_function_name(self, source_location: SourceLocation) -> str:
        """Extract function name from source context."""
        # Simple heuristic: use file name without extension as function name
        file_base = source_location.file_name.replace('.cc', '').replace('.h', '')

        # Common patterns
        if 'square' in file_base.lower():
            return "square"
        elif 'main' in file_base.lower():
            return "main"
        else:
            return file_base

    def format_gdb_style(self, callstack: Callstack) -> str:
        """Format callstack in GDB-style output."""
        lines = []

        for frame in callstack.frames:
            if frame.source_location:
                line = (f"#{frame.frame_index}  {frame.function_name} () "
                        f"at {frame.source_location}")
            else:
                line = (f"#{frame.frame_index}  0x{frame.pc_address:08x} "
                        f"in {frame.function_name} ()")
            lines.append(line)

        return "\n".join(lines)
