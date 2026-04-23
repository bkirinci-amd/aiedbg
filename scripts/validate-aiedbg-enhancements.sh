#!/bin/bash
#
# validate-aiedbg-enhancements.sh
#
# Comprehensive validation script for all aiedbg enhancement components.
# This script validates the complete enhancement implementation including:
# - Smart allocation strategy
# - Farm proxy functionality
# - Local discovery with auto-discovery
# - Console entry points
# - End-to-end installation workflow
#

set -e  # Exit on any error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Track validation results
VALIDATION_ERRORS=0

# Helper functions
log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[PASS]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[FAIL]${NC} $1"
    ((VALIDATION_ERRORS++))
}

# Function to check if command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Function to test Python import
test_import() {
    local module="$1"
    local description="$2"

    log_info "Testing import: $module"
    if python3 -c "import $module" 2>/dev/null; then
        log_success "$description import successful"
        return 0
    else
        log_error "$description import failed"
        return 1
    fi
}

# Function to test console entry point
test_console_entry() {
    local command="$1"
    local description="$2"

    log_info "Testing console entry point: $command"
    if command_exists "$command"; then
        log_success "$description console entry point available"
        return 0
    else
        log_error "$description console entry point not found"
        return 1
    fi
}

# Function to run pytest for specific test file
run_pytest() {
    local test_file="$1"
    local description="$2"

    log_info "Running tests: $test_file"
    if python3 -m pytest "$test_file" -v --tb=short; then
        log_success "$description tests passed"
        return 0
    else
        log_error "$description tests failed"
        return 1
    fi
}

# Main validation function
main() {
    log_info "Starting aiedbg enhancements validation"
    echo "=================================================="

    # Check if we're in the right directory
    if [[ ! -f "pyproject.toml" ]] || [[ ! -d "aiedbg" ]]; then
        log_error "Not in aiedbg project root directory"
        log_error "Please run this script from the aiedbg project root"
        exit 1
    fi

    # Step 1: Check Python module imports
    echo
    log_info "Step 1: Validating Python module imports"
    echo "----------------------------------------"
    test_import "aiedbg.farm_proxy" "Farm proxy module"
    test_import "aiedbg.local_discovery" "Local discovery module"
    test_import "aiedbg.discover" "Base discovery module"
    test_import "clients.aie_debug_attach" "Smart allocation module"

    # Step 2: Check console entry points
    echo
    log_info "Step 2: Validating console entry points"
    echo "--------------------------------------"
    test_console_entry "aiedbg-farm-proxy" "Farm proxy"
    test_console_entry "aiedbg-discover-auto" "Auto-discovery"
    test_console_entry "aiedbg-local" "Local board"
    test_console_entry "aiedbg" "Main aiedbg"

    # Step 3: Test smart allocation functionality
    echo
    log_info "Step 3: Testing smart allocation with sample data"
    echo "------------------------------------------------"

    # Test smart allocation logic with sample XSDB targets output
    log_info "Testing smart allocation logic"
    python3 -c "
import sys
sys.path.insert(0, '.')
from clients.aie_debug_attach import find_best_apu_core, get_smart_deployment_targets

# Test sample targets text
targets_text = '''
  tar   7  Cortex-A72 #0 (Running) <<<
  tar   8  Cortex-A72 #1 (Power On Reset)
'''

try:
    # Test customer allocation (should always get core 0)
    customer_target, customer_core = find_best_apu_core(targets_text, is_customer_elf=True)
    assert customer_core == 0, f'Customer core should be 0, got {customer_core}'

    # Test debug server allocation (should prefer core 1)
    debug_target, debug_core = find_best_apu_core(targets_text, is_customer_elf=False)
    assert debug_core == 1, f'Debug core should be 1, got {debug_core}'

    # Test smart deployment targets
    cust_target, dbg_target = get_smart_deployment_targets(targets_text)
    assert cust_target == 7 and dbg_target == 8, f'Smart targets should be (7,8), got ({cust_target},{dbg_target})'

    print('Smart allocation validation: PASSED')
except Exception as e:
    print(f'Smart allocation validation: FAILED - {e}')
    sys.exit(1)
"
    if [[ $? -eq 0 ]]; then
        log_success "Smart allocation logic validation passed"
    else
        log_error "Smart allocation logic validation failed"
    fi

    # Step 4: Test discovery functionality initialization
    echo
    log_info "Step 4: Testing discovery functionality initialization"
    echo "----------------------------------------------------"

    log_info "Testing AutoDiscovery initialization"
    python3 -c "
import sys
sys.path.insert(0, '.')
from aiedbg.local_discovery import AutoDiscovery

try:
    # Test basic initialization
    discovery = AutoDiscovery()
    assert '10.10.70.10' in discovery.hosts, 'Default hosts should include 10.10.70.10'
    assert '127.0.0.1' in discovery.hosts, 'Default hosts should include 127.0.0.1'
    assert 5555 in discovery.ports, 'Default ports should include 5555'
    assert discovery.timeout == 2.0, 'Default timeout should be 2.0'

    # Test with custom parameters
    custom_discovery = AutoDiscovery(hosts=['192.168.1.1'], ports=[6666], timeout=5.0)
    assert custom_discovery.hosts == ['192.168.1.1'], 'Custom hosts not set correctly'
    assert custom_discovery.ports == [6666], 'Custom ports not set correctly'
    assert custom_discovery.timeout == 5.0, 'Custom timeout not set correctly'

    print('AutoDiscovery initialization: PASSED')
except Exception as e:
    print(f'AutoDiscovery initialization: FAILED - {e}')
    sys.exit(1)
"
    if [[ $? -eq 0 ]]; then
        log_success "Discovery functionality initialization passed"
    else
        log_error "Discovery functionality initialization failed"
    fi

    # Step 5: Run core test suite
    echo
    log_info "Step 5: Running core test suite"
    echo "-------------------------------"

    # Check if pytest is available
    if ! command_exists "python3" || ! python3 -c "import pytest" 2>/dev/null; then
        log_warning "pytest not available, skipping test suite"
    else
        # Run smart allocation tests
        if [[ -f "tests/test_smart_core_allocation.py" ]]; then
            run_pytest "tests/test_smart_core_allocation.py" "Smart core allocation"
        else
            log_warning "Smart core allocation tests not found"
        fi

        # Run farm proxy tests
        if [[ -f "tests/test_farm_proxy.py" ]]; then
            run_pytest "tests/test_farm_proxy.py" "Farm proxy"
        else
            log_warning "Farm proxy tests not found"
        fi

        # Run local discovery tests
        if [[ -f "tests/test_local_discovery.py" ]]; then
            run_pytest "tests/test_local_discovery.py" "Local discovery"
        else
            log_warning "Local discovery tests not found"
        fi
    fi

    # Step 6: Test CLI help output
    echo
    log_info "Step 6: Testing CLI help output"
    echo "------------------------------"

    # Test main CLI help
    log_info "Testing aiedbg --help"
    if python3 -m aiedbg --help >/dev/null 2>&1; then
        log_success "aiedbg CLI help output working"
    else
        log_error "aiedbg CLI help output failed"
    fi

    # Test farm proxy help (if available)
    if command_exists "aiedbg-farm-proxy"; then
        log_info "Testing aiedbg-farm-proxy --help"
        if aiedbg-farm-proxy --help >/dev/null 2>&1; then
            log_success "aiedbg-farm-proxy CLI help output working"
        else
            log_error "aiedbg-farm-proxy CLI help output failed"
        fi
    fi

    # Test auto-discovery help (if available)
    if command_exists "aiedbg-discover-auto"; then
        log_info "Testing aiedbg-discover-auto --help"
        if aiedbg-discover-auto --help >/dev/null 2>&1; then
            log_success "aiedbg-discover-auto CLI help output working"
        else
            log_error "aiedbg-discover-auto CLI help output failed"
        fi
    fi

    # Final validation summary
    echo
    echo "=================================================="
    log_info "Validation Summary"
    echo "=================================================="

    if [[ $VALIDATION_ERRORS -eq 0 ]]; then
        log_success "All validation checks passed! ✅"
        log_info "The aiedbg enhancements are working correctly"
        exit 0
    else
        log_error "Validation completed with $VALIDATION_ERRORS error(s) ❌"
        log_info "Please review the failed checks above"
        exit 1
    fi
}

# Handle command line arguments
if [[ $# -gt 0 ]]; then
    case "$1" in
        -h|--help)
            echo "Usage: $0 [options]"
            echo "Validates all aiedbg enhancement components"
            echo ""
            echo "Options:"
            echo "  -h, --help     Show this help message"
            echo "  --quick        Skip test suite execution (faster validation)"
            echo ""
            echo "This script validates:"
            echo "  - Python module imports"
            echo "  - Console entry points"
            echo "  - Smart allocation logic"
            echo "  - Discovery functionality"
            echo "  - Core test suite"
            echo "  - CLI help output"
            exit 0
            ;;
        --quick)
            export QUICK_VALIDATION=1
            ;;
        *)
            log_error "Unknown option: $1"
            echo "Use --help for usage information"
            exit 1
            ;;
    esac
fi

# Run main validation
main "$@"