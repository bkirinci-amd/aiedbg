# AIEdbg Development Plan (Verified TCP Transport)

**Branch:** verified-tcp-flow
**Purpose:** Track development status for VERIFIED functionality only.
**Status:** April 2026 - Phase 0 (transport) COMPLETE and hardware-verified on VEK280.

## Current Status: STABLE

This branch contains only hardware-verified, production-ready functionality.

### Phase 0: Transport Layer (COMPLETE)
- [VERIFIED] TCP binary protocol v1.2 to VEK280 debug server
- [VERIFIED] Basic CLI commands: tile list, scan cores, reg read/write, mem read
- [VERIFIED] Client deployment tools (aie_debug_attach.py, resnet_binary_client.py)
- [VERIFIED] Python transport library (aiedbg.baremetal)
- [VERIFIED] End-to-end workflow on lab hardware (vek280-3, vek280-4)

## Implementation Location

**CLI:** `aiedbg/__main__.py` - implements verified commands only
**Transport:** `aiedbg/baremetal.py` - TCP protocol implementation
**Knowledge:** `aiedbg/tile_map.py`, `aiedbg/core_status.py` - basic tile/status knowledge

## NOT in This Branch

Extended functionality is available in the `extended-features` branch:
- Lock debugging and deadlock detection
- DMA stall analysis and performance metrics
- Python API (AieDebugger class)
- JSON output mode
- SSH proxy integration

## Verification Requirements

All functionality in this branch has been verified:
- Hardware tested on actual VEK280 boards
- Working SSH farm workflow documented
- TCP transport protocol stable (v1.2)
- No unverified or experimental features

## Development Philosophy

**Verified branch principle:** Only include functionality that has been:
1. Hardware tested on actual AIE boards
2. Proven reliable in lab environments
3. Documented with working examples
4. Stable and ready for production use

**For experimental/extended features:** Use `extended-features` branch

**Documentation Version:** verified-dev-plan-v1.0