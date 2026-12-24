/* The PSP's own Wi-Fi library "sceNetApctl" (user mode): the eight calls the SDK imports, plus the three scan calls
 * it has no import for (checked on a real PSP by the pspautotests project, tests/net/inet/apscan).
 * All eleven stand here in ONE block and -lpspnet_apctl is NOT linked: a library's imports must be one unbroken run
 * of stubs. Mixed with the SDK's own eight, the PSP would have linked none of them (test/imports.py checks this). */
    .set noreorder
#include "pspimport.s"

    IMPORT_START "sceNetApctl",0x00090000
    IMPORT_FUNC  "sceNetApctl",0xE2F91F9B,sceNetApctlInit
    IMPORT_FUNC  "sceNetApctl",0xB3EDD0EC,sceNetApctlTerm
    IMPORT_FUNC  "sceNetApctl",0x2BEFDF23,sceNetApctlGetInfo
    IMPORT_FUNC  "sceNetApctl",0x8ABADD51,sceNetApctlAddHandler
    IMPORT_FUNC  "sceNetApctl",0x5963991B,sceNetApctlDelHandler
    IMPORT_FUNC  "sceNetApctl",0xCFB957C6,sceNetApctlConnect
    IMPORT_FUNC  "sceNetApctl",0x24FE91A1,sceNetApctlDisconnect
    IMPORT_FUNC  "sceNetApctl",0x5DEAC81B,sceNetApctlGetState
    IMPORT_FUNC  "sceNetApctl",0xE9B2E5E6,sceNetApctlScanUser
    IMPORT_FUNC  "sceNetApctl",0x6BDDCB8C,sceNetApctlGetBSSDescIDListUser
    IMPORT_FUNC  "sceNetApctl",0x04776994,sceNetApctlGetBSSDescEntryUser
