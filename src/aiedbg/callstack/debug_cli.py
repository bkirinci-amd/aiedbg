"""Advanced debug CLI with L4→L1 hierarchical analysis for AIE callstack debugging."""


# Runnable both as `python3 -m aiedbg.callstack.<mod>` and as a plain
# script path; see _bootstrap.py. No-op when imported as part of the package.
if not __package__:
    import _bootstrap  # noqa: F401

import sys
import os
import click
from pathlib import Path
from typing import Optional, List, Tuple
import traceback

from aiedbg.callstack.backend_adapter import BackendAdapter
from aiedbg.callstack.coordinate_mapper import CoordinateMapper
from aiedbg.callstack.unified_txt_parser import UnifiedTxtParser
from aiedbg.callstack.simple_callstack import EnhancedCallstackBuilder
from aiedbg.callstack.stream_callstack import StreamCallStackReconstructor
from aiedbg.callstack.l4_l1_state import L4L1StateReader
from aiedbg.callstack.txt_parser import TxtParser


def parse_backend_url(backend_url: str) -> Tuple[str, str, int]:
    """Parse backend URL into type, host, and port.

    Args:
        backend_url: URL like 'tcp://host:port' or 'xsdb://host:port'

    Returns:
        Tuple of (backend_type, host, port)
    """
    if '://' not in backend_url:
        raise ValueError(f"Invalid backend URL format: {backend_url}")

    backend_type, address = backend_url.split('://', 1)

    if ':' in address:
        host, port_str = address.rsplit(':', 1)
        try:
            port = int(port_str)
        except ValueError:
            raise ValueError(f"Invalid port in backend URL: {backend_url}")
    else:
        host = address
        if backend_type == 'tcp':
            port = 5555  # Default TCP port
        elif backend_type == 'xsdb':
            port = 3121  # Default XSDB port
        else:
            raise ValueError(f"Unknown backend type: {backend_type}")

    return backend_type, host, port


def discover_debug_tiles(work_dir: str) -> List[Tuple[int, int]]:
    """Discover available tiles with debug artifacts in Work directory.

    Args:
        work_dir: Path to Work directory

    Returns:
        List of (col, row) tuples for tiles with debug artifacts
    """
    tiles = []
    work_path = Path(work_dir)

    if not work_path.exists():
        return tiles

    # Look for Work/aie/*/Release/ directories
    aie_dir = work_path / "aie"
    if not aie_dir.exists():
        return tiles

    for tile_dir in aie_dir.iterdir():
        if tile_dir.is_dir():
            release_dir = tile_dir / "Release"
            if release_dir.exists():
                # Check for .txt file (debug artifacts)
                txt_files = list(release_dir.glob("*.txt"))
                if txt_files:
                    # Extract coordinates from directory name (e.g., "4_1" -> (4, 1))
                    try:
                        parts = tile_dir.name.split('_')
                        if len(parts) == 2:
                            col, row = int(parts[0]), int(parts[1])
                            tiles.append((col, row))
                    except ValueError:
                        continue  # Skip malformed directory names

    return sorted(tiles)


@click.group()
@click.pass_context
def debug(ctx):
    """Advanced AIE debug CLI with L4→L1 hierarchical analysis."""
    ctx.ensure_object(dict)


@debug.command()
@click.option('--work-dir', type=click.Path(), default='.',
              help='Work directory containing aie/*/Release/ artifacts')
@click.pass_context
def tiles(ctx, work_dir: str):
    """List available tiles with debug artifacts."""
    try:
        tiles_list = discover_debug_tiles(work_dir)

        if not tiles_list:
            click.echo("No debug artifacts found. Expected Work/aie/*/Release/*.txt files.")
            click.echo(f"Searched in: {Path(work_dir).absolute()}")
            return

        click.echo(f"Found debug artifacts for {len(tiles_list)} tiles:")
        for col, row in tiles_list:
            click.echo(f"  ({col},{row})")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)


@debug.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.option('--work-dir', type=click.Path(), default='.',
              help='Work directory containing aie/*/Release/ artifacts')
@click.option('--backend', '-t', type=str, default='tcp://localhost:5555',
              help='Backend URL (tcp://host:port or xsdb://host:port)')
@click.option('--device', type=str, default='vek280',
              help='Device type (vek280, vek385, vck190, pal)')
@click.pass_context
def layers(ctx, col: int, row: int, work_dir: str, backend: str, device: str):
    """Complete L4→L1 hierarchical analysis for specific tile."""
    try:
        # Parse backend URL
        backend_type, host, port = parse_backend_url(backend)

        # Setup coordinate mapping
        mapper = CoordinateMapper(work_dir, aierow_offset=3)

        # Validate tile exists
        if not mapper.validate_tile_exists(col, row):
            click.echo(f"Error: No debug artifacts found for tile ({col},{row})", err=True)
            click.echo(f"Expected directory: {mapper.get_release_directory(col, row)}", err=True)
            return

        # Get physical coordinates and .txt file path
        physical_col, physical_row = mapper.logical_to_physical(col, row)
        txt_file_path = mapper.get_txt_file_path(col, row)

        # Initialize backend and state reader
        try:
            backend_adapter = BackendAdapter(backend_type, host, port, device)

            # Create a wrapper that provides the read_register interface
            class BackendWrapper:
                def __init__(self, adapter):
                    self.adapter = adapter

                def read_register(self, col, row, addr):
                    return self.adapter.read_reg(col, row, addr)

                def read_memory(self, col, row, addr, nwords):
                    return self.adapter.read_mem(col, row, addr, nwords)

            backend_wrapper = BackendWrapper(backend_adapter)
            state_reader = L4L1StateReader(backend_wrapper, device)

            # Get multilevel state
            multilevel_state = state_reader.get_multilevel_state(physical_col, physical_row)

            # Display L4→L1 hierarchical analysis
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

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        if '--debug' in sys.argv:
            traceback.print_exc()


@debug.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.option('--work-dir', type=click.Path(), default='.',
              help='Work directory containing aie/*/Release/ artifacts')
@click.option('--backend', '-t', type=str, default='tcp://localhost:5555',
              help='Backend URL (tcp://host:port or xsdb://host:port)')
@click.option('--device', type=str, default='vek280',
              help='Device type (vek280, vek385, vck190, pal)')
@click.option('--enhanced', is_flag=True, default=False,
              help='Use enhanced callstack with function arguments')
@click.pass_context
def backtrace(ctx, col: int, row: int, work_dir: str, backend: str, device: str, enhanced: bool):
    """Enhanced callstack with AIE stream context."""
    try:
        # Parse backend URL
        backend_type, host, port = parse_backend_url(backend)

        # Setup coordinate mapping
        mapper = CoordinateMapper(work_dir, aierow_offset=3)

        # Validate tile exists
        if not mapper.validate_tile_exists(col, row):
            click.echo(f"Error: No debug artifacts found for tile ({col},{row})", err=True)
            click.echo(f"Expected directory: {mapper.get_release_directory(col, row)}", err=True)
            return

        # Get physical coordinates and .txt file path
        physical_col, physical_row = mapper.logical_to_physical(col, row)
        txt_file_path = mapper.get_txt_file_path(col, row)

        try:
            if enhanced:
                # Use enhanced callstack with function arguments
                builder = EnhancedCallstackBuilder(backend_type, host, port, device)
                callstack_result = builder.build_enhanced_callstack(col, row, str(txt_file_path))
                output = builder.format_enhanced_output(callstack_result)
            else:
                # Use stream-aware callstack reconstruction
                backend_adapter = BackendAdapter(backend_type, host, port, device)

                # Create a wrapper that provides the read_register interface
                class BackendWrapper:
                    def __init__(self, adapter):
                        self.adapter = adapter

                    def read_register(self, col, row, addr):
                        return self.adapter.read_reg(col, row, addr)

                    def read_memory(self, col, row, addr, nwords):
                        return self.adapter.read_mem(col, row, addr, nwords)

                backend_wrapper = BackendWrapper(backend_adapter)
                state_reader = L4L1StateReader(backend_wrapper, device)

                # Create parsers
                txt_parser = TxtParser(str(txt_file_path))
                calltree_parser = None  # Not implemented in this basic version

                # Create stream-aware reconstructor
                reconstructor = StreamCallStackReconstructor(txt_parser, calltree_parser, state_reader)

                # Reconstruct callstack with stream context
                stream_callstack = reconstructor.reconstruct_callstack(physical_col, physical_row, str(mapper.get_release_directory(col, row)))

                # Format output with stream context
                output = reconstructor.format_gdb_style_output(stream_callstack)

            click.echo(output)

        except Exception as e:
            click.echo(f"Connection error (backend unavailable): {e}", err=True)
            click.echo("Note: This is expected when target hardware is not accessible", err=True)

            # Provide fallback information from .txt file
            click.echo("\nFallback analysis from .txt file:")
            try:
                parser = UnifiedTxtParser(str(txt_file_path))
                # Just show we can parse the file
                click.echo(f"#0  Analyzing .txt file: {txt_file_path}")
                click.echo("    (Hardware connection required for complete analysis)")
            except Exception as parse_error:
                click.echo(f"Could not parse .txt file: {parse_error}")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        if '--debug' in sys.argv:
            traceback.print_exc()


if __name__ == '__main__':
    debug()