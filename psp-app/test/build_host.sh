#!/bin/bash
# The app for this computer: test/bin/host. Every file on its own, four at a time, and only what changed.
#   O=<out file>  X=<extra flags>  B=<folder for the objects>  MAIN=<another main file in place of host/host.c>
cd "$(dirname "$0")/.."
B=${B:-test/bin/obj}; mkdir -p $B
F=(-O2 -g -Wall -Wno-unused-function -Wno-misleading-indentation -Wno-unused-result -Wno-format-truncation -Wno-stringop-truncation
   -DNET_RECV_TIMEOUT_MS=300000 -Drename=ae_rename -Dfwrite=ae_fwrite -Isrc/tls/include -Isrc/tls '-DMBEDTLS_CONFIG_FILE="novid_tls_config.h"')
NEW=$(ls -t src/*.h src/*.inc src/net_host.c host/*.h 2>/dev/null | head -1)
OBJ=(); JOBS=()
for f in host/host.c host/net_ext_host.c host/audio_host.c host/jpeg_host.c host/mic_host.c $(ls src/*.c | grep -v '_psp\.c$\|net_host\.c$') src/tls/*.c; do
    o=$B/$(echo "$f" | tr / _).o; OBJ+=("$o")
    case $f in src/tls/*) [ "$o" -nt "$f" ] || JOBS+=("$f") ;; *) [ "$o" -nt "$f" ] && [ "$o" -nt "$NEW" ] || JOBS+=("$f") ;; esac
done
export B X; export FLAGS="${F[*]}"
one() { f=$1; w=; case $f in src/tls/*) w=-w ;; esac; o=$B/$(echo "$f" | tr / _).o; gcc $FLAGS $w $X -c "$f" -o "$o" || rm -f "$o"; }
export -f one
[ ${#JOBS[@]} = 0 ] || printf '%s\n' "${JOBS[@]}" | xargs -P 4 -I{} bash -c 'one {}'
gcc $X -o "${O:-test/bin/host}" "${OBJ[@]}" -lpng -lturbojpeg -lz -lpthread -lm
