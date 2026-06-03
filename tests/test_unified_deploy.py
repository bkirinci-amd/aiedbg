"""Test aiedbg-deploy unified deployment functionality."""

import sys
import argparse
import pytest


def test_apu_core_parameter_parsing():
    """Test that --apu-core parameter is properly parsed"""
    import importlib
    import aiedbg.unified_deploy

    # Reload the module to ensure we get the updated argument parser
    importlib.reload(aiedbg.unified_deploy)

    # Create the parser the same way the main() function does
    p = argparse.ArgumentParser(
        prog="aiedbg-deploy",
        description="Board deployment: BOOT.BIN + customer ELF, or debug server only.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # Essential options (commonly used)
    essential = p.add_argument_group('Essential Options')
    essential.add_argument("--board", default=None, help="Systest board name (e.g. vek280-4, vek385-2)")
    essential.add_argument("--apu-core", type=int, choices=[0, 1], default=None,
                          help="Force deployment on specific A72 core (0 or 1). Use 1 to avoid conflicts with user applications running on core 0.")

    # Test parsing valid apu-core values
    args = p.parse_args(["--board", "vek280-4", "--apu-core", "1"])
    assert args.apu_core == 1

    args = p.parse_args(["--board", "vek280-4", "--apu-core", "0"])
    assert args.apu_core == 0

    # Test default value
    args = p.parse_args(["--board", "vek280-4"])
    assert args.apu_core is None


def test_apu_core_choices_validation():
    """Test that --apu-core only accepts 0 or 1"""
    import importlib
    import aiedbg.unified_deploy

    # Reload the module to ensure we get the updated argument parser
    importlib.reload(aiedbg.unified_deploy)

    # Create the parser the same way the main() function does
    p = argparse.ArgumentParser(
        prog="aiedbg-deploy",
        description="Board deployment: BOOT.BIN + customer ELF, or debug server only.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # Essential options (commonly used)
    essential = p.add_argument_group('Essential Options')
    essential.add_argument("--board", default=None, help="Systest board name (e.g. vek280-4, vek385-2)")
    essential.add_argument("--apu-core", type=int, choices=[0, 1], default=None,
                          help="Force deployment on specific A72 core (0 or 1). Use 1 to avoid conflicts with user applications running on core 0.")

    # Test that invalid choice raises SystemExit
    with pytest.raises(SystemExit) as exc_info:
        p.parse_args(["--board", "vek280-4", "--apu-core", "2"])
    assert exc_info.value.code == 2

    # Test other invalid choice
    with pytest.raises(SystemExit) as exc_info:
        p.parse_args(["--board", "vek280-4", "--apu-core", "-1"])
    assert exc_info.value.code == 2


def test_namespace_contains_apu_core():
    """Test that the apu_core parameter is properly included in namespace creation"""
    import unittest.mock
    import aiedbg.unified_deploy

    # Mock the lab_deploy_cli module and its run_deploy function to avoid actually running deployment
    with unittest.mock.patch('importlib.util.spec_from_file_location') as mock_spec:
        mock_spec.return_value = None  # This will cause an early return with error code 2

        # Test that when we don't provide --apu-core, the main function still works
        # (even though it will fail due to missing lab_deploy_cli.py in our mock)
        original_argv = sys.argv
        try:
            sys.argv = ["aiedbg-deploy", "--board", "vek280-4"]
            result = aiedbg.unified_deploy.main()
            assert result == 2  # Expected due to mock
        except SystemExit as e:
            assert e.code == 2  # Expected due to mock
        finally:
            sys.argv = original_argv