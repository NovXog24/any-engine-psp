"""Runs every test file in relay/ and here, each in its own process, four at a time. Shows the output of those that fail, and which tests were left
out because this computer misses something for them."""
import concurrent.futures
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RELAY = os.path.join(os.path.dirname(HERE), "relay")


def run(path):
    name = os.path.basename(path)[:-3]
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", "-v", name], cwd=os.path.dirname(path), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        return name, 1, "took more than 15 minutes"
    # One test is one line, also where its first words of explanation stand on a second one.
    return name, r.returncode, re.sub(r"(?m)^(test_\w+ \(\S+\))\n(?=.* \.\.\. )", r"\1 ", r.stderr)


def shorten(lines, most=400):
    """The first and the last of them, if there are too many."""
    if len(lines) <= 2 * most:
        return lines
    return lines[:most] + ["", "... %d lines are left out here ..." % (len(lines) - 2 * most), ""] + lines[-most:]


if __name__ == "__main__":
    files = sorted(glob.glob(os.path.join(RELAY, "test_*.py")) + glob.glob(os.path.join(HERE, "test_*.py")))
    if len(files) < 2:
        sys.exit("No tests found")
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for name, code, text in pool.map(run, files):
            lines = text.splitlines()
            said = [line for line in lines if line.startswith("OK")]
            print("%-22s %s" % (name, "FAILED" if code else " ".join(said[-1:])), flush=True)
            for line in lines:
                if " ... skipped " in line:
                    print("    left out: %s" % line, flush=True)
            if code:
                bad += 1
                print("\n".join(shorten([line for line in lines if not line.endswith(" ... ok")])), flush=True)
    sys.exit(bool(bad))
