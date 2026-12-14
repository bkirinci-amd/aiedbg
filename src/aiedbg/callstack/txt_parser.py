from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import re

@dataclass
class SourceInfo:
    file_name: str
    line_number: int
    address: int
    full_path: str = ""

class TxtParser:
    def __init__(self, txt_file_path: str):
        self.txt_file_path = Path(txt_file_path)
        self._pc_to_source: Dict[int, SourceInfo] = {}
        self._source_files: Dict[str, str] = {}
        self._parse_txt_file()

    def _parse_txt_file(self):
        """Parse .txt file to build PC-to-source mapping."""
        with open(self.txt_file_path, 'r') as f:
            content = f.read()

        current_file = ""
        current_full_path = ""

        for line in content.split('\n'):
            line = line.strip()

            # Detect file headers: "square.cc:" or full paths like "/path/to/square.cc:"
            if line.endswith('.cc:') or line.endswith('.h:'):
                if '/' in line:
                    # Full path like "/scratch/staff/sdas/aiebaremetal/example/testkernel/./src/4_1.cc:"
                    current_file = line.split('/')[-1].replace(':', '')
                    current_full_path = line.replace(':', '')
                else:
                    # Simple name like "square.cc:"
                    current_file = line.replace(':', '')
                    current_full_path = line.replace(':', '')

                self._source_files[current_file] = current_full_path
                continue

            # Parse mapping lines: "square.cc    100    0x2e0    2    x"
            # Format: file_name line_number starting_address view stmt
            if current_file and line and not line.startswith('File name') and not line.startswith('Contents'):
                parts = line.split()
                if len(parts) >= 3:  # Need at least: file, line, address
                    try:
                        file_part = parts[0]
                        line_num = int(parts[1]) if parts[1] != '-' else 0
                        address_str = parts[2]  # Starting address is 3rd column

                        if address_str.startswith('0x'):
                            address = int(address_str, 16)
                        else:
                            continue

                        if file_part == current_file and line_num > 0:
                            source_info = SourceInfo(
                                file_name=current_file,
                                line_number=line_num,
                                address=address,
                                full_path=current_full_path
                            )
                            self._pc_to_source[address] = source_info

                    except (ValueError, IndexError):
                        continue

    def map_pc_to_source(self, pc_address: int) -> Optional[SourceInfo]:
        """Map program counter to exact source file and line."""
        return self._pc_to_source.get(pc_address)

    def get_all_mappings(self) -> Dict[int, SourceInfo]:
        """Get all PC-to-source mappings."""
        return self._pc_to_source.copy()

    def get_source_files(self) -> List[str]:
        """Get list of all source files."""
        return list(self._source_files.keys())