#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2026 pumatrax
"""Serve the radio's web controls locally and relay computer microphone audio over USRP."""

import argparse
import base64
import hashlib
import http.client
import select
import socket
import struct
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from position_helper import radio_adapters
from usrp_client import HEADER, RADIO_PORT, SAMPLES, TYPE_VOICE

MIC_SCRIPT = Path(__file__).with_name("web_mic.js")
MAX_AUDIO_AGE = 0.3
MAX_TX_SECONDS = 180
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def radio_socket(adapter, kind):
    index, local, _, _ = adapter
    sock = socket.socket(socket.AF_INET, kind)
    try:
        sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", index))
        sock.bind((local, 0))
        return sock
    except OSError:
        sock.close()
        raise


class Audio:
    def __init__(self, adapter, sock=None, clock=time.monotonic):
        self.sock = sock if sock is not None else radio_socket(adapter, socket.SOCK_DGRAM)
        self.radio = (adapter[2], RADIO_PORT)
        self.clock = clock
        self.seq = 0
        self.armed = False
        self.keyed = False
        self.started = self.last = 0
        self.lock = threading.Lock()

    def down(self):
        with self.lock:
            if self.armed:
                raise ValueError("PTT is already held")
            self.armed = True
            self.started = self.last = self.clock()

    def push(self, pcm):
        if len(pcm) != SAMPLES * 2:
            raise ValueError("Invalid audio frame")
        with self.lock:
            now = self.clock()
            if not self.armed:
                raise ValueError("PTT is not held")
            if now - self.last >= MAX_AUDIO_AGE or now - self.started >= MAX_TX_SECONDS:
                self._up()
                raise ValueError("Microphone audio timed out; release PTT")
            if not self.keyed:
                # Reset the receiver's sequence window before the first audio frame.
                for seq in (0, 32):
                    self.sock.sendto(HEADER.pack(b"USRP", seq, 0, 0, 0, TYPE_VOICE, 0, 0), self.radio)
                self.seq = 33
            packet = HEADER.pack(b"USRP", self.seq & 0xFFFFFFFF, 0, 1, 0, TYPE_VOICE, 0, 0) + pcm
            self.sock.sendto(packet, self.radio)
            self.seq += 1
            self.keyed = True
            self.last = now

    def _up(self):
        self.armed = False
        if self.keyed:
            self.keyed = False
            packet = HEADER.pack(b"USRP", self.seq & 0xFFFFFFFF, 0, 0, 0, TYPE_VOICE, 0, 0)
            self.seq += 1
            self.sock.sendto(packet, self.radio)

    def up(self):
        with self.lock:
            self._up()

    def check(self):
        with self.lock:
            now = self.clock()
            if self.armed and (now - self.last >= MAX_AUDIO_AGE or now - self.started >= MAX_TX_SECONDS):
                self._up()
                return False
            return True

    def close(self):
        try:
            self.up()
        finally:
            self.sock.close()


def read_exact(sock, count, on_timeout=None):
    data = bytearray()
    while len(data) < count:
        try:
            part = sock.recv(count - len(data))
        except socket.timeout:
            if on_timeout is None:
                raise
            on_timeout()
            continue
        if not part:
            raise EOFError("Browser disconnected")
        data.extend(part)
    return bytes(data)


def read_frame(sock, on_timeout=None):
    first, second = read_exact(sock, 2, on_timeout)
    if first & 0x70 or not first & 0x80 or not second & 0x80:
        raise ValueError("Invalid WebSocket frame")
    op = first & 15
    n = second & 127
    if n == 126:
        n = struct.unpack("!H", read_exact(sock, 2, on_timeout))[0]
    elif n == 127:
        raise ValueError("WebSocket frame too large")
    if n > SAMPLES * 2 or (op >= 8 and n > 125):
        raise ValueError("WebSocket frame too large")
    mask = read_exact(sock, 4, on_timeout)
    data = read_exact(sock, n, on_timeout)
    return op, bytes(v ^ mask[i % 4] for i, v in enumerate(data))


def send_frame(sock, opcode, data=b""):
    if len(data) > 125:
        raise ValueError("WebSocket response too large")
    sock.sendall(bytes((0x80 | opcode, len(data))) + data)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, adapter):
        super().__init__(("127.0.0.1", 0), Handler)
        self.adapter = adapter
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.guard = threading.Lock()
        self.mic = None
        self.radio_ws = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(fmt % args, file=sys.stderr)

    def permitted(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        site = self.headers.get("Sec-Fetch-Site")
        return (host == self.server.origin[7:] and (origin is None or origin == self.server.origin)
                and site in (None, "same-origin", "none"))

    def do_GET(self):
        if not self.permitted():
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        if path == "/mic":
            self.mic()
        elif path == "/ws":
            self.radio_websocket()
        elif path in ("/", "/keys.json", "/radio.svg", "/mic.svg", "/status", "/api/screen.bmp"):
            self.proxy_http()
        elif path == "/web_mic.js":
            data = MIC_SCRIPT.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_error(404)

    def connected_radio(self):
        sock = radio_socket(self.server.adapter, socket.SOCK_STREAM)
        try:
            sock.settimeout(5)
            sock.connect((self.server.adapter[2], 80))
            return sock
        except OSError:
            sock.close()
            raise

    def proxy_http(self):
        conn = http.client.HTTPConnection(self.server.adapter[2], timeout=5)
        try:
            conn.sock = self.connected_radio()
            conn.request("GET", self.path, headers={"Host": self.server.adapter[2], "Connection": "close"})
            response = conn.getresponse()
            body = response.read()
            content_type = response.getheader("Content-Type", "application/octet-stream")
            encoding = response.getheader("Content-Encoding")
            if urlsplit(self.path).path == "/" and response.status == 200:
                if encoding == "gzip":
                    import gzip
                    body = gzip.decompress(body)
                    encoding = None
                if b"function press(" not in body or b"function release(" not in body:
                    raise ValueError("Radio page is not compatible with this helper")
                body += b'<script src="/web_mic.js"></script>'
            self.send_response(response.status)
            self.send_header("Content-Type", content_type)
            if encoding:
                self.send_header("Content-Encoding", encoding)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            self.send_error(502, str(exc))
        finally:
            conn.close()

    def radio_websocket(self):
        if self.headers.get("Origin") != self.server.origin:
            self.send_error(403)
            return
        key = self.headers.get("Sec-WebSocket-Key", "")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            self.send_error(400)
            return
        radio = None
        active = False
        try:
            radio = self.connected_radio()
            req = (f"GET /ws HTTP/1.1\r\nHost: {self.server.adapter[2]}\r\n"
                   f"Origin: {self.server.origin}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
            radio.sendall(req.encode("ascii"))
            header = bytearray()
            while not header.endswith(b"\r\n\r\n") and len(header) < 4096:
                header.extend(read_exact(radio, 1))
            if not header.startswith(b"HTTP/1.1 101 "):
                raise ConnectionError("Radio refused web control; close other radio pages")
            self.connection.sendall(header)
            self.close_connection = True
            with self.server.guard:
                self.server.radio_ws = self
                active = True
            radio.settimeout(1)
            self.connection.settimeout(1)
            while True:
                ready, _, _ = select.select([radio, self.connection], [], [], 1)
                for src in ready:
                    data = src.recv(4096)
                    if not data:
                        return
                    (self.connection if src is radio else radio).sendall(data)
        except (OSError, EOFError, ValueError) as exc:
            print(f"Radio web connection: {exc}", file=sys.stderr)
        finally:
            with self.server.guard:
                if active and self.server.radio_ws is self:
                    self.server.radio_ws = None
                if active and self.server.mic is not None:
                    self.server.mic.up()
            if radio is not None:
                radio.close()
            self.close_connection = True

    def mic(self):
        if self.headers.get("Origin") != self.server.origin or self.headers.get("Upgrade", "").lower() != "websocket":
            self.send_error(403)
            return
        key = self.headers.get("Sec-WebSocket-Key", "")
        try:
            if len(base64.b64decode(key, validate=True)) != 16:
                raise ValueError("Invalid WebSocket key")
        except (ValueError, TypeError):
            self.send_error(400)
            return
        with self.server.guard:
            if not self.server.radio_ws or self.server.mic is not None:
                self.send_error(409, "Radio page not connected or microphone already in use")
                return
            try:
                audio = Audio(self.server.adapter)
            except OSError as exc:
                self.send_error(500, str(exc))
                return
            self.server.mic = audio
        try:
            accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
            self.send_response(101, "Switching Protocols")
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", accept)
            self.end_headers()
            self.connection.settimeout(0.1)

            def watchdog():
                with self.server.guard:
                    if self.server.radio_ws is None:
                        raise ValueError("Radio page disconnected")
                    if not audio.check():
                        raise ValueError("Microphone audio timed out; release PTT")

            while True:
                op, data = read_frame(self.connection, watchdog)
                if op == 8:
                    break
                with self.server.guard:
                    if self.server.radio_ws is None:
                        raise ValueError("Radio page disconnected")
                    if op == 9:
                        send_frame(self.connection, 10, data)
                    elif op == 1 and data == b"down":
                        audio.down()
                    elif op == 1 and data == b"up":
                        audio.up()
                    elif op == 2:
                        audio.push(data)
                    else:
                        raise ValueError("Invalid microphone message")
        except (OSError, EOFError, ValueError) as exc:
            print(f"Microphone stopped: {exc}", file=sys.stderr)
            try:
                send_frame(self.connection, 1, str(exc).encode("utf-8")[:125])
            except OSError:
                pass
        finally:
            try:
                audio.close()
            finally:
                with self.server.guard:
                    self.server.mic = None
                self.close_connection = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", type=int, help="USB radio adapter interface index")
    args = parser.parse_args()
    try:
        adapters = radio_adapters()
        if args.adapter is not None:
            adapters = [a for a in adapters if a[0] == args.adapter]
        if len(adapters) != 1:
            for index, local, server, name in adapters:
                print(f"{index}: {name} ({local}, radio {server})")
            parser.error("Connect one radio in USB network mode, or select an adapter with --adapter INDEX")
        with Server(adapters[0]) as server:
            print(f"Radio page: {server.origin}/")
            print("Keep this window open. Press Ctrl+C to stop.")
            webbrowser.open(server.origin + "/")
            server.serve_forever()
    except (OSError, ValueError) as exc:
        print(f"Web microphone helper: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
