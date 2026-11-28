#!/usr/bin/env python3
"""The address the listener is bound to (`bind`, docs/design.md section 55). An oracle only: it starts the real service and
connects to it, it decides nothing.

1. With no `bind`, the service listens on 127.0.0.1 only: a connection to 127.0.0.1 is served, one to the machine's other IPv4
   address is refused (skipped, with a message, on a machine that has none).
2. `--bind any` and `bind = any` in the file listen on every interface: both addresses are served.
3. `--bind loopback` is the default said out loud; `--bind 0.0.0.0` (an address, not one of the two words) is refused at start.

    python3 tests/bind_test.py build/hooks
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chaos  # noqa: E402

BIN = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else "build/hooks"
FAILS = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"  {detail}"))
    if not ok:
        FAILS.append(name)


def other_address():
    """The machine's IPv4 address on the interface that routes outward, or None. No packet is sent."""
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.connect(("192.0.2.1", 9))
        a = u.getsockname()[0]
        u.close()
        return None if a.startswith("127.") or a == "0.0.0.0" else a
    except OSError:
        return None


def served(host, port):
    try:
        return urllib.request.urlopen(f"http://{host}:{port}/healthz", timeout=3).status == 200
    except OSError:
        return False


def start(args, conf=None):
    """Start the service with a port and directory of its own; answers (process, first stderr line, port, work dir)."""
    p = chaos.free_port()
    work = tempfile.mkdtemp(prefix="hooks-bind-")
    os.makedirs(os.path.join(work, "data"))
    full = list(args)
    if conf is not None:
        path = os.path.join(work, "hooks.conf")
        with open(path, "w") as f:
            f.write(conf)
        full += ["--config", path]
    full += ["--port", str(p), "--dir", os.path.join(work, "data")]
    proc = subprocess.Popen([BIN, *full], stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, cwd=work)
    line = proc.stderr.readline().decode().strip()
    return proc, line, p, work


def stop(proc, work):
    proc.kill()
    proc.wait()
    shutil.rmtree(work)


def main():
    lan = other_address()
    if lan is None:
        print("skip: no non-loopback IPv4 address on this machine; only loopback is checked")

    for label, args, conf, everywhere in (("no bind (the default)", [], None, False),
                                          ("--bind loopback", ["--bind", "loopback"], None, False),
                                          ("--bind any", ["--bind", "any"], None, True),
                                          ("bind = any in the file", [], "bind = any\n", True)):
        proc, line, port, work = start(args, conf)
        try:
            check(f"{label}: it starts", line == "listening", line)
            check(f"{label}: 127.0.0.1 is served", served("127.0.0.1", port))
            if lan is not None:
                if everywhere:
                    check(f"{label}: the other address ({lan}) is served", served(lan, port))
                else:
                    check(f"{label}: the other address ({lan}) is refused", not served(lan, port))
        finally:
            stop(proc, work)

    proc, line, port, work = start(["--bind", "0.0.0.0"])
    try:
        code = proc.wait(timeout=10)
        check("--bind 0.0.0.0 is refused at start (an address is not one of the two words)", code == 2 and "--bind" in line, f"{code} {line!r}")
    finally:
        shutil.rmtree(work)

    if FAILS:
        print(f"{len(FAILS)} failed")
        sys.exit(1)
    print("all passed")


if __name__ == "__main__":
    main()
