import pytest
from unittest.mock import Mock, patch
from aiedbg.callstack.simple_callstack import SimpleCallstackBuilder, CallFrame, Callstack

def test_simple_callstack_builder_basic():
    # Mock dependencies
    mock_client = Mock()
    mock_client.read_register.return_value = 0x2e0  # Mock PC value

    # Create mock TXT parser
    mock_parser = Mock()
    mock_location = Mock()
    mock_location.file_name = "square.cc"
    mock_location.line_number = 100
    mock_location.address = 0x2e0
    mock_parser.get_source_location.return_value = mock_location

    builder = SimpleCallstackBuilder(mock_client, "vek280")

    with patch('aiedbg.callstack.simple_callstack.SimpleTxtParser', return_value=mock_parser):
        callstack = builder.build_callstack(1, 5, "/tmp/test/1_2.txt")  # Physical coords

        assert len(callstack.frames) == 1
        assert callstack.frames[0].function_name == "square"
        assert callstack.frames[0].source_location == "square.cc:100"
        assert callstack.frames[0].pc_address == 0x2e0
        assert callstack.tile_coordinates == (1, 5)

def test_simple_callstack_builder_no_source_info():
    mock_client = Mock()
    mock_client.read_register.return_value = 0x999  # PC not in .txt file

    mock_parser = Mock()
    mock_parser.get_source_location.return_value = None  # No mapping found

    builder = SimpleCallstackBuilder(mock_client, "vek280")

    with patch('aiedbg.callstack.simple_callstack.SimpleTxtParser', return_value=mock_parser):
        callstack = builder.build_callstack(1, 5, "/tmp/test/1_2.txt")

        assert len(callstack.frames) == 1
        assert callstack.frames[0].function_name == "unknown"
        assert callstack.frames[0].source_location is None
        assert callstack.frames[0].pc_address == 0x999

def test_simple_callstack_builder_device_registers():
    # Test VEK385 device uses correct PC register
    mock_client = Mock()
    mock_client.read_register.return_value = 0x1000

    builder = SimpleCallstackBuilder(mock_client, "vek385")

    mock_parser = Mock()
    mock_parser.get_source_location.return_value = None

    with patch('aiedbg.callstack.simple_callstack.SimpleTxtParser', return_value=mock_parser):
        callstack = builder.build_callstack(1, 5, "/tmp/test.txt")

        # Verify it called with VEK385 PC register address
        mock_client.read_register.assert_called_with(1, 5, 0x38000)

    # Test VEK280 device uses correct PC register
    builder_vek280 = SimpleCallstackBuilder(mock_client, "vek280")
    mock_client.reset_mock()

    with patch('aiedbg.callstack.simple_callstack.SimpleTxtParser', return_value=mock_parser):
        callstack = builder_vek280.build_callstack(2, 3, "/tmp/test.txt")

        # Verify it called with VEK280 PC register address
        mock_client.read_register.assert_called_with(2, 3, 0x32000)

def test_simple_callstack_builder_gdb_formatting():
    mock_client = Mock()
    mock_client.read_register.return_value = 0x2e0

    # Create callstack with source info
    mock_parser = Mock()
    mock_location = Mock()
    mock_location.file_name = "main.cc"
    mock_location.line_number = 25
    mock_location.address = 0x2e0
    mock_parser.get_source_location.return_value = mock_location

    builder = SimpleCallstackBuilder(mock_client, "vek280")

    with patch('aiedbg.callstack.simple_callstack.SimpleTxtParser', return_value=mock_parser):
        callstack = builder.build_callstack(0, 3, "/tmp/test.txt")

        gdb_output = builder.format_gdb_style(callstack)
        assert gdb_output == "#0  main () at main.cc:25"

    # Test without source info
    mock_parser.get_source_location.return_value = None
    mock_client.read_register.return_value = 0x999

    with patch('aiedbg.callstack.simple_callstack.SimpleTxtParser', return_value=mock_parser):
        callstack = builder.build_callstack(0, 3, "/tmp/test.txt")

        gdb_output = builder.format_gdb_style(callstack)
        assert gdb_output == "#0  0x00000999 in unknown ()"

def test_simple_callstack_builder_register_read_failure():
    # Test exception handling when register read fails
    mock_client = Mock()
    mock_client.read_register.side_effect = Exception("Hardware error")

    mock_parser = Mock()
    mock_parser.get_source_location.return_value = None

    builder = SimpleCallstackBuilder(mock_client, "vek280")

    with patch('aiedbg.callstack.simple_callstack.SimpleTxtParser', return_value=mock_parser):
        callstack = builder.build_callstack(1, 5, "/tmp/test.txt")

        assert len(callstack.frames) == 1
        assert callstack.frames[0].pc_address == 0  # Fallback value
        assert callstack.frames[0].function_name == "unknown"