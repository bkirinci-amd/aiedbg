#!/bin/bash
# Build ResNet binary-protocol debug server (XAie backend from aie_lwip_debug_server/src/).

set -e
set -x

AIE_GEN=2
BOOTGEN=
RPU=
DUAL_APU=

if [ $# -gt 0 ] && [[ "$1" != --* ]]; then
    AIE_GEN="$1"
    shift
fi

while [[ "$#" -gt 0 ]]; do
    case "$1" in
        --bootgen) BOOTGEN=1; shift ;;
        --rpu) RPU=1; shift ;;
        --dual-apu) DUAL_APU=1; shift ;;
        -h|--help)
            echo "Usage: $0 [AIE_GEN] [--bootgen] [--rpu] [--dual-apu]"
            echo "  Binary protocol TCP/5555 — see docs/aie-debug-framework/AIE_DEBUG_TESTING.md"
            echo "  --dual-apu  Build resnet_debug_server_dual_apu.elf (relocated to 0x50000000)"
            exit 0
            ;;
        *) echo "Unknown option: $1"; exit 1 ;;
    esac
done

echo "Building resnet_debug_server: AIE_GEN=${AIE_GEN}"

if [ -n "$RPU" ]; then
    export AIE_PLATFORM="versal_rpu"
    case $AIE_GEN in
        1) ARCH_DIR=../../thirdparty/arch/ps/cortexr52_0/standalone_cortexr52_0/bsp/; MCPU=cortex-r52; LIB_AIEBAREMETAL_NAME=aiebaremetalr52 ;;
        2|5) ARCH_DIR=../../thirdparty/arch/ps/psv_cortexr5_0/; MCPU=cortex-r53; LIB_AIEBAREMETAL_NAME=aiebaremetalr53 ;;
        *) echo "Unsupported AIE_GEN: $AIE_GEN for RPU"; exit 1 ;;
    esac
else
    case $AIE_GEN in
        1|2) ARCH_DIR=../../thirdparty/arch/ps/psv_cortexa72_0/; MCPU=cortex-a72; LIB_AIEBAREMETAL_NAME=aiebaremetala72 ;;
        5) ARCH_DIR=../../thirdparty/arch/ps/cortexa78_0/standalone_cortexa78_0/bsp/; MCPU=cortex-a78; LIB_AIEBAREMETAL_NAME=aiebaremetala78 ;;
        *) echo "Unsupported AIE_GEN: $AIE_GEN"; exit 1 ;;
    esac
fi

source "$PWD/../../script/settings.sh" 1

pushd ../
make ./build/libxtflwipall.a
popd

if [ ! -e "../build/lib${LIB_AIEBAREMETAL_NAME}.a" ]; then
    pushd ../testkernel/
    source build.sh "${AIE_GEN}" ${RPU:+--rpu}
    popd
fi

if [ ! -f ../build/libxaienginea72.a ]; then
    echo "ERROR: ../build/libxaienginea72.a not found. Build from example/ first:"
    echo "  cd example && make ./build/libxaienginea72.a"
    exit 1
fi

MAKE_TARGET="all"
if [ -n "$DUAL_APU" ]; then
    MAKE_TARGET="dual-apu"
fi

CC=aarch64-none-elf-gcc AR=aarch64-none-elf-ar \
    make ${MAKE_TARGET} ARCH_DIR="${ARCH_DIR}" MCPU="${MCPU}" LIB_AIEBAREMETAL_NAME="${LIB_AIEBAREMETAL_NAME}"

if [ -n "$DUAL_APU" ]; then
    echo "Output: ./resnet_debug_server_dual_apu.elf"
else
    echo "Output: ./resnet_debug_server.elf"
fi

if [ -n "$BOOTGEN" ]; then
    echo "Generating BOOT.BIN with bootgen..."
    bootgen -arch versal -image vek280_boot_image.bif -o Vek280BOOT.BIN -w
    echo "Output: ./Vek280BOOT.BIN"
fi
