# desktop-receiver: the last hop on one machine

A subscriber for a `hooks` that runs on the same Mac as the person it notifies. It takes each delivery, checks its Standard Webhooks
signature, appends the event to an inbox file (one JSON line each) and shows it as a macOS notification.

```
cancho build --bin desktop-receiver
build/desktop-receiver --port 18191 --secret-file /abs/secret --inbox /abs/inbox.jsonl [--notify 0|1]
```

and, in `hooks`' data directory, an endpoint for it (`endpoints.conf`, `<id> <host> <port> <secret>`; `hooks` needs
`allow-private-hosts = 1` to deliver to a loopback address):

```
0 127.0.0.1 18191 whsec_...
```

The secret file holds the same `whsec_...` value on one line. Keep both files `0600`.

## What it answers

| status | reason | when |
|---|---|---|
| 204 | `accepted` | appended to the inbox, then shown (unless `--notify 0`) |
| 200 | `duplicate` | an event with this `webhook-id` is in the inbox already (read again at start): nothing written or shown |
| 400 | `malformed` | not a request it reads: no or two `Content-Length`, a head over 8 KiB |
| 400 | `unsigned` | `webhook-id`, `webhook-timestamp` or `webhook-signature` missing, empty or given twice |
| 401 | `stale` | the timestamp is more than 300 s from this machine's clock |
| 401 | `bad-signature` | no `v1,` signature in the header matches HMAC-SHA256 of `<id>.<timestamp>.<body>` under the secret |
| 405 | `method` | not `POST` |
| 413 | `too-large` | a body over 65,536 bytes |
| 500 | `inbox` | the inbox could not be appended to and synced (`hooks` retries) |

Every 2xx stops `hooks` retrying; every other answer is a failed attempt it retries on its schedule.

## What it can do, and what it cannot

`cancho authority` (checked by `tests/desktop_receiver_test.py`):

- `net_in("127.0.0.1:")`: it listens on loopback and nowhere else (`tcp_listen_on`); the test checks the machine's other address is
  refused. No outbound network.
- `exec("/usr/bin/osascript")`: the only program it can start, with a fixed `on run argv` script. The event's `text` and `title` (the
  JSON body's string fields, when there are) are **arguments** to that script, never part of it, so a title holding quotes, newlines or
  AppleScript is shown as written and runs nothing (tested with such a title against a stand-in that records the argument vector). A
  fixed first argument ends `osascript`'s own options, so a text that starts with `-` is not read as one. Each text is cut to 240 bytes
  on a character boundary. `child_signal`: a notification still running after 10 s is killed.
- the file system without a prefix (the two paths are given at start), the clock, pipes, poll.

One request a connection, one connection at a time: fine for one person's notifications, not a server.

The bound is `"127.0.0.1:"`, not `"127.0.0.1"`: under the 0.1.1 compiler the form without the colon type-checks and traps on every run
at `tcp_listen_on`, although cancho's `docs/native-sockets.md` section 12.3 lists both.
