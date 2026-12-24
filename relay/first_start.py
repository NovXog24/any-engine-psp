#!/usr/bin/env python3
"""The first start: a few questions, then the app and a key of its own on the PSP's memory card.

start.bat calls this by itself as long as there is no config.json.

    start.bat card        put the app on a memory card: a new card or a second PSP

The web and this PC's screen are off until you say yes here.  All of it can be changed later in
relay/config.json, and `start.bat remove <id>` takes a key back.
"""
import json
import os
import re
import shutil
import string
import subprocess
import sys
import urllib.request

import novid_live as live
import relay

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
APP = os.path.join(TOP, "psp", "ANY_ENGINE")
HOTSPOT = "192.168.137.1"             # this PC in its own hotspot, on every Windows


def lock_others_out(folder):
    """What lies directly under C:\\ or on another drive may be read and changed by every account of a PC.  This folder
    holds the keys of the PSP and programs that run as you, so from now on only you may open it, and Windows and its
    administrators.  -> False when that did not work"""
    if os.name != "nt":
        return True                    # there config.json and the keys are closed one by one
    if not relay.like_the_app(os.path.basename(folder)):
        return False                   # somebody else's things may lie here, too
    tools = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")

    def run(tool, *args):
        return subprocess.run([os.path.join(tools, tool), *args], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=120, check=True).stdout
    try:                               # by number: Windows translates the names
        me = re.search(rb'"(S-1-[0-9-]+)"\s*$', run("whoami.exe", "/user", "/fo", "csv", "/nh"))[1].decode()
        run("icacls.exe", folder, "/grant:r", *["*%s:(OI)(CI)F" % who for who in (me, "S-1-5-18", "S-1-5-32-544")])
        run("icacls.exe", folder, "/inheritance:r")
    except (OSError, subprocess.SubprocessError, TypeError):
        return False
    return True


def ask(text, default=False):
    """Yes or no; Enter is the default.  Nobody at the keyboard means no."""
    try:
        said = input("%s [%s] " % (text, "Y/n" if default else "y/N")).strip().lower()
    except EOFError:
        print()
        return False
    return default if not said else said[0] == "y"


def ollama():
    """The chat models that Ollama has on this PC, the newest first."""
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct.open("http://127.0.0.1:11434/api/tags", timeout=3) as r:
            names = [str(m["name"]) for m in json.load(r)["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [n for n in names if "embed" not in n.lower()]


def drives():
    """Memory cards and USB drives."""
    if os.name != "nt":
        return []
    import ctypes
    kind = ctypes.windll.kernel32.GetDriveTypeW
    return [c + ":\\" for c in string.ascii_uppercase if kind(c + ":\\") == 2]


def cards(roots):
    """Those that a PSP has set up."""
    return [r for r in roots if os.path.isdir(os.path.join(r, "PSP", "GAME"))]


def fill(root, port):
    """The app and a key of its own on one card; settings that are there stay.  -> the key's name"""
    to = os.path.join(root, "PSP", "GAME", "ANY_ENGINE")
    os.makedirs(to, exist_ok=True)
    for name in sorted(os.listdir(APP)):
        source = os.path.join(APP, name)
        if os.path.isfile(source) and name != "config.txt":
            shutil.copyfile(source, os.path.join(to, name + ".new"))
            live.swap(os.path.join(to, name + ".new"), os.path.join(to, name))
    path = os.path.join(to, "config.txt")
    if port != relay.DEFAULT_CONFIG["port"] and not os.path.exists(path):
        with open(path, "w", encoding="ascii", newline="\n") as f:
            f.write("relay_port=%d\n" % port)
    return live.add_card(live.LinkKeys(HERE), root, HOTSPOT)


def card(port, roots=None):
    """Find the PSP's memory card and fill it.  -> True when that worked"""
    if not os.path.isfile(os.path.join(APP, "EBOOT.PBP")):
        print("The app for the PSP is not in this folder. The ZIP on the Releases page has it:\n"
              "https://github.com/NovXog24/any-engine-psp/releases")
        return False
    print("\nNow the PSP's memory card. Connect the PSP with a USB cable and choose Settings >\n"
          "USB Connection on it, or put the card into this PC.")
    while True:
        found = cards(drives() if roots is None else roots)
        if found:
            break
        if not ask("No memory card of a PSP found yet. Look again?", True):
            print("Later: start.bat card")
            return False
    for root in found:
        if ask("Put ANY ENGINE on %s and give it a key of its own?" % root, True):
            try:
                name = fill(root, port)
            except OSError as e:
                print("That did not work: %s\nCheck the card, then: start.bat card" % e)
                return False
            print("Done. This PSP's key is called %s. Your games and saves were not touched.\n"
                  "Eject the card before you take it out." % name)
            return True
    print("Later: start.bat card")
    return False


def main(argv):
    path = os.path.join(HERE, "config.json")
    if argv[:1] == ["card"]:
        return 0 if card(relay.Config(path).get("port"), argv[1:] or None) else 1
    if os.path.exists(path):
        return 0
    home = os.path.join(os.path.expanduser("~"), "")
    if not lock_others_out(TOP) and not os.path.join(TOP, "").lower().startswith(home.lower()):
        print("Other accounts of this PC may be able to open this folder, and with it the keys of your PSP.\n"
              "Better close this window and move the folder any-engine to %s first.\n" % home)
    print("Welcome to ANY ENGINE. What may the PSP do? Enter means no.\n")
    screen = ask("See this PC's screen, hear it and control it? This includes web pages.")
    web = screen or ask("Open web pages? A separate Chrome on this PC shows them.")
    chosen = {"screen_enabled": screen, "web_enabled": web}
    models = ollama()
    if models and relay.LOCAL_AI_MODEL not in models:
        chosen["local_ai_model"] = models[0]
    with open(path, "x", encoding="utf-8") as f:
        json.dump(chosen, f)
    cfg = relay.Config(path)           # adds the secrets and writes the rest
    if screen:
        print("\nThe PSP asks for this PIN before it shows the screen:  %s\n"
              "start.bat show-key shows it again." % cfg.get("web_pin"))
    print("\nChat: %s" % ("your Ollama answers with %s." % cfg.get("local_ai_model") if models else
                          "for a local AI, install Ollama from https://ollama.com and then run:\n"
                          "      ollama pull %s" % relay.LOCAL_AI_MODEL))
    card(cfg.get("port"))
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
