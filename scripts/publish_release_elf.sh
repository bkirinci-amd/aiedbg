#!/usr/bin/env bash
# Copy a built debug-server ELF into release/ for commit (after Vitis build — buildfromsrc.md §1).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="${1:-$ROOT/example/resnet_debug_adapter/resnet_debug_server_dual_apu.elf}"
DST="${2:-$ROOT/release/resnet_debug_server_dual_apu.elf}"

if [[ ! -f "$SRC" ]]; then
  echo "publish_release_elf: missing build output: $SRC" >&2
  echo "  Build first (see buildfromsrc.md §1), or pass source path:" >&2
  echo "  $0 /path/to/your_debug_server.elf" >&2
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
echo "Next: git add release/resnet_debug_server_dual_apu.elf && git commit -m 'release: add prebuilt debug server ELF'"
echo "Optional: add release/resnet_debug_server_dual_apu.elf to pyproject.toml [tool.hatch.build.targets.wheel.force-include] so wheels include it."
