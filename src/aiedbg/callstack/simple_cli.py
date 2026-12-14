"""Enhanced CLI command implementation for callstack debugging."""


# Runnable both as `python3 -m aiedbg.callstack.<mod>` and as a plain
# script path; see _bootstrap.py. No-op when imported as part of the package.
if not __package__:
    import _bootstrap  # noqa: F401

import sys
import click
import os
from typing import Optional
from pathlib import Path

from aiedbg.callstack.backend_adapter import BackendAdapter
from aiedbg.callstack.simple_callstack import EnhancedCallstackBuilder


def get_backend_from_context(target: Optional[str] = None, device_type: str = 'vek280') -> BackendAdapter:
    """Create backend adapter from target URL or environment."""
    if target:
        if target.startswith('baremetal://') or target.startswith('tcp://'):
            # Handle both baremetal:// and tcp:// as TCP connections
            host_port = target.replace('baremetal://', '').replace('tcp://', '')

            if ':' in host_port:
                host, port = host_port.split(':')
                port = int(port)
            else:
                host = host_port
                port = 5555
            return BackendAdapter('tcp', host, port, device_type)
        elif target.startswith('xsdb://'):
            host_port = target.replace('xsdb://', '')
            if ':' in host_port:
                host, port = host_port.split(':')
                port = int(port)
            else:
                host = host_port
                port = 3121
            return BackendAdapter('xsdb', host, port, device_type)
        else:
            raise click.BadParameter(f"Unsupported target format: {target}")
    else:
        # Use environment variables like main CLI
        proxy_host = os.environ.get('AIEDBG_PROXY_HOST')
        proxy_port = os.environ.get('AIEDBG_PROXY_PORT', 15555)
        if proxy_host:
            return BackendAdapter('tcp', proxy_host, int(proxy_port), device_type)
        else:
            return BackendAdapter('tcp', 'localhost', 5555, device_type)


def handle_enhanced_callstack_print(args, host: str, port: int, device_type: str) -> int:
    """Handle enhanced 'aiedbg callstack COL ROW --work-dir PATH' command.

    Args:
        args: Parsed command line arguments with col, row, work_dir
        host: Connection host
        port: Connection port
        device_type: Device type (vek280, vek385, etc.)

    Returns:
        Exit code (0 for success, 1 for error)
    """
    try:
        work_path = Path(args.work_dir)
        txt_file_path = work_path / 'aie' / f"{args.col}_{args.row}" / 'Release' / f"{args.col}_{args.row}.txt"

        if not txt_file_path.exists():
            print(f"Error: No callstack artifacts found for tile ({args.col},{args.row})", file=sys.stderr)
            print(f"Expected directory: {txt_file_path.parent}", file=sys.stderr)
            return 1

        # Create backend adapter
        backend = BackendAdapter('tcp', host, port, device_type)

        # Build enhanced callstack
        builder = EnhancedCallstackBuilder(backend)
        callstack_result = builder.build_enhanced_callstack(args.col, args.row, str(txt_file_path))

        # Format and display enhanced output
        output = builder.format_enhanced_output(callstack_result)
        print(output)

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


@click.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.option('--work-dir', type=click.Path(exists=True), required=True,
              help='Work directory containing aie/*/Release/ artifacts')
@click.option('--device-type', type=str, default='vek280',
              help='Device type (vek280, vek385, pal, vck190)')
@click.option('--target', type=str,
              help='Target URL (baremetal://host:port or xsdb://host:port)')
def callstack(col: int, row: int, work_dir: str, device_type: str, target: Optional[str]):
    """Enhanced GDB-style call stack debugging with function arguments for specified tile."""
    try:
        work_path = Path(work_dir)
        txt_file_path = work_path / 'aie' / f"{col}_{row}" / 'Release' / f"{col}_{row}.txt"

        if not txt_file_path.exists():
            click.echo(f"Error: No callstack artifacts found for tile ({col},{row})", err=True)
            click.echo(f"Expected: {txt_file_path}", err=True)
            return

        # Get backend adapter
        backend = get_backend_from_context(target, device_type)

        # Build enhanced callstack
        builder = EnhancedCallstackBuilder(backend)
        callstack_result = builder.build_enhanced_callstack(col, row, str(txt_file_path))

        # Format and display enhanced output
        output = builder.format_enhanced_output(callstack_result)
        click.echo(output)

    except Exception as e:
        click.echo(f"Error: {e}", err=True)


# Also support direct invocation (aiedbg callstack 4 1 ...)
@click.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.option('--work-dir', type=click.Path(exists=True), required=True,
              help='Work directory containing aie/*/Release/ artifacts')
@click.option('--device-type', type=str, default='vek280',
              help='Device type (vek280, vek385, pal, vck190)')
@click.option('--target', type=str,
              help='Target URL (baremetal://host:port or xsdb://host:port)')
def enhanced_callstack(col: int, row: int, work_dir: str, device_type: str, target: Optional[str]):
    """Enhanced GDB-style call stack debugging with function arguments and local variables."""
    try:
        work_path = Path(work_dir)
        txt_file_path = work_path / 'aie' / f"{col}_{row}" / 'Release' / f"{col}_{row}.txt"

        if not txt_file_path.exists():
            click.echo(f"Error: No callstack artifacts found for tile ({col},{row})", err=True)
            click.echo(f"Expected: {txt_file_path}", err=True)
            return

        # Get backend adapter
        backend = get_backend_from_context(target, device_type)

        # Build enhanced callstack
        builder = EnhancedCallstackBuilder(backend)
        callstack_result = builder.build_enhanced_callstack(col, row, str(txt_file_path))

        # Format and display enhanced output
        output = builder.format_enhanced_output(callstack_result)
        click.echo(output)

    except Exception as e:
        click.echo(f"Error: {e}", err=True)


if __name__ == '__main__':
    enhanced_callstack()