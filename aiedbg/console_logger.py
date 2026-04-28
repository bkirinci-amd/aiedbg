# aiedbg/console_logger.py
"""Natural console logger for formatting and displaying output with console switching."""

import sys
from typing import Optional, List, TextIO


class ConsoleLogger:
    """
    A logger that captures output lines and provides natural console-like formatting.

    Supports switching between different console contexts and maintains formatted output
    for both real-time display and batch retrieval.

    Attributes:
        output_lines: List of all logged lines including console switches
        current_console: Name of the currently active console
        stream: Output stream for real-time printing
    """

    def __init__(self, output_stream: Optional[TextIO] = None) -> None:
        """
        Initialize the console logger.

        Args:
            output_stream: Optional output stream for real-time printing.
                          Defaults to sys.stdout if not provided.
        """
        self.output_lines: List[str] = []
        self.current_console: Optional[str] = None
        self.stream: TextIO = output_stream or sys.stdout

    def switch_console(self, console_name: Optional[str]) -> None:
        """
        Switch to a different console context.

        Only switches if the console name is different from the current one.
        Adds the console name to output lines and prints it to the stream.

        Args:
            console_name: Name of the console to switch to. If None or empty,
                         the operation is ignored gracefully.
        """
        # Input validation
        if not console_name or not isinstance(console_name, str):
            return

        if console_name != self.current_console:
            self.output_lines.append(console_name)
            self.current_console = console_name

            # Error handling for print operations
            try:
                print(console_name, file=self.stream, flush=True)
            except (BrokenPipeError, OSError):
                # Handle broken pipe or closed stream gracefully
                pass

    def log_output(self, line: Optional[str]) -> None:
        """
        Log a line of output.

        Adds the line to stored output and prints it to the stream in real-time.

        Args:
            line: The line to log. If None, an empty string is logged instead.
        """
        # Input validation - convert None to empty string
        safe_line = line if line is not None else ""

        self.output_lines.append(safe_line)

        # Error handling for print operations
        try:
            print(safe_line, file=self.stream, flush=True)
        except (BrokenPipeError, OSError):
            # Handle broken pipe or closed stream gracefully
            pass

    def get_formatted_output(self) -> str:
        """
        Get the complete formatted output as a single string.

        Returns:
            All logged lines joined with newlines and terminated with a final newline.
            Returns a single newline if no lines have been logged.
        """
        return '\n'.join(self.output_lines) + '\n'