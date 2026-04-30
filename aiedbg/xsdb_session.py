# aiedbg/xsdb_session.py
import re
from dataclasses import dataclass

@dataclass
class CommandResult:
    success: bool
    output: str
    error_message: str = ""

class XSDBSession:
    def __init__(self, logger):
        self.logger = logger
        self.session = None

    def parse_command_result(self, command, output):
        """Parse XSDB command output to detect success/failure"""
        # Simple error detection
        error_patterns = [
            r'ERROR:',
            r'Connection failed',
            r'No targets found',
            r'Invalid target'
        ]

        for pattern in error_patterns:
            match = re.search(pattern, output, re.IGNORECASE)
            if match:
                # Look for more specific error message in the same line
                error_line = ""
                for line in output.split('\n'):
                    if pattern.strip(':').lower() in line.lower():
                        error_line = line.strip()
                        break
                error_msg = error_line if error_line else match.group(0)
                return CommandResult(success=False, output=output, error_message=error_msg)

        return CommandResult(success=True, output=output)

    def detect_customer_tar(self, targets_output):
        """Auto-detect Cortex-A72 #0 tar ID from targets output"""
        # Simple parsing to find Cortex-A72 #0 target
        for line in targets_output.split('\n'):
            if 'Cortex-A72 #0' in line and 'Running' in line:
                # Extract the target number from the beginning of the line
                import re
                match = re.match(r'\s*(\d+)', line)
                if match:
                    return int(match.group(1))

        # Default fallback to target 6 if not found
        return 6