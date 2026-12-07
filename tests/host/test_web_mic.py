# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2026 pumatrax
import gzip
import http.client
import pathlib
import random
import socket
import struct
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))
import usrp_client
import web_mic
import gen_http_assets


class AudioTest(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.sock = Mock()
        self.audio = web_mic.Audio((5, "13.1.2.3", "12.1.2.3", "radio"), self.sock, lambda: self.now)
        self.pcm = struct.pack("<160h", *range(160))

    def frames(self):
        return [usrp_client.parse(call.args[0]) for call in self.sock.sendto.call_args_list]

    def test_ptt_sends_audio_and_unkeys(self):
        with self.assertRaises(ValueError):
            self.audio.push(self.pcm)
        self.audio.down()
        self.assertEqual(self.sock.sendto.call_count, 0)
        self.audio.push(self.pcm)
        self.audio.up()
        frames = self.frames()
        self.assertEqual([frame[1] for frame in frames], [False, False, True, False])
        self.assertEqual(frames[2][3], list(range(160)))
        self.assertTrue(all(call.args[1] == ("12.1.2.3", usrp_client.RADIO_PORT)
                            for call in self.sock.sendto.call_args_list))
        self.audio.close()
        self.assertEqual(len(self.frames()), 4)

    def test_timeout_and_close_do_not_rekey(self):
        self.audio.down()
        self.audio.push(self.pcm)
        self.now += web_mic.MAX_AUDIO_AGE + 0.01
        self.assertFalse(self.audio.check())
        self.assertFalse(self.frames()[-1][1])
        with self.assertRaises(ValueError):
            self.audio.push(self.pcm)
        self.audio.down()
        self.audio.push(self.pcm)
        self.audio.close()
        self.assertFalse(self.frames()[-1][1])
        self.sock.close.assert_called_once()

    def test_limit_and_invalid_frame(self):
        self.audio.down()
        with self.assertRaises(ValueError):
            self.audio.push(b"short")
        for _ in range(603):
            self.audio.push(self.pcm)
            self.now += 0.299
        with self.assertRaises(ValueError):
            self.audio.push(self.pcm)
        self.assertFalse(self.frames()[-1][1])

    def test_no_audio_times_out_without_transmitting(self):
        self.audio.down()
        self.now += 0.31
        self.assertFalse(self.audio.check())
        self.assertEqual(self.sock.sendto.call_count, 0)

    def test_radio_socket_is_bound_to_discovered_adapter(self):
        sock = Mock()
        with patch.object(web_mic.socket, "socket", return_value=sock):
            web_mic.radio_socket((5, "13.1.2.3", "12.1.2.3", "radio"), socket.SOCK_DGRAM)
        sock.setsockopt.assert_called_once_with(socket.IPPROTO_IP, 31, struct.pack("!I", 5))
        sock.bind.assert_called_once_with(("13.1.2.3", 0))


def frame(op, data):
    mask = b"\x12\x34\x56\x78"
    n = len(data)
    header = bytes([0x80 | op, 0x80 | (n if n < 126 else 126)])
    if n >= 126:
        header += struct.pack("!H", n)
    return header + mask + bytes(x ^ mask[i % 4] for i, x in enumerate(data))


class FrameTest(unittest.TestCase):
    def test_masked_frame_and_partial_timeout(self):
        raw = frame(2, bytes(range(160)) * 2)
        sock = Mock()
        parts = iter([raw[:1], socket.timeout(), raw[1:2], raw[2:4], raw[4:8], raw[8:]])

        def recv(n):
            item = next(parts)
            if isinstance(item, Exception):
                raise item
            self.assertLessEqual(len(item), n)
            return item

        sock.recv.side_effect = recv
        watchdog = Mock()
        self.assertEqual(web_mic.read_frame(sock, watchdog), (2, bytes(range(160)) * 2))
        watchdog.assert_called_once()

    def test_fuzz_rejects_bad_frames(self):
        rng = random.Random(2026)
        for _ in range(2000):
            raw = bytes(rng.randrange(256) for _ in range(rng.randrange(40)))
            sock = Mock()
            sock.recv.side_effect = lambda n: raw[:n]
            try:
                web_mic.read_frame(sock)
            except (ValueError, EOFError):
                pass

    def test_origin_guard(self):
        handler = object.__new__(web_mic.Handler)
        handler.server = Mock(origin="http://127.0.0.1:1234")
        handler.headers = {"Host": "127.0.0.1:1234", "Origin": handler.server.origin}
        self.assertTrue(handler.permitted())
        handler.headers["Origin"] = "https://example.com"
        self.assertFalse(handler.permitted())
        handler.headers = {"Host": "evil.example:1234"}
        self.assertFalse(handler.permitted())
        handler.headers = {"Host": "127.0.0.1:1234", "Sec-Fetch-Site": "cross-site"}
        self.assertFalse(handler.permitted())


class IntegrationTest(unittest.TestCase):
    def test_mock_radio_websocket_and_microphone(self):
        adapter = (1, "13.1.2.3", "12.1.2.3", "radio")
        udp = Mock()
        radio_sockets = []
        radio_threads = []
        page = gen_http_assets.source(str(pathlib.Path(__file__).resolve().parents[2] /
                                          "core" / "net" / "webctl_assets" / "index.html"))

        def fake_radio(_handler):
            helper, radio = socket.socketpair()
            radio_sockets.append(radio)

            def serve():
                request = bytearray()
                while not request.endswith(b"\r\n\r\n"):
                    part = radio.recv(1)
                    if not part:
                        return
                    request.extend(part)
                if request.startswith(b"GET /ws "):
                    radio.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                                  b"Connection: Upgrade\r\n\r\n")
                    while radio.recv(4096):
                        pass
                else:
                    compressed = gzip.compress(page)
                    radio.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Encoding: gzip\r\n"
                                  b"Content-Length: " + str(len(compressed)).encode() + b"\r\n\r\n" + compressed)
                radio.close()

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            radio_threads.append(thread)
            return helper

        with patch.object(web_mic.Handler, "connected_radio", fake_radio), \
             patch.object(web_mic, "radio_socket", return_value=udp):
            server = web_mic.Server(adapter)
            self.addCleanup(server.server_close)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(worker.join, 2)
            self.addCleanup(server.shutdown)

            client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            client.request("GET", "/")
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            body = response.read()
            self.assertEqual(body, page + b'<script src="/web_mic.js"></script>')
            self.assertIsNone(response.getheader("Content-Encoding"))
            client.close()

            def connect(path, origin=None):
                conn = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
                request = (f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{server.server_port}\r\n"
                           f"Origin: {origin or server.origin}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
                conn.sendall(request.encode())
                reply = bytearray()
                while not reply.endswith(b"\r\n\r\n"):
                    reply.extend(conn.recv(1))
                return conn, bytes(reply)

            bad, reply = connect("/mic", "https://example.com")
            self.assertIn(b"403", reply)
            bad.close()
            radio, reply = connect("/ws")
            self.addCleanup(radio.close)
            self.assertIn(b"101", reply)
            deadline = time.monotonic() + 2
            while server.radio_ws is None and time.monotonic() < deadline:
                time.sleep(0.005)
            mic, reply = connect("/mic")
            self.addCleanup(mic.close)
            self.assertIn(b"101", reply)
            second, reply = connect("/mic")
            self.assertIn(b"409", reply)
            second.close()
            mic.sendall(frame(1, b"down") + frame(2, b"\x00" * 320) + frame(1, b"up"))
            deadline = time.monotonic() + 2
            while udp.sendto.call_count < 4 and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertEqual([usrp_client.parse(c.args[0])[1] for c in udp.sendto.call_args_list],
                             [False, False, True, False])
            self.assertTrue(all(c.args[1] == (adapter[2], usrp_client.RADIO_PORT)
                                for c in udp.sendto.call_args_list))
            mic.sendall(frame(1, b"down") + frame(2, b"\x00" * 320))
            deadline = time.monotonic() + 2
            while udp.sendto.call_count < 7 and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertEqual(udp.sendto.call_count, 7)
            radio.close()
            deadline = time.monotonic() + 2
            while udp.sendto.call_count < 8 and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertFalse(usrp_client.parse(udp.sendto.call_args_list[-1].args[0])[1])
            mic.close()
        for sock in radio_sockets:
            sock.close()
        for thread in radio_threads:
            thread.join(2)


if __name__ == "__main__":
    unittest.main()
