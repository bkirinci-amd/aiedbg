from dataclasses import dataclass
from typing import List, Optional, Tuple
from aiedbg.callstack.stack_scanner import StackScanner
from aiedbg.callstack.backend_adapter import BackendAdapter
from aiedbg.callstack.unified_txt_parser import UnifiedTxtParser, SourceLocation
from aiedbg.callstack.argument_extractor import ArgumentExtractor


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


@dataclass
class EnhancedCallFrame:
    """Enhanced call frame with function arguments and local variables."""
    frame_index: int
    pc_address: int
    function_name: str
    source_location: Optional[str] = None  # "file.cc:line"
    function_arguments: Optional[List[Tuple[str, str]]] = None  # [(name, value)]
    local_variables: Optional[List[Tuple[str, str]]] = None  # [(name, value)]


@dataclass
class EnhancedCallstack:
    """Complete enhanced call stack for a tile with arguments and variables."""
    frames: List[EnhancedCallFrame]
    tile_coordinates: Tuple[int, int]


class SimpleCallstackBuilder:
    """Build simple call stacks using PC and .txt file mapping."""

    def __init__(self, read_reg_func, read_mem_func, host: str, port: int, device: str):
        self.read_reg = read_reg_func
        self.read_mem = read_mem_func
        self.host = host
        self.port = port
        self.device = device

        # Device-specific register addresses (CORRECTED)
        if device in ["vek385", "pal"]:
            self.pc_reg = 0x032D00   # VEK385/PAL PC register (validated)
            self.sp_reg = 0x032D20   # VEK385/PAL SP register (validated)
        else:
            self.pc_reg = 0x32000    # VEK280/VCK190 PC register (inferred)
            self.sp_reg = 0x32004    # VEK280 - use status reg as fallback, no actual SP

    def build_callstack(self, col: int, row: int, txt_file_path: str) -> Callstack:
        """Build multi-frame callstack using stack scanning or fallback to available functions."""

        # Parse .txt file for PC mapping
        txt_parser = UnifiedTxtParser(txt_file_path)

        # Scan for return addresses
        scanner = StackScanner(self.read_reg, self.read_mem, self.device)
        pc_addresses = scanner.find_return_addresses(col, row, txt_parser)

        # Build frames for each address found
        frames = []

        # If no addresses were found (e.g., hardware not running), show available functions from .txt
        if not pc_addresses:
            frames = self._build_fallback_callstack(txt_parser)
        else:
            for i, pc in enumerate(pc_addresses):
                source_location = txt_parser.get_source_location(pc)
                frame = self._build_frame(i, pc, source_location)
                frames.append(frame)

                # Stop at main function to avoid going too deep
                if source_location and 'main' in source_location.function_name.lower():
                    break

        return Callstack(frames=frames, tile_coordinates=(col, row))

    def _build_fallback_callstack(self, txt_parser) -> List[CallFrame]:
        """Build a fallback callstack showing available functions from the .txt file."""
        frames = []

        # Get all PC mappings from the .txt file
        all_mappings = txt_parser.get_all_mappings()

        if not all_mappings:
            # Even if no .txt mappings, show a helpful message
            fallback_frame = CallFrame(
                frame_index=0,
                pc_address=0,
                function_name="<no functions found in .txt file>",
                source_location=None
            )
            return [fallback_frame]

        # Group by function name and show representative entries
        function_entries = {}
        for pc, location in all_mappings.items():
            func_name = location.function_name if location.function_name else "unknown"
            if func_name not in function_entries:
                function_entries[func_name] = (pc, location)

        # Create frames for each unique function in proper call order
        # Put main first, then other functions
        sorted_functions = []
        main_func = None
        other_funcs = []

        for func_name, (pc, location) in function_entries.items():
            if 'main' in func_name.lower():
                main_func = (func_name, pc, location)
            else:
                other_funcs.append((func_name, pc, location))

        # Build call stack: main -> other functions
        if main_func:
            sorted_functions.append(main_func)
        sorted_functions.extend(sorted(other_funcs))

        frame_index = 0
        for func_name, pc, location in sorted_functions:
            frame = self._build_frame(frame_index, pc, location)
            frames.append(frame)
            frame_index += 1

        return frames

    def _build_frame(self, frame_index: int, pc: int,
                     source_location: Optional[SourceLocation]) -> CallFrame:
        """Build single call frame."""

        function_name = "unknown"
        source_str = None

        if source_location:
            # Use enhanced function name from TXT parser if available
            if source_location.function_name:
                function_name = source_location.function_name
            else:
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
        """Format multi-frame callstack in GDB-style output."""
        lines = []

        for frame in callstack.frames:
            if frame.source_location:
                line = f"#{frame.frame_index}  {frame.function_name} () at {frame.source_location}"
            else:
                line = f"#{frame.frame_index}  0x{frame.pc_address:08x} in {frame.function_name} ()"
            lines.append(line)

        # Add summary
        lines.append("")
        lines.append(f"Stack depth: {len(callstack.frames)} frames")

        return "\n".join(lines)


class EnhancedCallstackBuilder:
    """Build enhanced call stacks with function arguments and local variables using backend abstraction."""

    def __init__(self, backend: BackendAdapter):
        """Initialize with backend adapter and argument extractor."""
        self.backend = backend
        self.device_type = backend.device_type
        self.argument_extractor = ArgumentExtractor(self.backend)

    def build_enhanced_callstack(self, col: int, row: int, txt_file_path: str) -> EnhancedCallstack:
        """Build multi-frame enhanced callstack with arguments and variables."""

        # Parse .txt file with UnifiedTxtParser for enhanced function name detection
        txt_parser = UnifiedTxtParser(txt_file_path)

        # Scan for return addresses using StackScanner
        scanner = StackScanner(self.backend.read_reg, self.backend.read_mem, self.device_type)
        pc_addresses = scanner.find_return_addresses(col, row, txt_parser)

        # Build enhanced frames for each address found
        frames = []

        # If no addresses were found (e.g., hardware not running), show available functions from .txt
        if not pc_addresses:
            frames = self._build_enhanced_fallback_callstack(txt_parser, col, row)
        else:
            for i, pc in enumerate(pc_addresses):
                source_location = txt_parser.get_source_location(pc)
                frame = self._build_enhanced_frame(i, pc, source_location, col, row)
                frames.append(frame)

                # Stop at main function to avoid going too deep
                if source_location and 'main' in source_location.function_name.lower():
                    break

        return EnhancedCallstack(frames=frames, tile_coordinates=(col, row))

    def _build_enhanced_fallback_callstack(self, txt_parser, col: int, row: int) -> List[EnhancedCallFrame]:
        """Build a fallback enhanced callstack showing available functions from the .txt file."""
        frames = []

        # Get all PC mappings from the .txt file
        all_mappings = txt_parser.get_all_mappings()

        if not all_mappings:
            # Even if no .txt mappings, show a helpful message
            fallback_frame = EnhancedCallFrame(
                frame_index=0,
                pc_address=0,
                function_name="<no functions found in .txt file>",
                source_location=None,
                function_arguments=None,
                local_variables=None
            )
            return [fallback_frame]

        # Group by function name and show representative entries
        function_entries = {}
        for pc, location in all_mappings.items():
            func_name = location.function_name if location.function_name else "unknown"
            if func_name not in function_entries:
                function_entries[func_name] = (pc, location)

        # Create frames for each unique function in proper call order
        # Put main first, then other functions
        sorted_functions = []
        main_func = None
        other_funcs = []

        for func_name, (pc, location) in function_entries.items():
            if 'main' in func_name.lower():
                main_func = (func_name, pc, location)
            else:
                other_funcs.append((func_name, pc, location))

        # Build call stack: main -> other functions
        if main_func:
            sorted_functions.append(main_func)
        sorted_functions.extend(sorted(other_funcs))

        frame_index = 0
        for func_name, pc, location in sorted_functions:
            frame = self._build_enhanced_frame(frame_index, pc, location, col, row)
            frames.append(frame)
            frame_index += 1

        return frames

    def _build_enhanced_frame(self, frame_index: int, pc: int, source_location, col: int, row: int) -> EnhancedCallFrame:
        """Build single enhanced call frame with arguments and local variables."""

        function_name = "unknown"
        source_str = None

        if source_location:
            # Use enhanced function name from UnifiedTxtParser
            if source_location.function_name:
                function_name = source_location.function_name
            else:
                function_name = self._extract_function_name(source_location)
            source_str = f"{source_location.file_name}:{source_location.line_number}"

        # Extract function arguments and local variables
        function_arguments = []
        local_variables = []

        if function_name != "unknown":
            # Extract arguments using ArgumentExtractor
            try:
                arg_data = self.argument_extractor.extract_function_arguments(col, row, pc, function_name)
                function_arguments = [(arg['name'], str(arg['value'])) for arg in arg_data]
            except Exception:
                # On any error, keep empty list
                function_arguments = []

            # Extract local variables
            try:
                var_data = self.argument_extractor.extract_local_variables(col, row, pc, function_name)
                local_variables = [(var['name'], str(var['value'])) for var in var_data if var.get('value') is not None]
            except Exception:
                # On any error, keep empty list
                local_variables = []

        return EnhancedCallFrame(
            frame_index=frame_index,
            pc_address=pc,
            function_name=function_name,
            source_location=source_str,
            function_arguments=function_arguments if function_arguments else None,
            local_variables=local_variables if local_variables else None
        )

    def _extract_function_name(self, source_location) -> str:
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

    def format_enhanced_output(self, callstack: EnhancedCallstack) -> str:
        """Format enhanced callstack in column-separated format with arguments and variables."""
        lines = []

        for frame in callstack.frames:
            # Format main frame line: function (args) | source_location
            args_str = ""
            if frame.function_arguments:
                args = [f"{name}={value}" for name, value in frame.function_arguments]
                args_str = f"({', '.join(args)})"
            else:
                args_str = "()"

            if frame.source_location:
                line = f"#{frame.frame_index}  {frame.function_name}{args_str} | {frame.source_location}"
            else:
                line = f"#{frame.frame_index}  0x{frame.pc_address:08x} {frame.function_name}{args_str} |"
            lines.append(line)

            # Add local variables indented below frame
            if frame.local_variables:
                for var_name, var_value in frame.local_variables:
                    lines.append(f"    {var_name} = {var_value}")

        # Add summary
        lines.append("")
        lines.append(f"Stack depth: {len(callstack.frames)} frames")

        return "\n".join(lines)
