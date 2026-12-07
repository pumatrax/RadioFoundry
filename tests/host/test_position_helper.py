# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2026 pumatrax
import datetime
import json
import pathlib
import queue
import random
import subprocess
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))
import aprs_gate
import position_helper as helper


class PositionHelperTest(unittest.TestCase):
    def test_fixed_position_and_utc(self):
        coords = helper.fixed_fields("40.5881", "-74.1582", "15")
        self.assertEqual(coords, ("4035.28600", "N", "07409.49200", "W", 15))
        now = datetime.datetime(2026, 12, 6, 17, 41, 38, tzinfo=datetime.timezone.utc)
        for line in (helper.gga(now, coords), helper.rmc(now, coords), helper.rmc(now, None)):
            self.assertTrue(aprs_gate.nmea_ok(line))
        self.assertIn(",061226,", helper.rmc(now, coords))
        self.assertIn(",V,,,,,,,061226,", helper.rmc(now, None))
        self.assertEqual(helper.coordinate(89.999999999, True), ("9000.00000", "N"))
        for lat, lon, alt in [("nan", "0", "0"), ("91", "0", "0"), ("0", "181", "0"), ("0", "0", "32768")]:
            with self.assertRaises(ValueError):
                helper.fixed_fields(lat, lon, alt)

    def test_gps_gga_checks_and_no_fix(self):
        line = helper.sentence("GNGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,")
        self.assertEqual(helper.gps_gga(line)[1], ("4807.038", "N", "01131.000", "E"))
        void = helper.sentence("GNGGA,123519,,,,,0,00,99.9,,M,,M,,")
        self.assertEqual(helper.gps_gga(void), (void, None))
        self.assertIsNone(helper.gps_gga(line[:-2] + "00"))
        self.assertIsNone(helper.gps_gga(helper.sentence("GNGGA,123519,4899.000,N,01131.000,E,1,08,0.9,1,M,0,M,,")))

    def test_gps_status_and_decimal_degrees(self):
        self.assertAlmostEqual(helper.decimal_degrees("4807.038", "N", 2), 48.1173)
        self.assertAlmostEqual(helper.decimal_degrees("07409.492", "W", 3), -74.158200, places=5)
        self.assertIn("No data", helper.describe_input(0, None))
        self.assertIn("baud", helper.describe_input(40, None))
        self.assertIn("GPS", helper.describe_input(40, "$GNRMC", "GPS note"))
        void = helper.sentence("GPGGA,123519,,,,,0,00,99.9,,M,,M,,")
        self.assertIn("no satellite fix", helper.gga_problem(void))
        self.assertIn("rejected", helper.gga_problem(void[:-2] + "00"))
        self.assertIsNone(helper.gga_problem("$GPGSV,1,1,00*79"))

    def test_gps_input_fuzz(self):
        rng = random.Random(2026)
        alphabet = "$*,.0123456789GNSEWabc"
        for _ in range(2000):
            helper.gps_gga("".join(rng.choice(alphabet) for _ in range(rng.randrange(100))))

    @patch("position_helper.subprocess.run")
    def test_adapter_discovery_requires_dhcp(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps([
            {"index": 4, "name": "Radio", "dhcp": "12.1.2.3", "addresses": ["fe80::1", "13.1.2.3"]},
            {"index": 5, "name": "No DHCP", "dhcp": None, "addresses": ["13.1.2.4"]},
        ]), "")
        self.assertEqual(helper.radio_adapters(), [(4, "13.1.2.3", "12.1.2.3", "Radio")])

    @patch("position_helper.socket.socket")
    def test_udp_sends_only_to_discovered_dhcp_server(self, socket_factory):
        events = queue.Queue()
        worker = helper.Helper((4, "13.1.2.3", "12.1.2.3", "Radio"), "Fixed",
                               helper.fixed_fields("40", "-74", "15"), "", 9600, events)
        sock = socket_factory.return_value.__enter__.return_value
        sent = []

        def send(data, address):
            sent.append((data, address))
            if len(sent) == 2:
                worker.stop()

        sock.sendto.side_effect = send
        worker.run()
        sock.bind.assert_called_once_with(("13.1.2.3", 0))
        self.assertEqual([x[1] for x in sent], [("12.1.2.3", 3334)] * 2)
        decoder = aprs_gate.KissDecoder()
        frames = [decoder.feed(data)[0] for data, _ in sent]
        self.assertEqual([frame[0] for frame in frames], [aprs_gate.CMD_SETHW] * 2)
        self.assertTrue(all(frame[1].startswith(b"N$GP") for frame in frames))

    @patch("position_helper.socket.socket")
    def test_serial_gps_sends_gga_and_pc_time(self, socket_factory):
        events = queue.Queue()
        worker = helper.Helper((4, "13.1.2.3", "12.1.2.3", "Radio"), "GPS", None, "COM9", 9600, events)
        sock = socket_factory.return_value.__enter__.return_value
        line = helper.sentence("GNGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,")
        serial_port = unittest.mock.Mock()
        serial_port.readline.return_value = (line + "\r\n").encode("ascii")
        frames = []

        def send(data, address):
            frames.extend(aprs_gate.KissDecoder().feed(data))
            if len(frames) == 2:
                worker.stop()

        sock.sendto.side_effect = send
        with patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=lambda *a, **k: serial_port)}):
            worker.run()
        self.assertIn(b"GNGGA", frames[0][1])
        self.assertIn(b"GPRMC", frames[1][1])
        self.assertIn(b"4807.038,N,01131.000,E", frames[1][1])
        serial_port.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
