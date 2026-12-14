from typing import List

class StackScanner:
    """Conservative stack scanner for AIE callstack reconstruction."""

    def __init__(self, read_reg_func, read_mem_func, device: str):
        self.read_reg = read_reg_func
        self.read_mem = read_mem_func
        self.device = device

        # Correct register addresses
        if device in ["vek385", "pal"]:
            self.pc_reg = 0x032D00
            self.sp_reg = 0x032D20
        else:
            self.pc_reg = 0x32000
            self.sp_reg = None  # No SP register for VEK280

    def find_return_addresses(self, col: int, row: int, txt_parser) -> List[int]:
        """Find potential return addresses in stack memory."""
        addresses = []

        try:
            current_pc = self.read_reg("", 0, col, row, self.pc_reg)
            addresses.append(current_pc)  # Frame 0

            # Try to get SP if available
            if self.sp_reg:
                try:
                    current_sp = self.read_reg("", 0, col, row, self.sp_reg)
                    # Search stack memory around SP
                    stack_addresses = self._search_stack_memory(col, row, current_sp, txt_parser)
                    addresses.extend(stack_addresses)
                except:
                    pass  # SP read failed, only return current PC

        except Exception:
            pass

        return addresses[:5]  # Limit to 5 frames max for safety

    def _search_stack_memory(self, col: int, row: int, sp_addr: int, txt_parser) -> List[int]:
        """Search stack memory for valid return addresses."""
        return_addresses = []

        try:
            # Read stack memory in small chunks (conservative approach)
            search_range = min(64, 256)  # Search up to 64 words max

            for offset in range(0, search_range, 16):  # Check every 16 words
                try:
                    mem_addr = sp_addr + (offset * 4)  # Convert to byte address
                    if mem_addr < 0 or mem_addr >= 0x8000:  # Stay in reasonable range
                        continue

                    # Read 4 words at this location
                    words = self.read_mem("", 0, col, row, mem_addr, 4)

                    for word in words:
                        # Check if word looks like a valid PC address
                        if self._is_valid_pc_address(word, txt_parser):
                            if word not in return_addresses:  # Avoid duplicates
                                return_addresses.append(word)

                except Exception:
                    continue  # Skip failed reads

        except Exception:
            pass

        return return_addresses[:3]  # Max 3 additional frames

    def _is_valid_pc_address(self, address: int, txt_parser) -> bool:
        """Check if address could be a valid PC/return address."""
        # Basic sanity checks
        if address == 0 or address < 0x200 or address > 0x10000:
            return False

        # Check if address is in our PC mapping
        location = txt_parser.get_source_location(address)
        return location is not None