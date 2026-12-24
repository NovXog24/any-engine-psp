#!/usr/bin/env python3
"""Packs what people download. The names never change, so a link to the latest version never breaks.

    python3 tools/make_release.py

    dist/any-engine.zip           everything for a Windows PC, with the finished PSP app
    dist/any-engine-psp-app.zip   only the app, to unpack onto a memory card
    dist/any-engine-relay.zip     only the PC side
    dist/SHA256SUMS.txt

Only files that git knows go in, plus the app that was just built into psp/ANY_ENGINE.
The same input gives the same ZIP, byte for byte, with the same Python version and system: they bring different compressors.
The files inside are always the same.
"""
import hashlib
import posixpath
import re
import subprocess
import sys
import zipfile
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
PICTURES = "https://raw.githubusercontent.com/NovXog24/any-engine-psp/main/"
PAGES = "https://github.com/NovXog24/any-engine-psp/blob/main/"
NOT_FOR_USERS = re.compile(r"\.git|media/|psp-app/|tests/|tools/|relay/test_")
LICENCES = re.compile(r"LICENSE|LICENSES/|NOTICE|THIRD_PARTY")


def links(text, page, there):
    """Links to files that are not in this ZIP lead to the web."""
    def fix(m):
        path, hash_, part = m[2].partition("#")
        to = posixpath.normpath(posixpath.join(posixpath.dirname(page), path))
        if not path or "://" in path or any(f == to or f.startswith(to + "/") for f in there):
            return m[0]
        if not (TOP / to).exists():
            sys.exit("%s has a dead link: %s" % (page, m[2]))
        return m[1] + "](" + (PICTURES if m[1].startswith("!") else PAGES) + to + hash_ + part + ")"
    return re.sub(r"(!?\[[^\]]*)\]\(([^)\s]+)\)", fix, text)


def pack(name, files):
    """files: (name inside the ZIP, path on disk)"""
    path = TOP / "dist" / name
    there = {source.relative_to(TOP).as_posix() for _, source in files}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for inside, source in sorted(files):
            info = zipfile.ZipInfo(inside, (2026, 1, 1, 0, 0, 0))
            info.create_system, info.compress_type, info.external_attr = 3, zipfile.ZIP_DEFLATED, 0o100644 << 16
            body = source.read_bytes()
            if inside.endswith(".md") and "LICENSES/" not in inside:
                body = links(body.decode("utf-8"), source.relative_to(TOP).as_posix(), there).encode("utf-8")
            if inside.endswith((".bat", ".ps1")):      # Windows wants its own line ends
                body = body.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            z.writestr(info, body)
    return path


def main():
    known = subprocess.run(["git", "ls-files"], cwd=TOP, check=True, capture_output=True, text=True).stdout.splitlines()
    app = sorted(p for p in (TOP / "psp" / "ANY_ENGINE").glob("*") if p.is_file())
    if not any(p.name == "EBOOT.PBP" for p in app):
        sys.exit("The app is missing: psp/ANY_ENGINE/EBOOT.PBP")
    (TOP / "dist").mkdir(exist_ok=True)
    user = [f for f in known if not NOT_FOR_USERS.match(f)]
    made = [
        pack("any-engine.zip", [("any-engine/" + f, TOP / f) for f in user] + [("any-engine/psp/ANY_ENGINE/" + p.name, p) for p in app]),
        pack("any-engine-psp-app.zip", [("PSP/GAME/ANY_ENGINE/" + p.name, p) for p in app]
             + [("ANY_ENGINE_LICENSES/" + f, TOP / f) for f in known if LICENCES.match(f)]),
        pack("any-engine-relay.zip", [("any-engine-relay/" + f, TOP / f) for f in user if not f.startswith(("psp", "wpa2psp"))]),
    ]
    lines = "".join("%s  %s\n" % (hashlib.sha256(p.read_bytes()).hexdigest(), p.name) for p in made)
    (TOP / "dist" / "SHA256SUMS.txt").write_text(lines, encoding="ascii", newline="\n")
    print(lines, end="")


if __name__ == "__main__":
    main()
