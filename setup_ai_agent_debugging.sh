#!/bin/bash

# AI Agent Debugging Setup Script
# This script automates the complete setup for AI agent debugging with aiedbg

set -e

# Parse command line arguments
MODE="setup"  # Default mode
if [ "$1" = "--troubleshoot" ] || [ "$1" = "-t" ]; then
    MODE="troubleshoot"
    shift
elif [ "$1" = "--recover" ] || [ "$1" = "-r" ]; then
    MODE="recover"
    shift
elif [ "$1" = "--help" ] || [ "$1" = "-h" ]; then
    echo "AI Agent Debugging Setup Script"
    echo ""
    echo "Usage: $0 [MODE] [BOARD] [FARM_HOST] [PROXY_PORT] [DEBUG_PORT] [BOARD_IP]"
    echo ""
    echo "Modes:"
    echo "  (default)           Full setup: deploy board, attach debug server, start proxy"
    echo "  --troubleshoot, -t  Test connections and diagnose issues"
    echo "  --recover, -r       Attempt to recover from connection failures"
    echo "  --help, -h          Show this help"
    echo ""
    echo "Arguments:"
    echo "  BOARD      VEK280 board name (default: vek280-5)"
    echo "  FARM_HOST  VEK280 farm hostname (default: chanterelle19)"
    echo "  PROXY_PORT Proxy port (default: 15555)"
    echo "  DEBUG_PORT Debug server port (default: 5555)"
    echo "  BOARD_IP   VEK280 board IP (default: 10.10.70.10)"
    echo ""
    echo "Examples:"
    echo "  $0                                    # Full setup with defaults"
    echo "  $0 vek280-4 chanterelle19            # Setup with different VEK280 board"
    echo "  $0 --troubleshoot                    # Test current connections"
    echo "  $0 --recover vek280-4                # Recover connections for specific board"
    exit 0
fi

# Configuration
BOARD=${1:-vek280-5}
FARM_HOST=${2:-chanterelle19}
PROXY_PORT=${3:-15555}
DEBUG_PORT=${4:-5555}
BOARD_IP=${5:-10.10.70.10}
BOOT_BIN="$HOME/Vek280BOOT.BIN"
CUSTOMER_ELF="$HOME/vek280.elf"

echo "=========================================="
echo "VEK280 AI Agent Debugging Setup"
echo "=========================================="
echo "Board: $BOARD"
echo "Farm Host: $FARM_HOST"
echo "Proxy Port: $PROXY_PORT"
echo "Board IP: $BOARD_IP"
echo "=========================================="

# Function to check if file exists
check_file() {
    if [ ! -f "$1" ]; then
        echo "ERROR: Required file not found: $1"
        exit 1
    fi
    echo "✓ Found: $1"
}

# Function to wait for deployment
wait_for_deployment() {
    echo "Waiting for deployment to complete..."
    local max_wait=300  # 5 minutes
    local wait_time=0

    while [ $wait_time -lt $max_wait ]; do
        if ! pgrep -f "aiedbg-deploy.*$BOARD" > /dev/null; then
            echo "✓ Deployment process completed"
            return 0
        fi
        sleep 10
        wait_time=$((wait_time + 10))
        echo "  Still deploying... ($wait_time/$max_wait seconds)"
    done

    echo "WARNING: Deployment taking longer than expected"
    return 1
}

# Function to test debug server connectivity
test_debug_server() {
    echo "Testing debug server connectivity..."
    local max_attempts=10
    local attempt=1

    while [ $attempt -le $max_attempts ]; do
        echo "  Attempt $attempt/$max_attempts..."
        if timeout 5 bash -c "nc -z $BOARD_IP $DEBUG_PORT" 2>/dev/null; then
            echo "✓ Debug server is responding"
            return 0
        fi
        sleep 5
        attempt=$((attempt + 1))
    done

    echo "ERROR: Debug server not responding after $max_attempts attempts"
    return 1
}

# Function to deploy TCP proxy with tmux
deploy_proxy() {
    echo "Deploying TCP proxy with tmux..."

    # Kill existing proxy processes and sessions
    ssh $FARM_HOST "pkill -f 'aiedbg-tcp-forward.*$PROXY_PORT' 2>/dev/null || true"
    ssh $FARM_HOST "tmux kill-session -t aiedbgproxy 2>/dev/null || true"
    sleep 2

    # Build proxy if needed
    echo "Building proxy on $FARM_HOST..."
    ssh $FARM_HOST "cd ~/aiedbg && git pull && gcc -O2 -Wall -o ~/aiedbg-tcp-forward proxy/proxy.c -pthread" || {
        echo "ERROR: Failed to build proxy"
        return 1
    }

    # Start tmux session with proxy
    echo "Starting persistent proxy: $FARM_HOST:$PROXY_PORT -> $BOARD_IP:$DEBUG_PORT"
    ssh $FARM_HOST "tmux new-session -d -s aiedbgproxy" || {
        echo "ERROR: Failed to create tmux session"
        return 1
    }

    ssh $FARM_HOST "tmux send-keys -t aiedbgproxy '~/aiedbg-tcp-forward $PROXY_PORT $BOARD_IP $DEBUG_PORT' Enter" || {
        echo "ERROR: Failed to start proxy in tmux"
        return 1
    }

    sleep 3

    # Test proxy connection
    if nc -vz $FARM_HOST $PROXY_PORT 2>/dev/null; then
        echo "✓ TCP proxy is running persistently in tmux"
        echo "  To check status: ssh $FARM_HOST 'tmux capture-pane -t aiedbgproxy -p'"
        echo "  To stop proxy: ssh $FARM_HOST 'tmux kill-session -t aiedbgproxy'"
        return 0
    else
        echo "ERROR: TCP proxy failed to start"
        return 1
    fi
}

# Function to test aiedbg commands
test_aiedbg() {
    echo "Testing aiedbg commands through proxy..."

    export AIEDBG_PROXY_HOST=$FARM_HOST
    export AIEDBG_PROXY_PORT=$PROXY_PORT
    export AIEDBG_NO_TIMEOUT=1
    export BOARD_TYPE=VEK280
    export BOARD_IP=$BOARD_IP
    export AIE_GEN=2

    echo "Testing tile list..."
    if timeout 30 python3 -m aiedbg --json tile list > /dev/null; then
        echo "✓ tile list command successful"
    else
        echo "ERROR: tile list command failed"
        return 1
    fi

    echo "Testing simple register read..."
    if timeout 30 python3 -m aiedbg --json reg read 0 3 0x32004 > /dev/null; then
        echo "✓ register read command successful"
    else
        echo "WARNING: register read command failed (may be normal if cores not active)"
    fi

    return 0
}

# Function to troubleshoot connections
troubleshoot_connections() {
    echo "=========================================="
    echo "Connection Troubleshooting"
    echo "=========================================="

    # Test 1: Proxy connectivity
    echo "1. Testing proxy connectivity..."
    if nc -vz $FARM_HOST $PROXY_PORT 2>/dev/null; then
        echo "✓ Proxy connection successful: $FARM_HOST:$PROXY_PORT"
    else
        echo "✗ Proxy connection FAILED"
        echo "Solution: Restart proxy with this script or manually:"
        echo "  ssh $FARM_HOST 'tmux kill-session -t aiedbgproxy || true'"
        echo "  ssh $FARM_HOST 'tmux new-session -d -s aiedbgproxy'"
        echo "  ssh $FARM_HOST 'tmux send-keys -t aiedbgproxy \"~/aiedbg-tcp-forward $PROXY_PORT $BOARD_IP $DEBUG_PORT\" Enter'"
        return 1
    fi

    # Test 2: Debug server connectivity (from farm host)
    echo "2. Testing debug server connectivity from farm host..."
    if ssh $FARM_HOST "timeout 5 nc -z $BOARD_IP $DEBUG_PORT" 2>/dev/null; then
        echo "✓ Debug server responding: $BOARD_IP:$DEBUG_PORT"
    else
        echo "✗ Debug server connection FAILED"
        echo "Solution: Restart debug server:"
        echo "  cd $PWD"
        echo "  AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy --board $BOARD"
        return 1
    fi

    # Test 3: Full aiedbg command
    echo "3. Testing full aiedbg command..."
    export AIEDBG_PROXY_HOST=$FARM_HOST
    export AIEDBG_PROXY_PORT=$PROXY_PORT
    export AIEDBG_NO_TIMEOUT=1

    if timeout 30 python3 -m aiedbg --json tile list > /dev/null 2>&1; then
        echo "✓ Full aiedbg command successful"
        echo "=========================================="
        echo "All connections working correctly!"
        echo "=========================================="
        return 0
    else
        echo "✗ aiedbg command FAILED"
        echo "Check aiedbg environment and command syntax"
        return 1
    fi
}

# Function to recover from connection failures
recover_connection() {
    echo "=========================================="
    echo "Attempting Connection Recovery"
    echo "=========================================="

    echo "Step 1: Restarting proxy..."
    if deploy_proxy; then
        echo "✓ Proxy restarted successfully"
    else
        echo "✗ Proxy restart failed"
        return 1
    fi

    echo "Step 2: Testing debug server..."
    if ! ssh $FARM_HOST "timeout 5 nc -z $BOARD_IP $DEBUG_PORT" 2>/dev/null; then
        echo "Debug server not responding, attempting restart..."
        echo "Running: AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy --board $BOARD"

        # Kill any existing deployment
        pkill -f "aiedbg-deploy.*$BOARD" 2>/dev/null || true
        sleep 2

        # Restart debug server with fallback
        AIEDBG_DEBUG_SERVER_FALLBACK_IDLE=1 aiedbg-deploy --board $BOARD &
        DEPLOY_PID=$!
        echo "Debug server restart initiated (PID: $DEPLOY_PID)"

        # Wait for server to be accessible
        local attempt=1
        while [ $attempt -le 20 ]; do
            echo "  Attempt $attempt/20: Testing debug server..."
            if ssh $FARM_HOST "timeout 3 nc -z $BOARD_IP $DEBUG_PORT" 2>/dev/null; then
                echo "✓ Debug server is now responding"
                break
            fi
            sleep 10
            attempt=$((attempt + 1))
        done

        if [ $attempt -gt 20 ]; then
            echo "✗ Debug server recovery failed after 20 attempts"
            return 1
        fi
    fi

    echo "Step 3: Testing full connection chain..."
    sleep 5  # Give everything a moment to stabilize

    if troubleshoot_connections; then
        echo "=========================================="
        echo "Connection Recovery Successful!"
        echo "=========================================="
        return 0
    else
        echo "=========================================="
        echo "Connection Recovery Failed"
        echo "Manual intervention required"
        echo "=========================================="
        return 1
    fi
}

# Main execution flow based on mode
case "$MODE" in
    "troubleshoot")
        echo "Mode: Troubleshoot connections"
        if troubleshoot_connections; then
            echo "Troubleshooting completed successfully"
            exit 0
        else
            echo "Issues detected. Run with --recover to attempt automatic recovery."
            exit 1
        fi
        ;;

    "recover")
        echo "Mode: Recover connections"
        if recover_connection; then
            echo "Recovery completed successfully"
            exit 0
        else
            echo "Recovery failed. Manual intervention required."
            exit 1
        fi
        ;;

    "setup")
        echo "Mode: Full setup"

        echo "Step 1: Checking required files..."
        check_file "$BOOT_BIN"
        check_file "$CUSTOMER_ELF"

        echo "Step 2: Stopping any existing deployment..."
        pkill -f "aiedbg-deploy.*$BOARD" 2>/dev/null || true
        sleep 2

        echo "Step 3: Starting board deployment..."
        echo "Command: aiedbg-deploy --board $BOARD --boot-bin $BOOT_BIN --customer-elf $CUSTOMER_ELF --com0-seconds 30 --keep-alive"
        aiedbg-deploy --board $BOARD \
          --boot-bin "$BOOT_BIN" \
          --customer-elf "$CUSTOMER_ELF" \
          --com0-seconds 30 \
          --keep-alive &

        DEPLOY_PID=$!
        echo "✓ Deployment started (PID: $DEPLOY_PID)"

        echo "Step 4: Waiting for deployment to stabilize..."
        sleep 60  # Give deployment time to get going

        echo "Step 5: Testing debug server connectivity..."
        if ! test_debug_server; then
            echo "WARNING: Debug server not responding yet, continuing with proxy setup"
        fi

        echo "Step 6: Deploying TCP proxy..."
        if deploy_proxy; then
            echo "✓ TCP proxy deployed successfully"
        else
            echo "ERROR: Failed to deploy TCP proxy"
            exit 1
        fi

        echo "Step 7: Testing aiedbg commands..."
        if test_aiedbg; then
            echo "✓ aiedbg testing successful"
        else
            echo "WARNING: Some aiedbg commands failed"
        fi

        echo ""
        echo "=========================================="
        echo "Setup Complete!"
        echo "=========================================="
        echo "VEK280 environment variables for AI agents:"
        echo "export AIEDBG_PROXY_HOST=$FARM_HOST"
        echo "export AIEDBG_PROXY_PORT=$PROXY_PORT"
        echo "export AIEDBG_NO_TIMEOUT=1"
        echo "export BOARD_TYPE=VEK280"
        echo "export BOARD_IP=$BOARD_IP"
        echo "export AIE_GEN=2"
        echo ""
        echo "Test command:"
        echo "python3 -m aiedbg --json tile list"
        echo ""
        echo "Troubleshooting:"
        echo "$0 --troubleshoot   # Test current connections"
        echo "$0 --recover        # Recover from connection failures"
        echo ""
        echo "Deployment PID: $DEPLOY_PID (running in background)"
        echo "Proxy running on: $FARM_HOST:$PROXY_PORT -> $BOARD_IP:$DEBUG_PORT"
        echo "=========================================="
        ;;

    *)
        echo "Unknown mode: $MODE"
        echo "Use --help for usage information"
        exit 1
        ;;
esac