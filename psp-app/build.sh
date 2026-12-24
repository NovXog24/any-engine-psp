#!/bin/bash
# Builds EBOOT.PBP, the whole app in one file.   ./build.sh [HOME_SERVER=192.168.1.50]
# Needs the free PSP toolchain (github.com/pspdev/pspdev): PSPDEV set and $PSPDEV/bin in PATH.
set -e
cd "$(dirname "$0")"
command -v psp-gcc >/dev/null || { echo "psp-gcc not found: set PSPDEV and add \$PSPDEV/bin to PATH"; exit 1; }
find src -name '*.o' -delete
rm -f any_engine.elf any_engine.map EBOOT.PBP PARAM.SFO
make -j"$(nproc)" "$@" > build.log 2>&1 || { tail -20 build.log; exit 1; }
grep -E "^src/[^t].*(warning|error):" build.log || true
# A broken import table starts the wrong functions on a real PSP, though the emulator does not mind.
if command -v python3 >/dev/null; then
  table=$(python3 test/imports.py any_engine.elf) || { echo "$table"; exit 1; }
  echo "${table##*$'\n'}"
else
  echo "NOT CHECKED, there is no python3 here. Before you use the file:  python3 test/imports.py any_engine.elf"
fi
sha256sum EBOOT.PBP
echo "Copy EBOOT.PBP to ms0:/PSP/GAME/ANY_ENGINE/ on the memory card."
