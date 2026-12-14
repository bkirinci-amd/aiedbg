"""Unified CLI implementation for comprehensive AIE callstack debugging.

This module provides a unified command structure that replaces the separate
'callstack' and 'advanced-callstack' commands with a single 'callstack' command
that has subcommands for different debugging scenarios.
"""


# Runnable both as `python3 -m aiedbg.callstack.<mod>` and as a plain
# script path; see _bootstrap.py. No-op when imported as part of the package.
if not __package__:
    import _bootstrap  # noqa: F401

import sys
import os
import json
import click
import shutil
from pathlib import Path
from typing import Optional
from click.testing import CliRunner

from aiedbg.callstack.backend_adapter import BackendAdapter
from aiedbg.callstack.simple_cli import handle_enhanced_callstack_print, get_backend_from_context
from aiedbg.callstack.debug_cli import discover_debug_tiles, parse_backend_url
from aiedbg.callstack.host_cli import handle_host_debugging, discover_processes_command
from aiedbg.callstack.simple_callstack import EnhancedCallstackBuilder


def check_dependencies() -> None:
    """Check that required dependencies are available."""
    missing_deps = []

    # Check for GDB (needed for host debugging)
    if not shutil.which('gdb'):
        missing_deps.append("gdb - required for host debugging")

    # Check for psutil (needed for process analysis)
    try:
        import psutil
    except ImportError:
        missing_deps.append("psutil - required for process discovery")

    if missing_deps:
        click.echo("Warning: Missing optional dependencies:", err=True)
        for dep in missing_deps:
            click.echo(f"  - {dep}", err=True)
        click.echo("Some features may not work correctly.", err=True)


def handle_backend_error(e: Exception, operation: str = "operation") -> None:
    """Handle backend connection errors consistently."""
    if "Connection refused" in str(e) or "timeout" in str(e).lower():
        click.echo(f"Connection error (backend unavailable): {e}", err=True)
        click.echo("Note: This is expected when target hardware is not accessible", err=True)
    else:
        click.echo(f"Backend error during {operation}: {e}", err=True)


def handle_show_command(args, host: str, port: int, device_type: str) -> int:
    """Handle backward compatible show command (old callstack COL ROW syntax)."""
    try:
        work_path = Path(args.work_dir)
        txt_file_path = work_path / 'aie' / f"{args.col}_{args.row}" / 'Release' / f"{args.col}_{args.row}.txt"

        if not txt_file_path.exists():
            print(f"Error: No callstack artifacts found for tile ({args.col},{args.row})", file=sys.stderr)
            print(f"Expected: {txt_file_path}", file=sys.stderr)
            return 1

        # Create backend adapter
        backend_adapter = BackendAdapter('tcp', host, port, device_type)

        # Build enhanced callstack
        builder = EnhancedCallstackBuilder(backend_adapter)
        callstack_result = builder.build_enhanced_callstack(args.col, args.row, str(txt_file_path))

        # Check if JSON output is requested (compatibility with main CLI --json flag)
        json_output = getattr(args, 'json', False)

        if json_output:
            # Format as JSON for AI agents
            import json
            output_data = {
                "command": "callstack show",
                "tile": {"col": args.col, "row": args.row},
                "callstack": {
                    "frames": [
                        {
                            "index": frame.frame_index,
                            "address": f"0x{frame.pc_address:08x}",
                            "function": frame.function_name,
                            "source": frame.source_location,
                            "arguments": frame.function_arguments
                        }
                        for frame in callstack_result.frames
                    ],
                    "current_function": callstack_result.frames[0].function_name if callstack_result.frames else None
                }
            }
            print(json.dumps(output_data, indent=2))
        else:
            # Format and display enhanced output
            output = builder.format_enhanced_output(callstack_result)
            print(output)

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def get_backend_adapter(target: Optional[str] = None, device_type: str = 'vek280') -> BackendAdapter:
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


@click.group()
@click.option('--work-dir', type=click.Path(exists=True), required=True,
              help='Work directory containing AIE debug artifacts')
@click.option('--device-type', type=str, default='vek280',
              help='Device type (vek280, vek385, pal, vck190)')
@click.option('--target', type=str,
              help='Target URL (baremetal://host:port or xsdb://host:port)')
@click.option('--json', 'json_output', is_flag=True, default=False,
              help='Output results in JSON format')
@click.pass_context
def callstack(ctx, work_dir, device_type, target, json_output):
    """Comprehensive AIE application debugging: host ARM CPU and AIE tile analysis."""
    # Check dependencies on first run
    check_dependencies()

    ctx.ensure_object(dict)
    ctx.obj['work_dir'] = work_dir
    ctx.obj['device_type'] = device_type
    ctx.obj['target'] = target
    ctx.obj['json_output'] = json_output


@callstack.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.pass_context
def show(ctx, col, row):
    """Enhanced GDB-style callstack for AIE tile (default AIE debugging)."""
    work_dir = ctx.obj['work_dir']
    device_type = ctx.obj['device_type']
    target = ctx.obj['target']
    json_output = ctx.obj['json_output']

    try:
        work_path = Path(work_dir)
        txt_file_path = work_path / 'aie' / f"{col}_{row}" / 'Release' / f"{col}_{row}.txt"

        if not txt_file_path.exists():
            click.echo(f"Error: No callstack artifacts found for tile ({col},{row})", err=True)
            click.echo(f"Expected: {txt_file_path}", err=True)
            ctx.exit(1)

        # Get backend adapter
        backend = get_backend_from_context(target, device_type)

        # Build enhanced callstack
        from aiedbg.callstack.simple_callstack import EnhancedCallstackBuilder
        builder = EnhancedCallstackBuilder(backend)
        callstack_result = builder.build_enhanced_callstack(col, row, str(txt_file_path))

        if json_output:
            # Format as JSON for AI agents
            import json
            output_data = {
                "command": "callstack show",
                "tile": {"col": col, "row": row},
                "callstack": {
                    "frames": [
                        {
                            "index": frame.frame_index,
                            "address": f"0x{frame.pc_address:08x}",
                            "function": frame.function_name,
                            "source": frame.source_location,
                            "arguments": frame.function_arguments
                        }
                        for frame in callstack_result.frames
                    ],
                    "current_function": callstack_result.frames[0].function_name if callstack_result.frames else None
                }
            }
            click.echo(json.dumps(output_data, indent=2))
        else:
            # Format and display enhanced output
            output = builder.format_enhanced_output(callstack_result)
            click.echo(output)

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        ctx.exit(1)


@callstack.command()
@click.pass_context
def host(ctx):
    """Host ARM CPU debugging (simplified process analysis)."""
    work_dir = ctx.obj['work_dir']
    json_output = ctx.obj['json_output']

    click.echo("Host ARM CPU Process Analysis:")
    click.echo("=============================")

    try:
        import psutil
        import os

        work_path = os.path.abspath(work_dir)
        click.echo(f"Work directory: {work_path}")
        click.echo("")

        # Find processes that might be AIE-related
        aie_processes = []
        for proc in psutil.process_iter(['pid', 'name', 'cwd', 'cmdline']):
            try:
                if proc.info['cwd'] == work_path:
                    aie_processes.append(proc.info)
                elif proc.info['cmdline'] and any('aie' in arg.lower() or 'graph' in arg.lower() for arg in proc.info['cmdline']):
                    aie_processes.append(proc.info)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        if json_output:
            import json
            output_data = {
                "command": "callstack host",
                "work_dir": work_path,
                "processes": [
                    {
                        "pid": proc['pid'],
                        "name": proc['name'],
                        "cwd": proc['cwd'],
                        "cmdline": proc['cmdline']
                    } for proc in aie_processes
                ]
            }
            click.echo(json.dumps(output_data, indent=2))
        else:
            if aie_processes:
                click.echo("AIE-related processes found:")
                for proc in aie_processes:
                    click.echo(f"  PID {proc['pid']}: {proc['name']}")
                    if proc['cwd']:
                        click.echo(f"    Working directory: {proc['cwd']}")
                    if proc['cmdline']:
                        click.echo(f"    Command: {' '.join(proc['cmdline'][:5])}")
            else:
                click.echo("No AIE-related processes currently running.")
                click.echo("Note: AIE application may have completed or not started yet.")

    except ImportError:
        if json_output:
            import json
            click.echo(json.dumps({"error": "psutil not available"}, indent=2))
        else:
            click.echo("psutil not available for process listing.")
    except Exception as e:
        if json_output:
            import json
            click.echo(json.dumps({"error": str(e)}, indent=2))
        else:
            click.echo(f"Error during host analysis: {e}", err=True)


@callstack.command()
@click.pass_context
def tiles(ctx):
    """List available tiles with debug artifacts."""
    work_dir = ctx.obj['work_dir']
    json_output = ctx.obj['json_output']

    try:
        tiles_list = discover_debug_tiles(work_dir)

        if json_output:
            import json
            output_data = {
                "command": "callstack tiles",
                "work_dir": work_dir,
                "tiles": [{"col": col, "row": row} for col, row in tiles_list],
                "tile_count": len(tiles_list)
            }
            click.echo(json.dumps(output_data, indent=2))
        else:
            if not tiles_list:
                click.echo("No debug artifacts found. Expected Work/aie/*/Release/*.txt files.")
                click.echo(f"Searched in: {Path(work_dir).absolute()}")
                ctx.exit(1)

            click.echo(f"Found debug artifacts for {len(tiles_list)} tiles:")
            for col, row in tiles_list:
                click.echo(f"  ({col},{row})")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        ctx.exit(1)


@callstack.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.pass_context
def layers(ctx, col, row):
    """Complete L4→L1 hierarchical analysis for AIE tiles."""
    work_dir = ctx.obj['work_dir']
    device_type = ctx.obj['device_type']
    target = ctx.obj['target']
    json_output = ctx.obj['json_output']

    try:
        # Parse backend URL (reuse debug_cli logic)
        if target:
            backend_type, host, port = parse_backend_url(target)
        else:
            # Default backend
            proxy_host = os.environ.get('AIEDBG_PROXY_HOST', 'localhost')
            proxy_port = int(os.environ.get('AIEDBG_PROXY_PORT', 5555))
            target = f"baremetal://{proxy_host}:{proxy_port}"
            backend_type, host, port = parse_backend_url(target)

        # Setup coordinate mapping
        from aiedbg.callstack.coordinate_mapper import CoordinateMapper
        mapper = CoordinateMapper(work_dir, aierow_offset=3)

        # Validate tile exists
        if not mapper.validate_tile_exists(col, row):
            click.echo(f"Error: No debug artifacts found for tile ({col},{row})", err=True)
            click.echo(f"Expected directory: {mapper.get_release_directory(col, row)}", err=True)
            ctx.exit(1)

        # Get physical coordinates and .txt file path
        physical_col, physical_row = mapper.logical_to_physical(col, row)

        # Initialize backend and state reader
        try:
            backend_adapter = BackendAdapter(backend_type, host, port, device_type)

            # Create a wrapper that provides the read_register interface
            class BackendWrapper:
                def __init__(self, adapter):
                    self.adapter = adapter

                def read_register(self, col, row, addr):
                    return self.adapter.read_reg(col, row, addr)

                def read_memory(self, col, row, addr, nwords):
                    return self.adapter.read_mem(col, row, addr, nwords)

            backend_wrapper = BackendWrapper(backend_adapter)

            from aiedbg.callstack.l4_l1_state import L4L1StateReader
            state_reader = L4L1StateReader(backend_wrapper, device_type)

            # Get multilevel state
            multilevel_state = state_reader.get_multilevel_state(physical_col, physical_row)

            if json_output:
                import json
                output_data = {
                    "command": "callstack layers",
                    "tile": {"col": col, "row": row},
                    "physical_tile": {"col": physical_col, "row": physical_row},
                    "analysis": {
                        "L4": {
                            "pc": f"0x{multilevel_state.L4.pc:08x}",
                            "sp": f"0x{multilevel_state.L4.sp:08x}",
                            "function_context": multilevel_state.L4.function_context,
                            "source_location": multilevel_state.L4.source_location,
                            "call_status": multilevel_state.L4.call_status
                        },
                        "L3": {
                            "vector_utilization": multilevel_state.L3.vector_utilization,
                            "core_utilization": multilevel_state.L3.core_utilization,
                            "memory_banks": list(multilevel_state.L3.memory_banks.keys()) if multilevel_state.L3.memory_banks else []
                        },
                        "L2": {
                            "dma_channels": multilevel_state.L2.dma_channels,
                            "locks": multilevel_state.L2.locks,
                            "stream_fifos": multilevel_state.L2.stream_fifos
                        },
                        "L1": {
                            "tile_coordinates": multilevel_state.L1.tile_coordinates,
                            "hardware_status": f"0x{multilevel_state.L1.hardware_status:08x}",
                            "raw_register_count": len(multilevel_state.L1.raw_registers)
                        }
                    }
                }
                click.echo(json.dumps(output_data, indent=2))
            else:
                # Display L4→L1 hierarchical analysis (reuse debug_cli formatting)
                click.echo(f"L4→L1 Analysis for tile ({col},{row}):")
                click.echo("=" * 50)

                # L4: Computation Semantic
                click.echo("\n🔸 L4 - Computation Semantic (Function Context)")
                click.echo(f"  PC: 0x{multilevel_state.L4.pc:08x}")
                click.echo(f"  SP: 0x{multilevel_state.L4.sp:08x}")
                click.echo(f"  Function: {multilevel_state.L4.function_context or 'unknown'}")
                click.echo(f"  Source: {multilevel_state.L4.source_location or 'unknown'}")
                click.echo(f"  Call Status: {multilevel_state.L4.call_status or 'unknown'}")

                # L3: Computation Unit
                click.echo("\n🔸 L3 - Computation Unit (Vector & Memory)")
                click.echo(f"  Vector Utilization: {multilevel_state.L3.vector_utilization or 'N/A'}%")
                click.echo(f"  Core Utilization: {multilevel_state.L3.core_utilization or 'N/A'}%")
                if multilevel_state.L3.memory_banks:
                    click.echo(f"  Memory Banks: {list(multilevel_state.L3.memory_banks.keys())}")

                # L2: Scheduling Logic
                click.echo("\n🔸 L2 - Scheduling Logic (DMA, Locks, Streams)")
                if multilevel_state.L2.dma_channels:
                    for channel, status in multilevel_state.L2.dma_channels.items():
                        click.echo(f"  DMA {channel}: {status}")
                if multilevel_state.L2.locks:
                    for lock_id, status in multilevel_state.L2.locks.items():
                        click.echo(f"  Lock {lock_id}: {status}")
                if multilevel_state.L2.stream_fifos:
                    for fifo, level in multilevel_state.L2.stream_fifos.items():
                        click.echo(f"  {fifo} FIFO: {level}%")

                # L1: Physical
                click.echo("\n🔸 L1 - Physical (Raw Hardware)")
                click.echo(f"  Tile Coordinates: {multilevel_state.L1.tile_coordinates}")
                click.echo(f"  Hardware Status: 0x{multilevel_state.L1.hardware_status:08x}")
                click.echo(f"  Raw Registers: {len(multilevel_state.L1.raw_registers)} registers read")

                # Stream Analysis
                if multilevel_state.stream_connections:
                    click.echo("\n🔸 Stream Analysis")
                    click.echo(f"  Data Flow: {multilevel_state.data_flow_analysis}")
                    for connection in multilevel_state.stream_connections[:3]:  # Show first 3
                        click.echo(f"  {connection}")

        except Exception as e:
            click.echo(f"Connection error (backend unavailable): {e}", err=True)
            click.echo("Note: This is expected when target hardware is not accessible", err=True)
            ctx.exit(1)

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        ctx.exit(1)


@callstack.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.option('--enhanced', is_flag=True, default=False,
              help='Use enhanced callstack with function arguments')
@click.pass_context
def stream(ctx, col, row, enhanced):
    """Stream-aware AIE callstack with bottleneck analysis."""
    work_dir = ctx.obj['work_dir']
    device_type = ctx.obj['device_type']
    target = ctx.obj['target']
    json_output = ctx.obj['json_output']

    try:
        # Parse backend URL (reuse debug_cli logic)
        if target:
            backend_type, host, port = parse_backend_url(target)
        else:
            # Default backend
            proxy_host = os.environ.get('AIEDBG_PROXY_HOST', 'localhost')
            proxy_port = int(os.environ.get('AIEDBG_PROXY_PORT', 5555))
            target = f"baremetal://{proxy_host}:{proxy_port}"
            backend_type, host, port = parse_backend_url(target)

        # Setup coordinate mapping
        from aiedbg.callstack.coordinate_mapper import CoordinateMapper
        mapper = CoordinateMapper(work_dir, aierow_offset=3)

        # Validate tile exists
        if not mapper.validate_tile_exists(col, row):
            click.echo(f"Error: No debug artifacts found for tile ({col},{row})", err=True)
            click.echo(f"Expected directory: {mapper.get_release_directory(col, row)}", err=True)
            ctx.exit(1)

        # Get physical coordinates and .txt file path
        physical_col, physical_row = mapper.logical_to_physical(col, row)
        txt_file_path = mapper.get_txt_file_path(col, row)

        try:
            if enhanced:
                # Use enhanced callstack with function arguments
                backend = BackendAdapter(backend_type, host, port, device_type)
                from aiedbg.callstack.simple_callstack import EnhancedCallstackBuilder
                builder = EnhancedCallstackBuilder(backend)
                callstack_result = builder.build_enhanced_callstack(col, row, str(txt_file_path))
                output = builder.format_enhanced_output(callstack_result)
            else:
                # Use stream-aware callstack reconstruction
                backend_adapter = BackendAdapter(backend_type, host, port, device_type)

                # Create a wrapper that provides the read_register interface
                class BackendWrapper:
                    def __init__(self, adapter):
                        self.adapter = adapter

                    def read_register(self, col, row, addr):
                        return self.adapter.read_reg(col, row, addr)

                    def read_memory(self, col, row, addr, nwords):
                        return self.adapter.read_mem(col, row, addr, nwords)

                backend_wrapper = BackendWrapper(backend_adapter)

                from aiedbg.callstack.l4_l1_state import L4L1StateReader
                state_reader = L4L1StateReader(backend_wrapper, device_type)

                # Create parsers
                from aiedbg.callstack.txt_parser import TxtParser
                txt_parser = TxtParser(str(txt_file_path))
                calltree_parser = None  # Not implemented in this basic version

                # Create stream-aware reconstructor
                from aiedbg.callstack.stream_callstack import StreamCallStackReconstructor
                reconstructor = StreamCallStackReconstructor(txt_parser, calltree_parser, state_reader)

                # Reconstruct callstack with stream context
                stream_callstack = reconstructor.reconstruct_callstack(
                    physical_col, physical_row, str(mapper.get_release_directory(col, row))
                )

                if json_output:
                    import json
                    output_data = {
                        "command": "callstack stream",
                        "tile": {"col": col, "row": row},
                        "callstack": {
                            "frames": [
                                {
                                    "index": frame.frame_index,
                                    "function_name": frame.function_name,
                                    "address": f"0x{frame.address:08x}",
                                    "source_location": frame.source_location
                                }
                                for frame in stream_callstack.frames
                            ],
                            "current_function": stream_callstack.frames[0].function_name if stream_callstack.frames else None,
                            "tile_coordinates": stream_callstack.tile_coordinates,
                            "call_issue": stream_callstack.call_issue,
                            "stack_usage": stream_callstack.stack_usage
                        },
                        "stream_analysis": {
                            "connections": stream_callstack.stream_connections,
                            "data_flow": stream_callstack.data_flow_analysis
                        }
                    }
                    click.echo(json.dumps(output_data, indent=2))
                else:
                    # Format output with stream context
                    output = reconstructor.format_gdb_style_output(stream_callstack)

            if not json_output:
                click.echo(output)

        except Exception as e:
            click.echo(f"Connection error (backend unavailable): {e}", err=True)
            click.echo("Note: This is expected when target hardware is not accessible", err=True)

            # Provide fallback information from .txt file
            click.echo("\nFallback analysis from .txt file:")
            try:
                from aiedbg.callstack.unified_txt_parser import UnifiedTxtParser
                parser = UnifiedTxtParser(str(txt_file_path))
                # Just show we can parse the file
                click.echo(f"#0  Analyzing .txt file: {txt_file_path}")
                click.echo("    (Hardware connection required for complete analysis)")
            except Exception as parse_error:
                click.echo(f"Could not parse .txt file: {parse_error}")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        ctx.exit(1)


def handle_unified_callstack(args, host: str, port: int, device_type: str, json_output: bool = False) -> int:
    """Handle unified callstack command for integration with main CLI.

    This function provides the interface for integrating with the existing
    main CLI structure in __main__.py.
    """
    # Check for backward compatibility first - old style "aiedbg callstack COL ROW --work-dir PATH"
    if hasattr(args, 'col') and hasattr(args, 'row') and not hasattr(args, 'callstack_action'):
        print("Warning: Old syntax detected. Please use 'aiedbg callstack show {} {} --work-dir {}'".format(
            args.col, args.row, getattr(args, 'work_dir', 'PATH')), file=sys.stderr)
        print("         The old syntax will be removed in a future version.", file=sys.stderr)

        # Route to show subcommand with backward compatibility
        return handle_show_command(args, host, port, device_type)

    # Convert args to click context for the unified CLI
    # Build command line arguments for click
    cmd_args = ['callstack']

    # Add global options
    if hasattr(args, 'work_dir') and args.work_dir:
        cmd_args.extend(['--work-dir', args.work_dir])

    cmd_args.extend(['--device-type', device_type])

    # Build target URL (use baremetal:// for TCP connections)
    target = f"baremetal://{host}:{port}"
    cmd_args.extend(['--target', target])

    # Add JSON flag if requested
    if json_output:
        cmd_args.append('--json')

    # Determine subcommand based on args
    if hasattr(args, 'callstack_action'):
        action = args.callstack_action
        cmd_args.append(action)

        if action in ['show', 'layers', 'stream'] and hasattr(args, 'col') and hasattr(args, 'row'):
            cmd_args.extend([str(args.col), str(args.row)])

            if action == 'stream' and hasattr(args, 'enhanced') and args.enhanced:
                cmd_args.append('--enhanced')
        elif action == 'host':
            if hasattr(args, 'pid') and args.pid:
                cmd_args.extend(['--pid', str(args.pid)])
            if hasattr(args, 'discover') and args.discover:
                cmd_args.append('--discover')
    else:
        # Default to tiles listing if no specific command
        cmd_args.append('tiles')

    # Execute the unified CLI
    try:
        runner = CliRunner()
        result = runner.invoke(callstack, cmd_args[1:])  # Skip 'callstack' itself

        if result.output:
            print(result.output, end='')

        return result.exit_code if result.exit_code is not None else 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    callstack()