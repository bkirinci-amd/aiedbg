"""Tests for COM0Reader class."""

import pytest
import io
import threading
import queue


def test_com0_reader_basic_functionality():
    from aiedbg.com0_reader import COM0Reader
    from aiedbg.console_logger import ConsoleLogger

    logger = ConsoleLogger()
    reader = COM0Reader("test-host", "vek280-4", logger)

    # Should be able to create reader instance
    assert reader.farm_host == "test-host"
    assert reader.board == "vek280-4"
    assert reader.logger == logger


def test_com0_reader_ssh_connection_commands():
    from aiedbg.com0_reader import COM0Reader
    from aiedbg.console_logger import ConsoleLogger

    output_stream = io.StringIO()
    logger = ConsoleLogger(output_stream)
    reader = COM0Reader("muscaria17", "vek280-4", logger)

    commands = reader.get_connection_commands()
    expected = [
        "ssh muscaria17",
        "/opt/systest/common/bin/systest-client",
        "connectcom0"
    ]
    assert commands == expected


def test_com0_reader_initialization_validation():
    """Test input validation during initialization."""
    from aiedbg.com0_reader import COM0Reader
    from aiedbg.console_logger import ConsoleLogger

    logger = ConsoleLogger()

    # Test valid initialization
    reader = COM0Reader("valid-host", "vek280-1", logger)
    assert reader.farm_host == "valid-host"
    assert reader.board == "vek280-1"

    # Test invalid farm_host
    with pytest.raises(ValueError, match="farm_host must be a non-empty string"):
        COM0Reader("", "vek280-1", logger)

    with pytest.raises(ValueError, match="farm_host must be a non-empty string"):
        COM0Reader(None, "vek280-1", logger)

    # Test invalid board
    with pytest.raises(ValueError, match="board must be a non-empty string"):
        COM0Reader("valid-host", "", logger)

    with pytest.raises(ValueError, match="board must be a non-empty string"):
        COM0Reader("valid-host", None, logger)

    # Test invalid logger
    with pytest.raises(TypeError, match="logger cannot be None"):
        COM0Reader("valid-host", "vek280-1", None)


def test_com0_reader_attributes():
    """Test that all expected attributes are properly initialized."""
    from aiedbg.com0_reader import COM0Reader
    from aiedbg.console_logger import ConsoleLogger

    logger = ConsoleLogger()
    reader = COM0Reader("test-host", "vek280-4", logger)

    # Check all attributes exist and have expected initial values
    assert reader.farm_host == "test-host"
    assert reader.board == "vek280-4"
    assert reader.logger == logger
    assert reader.session is None
    assert reader.reader_thread is None
    assert isinstance(reader.output_queue, queue.Queue)
    assert isinstance(reader.stop_event, threading.Event)
    assert not reader.stop_event.is_set()


def test_com0_reader_drain_uart_buffer():
    """Test drain_uart_buffer method."""
    from aiedbg.com0_reader import COM0Reader
    from aiedbg.console_logger import ConsoleLogger

    logger = ConsoleLogger()
    reader = COM0Reader("test-host", "vek280-4", logger)

    # Test default timeout
    result = reader.drain_uart_buffer()
    assert result == []

    # Test custom timeout
    result = reader.drain_uart_buffer(timeout=60)
    assert result == []


def test_com0_reader_monitoring_methods():
    """Test monitoring start/stop methods exist and can be called."""
    from aiedbg.com0_reader import COM0Reader
    from aiedbg.console_logger import ConsoleLogger

    logger = ConsoleLogger()
    reader = COM0Reader("test-host", "vek280-4", logger)

    # Methods should exist and be callable
    reader.start_monitoring()
    reader.stop_monitoring()


def test_com0_reader_connection_commands_with_different_hosts():
    """Test connection commands with various host names."""
    from aiedbg.com0_reader import COM0Reader
    from aiedbg.console_logger import ConsoleLogger

    logger = ConsoleLogger()

    # Test with different host names
    test_cases = [
        "muscaria17",
        "farm-host-01",
        "localhost",
        "192.168.1.100"
    ]

    for host in test_cases:
        reader = COM0Reader(host, "vek280-4", logger)
        commands = reader.get_connection_commands()
        expected = [
            f"ssh {host}",
            "/opt/systest/common/bin/systest-client",
            "connectcom0"
        ]
        assert commands == expected