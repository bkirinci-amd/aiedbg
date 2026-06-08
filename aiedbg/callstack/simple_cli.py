"""Simple CLI command implementation for callstack debugging."""

import sys
from pathlib import Path

from .cli_commands import get_baremetal_client
from .coordinate_mapper import CoordinateMapper
from .simple_callstack import SimpleCallstackBuilder


def handle_callstack_print(args, host: str, port: int, device_type: str) -> int:
    """Handle 'aiedbg callstack print COL ROW --work-dir PATH' command.

    Args:
        args: Parsed command line arguments with col, row, work_dir
        host: Connection host
        port: Connection port
        device_type: Device type (vek280, vek385, etc.)

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        # Setup coordinate mapping
        mapper = CoordinateMapper(args.work_dir, aierow_offset=3)

        # Validate tile exists
        if not mapper.validate_tile_exists(args.col, args.row):
            print(f"Error: No callstack artifacts found for tile ({args.col},{args.row})", file=sys.stderr)
            print(f"Expected directory: {mapper.get_release_directory(args.col, args.row)}", file=sys.stderr)
            return 1

        # Get physical coordinates and .txt file path
        physical_col, physical_row = mapper.logical_to_physical(args.col, args.row)
        txt_file_path = mapper.get_txt_file_path(args.col, args.row)

        # Setup baremetal client
        target = f"baremetal://{host}:{port}" if host else None
        client = get_baremetal_client(target)

        # Build callstack
        builder = SimpleCallstackBuilder(client, device_type)
        callstack_result = builder.build_callstack(physical_col, physical_row, str(txt_file_path))

        # Format and display output
        output = builder.format_gdb_style(callstack_result)
        print(output)

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1