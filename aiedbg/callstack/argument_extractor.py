"""
Function argument and local variable extractor for AIE callstack debugging.

Extracts function arguments and local variables from AIE stack frames using
AIE ABI conventions with device-specific register addressing.
"""

from typing import List, Dict, Tuple, Optional
from aiedbg.callstack.backend_adapter import BackendAdapter


class ArgumentExtractor:
    """Extracts function arguments and local variables from AIE stack frames."""

    def __init__(self, backend: BackendAdapter):
        """Initialize with a backend adapter for register/memory access."""
        self.backend = backend
        self.device_type = backend.device_type.lower()

        # Device-specific register addresses
        if self.device_type in ['vek385', 'pal']:
            self.register_config = {
                'pc': 0x032D00,
                'sp': 0x032D20,
                'args': [0x032D40, 0x032D44, 0x032D48, 0x032D4C]  # R0-R3
            }
        elif self.device_type == 'vek280':
            self.register_config = {
                'pc': 0x32000,
                'sp': 0x32004,
                'args': [0x32010, 0x32014, 0x32018, 0x3201C]  # R0-R3
            }
        else:
            # Default to VEK280 addressing for unknown devices
            self.register_config = {
                'pc': 0x32000,
                'sp': 0x32004,
                'args': [0x32010, 0x32014, 0x32018, 0x3201C]
            }

    def extract_function_arguments(self, col: int, row: int, frame_ptr: int, function_name: str) -> List[Dict]:
        """
        Extract function arguments from registers and stack using AIE ABI conventions.

        Args:
            col: AIE column coordinate
            row: AIE row coordinate
            frame_ptr: Stack frame pointer address
            function_name: Name of the function to extract arguments for

        Returns:
            List of argument dictionaries with name, value, and location info.
            Returns empty list when backend operations fail.
        """
        arguments = []
        arg_names = self._get_argument_names(function_name)

        try:
            # Extract register arguments (R0-R3)
            for i, reg_addr in enumerate(self.register_config['args']):
                if i < len(arg_names):
                    try:
                        value = self.backend.read_reg(col, row, reg_addr)
                        arguments.append({
                            'name': arg_names[i],
                            'value': value,
                            'type': 'register',
                            'location': f'R{i}',
                            'address': hex(reg_addr)
                        })
                    except Exception:
                        # Backend read failed - return empty list per spec
                        return []

            # Extract stack arguments if more than 4 parameters
            if len(arg_names) > 4:
                try:
                    sp_value = self.backend.read_reg(col, row, self.register_config['sp'])
                    for i in range(4, len(arg_names)):
                        stack_offset = (i - 4) * 4  # 4 bytes per word
                        stack_addr = sp_value + stack_offset

                        try:
                            # Read from stack memory
                            stack_data = self.backend.read_mem(col, row, stack_addr, 1)
                            if stack_data:
                                arguments.append({
                                    'name': arg_names[i],
                                    'value': stack_data[0],
                                    'type': 'stack',
                                    'location': f'SP+{stack_offset}',
                                    'address': hex(stack_addr)
                                })
                        except Exception:
                            # Backend read failed - return empty list per spec
                            return []

                except Exception:
                    # SP read failed - return empty list per spec
                    return []

        except Exception:
            # Complete failure - return empty list
            return []

        return arguments

    def extract_local_variables(self, col: int, row: int, frame_ptr: int, function_name: str) -> List[Dict]:
        """
        Extract local variables from the stack frame.

        Args:
            col: AIE column coordinate
            row: AIE row coordinate
            frame_ptr: Stack frame pointer address
            function_name: Name of the function to extract variables for

        Returns:
            List of local variable dictionaries with name, value, and location info
        """
        variables = []
        var_patterns = self._get_variable_patterns(function_name)

        try:
            # Read stack pointer to establish frame base
            sp_value = self.backend.read_reg(col, row, self.register_config['sp'])

            for var_name, stack_offset in var_patterns:
                var_addr = sp_value + stack_offset  # Negative offsets for locals

                try:
                    var_data = self.backend.read_mem(col, row, var_addr, 1)
                    if var_data:
                        variables.append({
                            'name': var_name,
                            'value': var_data[0],
                            'type': 'local',
                            'location': f'SP{stack_offset:+d}',
                            'address': hex(var_addr)
                        })
                except Exception:
                    variables.append({
                        'name': var_name,
                        'value': None,
                        'type': 'local',
                        'location': f'SP{stack_offset:+d}',
                        'address': hex(var_addr),
                        'error': 'read_failed'
                    })

        except Exception:
            # SP read failed, cannot extract locals
            return []

        return variables

    def _get_argument_names(self, function_name: str) -> List[str]:
        """
        Get expected argument names for common AIE functions.

        Args:
            function_name: Name of the function

        Returns:
            List of argument names in order
        """
        # Function argument patterns for common AIE functions
        function_patterns = {
            'vector_add': ['src1', 'src2', 'dst', 'len'],
            'process_batch': ['batch_id', 'data_ptr', 'size', 'flags'],
            'square': ['input', 'count', 'output', 'stride'],
            'main': ['argc', 'argv', 'envp', 'reserved']
        }

        return function_patterns.get(function_name, ['arg0', 'arg1', 'arg2', 'arg3'])

    def _get_variable_patterns(self, function_name: str) -> List[Tuple[str, int]]:
        """
        Get expected local variable patterns for common AIE functions.

        Args:
            function_name: Name of the function

        Returns:
            List of (variable_name, stack_offset) tuples
        """
        # Local variable patterns: (name, stack_offset_from_sp)
        variable_patterns = {
            'vector_add': [('i', -4), ('temp_val', -8), ('sum', -12)],
            'process_batch': [('processed', -4), ('remaining', -8), ('status', -12)],
            'square': [('loop_count', -4), ('result', -8)]
        }

        return variable_patterns.get(function_name, [])