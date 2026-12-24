#!/bin/bash
# Two unit tests on this computer (gcc, libpng, libjpeg-turbo, zlib):
#   test_card      config.txt when the power goes at any byte, the card is full, write-protected or cannot rename
#   test_wpa2look  does the app see correctly whether the WPA2 plugin is loaded?
set -e
cd "$(dirname "$0")/.."
mkdir -p test/bin
SRC=(host/host.c host/net_ext_host.c host/audio_host.c host/jpeg_host.c host/mic_host.c $(ls src/*.c | grep -v '_psp\.c$\|net_host\.c$\|src/app\.c$') src/tls/*.c)
W=(); for f in fopen fwrite fclose remove rename plat_rename; do W+=("-Wl,--wrap=$f"); done
gcc -O1 -g -w -DNET_RECV_TIMEOUT_MS=300000 -Dmain=host_main -Isrc/tls/include -Isrc/tls '-DMBEDTLS_CONFIG_FILE="novid_tls_config.h"' \
    -o test/bin/test_card test/test_card.c "${SRC[@]}" "${W[@]}" -lpng -lturbojpeg -lz -lpthread -lm
for kind in 0 1 2; do test/bin/test_card $kind; done
gcc -O1 -g -fsanitize=address,undefined -Wall -o test/bin/test_wpa2look test/test_wpa2look.c
test/bin/test_wpa2look
echo "units: OK"
