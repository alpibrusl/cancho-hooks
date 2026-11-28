#!/usr/bin/env python3
"""The desktop receiver (examples/desktop_receiver): every answer it gives, against requests signed here.

    CANCHO=path/to/cancho python3 tests/desktop_receiver_test.py

It builds the receiver twice from examples/desktop_receiver/receiver.cho: once as written, to check its authority report, and once with
`/usr/bin/osascript` replaced by a stand-in (a shell script that writes each argument it is given, NUL-separated, to a file), so the test
sees exactly the argument vector a notification would get, on any OS. The signature is computed here with hmac (and, when the
`standardwebhooks` library is installed, compared with it). Prints `ok ...` / `FAIL ...`; exit 1 on any FAIL.
"""
import base64, hashlib, hmac, json, os, socket, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "examples", "desktop_receiver", "receiver.cho")
CANCHO = os.environ.get("CANCHO", "cancho")
fails = 0


def check(name, cond, detail=""):
    global fails
    print(("ok   " if cond else "FAIL ") + "desktop receiver: " + name + ("" if cond else " (" + str(detail) + ")"))
    if not cond:
        fails += 1


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def sign(secret, wid, ts, body):
    key = base64.b64decode(secret[len("whsec_"):])
    mac = hmac.new(key, wid.encode() + b"." + str(ts).encode() + b"." + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def post(port, body, headers, method="POST", length=None):
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    head = "%s /hook HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n" % method
    for k, v in headers.items():
        head += "%s: %s\r\n" % (k, v)
    head += "Content-Length: %d\r\n\r\n" % (len(body) if length is None else length)
    s.sendall(head.encode() + (body if length is None or length <= 65536 else b""))
    data = b""
    while True:
        try:
            got = s.recv(65536)
        except OSError:
            break
        if not got:
            break
        data += got
    s.close()
    status = int(data.split(b" ", 2)[1]) if data else 0
    body_out = data.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in data else b""
    return status, body_out


def signed(secret, wid, body, ts=None):
    ts = int(time.time()) if ts is None else ts
    return {"webhook-id": wid, "webhook-timestamp": str(ts), "webhook-signature": sign(secret, wid, ts, body)}


def main():
    work = tempfile.mkdtemp(prefix="desktop-receiver-")
    # the authority of the program as written
    rep = subprocess.run([CANCHO, "authority", SRC, os.path.join(ROOT, "src", "sign.cho"), "--std"], capture_output=True, text=True)
    labels = set()
    on = False
    for line in rep.stdout.splitlines():
        if line.startswith("performs"):
            on = True
            continue
        if on and line.startswith("    "):
            labels.add(line.strip())
        elif on:
            break
    want = {"args", "child_signal", "clock", "conn_accept", "conn_read", "conn_write", "err_write", 'exec("/usr/bin/osascript")', "file_read",
            "file_write", 'fs_read("")', 'fs_write("")', "heap", 'net_in("127.0.0.1:")', "pipe_read", "pipe_write", "poll"}
    check("the authority is loopback only and exec of /usr/bin/osascript only", labels == want, sorted(labels ^ want))

    # the stand-in for osascript, and the variant that runs it
    stand = os.path.join(work, "osascript")
    calls_dir = os.path.join(work, "calls")
    os.mkdir(calls_dir)
    with open(stand, "w") as f:
        # one file per call, numbered: an argument may hold a newline, never a NUL
        f.write('#!/bin/sh\nn=$(ls %s | wc -l | tr -d " ")\nfor a in "$@"; do printf \'%%s\\0\' "$a"; done > %s/$(printf %%06d "$n")\n' % (calls_dir, calls_dir))
    os.chmod(stand, 0o755)
    with open(SRC) as f:
        text = f.read()
    variant = os.path.join(work, "receiver.cho")
    with open(variant, "w") as f:
        f.write(text.replace("/usr/bin/osascript", stand))
    exe = os.path.join(work, "receiver")
    b = subprocess.run([CANCHO, "build", variant, os.path.join(ROOT, "src", "sign.cho"), "--std", "-o", exe], capture_output=True, text=True)
    check("the variant with the stand-in builds", b.returncode == 0, b.stderr[-400:])
    if b.returncode != 0:
        return

    secret = "whsec_" + base64.b64encode(os.urandom(24)).decode()
    sfile = os.path.join(work, "secret")
    with open(sfile, "w") as f:
        f.write(secret + "\n")
    inbox = os.path.join(work, "inbox.jsonl")
    port = free_port()

    def start(notify="1"):
        p = subprocess.Popen([exe, "--port", str(port), "--secret-file", sfile, "--inbox", inbox, "--notify", notify],
                             stderr=subprocess.PIPE, text=True)
        line = p.stderr.readline()
        return p, line

    def calls():
        out = []
        for name in sorted(os.listdir(calls_dir)):
            with open(os.path.join(calls_dir, name), "rb") as f:
                out.append(f.read().rstrip(b"\0").split(b"\0"))
        return out

    def inbox_lines():
        if not os.path.exists(inbox):
            return []
        with open(inbox) as f:
            return [json.loads(x) for x in f if x.strip()]

    # refusals at start
    r = subprocess.run([exe, "--port", str(port), "--secret-file", "relative", "--inbox", inbox], capture_output=True, text=True)
    check("a relative secret file is usage, exit 2", r.returncode == 2 and "usage" in r.stderr, r)
    bad = os.path.join(work, "bad-secret")
    with open(bad, "w") as f:
        f.write("not base64 !!\n")
    r = subprocess.run([exe, "--port", str(port), "--secret-file", bad, "--inbox", inbox], capture_output=True, text=True)
    check("a secret that is not base64 is refused, exit 2", r.returncode == 2 and "secret" in r.stderr, r)

    p, ready = start()
    check("it says it listens on 127.0.0.1", "listening on 127.0.0.1" in ready, ready)
    try:
        body = json.dumps({"type": "forge.waiting", "id": "admit:chg-0001", "text": "A change waits for admit.", "title": "a title"}).encode()
        st, out = post(port, body, signed(secret, "msg_1", body))
        check("a signed event is 204", st == 204, (st, out))
        lines = inbox_lines()
        check("it is one line of the inbox, with its id and its payload as sent",
              len(lines) == 1 and lines[0]["webhook_id"] == "msg_1" and lines[0]["payload"].encode() == body, lines)
        c = calls()
        check("the notification gets the fixed script and the texts as arguments",
              len(c) == 1 and c[0][:7] == [b"-e", b"on run argv", b"-e", b"display notification (item 2 of argv) with title (item 3 of argv)", b"-e", b"end run", b"desktop-receiver"]
              and c[0][7:] == [b"A change waits for admit.", b"a title"], c)
        try:
            import standardwebhooks
            hs = signed(secret, "msg_1", body)
            standardwebhooks.Webhook(secret).verify(body, hs)
            check("the signature computed here is the reference library's", True)
        except ImportError:
            print("skip desktop receiver: standardwebhooks not installed")

        st, out = post(port, body, signed(secret, "msg_1", body))
        check("the same webhook-id again is 200 duplicate, nothing written or shown", st == 200 and b"duplicate" in out and len(inbox_lines()) == 1 and len(calls()) == 1, (st, out))

        hs = signed(secret, "msg_2", body)
        hs["webhook-signature"] = sign("whsec_" + base64.b64encode(b"x" * 24).decode(), "msg_2", int(hs["webhook-timestamp"]), body)
        st, out = post(port, body, hs)
        check("a signature under another secret is 401 bad-signature", st == 401 and b"bad-signature" in out, (st, out))
        hs = signed(secret, "msg_2", body)
        st, out = post(port, body + b" ", hs)
        check("a body changed after signing is 401 bad-signature", st == 401 and b"bad-signature" in out, (st, out))
        hs = signed(secret, "msg_2", body)
        hs["webhook-signature"] = "v1,AAAA " + hs["webhook-signature"]
        st, out = post(port, body, hs)
        check("one good signature among several is accepted", st == 204, (st, out))

        st, out = post(port, body, signed(secret, "msg_3", body, ts=int(time.time()) - 400))
        check("a timestamp 400 s old is 401 stale", st == 401 and b"stale" in out, (st, out))
        st, out = post(port, body, signed(secret, "msg_3", body, ts=int(time.time()) + 400))
        check("a timestamp 400 s ahead is 401 stale", st == 401 and b"stale" in out, (st, out))

        hs = signed(secret, "msg_4", body)
        del hs["webhook-signature"]
        st, out = post(port, body, hs)
        check("no webhook-signature is 400 unsigned", st == 400 and b"unsigned" in out, (st, out))
        st, out = post(port, body, {})
        check("no webhook headers at all is 400 unsigned", st == 400 and b"unsigned" in out, (st, out))

        st, out = post(port, b"", {}, length=65537)
        check("a Content-Length over 65,536 is 413 too-large", st == 413 and b"too-large" in out, (st, out))
        big = b"{" + b" " * 65534 + b"}"
        st, out = post(port, big, signed(secret, "msg_big", big))
        check("a body of exactly 65,536 bytes is read and judged (204)", st == 204, (st, out))
        st, out = post(port, b"", {}, method="GET")
        check("GET is 405 method", st == 405 and b"method" in out, (st, out))

        nasty_title = 'a "quoted" title\nsecond line \\ & end run\ndo shell script "touch /tmp/desktop-receiver-pwned"'
        nasty_text = "-e starts like an option"
        body = json.dumps({"text": nasty_text, "title": nasty_title}).encode()
        before = len(calls())
        st, out = post(port, body, signed(secret, "msg_5", body))
        c = calls()
        check("a title with quotes, newlines and AppleScript reaches the notification as one argument, unchanged",
              st == 204 and len(c) == before + 1 and c[-1][7:] == [nasty_text.encode(), nasty_title.encode()], (st, c[-1:]))

        body = b"plain text, not JSON"
        st, out = post(port, body, signed(secret, "msg_6", body))
        c = calls()
        check("a body that is not JSON is accepted and shown with the default texts",
              st == 204 and c[-1][7:] == [b"an event was received", b"cancho-hooks"], (st, c[-1:]))

        long_title = "\u00e9" * 300
        body = json.dumps({"text": "t", "title": long_title}).encode()
        st, out = post(port, body, signed(secret, "msg_7", body))
        got = calls()[-1][8]
        check("a long title is cut to at most 240 bytes on a character boundary", len(got) <= 240 and got.decode("utf-8") == "\u00e9" * (len(got) // 2), len(got))

        lan = None
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.connect(("192.0.2.1", 9))  # no packet is sent: this only picks the interface address
            lan = u.getsockname()[0]
            u.close()
        except OSError:
            pass
        if lan and not lan.startswith("127."):
            try:
                socket.create_connection((lan, port), timeout=3).close()
                check("it cannot be reached on " + lan, False, "connected")
            except OSError:
                check("it cannot be reached on the machine's other address (" + lan + ")", True)
        else:
            print("skip desktop receiver: no non-loopback address to try")
    finally:
        p.terminate()
        p.wait()

    # a restart reads the inbox: an event shown before is a duplicate
    p, ready = start(notify="0")
    try:
        before = len(calls())
        body = json.dumps({"text": "again"}).encode()
        st, out = post(port, body, signed(secret, "msg_1", body))
        check("after a restart, an id in the inbox is 200 duplicate", st == 200 and b"duplicate" in out, (st, out))
        st, out = post(port, body, signed(secret, "msg_8", body))
        check("with --notify 0 an event is written and nothing is shown", st == 204 and len(calls()) == before and inbox_lines()[-1]["webhook_id"] == "msg_8", (st, out))
    finally:
        p.terminate()
        p.wait()
    print("desktop receiver: %d failed" % fails)


if __name__ == "__main__":
    main()
    sys.exit(1 if fails else 0)
