#!/usr/bin/env python3
"""
Local SMTP sink for e-mail checks (stdlib only; docs/development.md).

Listens on 127.0.0.1 only (a non-loopback --host is refused), accepts every message without authentication or
encryption and stores each as ``<n>.eml`` in the given directory; nothing is relayed anywhere. The chosen port is
printed as ``PORT <n>`` on the first line and written to ``<directory>/port``.

    python3 tools/lab/smtp_sink.py --dir DIR [--port N]      # port 0 (default): a free port

Stop it with SIGTERM or Ctrl-C. Only for isolated test instances: it keeps every message it receives.
"""

import argparse
import ipaddress
import os
import signal
import socketserver
import sys
import threading
from pathlib import Path


class Handler(socketserver.StreamRequestHandler):
    def reply(self, text):
        self.wfile.write(text.encode("ascii") + b"\r\n")
        self.wfile.flush()

    def handle(self):
        self.reply("220 nbp-smtp-sink ready")
        sender, recipients = "", []
        while True:
            line = self.rfile.readline(4096)
            if not line:
                return
            text = line.decode("utf-8", "replace").strip()
            verb = text.upper()
            if verb.startswith(("EHLO", "HELO")):
                self.reply("250 nbp-smtp-sink")
            elif verb.startswith("MAIL FROM"):
                sender, recipients = text[9:].lstrip(": "), []
                self.reply("250 ok")
            elif verb.startswith("RCPT TO"):
                recipients.append(text[7:].lstrip(": "))
                self.reply("250 ok")
            elif verb == "DATA":
                self.reply("354 end with <CRLF>.<CRLF>")
                self.store(sender, recipients, self.read_data())
                sender, recipients = "", []
                self.reply("250 stored")
            elif verb in ("RSET", "NOOP"):
                sender, recipients = "", []
                self.reply("250 ok")
            elif verb == "QUIT":
                self.reply("221 bye")
                return
            else:  # no STARTTLS, no AUTH: the client must send in clear to the loopback sink
                self.reply("502 not implemented")

    def read_data(self):
        lines = []
        while True:
            line = self.rfile.readline(1 << 20)
            if not line or line in (b".\r\n", b".\n"):
                return b"".join(lines)
            lines.append(line[1:] if line.startswith(b"..") else line)

    def store(self, sender, recipients, data):
        server = self.server
        with server.lock:
            server.count += 1
            number = server.count
        envelope = f"X-Sink-Envelope-From: {sender}\r\nX-Sink-Envelope-To: {', '.join(recipients)}\r\n".encode()
        path = server.directory / f"{number:04d}.eml"
        path.write_bytes(envelope + data)


class Sink(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    try:
        loopback = ipaddress.ip_address(args.host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        sys.exit(f"smtp_sink: refusing non-loopback host {args.host!r}")
    args.dir.mkdir(parents=True, exist_ok=True)
    for old in args.dir.glob("*.eml"):
        old.unlink()
    server = Sink((args.host, args.port), Handler)
    server.directory, server.count, server.lock = args.dir, 0, threading.Lock()
    port = server.server_address[1]
    (args.dir / "port.tmp").write_text(str(port), "utf-8")
    os.replace(args.dir / "port.tmp", args.dir / "port")
    print(f"PORT {port}", flush=True)

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
