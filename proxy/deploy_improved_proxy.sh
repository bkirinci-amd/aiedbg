#!/bin/bash

# Deploy improved proxy script
# Usage: ./deploy_improved_proxy.sh [listen_port] [remote_host] [remote_port]

LISTEN_PORT=${1:-15555}
REMOTE_HOST=${2:-10.10.70.10}
REMOTE_PORT=${3:-5555}

echo "Deploying improved aiedbg proxy..."
echo "Listen port: $LISTEN_PORT"
echo "Remote: $REMOTE_HOST:$REMOTE_PORT"
echo "----------------------------------------"

# Kill any existing proxy processes
echo "Stopping existing proxy processes..."
pkill -f "aiedbg-tcp-forward.*$LISTEN_PORT" 2>/dev/null || true
pkill -f "improved_proxy.*$LISTEN_PORT" 2>/dev/null || true

# Give processes time to clean up
sleep 2

# Check if port is free
if lsof -i:$LISTEN_PORT >/dev/null 2>&1; then
    echo "ERROR: Port $LISTEN_PORT is still in use"
    echo "Current processes using port $LISTEN_PORT:"
    lsof -i:$LISTEN_PORT
    exit 1
fi

# Start improved proxy
echo "Starting improved proxy..."
cd "$(dirname "$0")"

if [ ! -f improved_proxy ]; then
    echo "Compiling improved proxy..."
    gcc -O2 -Wall -o improved_proxy improved_proxy.c
    if [ $? -ne 0 ]; then
        echo "ERROR: Failed to compile improved proxy"
        exit 1
    fi
fi

echo "Launching: ./improved_proxy $LISTEN_PORT $REMOTE_HOST $REMOTE_PORT"
./improved_proxy $LISTEN_PORT $REMOTE_HOST $REMOTE_PORT