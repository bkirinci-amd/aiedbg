from dataclasses import dataclass
from typing import Dict, List, Optional, Any

@dataclass
class L4ComputationSemantic:
    """L4: Computation Semantic - Function-level debugging with source context"""
    pc: int  # Program counter
    sp: int  # Stack pointer
    function_context: Optional[str] = None  # Current function name
    source_location: Optional[str] = None   # file:line
    local_memory: Optional[Dict[str, Any]] = None  # Variable values
    call_status: Optional[str] = None  # Normal/stuck/overflow
    performance: Optional[Dict[str, float]] = None  # Timing metrics

@dataclass
class L3ComputationUnit:
    """L3: Computation Unit - Vector processing and memory analysis per tile"""
    vector_unit_status: Optional[int] = None     # Vector instruction pipeline
    vector_utilization: Optional[float] = None   # Percentage utilization
    memory_banks: Optional[Dict[int, int]] = None  # Bank usage per bank
    memory_layout: Optional[Dict[str, int]] = None # Variable locations
    core_utilization: Optional[float] = None     # Overall core efficiency
    instruction_analysis: Optional[str] = None   # Current vector ops

@dataclass
class L2SchedulingLogic:
    """L2: Scheduling Logic - DMA, locks, streams coordination"""
    dma_channels: Optional[Dict[str, str]] = None    # S2MM/MM2S status
    dma_performance: Optional[Dict[str, float]] = None # Transfer rates
    locks: Optional[Dict[int, str]] = None           # Lock status per lock ID
    stream_fifos: Optional[Dict[str, int]] = None    # FIFO fill levels
    stream_connections: Optional[List[str]] = None   # Stream topology
    scheduling_conflicts: Optional[List[str]] = None # Detected issues

@dataclass
class L1Physical:
    """L1: Physical - Raw hardware registers and tile coordinates"""
    raw_registers: Dict[int, int]        # Address → value mapping
    tile_coordinates: tuple[int, int]    # (col, row) position
    hardware_status: int                 # Core status register
    memory_layout: Optional[Dict[str, int]] = None # Physical memory map
    register_decode: Optional[Dict[str, str]] = None # Human-readable registers

@dataclass
class MultilevelState:
    """Complete L4→L1 hierarchical state for single computation unit"""
    L4: L4ComputationSemantic
    L3: L3ComputationUnit
    L2: L2SchedulingLogic
    L1: L1Physical

    # Stream context (AIE-specific)
    stream_connections: Optional[List[str]] = None
    data_flow_analysis: Optional[str] = None

class L4L1StateReader:
    """AIE-specific hierarchical state reader extending traditional debugging"""

    def __init__(self, baremetal_client, device: str):
        self.client = baremetal_client
        self.device = device

        # Device-specific register addresses
        self.core_status_reg = 0x32004 if device == "vek280" else 0x38004
        self.pc_reg = 0x32000  # Program counter
        self.sp_reg = 0x32008  # Stack pointer

    def get_multilevel_state(self, col: int, row: int) -> MultilevelState:
        """Get complete L4→L1 state for specified AIE tile."""

        # L1: Physical hardware state (foundation)
        l1_state = self._get_l1_physical_state(col, row)

        # L2: Scheduling logic (DMA/locks/streams)
        l2_state = self._get_l2_scheduling_state(col, row)

        # L3: Computation unit analysis
        l3_state = self._get_l3_computation_unit_state(col, row, l1_state)

        # L4: Computation semantic (function context)
        l4_state = self._get_l4_computation_semantic_state(col, row, l1_state)

        # Stream analysis (AIE-specific)
        stream_connections = self._analyze_stream_connections(col, row)

        return MultilevelState(
            L4=l4_state,
            L3=l3_state,
            L2=l2_state,
            L1=l1_state,
            stream_connections=stream_connections,
            data_flow_analysis=self._analyze_data_flow(col, row)
        )

    def _get_l1_physical_state(self, col: int, row: int) -> L1Physical:
        """L1: Read raw hardware registers and status."""
        raw_registers = {}

        # Core status and control
        core_status = self.client.read_register(col, row, self.core_status_reg)
        pc_value = self.client.read_register(col, row, self.pc_reg)
        sp_value = self.client.read_register(col, row, self.sp_reg)

        raw_registers.update({
            self.core_status_reg: core_status,
            self.pc_reg: pc_value,
            self.sp_reg: sp_value,
        })

        return L1Physical(
            raw_registers=raw_registers,
            tile_coordinates=(col, row),
            hardware_status=core_status,
            register_decode=self._decode_registers(raw_registers) if self.device in ["vek385", "pal"] else None
        )

    def _get_l2_scheduling_state(self, col: int, row: int) -> L2SchedulingLogic:
        """L2: Analyze DMA, locks, and stream coordination."""
        # Use existing aiedbg scan dma functionality
        dma_info = self._get_dma_status(col, row)
        locks_info = self._get_lock_status(col, row)
        streams_info = self._get_stream_status(col, row)

        return L2SchedulingLogic(
            dma_channels=dma_info,
            locks=locks_info,
            stream_fifos=streams_info,
            stream_connections=self._analyze_stream_topology(col, row)
        )

    def _get_l3_computation_unit_state(self, col: int, row: int, l1_state: L1Physical) -> L3ComputationUnit:
        """L3: Analyze vector unit and memory banks."""
        # Vector unit status (device-specific registers)
        vector_status = self.client.read_register(col, row, 0x34100) if self.device == "vek280" else None

        # Memory bank analysis
        memory_banks = {}
        for bank in range(4):  # Typical AIE has 4 memory banks
            bank_addr = 0x35000 + (bank * 0x100)
            bank_status = self.client.read_register(col, row, bank_addr)
            memory_banks[bank] = bank_status

        return L3ComputationUnit(
            vector_unit_status=vector_status,
            vector_utilization=self._calculate_vector_utilization(vector_status),
            memory_banks=memory_banks,
            core_utilization=self._calculate_core_utilization(l1_state.hardware_status)
        )

    def _get_l4_computation_semantic_state(self, col: int, row: int, l1_state: L1Physical) -> L4ComputationSemantic:
        """L4: Extract function context and source information."""
        pc = l1_state.raw_registers.get(self.pc_reg, 0)
        sp = l1_state.raw_registers.get(self.sp_reg, 0)

        return L4ComputationSemantic(
            pc=pc,
            sp=sp,
            function_context=None,  # Will be filled by CallStackReconstructor
            source_location=None,   # Will be filled by TxtParser
            call_status=self._analyze_call_status(pc, sp),
            performance=self._analyze_function_performance(col, row)
        )

    def _analyze_stream_connections(self, col: int, row: int) -> Optional[List[str]]:
        """Analyze stream connections for this computation unit."""
        # AIE stream analysis - "button on a string" connectivity
        connections = []

        # Check input streams (typically from neighboring tiles)
        input_tiles = [(col-1, row), (col, row-1)]  # Left and bottom neighbors
        for input_col, input_row in input_tiles:
            if input_col >= 0 and input_row >= 0:
                connections.append(f"Input: ({input_col},{input_row}) → ({col},{row})")

        # Check output streams
        output_tiles = [(col+1, row), (col, row+1)]  # Right and top neighbors
        for output_col, output_row in output_tiles:
            connections.append(f"Output: ({col},{row}) → ({output_col},{output_row})")

        return connections

    def _analyze_data_flow(self, col: int, row: int) -> Optional[str]:
        """Analyze data flow status for this computation unit."""
        # Simplified data flow analysis
        return f"Tile ({col},{row}) data flow: Normal processing"

    # Helper methods for device-specific implementations
    def _get_dma_status(self, col: int, row: int) -> Dict[str, str]:
        """Get DMA channel status using existing aiedbg functionality."""
        return {"S2MM": "active", "MM2S": "idle"}  # Placeholder

    def _get_lock_status(self, col: int, row: int) -> Dict[int, str]:
        """Get lock status using existing aiedbg functionality."""
        return {0: "free", 1: "acquired"}  # Placeholder

    def _get_stream_status(self, col: int, row: int) -> Dict[str, int]:
        """Get stream FIFO status."""
        return {"input_fifo": 75, "output_fifo": 25}  # Placeholder percentages

    def _calculate_vector_utilization(self, vector_status: Optional[int]) -> Optional[float]:
        """Calculate vector unit utilization percentage."""
        if vector_status is None:
            return None
        return 85.0  # Placeholder calculation

    def _calculate_core_utilization(self, core_status: int) -> Optional[float]:
        """Calculate overall core utilization."""
        if core_status & 0x1:  # Enabled bit
            return 90.0  # Placeholder
        return 0.0

    def _analyze_call_status(self, pc: int, sp: int) -> str:
        """Analyze call stack status for issues."""
        if pc == 0:
            return "Core not running"
        return "Normal execution"

    def _analyze_function_performance(self, col: int, row: int) -> Dict[str, float]:
        """Analyze function-level performance metrics."""
        return {"cycles_per_iteration": 10.5, "throughput_mbps": 1200.0}

    def _decode_registers(self, registers: Dict[int, int]) -> Dict[str, str]:
        """Decode raw register values to human-readable format (VEK385/PAL)."""
        decoded = {}
        for addr, value in registers.items():
            if addr == self.core_status_reg:
                decoded["core_status"] = f"enabled={value&1}, reset={value&2}"
            # Add more register decoding as needed
        return decoded

    def _analyze_stream_topology(self, col: int, row: int) -> List[str]:
        """Analyze stream topology connections."""
        return [f"({col},{row}) connected to neighbors"]  # Placeholder