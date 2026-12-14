import click
import json
import os
from pathlib import Path
from typing import Optional
from aiedbg.transport.baremetal import read_reg, parse_baremetal_target, get_device_info
from aiedbg.callstack.txt_parser import TxtParser
from aiedbg.callstack.l4_l1_state import L4L1StateReader
from aiedbg.callstack.stream_callstack import StreamCallStackReconstructor


class BaremetalClient:
    """Simple wrapper around aiedbg.transport.baremetal functions for callstack debugging."""

    def __init__(self, host: str = None, port: int = 5555):
        if host is None:
            # Use environment variables like main CLI
            proxy_host = os.environ.get('AIEDBG_PROXY_HOST')
            proxy_port = os.environ.get('AIEDBG_PROXY_PORT', 15555)
            if proxy_host:
                self.host = proxy_host
                self.port = int(proxy_port)
            else:
                # Default to localhost for testing
                self.host = "localhost"
                self.port = port
        else:
            self.host = host
            self.port = port

    def read_register(self, col: int, row: int, addr: int) -> int:
        """Read register using aiedbg.transport.baremetal.read_reg"""
        return read_reg(self.host, self.port, col, row, addr)


def get_baremetal_client(target: Optional[str] = None) -> BaremetalClient:
    """Get baremetal client from target URL or environment."""
    if target:
        host, port = parse_baremetal_target(target)
        return BaremetalClient(host, port)
    return BaremetalClient()


@click.group()
def advanced_callstack():
    """Advanced AIE call stack debugging with L4→L1 hierarchy and stream analysis."""
    pass


@advanced_callstack.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.option('--work-dir', type=click.Path(exists=True), required=True,
              help='Work directory containing aie/*/Release/ artifacts')
@click.option('--device', type=str, default='vek280',
              help='Device type (vek280, vek385, vck190)')
@click.option('--json', 'output_json', is_flag=True,
              help='Output in JSON format')
@click.option('--target', type=str,
              help='Target URL (e.g., baremetal://host:port)')
def backtrace(col: int, row: int, work_dir: str, device: str, output_json: bool, target: Optional[str]):
    """Show GDB-style call stack backtrace with L4→L1 analysis and stream context."""

    # Find Release directory for this core
    work_path = Path(work_dir)
    release_dir = work_path / "aie" / f"{col}_{row}" / "Release"

    if not release_dir.exists():
        click.echo(f"Error: Release directory not found: {release_dir}", err=True)
        return

    # Find required artifacts
    txt_files = list(release_dir.glob("*.txt"))
    calltree_files = list(release_dir.glob("*.calltree"))

    if not txt_files:
        click.echo(f"Error: No .txt file found in {release_dir}", err=True)
        return

    try:
        # Initialize components
        client = get_baremetal_client(target)
        txt_parser = TxtParser(str(txt_files[0]))
        state_reader = L4L1StateReader(client, device)

        # Mock calltree parser for now
        calltree_parser = None
        if calltree_files:
            # TODO: Initialize actual CallTreeParser
            pass

        reconstructor = StreamCallStackReconstructor(txt_parser, calltree_parser, state_reader)

        # Reconstruct call stack
        callstack_result = reconstructor.reconstruct_callstack(col, row, str(release_dir))

        if output_json:
            output = {
                "command": "callstack backtrace",
                "col": col,
                "row": row,
                "frames": [
                    {
                        "frame": f"#{frame.frame_index}",
                        "function": frame.function_name,
                        "source": frame.source_location,
                        "pc": f"0x{frame.pc_address:08x}",
                        "L4_context": frame.L4_context,
                        "stream_context": frame.stream_context
                    }
                    for frame in callstack_result.frames
                ],
                "call_analysis": {
                    "current_function": callstack_result.frames[0].function_name,
                    "tile": callstack_result.tile_coordinates,
                    "call_issue": callstack_result.call_issue,
                    "stack_usage": callstack_result.stack_usage
                },
                "stream_analysis": {
                    "connections": callstack_result.stream_connections,
                    "data_flow": callstack_result.data_flow_analysis
                }
            }
            click.echo(json.dumps(output, indent=2))
        else:
            # GDB-style output
            output = reconstructor.format_gdb_style_output(callstack_result)
            click.echo(output)

    except Exception as e:
        click.echo(f"Error: {e}", err=True)


@advanced_callstack.command()
@click.argument('col', type=int)
@click.argument('row', type=int)
@click.option('--work-dir', type=click.Path(exists=True), required=True)
@click.option('--device', type=str, default='vek280')
@click.option('--target', type=str,
              help='Target URL (e.g., baremetal://host:port)')
def layers(col: int, row: int, work_dir: str, device: str, target: Optional[str]):
    """Show complete L4→L1 hierarchical analysis for specified tile."""

    try:
        client = get_baremetal_client(target)
        state_reader = L4L1StateReader(client, device)
        state = state_reader.get_multilevel_state(col, row)

        click.echo(f"L4→L1 Analysis for Tile ({col},{row}):")
        click.echo("")

        click.echo("L4 Computation Semantic:")
        click.echo(f"  PC: 0x{state.L4.pc:08x}")
        click.echo(f"  Function: {state.L4.function_context or 'unknown'}")
        click.echo(f"  Source: {state.L4.source_location or 'unknown'}")
        click.echo(f"  Status: {state.L4.call_status}")
        click.echo("")

        click.echo("L3 Computation Unit:")
        click.echo(f"  Vector Utilization: {state.L3.vector_utilization or 'unknown'}%")
        click.echo(f"  Core Utilization: {state.L3.core_utilization or 'unknown'}%")
        click.echo(f"  Memory Banks: {len(state.L3.memory_banks or {})} banks")
        click.echo("")

        click.echo("L2 Scheduling Logic:")
        click.echo(f"  DMA Channels: {state.L2.dma_channels}")
        click.echo(f"  Locks: {state.L2.locks}")
        click.echo(f"  Stream FIFOs: {state.L2.stream_fifos}")
        click.echo("")

        click.echo("L1 Physical:")
        click.echo(f"  Tile Coordinates: {state.L1.tile_coordinates}")
        click.echo(f"  Hardware Status: 0x{state.L1.hardware_status:08x}")
        click.echo(f"  Registers: {len(state.L1.raw_registers)} registers")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)


@advanced_callstack.command()
@click.option('--work-dir', type=click.Path(exists=True), required=True)
@click.option('--device', type=str, default='vek280')
def tiles(work_dir: str, device: str):
    """List all AIE tiles with call stack analysis availability."""

    work_path = Path(work_dir)
    aie_dir = work_path / "aie"

    if not aie_dir.exists():
        click.echo(f"Error: AIE directory not found: {aie_dir}", err=True)
        return

    click.echo("Available AIE Tiles for Call Stack Analysis:")
    click.echo("")
    click.echo("Col Row  Release Dir                    Artifacts")
    click.echo("--- ---  -----------------------------  ---------")

    for tile_dir in aie_dir.iterdir():
        if tile_dir.is_dir() and '_' in tile_dir.name:
            try:
                col, row = map(int, tile_dir.name.split('_'))
                release_dir = tile_dir / "Release"

                artifacts = []
                if release_dir.exists():
                    if list(release_dir.glob("*.txt")):
                        artifacts.append("TXT")
                    if list(release_dir.glob("*.calltree")):
                        artifacts.append("CALL")
                    if list(release_dir.glob("*.map")):
                        artifacts.append("MAP")

                artifacts_str = "+".join(artifacts) if artifacts else "None"
                click.echo(f"{col:3d} {row:3d}  {str(release_dir):30s} {artifacts_str}")

            except ValueError:
                continue