"""A stranger's first start, from a clean folder, with Enter as the answer to every question.

Then it looks from outside: who gets an answer, what is switched on, and whether a memory card that is set up here
opens the encrypted link, and no longer does once its key is taken back.
Windows runs start.bat itself and needs the internet for three small packages and five websites. Other systems run the
two programs that start.bat calls, with the Python that runs this test.
"""
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELAY = os.path.join(ROOT, "relay")
CONFIG = os.path.join(RELAY, "config.json")
APP = os.path.join(ROOT, "psp", "ANY_ENGINE", "EBOOT.PBP")
PORT = 8765
WINDOWS = os.name == "nt"
PYTHON = os.path.join(ROOT, ".venv", "Scripts", "python.exe") if WINDOWS else sys.executable
ASK = b"GET /ping HTTP/1.0\r\n\r\n"
# A new PC has met few websites, and Windows gives Python only the root certificates of those. Here it gives none.
SITES = """import ssl
ssl.enum_certificates = lambda store: []
import relay
for site in ("example.com", "www.gutenberg.org", "archive.org", "huggingface.co", "registry.npmjs.org"):
    try:
        relay.fetch_page("https://%s/" % site, 20)
        print(site, "opens")
    except relay.RelayError as e:
        print(site, e)
"""


def answer(address="127.0.0.1", data=ASK):
    """What a stranger gets there: None when nobody listens, b"" when the line is closed without a word."""
    try:
        with socket.create_connection((address, PORT), 3) as s:
            s.settimeout(5)
            try:
                s.sendall(data)
                return s.recv(300)
            except OSError:
                return b""
    except OSError:
        return None


def with_key(name, key):
    """The same question over the encrypted link: the answer, or why the line was refused."""
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode, c.maximum_version = False, ssl.CERT_NONE, ssl.TLSVersion.TLSv1_2
    c.set_ciphers("PSK-CHACHA20-POLY1305")
    c.set_psk_client_callback(lambda hint: (name, bytes.fromhex(key)))
    try:
        with socket.create_connection(("127.0.0.1", PORT), 5) as s, c.wrap_socket(s) as t:
            t.sendall(ASK)
            return t.recv(300)
    except OSError as e:
        return "refused (%s)" % (getattr(e, "reason", None) or type(e).__name__)


def addresses():
    """This computer's addresses in the networks it is in."""
    found = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))        # sends nothing, only asks for the way
            found.add(s.getsockname()[0])
        except OSError:
            pass
    return {a for a in found if not a.startswith("127.")}


def rights(path):
    """Who may do something there, in Windows' own short words: SY is the system, BA the administrators."""
    with tempfile.TemporaryDirectory() as tmp:
        at = os.path.join(tmp, "rights")
        subprocess.run(["icacls", path, "/save", at], check=True, capture_output=True)
        with open(at, encoding="utf-16-le") as f:
            return set(re.findall(r";;;([^;)]+)\)", f.read()))


def run(*args):
    return subprocess.run([PYTHON, *args], cwd=RELAY, input=b"\n" * 6, capture_output=True, timeout=120).stdout.decode()


def check(what, good, seen):
    print("%-58s %s" % (what, "yes" if good else "NO: %r" % (seen,)), flush=True)
    if not good:
        sys.exit("A new installation does not do what it should")


def look():
    print("It runs with", run("--version").strip(), flush=True)
    with open(CONFIG, encoding="utf-8") as f:
        config = json.load(f)
    on = [k for k in ("screen_enabled", "web_enabled", "web_downloads", "voice", "card_page", "shared_key", "add_by_itself")
          if config[k] is not False]
    check("everything is off until somebody says yes", not on and config["link_only"] is True, on)
    if WINDOWS:
        who = {p: rights(p) for p in (ROOT, CONFIG, PYTHON, os.path.join(ROOT, "start.bat"))}
        check("this folder belongs to this user alone", all(len(w) == 3 and w > {"SY", "BA"} for w in who.values()), who)
        said = run("-c", SITES)
        check("websites can prove who they are, also on a new PC", "opens" in said and "TLS" not in said
              and "prove" not in said, said)
    got = answer()
    check("a stranger on this computer is refused", got and b" 403 " in got.split(b"\n")[0], got)
    said = {a: answer(a) for a in addresses() - {"192.168.137.1"}}
    check("no word on %d other address(es) of this computer" % len(said), not any(said.values()), said)
    with tempfile.TemporaryDirectory() as card:
        folder = os.path.join(card, "PSP", "GAME")
        os.makedirs(folder)
        said = run("first_start.py", "card", card)
        folder = os.path.join(folder, "ANY_ENGINE")
        with open(APP, "rb") as a, open(os.path.join(folder, "EBOOT.PBP"), "rb") as b:
            check("the app is on the memory card", a.read() == b.read(), said)
        with open(os.path.join(folder, "config.txt"), encoding="ascii") as f:
            text = f.read()
    lines = dict(line.split("=", 1) for line in text.splitlines())
    check("its settings have everything the app looks for", text.endswith("\n") and lines["relay_key"] == ""
          and lines["relay_ip"] == "192.168.137.1", sorted(lines))
    name, key = lines["link_id"], lines["link_key"]
    got = with_key(name, key)
    check("the card's key opens the encrypted link", b" 200 OK" in got if isinstance(got, bytes) else False, got)
    got = with_key(name, "00" * 32)
    check("another key does not", isinstance(got, str), got)
    said = run("novid_live.py", "remove", name)
    got = with_key(name, key)
    check("the card's key taken back: refused at once", isinstance(got, str), (said, got))


def main():
    if os.path.exists(CONFIG):
        sys.exit("There is a config.json already. This test is only for a clean folder.")
    if answer() is not None:
        sys.exit("Something answers on port %d already. Close it first." % PORT)
    made = not os.path.exists(APP)
    if made:                           # a stand-in, when the app was not built here
        os.makedirs(os.path.dirname(APP), exist_ok=True)
        with open(APP, "wb") as f:
            f.write(b"\0PBP stand-in")
    if WINDOWS:
        command = ["cmd", "/c", os.path.join(ROOT, "start.bat")]
    else:
        subprocess.run([PYTHON, "first_start.py"], cwd=RELAY, input=b"\n" * 6, timeout=60, check=True)
        command = [PYTHON, os.path.join(RELAY, "relay.py")]
    program = subprocess.Popen(command, stdin=subprocess.PIPE)
    try:
        program.stdin.write(b"\r\n" * 6)
        program.stdin.close()
        end = time.time() + 240
        while answer() is None:
            if program.poll() is not None:
                sys.exit("It stopped early with code %s" % program.returncode)
            if time.time() > end:
                sys.exit("The relay did not start in time")
            time.sleep(1)
        look()
        print("fine")
    finally:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(program.pid)], capture_output=True)
        program.kill()
        program.wait()
        if made:
            os.remove(APP)


if __name__ == "__main__":
    main()
