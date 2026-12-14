#!/usr/bin/env bash
# Copy a built debug-server ELF into firmware/prebuilt/ for commit
# (after the Vitis build — docs/deploy/build-from-source.md section 1).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -n "${1:-}" ]]; then
  SRC="$1"
elif [[ -n "${AIE_BAREMETAL_ROOT:-}" ]]; then
  SRC="${AIE_BAREMETAL_ROOT}/example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf"
else
  SRC="$ROOT/example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf"
fi
DST="${2:-$ROOT/firmware/prebuilt/resnet_debug_server_dual_apu.elf}"

if [[ ! -f "$SRC" ]]; then
  echo "publish_release_elf: missing build output: $SRC" >&2
  echo "  Build in aiebaremetal (docs/deploy/build-from-source.md section 1), then either:" >&2
  echo "    $0 /path/to/aiebaremetal/example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf" >&2
  echo "  or: export AIE_BAREMETAL_ROOT=/path/to/aiebaremetal && $0" >&2
  exit 1
fi

if ! head -c 4 "$SRC" | cmp -s - <(printf '\x7fELF'); then
  echo "publish_release_elf: $SRC is not an ELF (expected 0x7f 'ELF')" >&2
  exit 1
fi

sz=$(stat -c%s "$SRC" 2>/dev/null || stat -f%z "$SRC")
if [[ "$sz" -lt 4096 ]]; then
  echo "publish_release_elf: $SRC too small ($sz bytes); refusing" >&2
  exit 1
fi

mkdir -p "$(dirname "$DST")"
cp -f "$SRC" "$DST"
echo "Copied -> $DST"
echo "Next: git add ${DST#$ROOT/} && git commit -m 'release: add prebuilt debug server ELF'"
echo "Note: the ELF is too large to package; it ships in the source tree only."
