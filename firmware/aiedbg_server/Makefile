# ResNet / binary-protocol AIE debug server (TCP :5555, length-prefixed binary)
# XAie backend sources live in ../aie_lwip_debug_server/src/ (shared hardware abstraction).

CC?=aarch64-none-elf-gcc
AR?=aarch64-none-elf-ar

ARCH_DIR		?=../../thirdparty/arch/ps/psv_cortexa72_0/
MCPU			?=cortex-a72
LIB_AIEBAREMETAL_NAME	?=aiebaremetala72

AIELWIP_SRC		:=../aie_lwip_debug_server/src

C_FILES			:= main.c \
			src/debug_server.c \
			$(AIELWIP_SRC)/aie_debug_handler.c \
			$(AIELWIP_SRC)/xaie_integration.c

INCLUDE_DIR:=	-I../../thirdparty/xtf/hw/export/hw/sw/hw/mybsp/bspinclude/include \
		-I../../thirdparty/embeddedsw/ThirdParty/sw_services/lwip220/src/lwip-2.2.0/contrib/ports/xilinx/include/ \
		-I../../thirdparty/embeddedsw/ThirdParty/sw_services/lwip220/src/lwip-2.2.0/src/include \
		-I../../thirdparty/embeddedsw/XilinxProcessorIPLib/drivers/ttcps/src/ \
		-I../../thirdparty/xtf/app/src/ \
		-I../../src/include/common/net/ \
		-I../../src/include/ \
		-I../../thirdparty/aielib/aie-rt/driver/include \
		-I$(AIELWIP_SRC) \
		-I./src/

DEFINES:=	-DAIE_DEBUG_SERVER \
		-DLWIP_TCP_DEBUG_SERVER \
		-DAIE_DEBUG_PORT=5555 \
		-DRESNET_DEBUG_ADAPTER

APP?=./resnet_debug_server.elf
APP_DUAL_APU?=./resnet_debug_server_dual_apu.elf

LIBS:=-Wl,--start-group,-lxtflwipall,-l${LIB_AIEBAREMETAL_NAME},-lxaienginea72,-lxil,-lgcc,-lc,-lstdc++,--end-group

.PHONY: all dual-apu clean help

all: $(APP)

$(APP): $(C_FILES) Makefile
	@echo "Building ResNet binary debug server..."
	@echo "Architecture: $(ARCH_DIR)"
	$(CC) -mcpu=${MCPU} \
		-Wl,-T -Wl,$(ARCH_DIR)/lscript.ld \
		$(DEFINES) $(INCLUDE_DIR) \
		-L$(ARCH_DIR)/lib/ -L../build/ \
		-o $(APP) $(C_FILES) $(LIBS)
	@echo "Build completed: $(APP)"

dual-apu: $(APP_DUAL_APU)

$(APP_DUAL_APU): $(C_FILES) Makefile lscript_dual_apu.ld
	@echo "Building dual-APU debug server (for A72 #1)..."
	$(CC) -mcpu=${MCPU} \
		-Wl,-T -Wl,./lscript_dual_apu.ld \
		$(DEFINES) -DDUAL_APU_DEBUG_SERVER $(INCLUDE_DIR) \
		-L$(ARCH_DIR)/lib/ -L../build/ \
		-o $(APP_DUAL_APU) $(C_FILES) $(LIBS)
	@echo "Build completed: $(APP_DUAL_APU)"

clean:
	rm -rf *.o src/*.o *.elf

help:
	@echo "ResNet binary debug server — XAie register/memory access over TCP"
	@echo "  ./build.sh 2 --bootgen"
