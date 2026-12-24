TARGET = any_engine
# net_ext_psp.c #includes the unmodified aenet net_psp.c (so it is NOT listed separately)
TLS = ssl_tls ssl_cli ssl_msg ssl_ciphersuites cipher cipher_wrap chacha20 poly1305 chachapoly sha256 md pkcs5 platform_util constant_time
OBJS = src/plat_psp.o src/gfx_psp.o src/gfx_common.o src/theme.o src/flower.o src/notes.o src/draw.o \
       src/util.o src/jobs.o src/net_ext_psp.o src/scan_stubs.o src/link.o src/relay.o src/live.o src/stream.o src/jpeg_psp.o src/sound.o src/voice.o src/mic_psp.o \
       src/img.o src/mp3info.o src/audio.o src/audio_psp.o src/art5.o src/scr_home.o src/scr_view.o src/scr_setup.o src/scr_silence.o \
       src/scr_wifi.o src/scr_games.o src/scr_movies.o src/scr_music.o src/sites.o src/update.o src/app.o $(TLS:%=src/tls/%.o)

INCDIR =
# optional, the server's address on your home network, tried when SETUP has none:  make HOME_SERVER=192.168.1.50
HOME_SERVER =
comma := ,
# receive timeout (silence on an open connection): the Toughbook may think about an answer for minutes and
# download + unpack a game for minutes before /get/manifest answers. Every transfer can be cancelled (CIRCLE).
CFLAGS = -Os -G0 -ffunction-sections -fdata-sections -Wall -Wno-unused-function -Wno-format-truncation -ffast-math -DNET_RECV_TIMEOUT_MS=300000 \
         -Isrc/tls/include -Isrc/tls -DMBEDTLS_CONFIG_FILE='"novid_tls_config.h"' $(if $(HOME_SERVER),-DHOME_SERVER='"$(HOME_SERVER)"')
# drawing and pictures: speed counts; everything else is built for size
SAME = plat_psp gfx_psp gfx_common theme flower notes draw util jobs img mp3info audio audio_psp scr_games scr_music
$(SAME:%=src/%.o): CFLAGS += -O2
CXXFLAGS = $(CFLAGS)
ASFLAGS = $(CFLAGS)
LIBDIR =
# LAYOUT=<script>: an own linker script (not needed)
LDFLAGS = -Wl,-Map,any_engine.map $(if $(LAYOUT),-Wl$(comma)-T$(comma)$(LAYOUT))
LIBS = -lturbojpeg -lpng16 -lz -lpspgu -lpsppower -lpsprtc -lpspmp3 -lpspaudio -lm \
       -lpspnet_resolver -lpspnet_inet -lpspnet -lpsputility -lpspwlan -lpspjpeg

EXTRA_TARGETS = EBOOT.PBP
# the version stands in src/ui.h only
PSP_EBOOT_TITLE = ANY Engine v$(shell sed -n 's/^.define APP_VERSION "\(.*\)"/\1/p' src/ui.h)
SFOFLAGS = -s APP_VER=06.40
PSP_EBOOT_ICON = art/ICON0.PNG
PSP_EBOOT_PIC1 = art/PIC1.PNG
PSP_LARGE_MEMORY = 1
PSP_FW_VERSION = 661

PSPSDK = $(shell psp-config --pspsdk-path)
include $(PSPSDK)/lib/build.mak
