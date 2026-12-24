#!/usr/bin/env python3
"""Downloads the speech model for voice typing, checks it, and switches voice typing on.

add-voice.bat calls this.

Two files come from Hugging Face, always the same version, and are kept only
if their SHA-256 is the one written below.  Nothing is uploaded.

Model: NVIDIA Parakeet TDT-CTC 110M (English), CC-BY-4.0, (c) NVIDIA,
converted for ONNX (int8) by VocaHQ for sherpa-onnx.
"""
import hashlib
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import relay                                                    # noqa: E402

PAGE = ("https://huggingface.co/VocaHQ/"
        "sherpa-onnx-nemo-parakeet-tdt-ctc-110m-en-int8/resolve/"
        "43869f73831659dd8b0ccee617ee42474b7aa974/")
FILES = {
    "model.int8.onnx": (131652171, "9177a9146cf32ee0cc8152276ef95116"
                                   "f312018d316be37ccf57f7efea81fc1a"),
    "tokens.txt": (9953, "450e56bd2f036fe5b6aa821865838cc5"
                         "aa9d8b0106134ce9a9ba0664abe6cd10"),
}


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def get(name, size, want, folder=HERE, page=PAGE):
    """Download one file.  It gets its real name only after the check."""
    path = os.path.join(folder, name)
    if os.path.isfile(path) and digest(path) == want:
        print("%s is already here." % name)
        return
    part, h, done, shown = path + ".part", hashlib.sha256(), 0, -1
    try:
        with urllib.request.urlopen(page + name, timeout=60,
                                    context=relay.site_tls()) as r, \
                open(part, "wb") as f:
            while block := r.read(1 << 18):
                done += len(block)
                if done > size:
                    break
                h.update(block)
                f.write(block)
                if done * 10 // size > shown:
                    shown = done * 10 // size
                    print("%s: %d%%" % (name, shown * 10), flush=True)
        if done != size or h.hexdigest() != want:
            raise ValueError("%s is not the expected file, so it was not kept"
                             % name)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def switch_on(folder=os.path.dirname(HERE)):
    """"voice": true in the relay's config.json; a relay that runs notices it."""
    relay.Config(os.path.join(folder, "config.json")).change({"voice": True})


def main():
    try:
        for name, (size, want) in FILES.items():
            get(name, size, want)
        switch_on()
    except (OSError, ValueError) as e:
        print("That did not work: %s" % e)
        return 1
    print("Voice typing is on. Hold SQUARE on the PSP and talk.\n"
          "To switch it off, write \"voice\": false in relay\\config.json.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
