"""Runs every test file in relay/ and here, each in its own process, four at a time, and shows the output of those that fail."""
import concurrent.futures
import glob
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RELAY = os.path.join(os.path.dirname(HERE), "relay")


def run(path):
    name = os.path.basename(path)[:-3]
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", name], cwd=os.path.dirname(path), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        return name, 1, "took more than 15 minutes"
    return name, r.returncode, r.stderr


if __name__ == "__main__":
    files = sorted(glob.glob(os.path.join(RELAY, "test_*.py")) + glob.glob(os.path.join(HERE, "test_*.py")))
    if len(files) < 2:
        sys.exit("No tests found")
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for name, code, text in pool.map(run, files):
            said = [line for line in text.splitlines() if line.startswith("OK")]
            print("%-22s %s" % (name, "FAILED" if code else " ".join(said[-1:])), flush=True)
            if code:
                bad += 1
                print(text[-6000:], flush=True)
    sys.exit(bool(bad))
