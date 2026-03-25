# ResNet / binary-protocol AIE debug server

TCP port 5555, length-prefixed binary commands (see `src/binary_protocol.h`).
XAie backend sources live in `../aie_lwip_debug_server/src/`:

- `aie_debug_handler.c/h` — tile coordinate validation
- `xaie_integration.c/h` — XAie driver calls (`XAie_Read32`, `XAie_Write32`)
- `xaie_hw_config.h` — VEK280 AIEML geometry (38×11)

## Build

Requires `example/build/libxaienginea72.a` (build with `cd example && make ./build/libxaienginea72.a`).

```bash
source ../../script/settings.sh 1
./build.sh 2 --bootgen
```

Output: `resnet_debug_server.elf` + `Vek280BOOT.BIN`

## Host client

```bash
python3 clients/resnet_binary_client.py <board_ip> --info
python3 clients/resnet_binary_client.py <board_ip> --read-reg 0 3 0x32004
```

## Tests (layout only, no hardware)

```bash
pytest tests/test_binary_protocol_layout.py -v
```