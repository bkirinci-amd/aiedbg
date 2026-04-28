# aiedbg/console_logger.py
import sys

class ConsoleLogger:
    def __init__(self, output_stream=None):
        self.output_lines = []
        self.current_console = None
        self.stream = output_stream or sys.stdout

    def switch_console(self, console_name):
        if console_name != self.current_console:
            self.output_lines.append(console_name)
            self.current_console = console_name
            print(console_name, file=self.stream, flush=True)

    def log_output(self, line):
        self.output_lines.append(line)
        print(line, file=self.stream, flush=True)

    def get_formatted_output(self):
        return '\n'.join(self.output_lines) + '\n'