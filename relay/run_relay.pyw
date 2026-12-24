# Runs the ANY_ENGINE relay in the background and starts it again if it stops.
# Start it with pythonw (no window), for example from Task Scheduler at sign-in.
# Output: logs\relay.log beside this file.  At 2 MB that becomes relay.log.1
# and a new one begins, so the two together stay at about 4 MB.
import os
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "logs", "relay.log")
MOST = 2000000


class Log:
    """What the relay prints, in a file that never grows too large."""

    encoding = "utf-8"

    def __init__(self, path, most=MOST):
        self.path, self.most, self.lock = path, most, threading.RLock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._open()

    def _open(self):
        self.file = open(self.path, "a", encoding="utf-8", errors="replace")
        self.size = os.path.getsize(self.path)

    def write(self, text):
        with self.lock:
            if self.size > self.most:
                self.file.close()
                try:
                    os.replace(self.path, self.path + ".1")
                except OSError:            # somebody reads it: a little later
                    pass
                self._open()
                self.size = min(self.size, self.most - self.most // 10)
            self.file.write(text)
            self.size += len(text)
            if text.endswith("\n"):
                self.file.flush()
        return len(text)

    def flush(self):
        with self.lock:
            self.file.flush()

    def isatty(self):
        return False


def main():
    os.chdir(HERE)
    sys.path.insert(0, HERE)
    sys.stdout = sys.stderr = Log(LOG)
    delay = 5
    while True:
        print("=== relay start %s ===" % time.strftime("%Y-%m-%d %H:%M:%S"))
        started = time.time()
        try:
            import relay
            print("relay stopped (exit %s)" % relay.main(["serve"]))
        except SystemExit as e:
            print("relay stopped (%s)" % e)
        except BaseException:
            traceback.print_exc()
        delay = 5 if time.time() - started > 300 else min(delay * 2, 300)
        print("restarting in %d s" % delay)
        time.sleep(delay)


if __name__ == "__main__":
    main()
