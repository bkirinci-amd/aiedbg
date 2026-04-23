#!/usr/bin/env python3
"""
Validation script for Simple ResNet Pattern implementation.
Tests end-to-end workflow without requiring actual hardware.
"""

import os
import sys
import subprocess
from pathlib import Path


def test_proxy_scripts_exist():
    """Verify proxy scripts are present"""
    proxy_dir = Path(__file__).parent.parent / 'proxy'
    assert (proxy_dir / 'simple_proxy.py').exists(), "simple_proxy.py not found"
    assert (proxy_dir / 'proxy.c').exists(), "proxy.c not found"
    print("✓ Proxy scripts exist")


def test_console_entries_simplified():
    """Verify complex console entries were removed"""
    result = subprocess.run([sys.executable, '-c',
        'import subprocess; result = subprocess.run([sys.executable, "-m", "pip", "show", "aiedbg"], capture_output=True, text=True); print(result.stdout)'],
        capture_output=True, text=True)

    # Should not contain complex entries
    assert 'aiedbg-local' not in result.stdout, "aiedbg-local entry still exists"
    assert 'aiedbg-farm-proxy' not in result.stdout, "aiedbg-farm-proxy entry still exists"
    print("✓ Complex console entries removed")


def test_environment_variable_support():
    """Test aiedbg respects proxy environment variables"""
    old_host = os.environ.get('AIEDBG_PROXY_HOST')
    old_port = os.environ.get('AIEDBG_PROXY_PORT')

    try:
        os.environ['AIEDBG_PROXY_HOST'] = 'test-host'
        os.environ['AIEDBG_PROXY_PORT'] = '9999'

        # Import and test discovery
        from aiedbg._discovery import find_best_server
        from aiedbg.__main__ import _resolve_endpoint

        # Test auto-discovery respects environment
        with unittest.mock.patch('aiedbg._discovery._test_connection') as mock_test:
            mock_test.return_value = True
            result = find_best_server()
            assert result == 'test-host:9999', f"Expected test-host:9999, got {result}"

        # Test direct resolution respects environment
        import argparse
        args = argparse.Namespace()
        args.target = None
        args.host = None
        args.port = 5555
        args.auto_discover = False

        host, port = _resolve_endpoint(args)
        assert host == 'test-host', f"Expected test-host, got {host}"
        assert port == 9999, f"Expected 9999, got {port}"

        print("✓ Environment variable support works")

    finally:
        # Restore environment
        if old_host is None:
            os.environ.pop('AIEDBG_PROXY_HOST', None)
        else:
            os.environ['AIEDBG_PROXY_HOST'] = old_host

        if old_port is None:
            os.environ.pop('AIEDBG_PROXY_PORT', None)
        else:
            os.environ['AIEDBG_PROXY_PORT'] = old_port


def test_documentation_updated():
    """Verify documentation reflects simple pattern"""
    process_doc = Path(__file__).parent.parent / 'PROCESS_CHANGES_AND_TESTING.md'
    readme = Path(__file__).parent.parent / 'README.md'

    # Check key files exist and contain simple pattern references
    assert process_doc.exists(), "PROCESS_CHANGES_AND_TESTING.md not found"
    assert readme.exists(), "README.md not found"

    process_content = process_doc.read_text()
    assert 'Simple ResNet Pattern' in process_content, "PROCESS_CHANGES_AND_TESTING.md missing ResNet pattern"
    assert 'export AIEDBG_PROXY_HOST' in process_content, "Missing environment variable docs"

    readme_content = readme.read_text()
    assert 'AIEDBG_PROXY_HOST' in readme_content, "README.md missing proxy environment variables"

    print("✓ Documentation updated")


def test_aiedbg_help_mentions_proxy():
    """Test aiedbg --help mentions proxy environment variables"""
    result = subprocess.run([sys.executable, '-m', 'aiedbg', '--help'],
                           capture_output=True, text=True)
    assert result.returncode == 0, "aiedbg --help failed"
    assert 'AIEDBG_PROXY_HOST' in result.stdout, "Help doesn't mention AIEDBG_PROXY_HOST"
    assert 'AIEDBG_PROXY_PORT' in result.stdout, "Help doesn't mention AIEDBG_PROXY_PORT"
    print("✓ aiedbg help mentions proxy environment variables")


def test_auto_discover_flag_exists():
    """Test aiedbg has --auto-discover functionality"""
    result = subprocess.run([sys.executable, '-m', 'aiedbg', '--help'],
                           capture_output=True, text=True)
    assert result.returncode == 0, "aiedbg --help failed"
    assert '--auto-discover' in result.stdout, "Missing --auto-discover flag"
    print("✓ Auto-discover functionality exists")


def test_integration_tests_pass():
    """Verify integration tests pass"""
    test_file = Path(__file__).parent.parent / 'tests' / 'test_simple_integration.py'
    assert test_file.exists(), "Integration test file not found"

    result = subprocess.run([sys.executable, '-m', 'pytest', str(test_file), '-v'],
                           capture_output=True, text=True)
    assert result.returncode == 0, f"Integration tests failed:\n{result.stdout}\n{result.stderr}"
    assert "FAILED" not in result.stdout, "Some integration tests failed"
    print("✓ Integration tests pass")


def test_simple_pattern_workflow():
    """Test end-to-end simple pattern workflow"""
    # This simulates the user workflow:
    # 1. Set environment variables
    # 2. Run aiedbg command
    # 3. Verify proxy is used

    env_vars = {
        'AIEDBG_PROXY_HOST': 'workflow-test-proxy',
        'AIEDBG_PROXY_PORT': '15555'
    }

    # Run aiedbg help to verify it mentions proxy
    result = subprocess.run([sys.executable, '-m', 'aiedbg', '--help'],
                           env={**os.environ, **env_vars},
                           capture_output=True, text=True)
    assert result.returncode == 0, "aiedbg command failed"

    # Run a command that would use proxy (will fail with DNS error, but that's expected)
    result = subprocess.run([sys.executable, '-m', 'aiedbg', 'tile', 'list'],
                           env={**os.environ, **env_vars},
                           capture_output=True, text=True)
    # Should fail with connection error but show proxy usage
    assert result.returncode == 1, "Expected connection failure"
    assert 'Using proxy: workflow-test-proxy:15555' in result.stdout, "Proxy not used"

    print("✓ Simple pattern workflow works")


if __name__ == '__main__':
    print("Validating Simple ResNet Pattern implementation...")

    # Import unittest.mock here to avoid import issues if not available
    import unittest.mock

    try:
        test_proxy_scripts_exist()
        test_console_entries_simplified()
        test_environment_variable_support()
        test_documentation_updated()
        test_aiedbg_help_mentions_proxy()
        test_auto_discover_flag_exists()
        test_integration_tests_pass()
        test_simple_pattern_workflow()

        print("\n✅ All validation tests passed! Simple ResNet Pattern is working correctly.")
    except Exception as e:
        print(f"\n❌ Validation failed: {e}")
        sys.exit(1)