# aiedbg

A GDB-like interactive debug tool for AMD AIE (AI Engine) hardware.

Debug lock stalls, DMA hangs, stream switch misconfigurations, and core faults -- with a unified command interface that works against both real hardware (via xsdb) and simulation (via QEMU).

## Features

- **Tile-based navigation** -- `tile 0,3` to switch context, then inspect core, locks, DMA, stream switch
- **Lock debugging** -- scan all tiles for stuck locks, inspect individual lock values
- **DMA inspection** -- view channel status, BD chains, transfer progress, stall reasons
- **Stream switch analysis** -- decode circuit-switched and packet-switched routes per tile
- **Call stack** -- `bt` to get a full backtrace with ELF symbol and DWARF source line resolution
- **Dual backend** -- same commands work against xsdb (real HW) or QEMU (simulated)
- **Global scans** -- `scan locks`, `scan dma`, `scan cores` across the entire AIE array

## Architecture

See [architecture.md](architecture.md) for the full design document.

## Status

Under active development. See [architecture.md](architecture.md) for the design.
