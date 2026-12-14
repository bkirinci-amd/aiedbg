"""Simple TXT parser for AIE compiler .txt files."""

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional


@dataclass
class SourceLocation:
    """Source file location for a PC address."""
    file_name: str
    line_number: int
    address: int
    full_path: str = ""
    function_name: str = ""


class SimpleTxtParser:
    """Simple parser for AIE compiler .txt files."""

    def __init__(self, txt_file_path: str):
        self.txt_file_path = Path(txt_file_path)
        self._pc_to_source: Dict[int, SourceLocation] = {}
        self._parse_file()

    def _parse_file(self):
        """Parse the TXT file and build PC-to-source mapping."""
        if not self.txt_file_path.exists():
            return

        try:
            with open(self.txt_file_path, 'r') as f:
                lines = f.readlines()
        except (IOError, OSError):
            return

        current_file = ""
        for line in lines:
            line = line.strip()

            # File header detection
            if line.endswith('.cc:') or line.endswith('.h:'):
                current_file = line.replace(':', '')
                continue

            # Parse line mappings - format: "filename  line_num  address"
            parts = line.split()
            if len(parts) >= 3 and current_file:
                try:
                    file_name = parts[0]
                    line_num = int(parts[1])
                    address = int(parts[2], 16)  # Hex address

                    # Create source location
                    location = SourceLocation(
                        file_name=file_name,
                        line_number=line_num,
                        address=address,
                        function_name=self._guess_function_name(file_name, line_num)
                    )
                    self._pc_to_source[address] = location

                except ValueError:
                    continue

    def _guess_function_name(self, file_name: str, line_num: int) -> str:
        """Enhanced function name inference with better patterns."""
        file_base = file_name.lower()

        # Common AIE function patterns
        function_patterns = {
            'main': 'main',
            'square': 'square',
            'vector': 'vector_op',
            'matrix': 'matrix_op',
            'filter': 'filter_func',
            'graph': 'graph_func',
            'kernel': 'kernel_func',
            'compute': 'compute_func',
            'aie': 'aie_func'
        }

        # Look for patterns in the filename
        for pattern, func_name in function_patterns.items():
            if pattern in file_base:
                return func_name

        # Fallback to basename without extension
        base_name = file_name.replace('.cc', '').replace('.cpp', '').replace('.c', '')
        return base_name if base_name else 'unknown'

    def get_source_location(self, pc_address: int) -> Optional[SourceLocation]:
        """Get source location for PC address."""
        return self._pc_to_source.get(pc_address)