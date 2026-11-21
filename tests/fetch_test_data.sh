#!/usr/bin/env bash
# Fetch KiCad demo boards (versions 6..10) used as parser test data. Data only, never executed.
set -euo pipefail
cd "$(dirname "$0")/data"
mkdir -p downloads
for tag in 6.0.0 7.0.0 8.0.0 9.0.0 10.0.0; do
  mkdir -p "downloads/$tag"
  for f in ecc83/ecc83-pp.kicad_pcb pic_programmer/pic_programmer.kicad_pcb; do
    out="downloads/$tag/$(basename "$f")"
    [ -s "$out" ] || curl -sfL -o "$out" "https://raw.githubusercontent.com/KiCad/kicad-source-mirror/$tag/demos/$f"
  done
done
echo "ok"
