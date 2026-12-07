#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2026 pumatrax
"""Windows USB-network position and UTC helper."""

import datetime
import ipaddress
import json
import math
import queue
import socket
import struct
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from aprs_gate import CMD_SETHW, TAG_NMEA, kiss_encode, nmea_ok
from rfoundry_gps import nmea, nmea_coord


def sentence(body):
    return nmea(body).rstrip("\r\n")


def coordinate(value, latitude):
    limit = 90 if latitude else 180
    value = float(value)
    if not math.isfinite(value) or abs(value) > limit:
        raise ValueError(f"{'Latitude' if latitude else 'Longitude'} is out of range")
    width = 2 if latitude else 3
    return nmea_coord(value, width, "N" if latitude else "E", "S" if latitude else "W")


def fixed_fields(lat, lon, alt):
    lat_s, ns = coordinate(lat, True)
    lon_s, ew = coordinate(lon, False)
    altitude = int(alt)
    if not -32767 <= altitude <= 32767:
        raise ValueError("Altitude must be between -32767 and 32767 meters")
    return lat_s, ns, lon_s, ew, altitude


def rmc(now, coords):
    stamp = now.strftime("%H%M%S")
    date = now.strftime("%d%m%y")
    if coords is None:
        return sentence(f"GPRMC,{stamp},V,,,,,,,{date},,,N")
    lat, ns, lon, ew = coords[:4]
    return sentence(f"GPRMC,{stamp},A,{lat},{ns},{lon},{ew},0.0,0.0,{date},,,A")


def gga(now, coords):
    lat, ns, lon, ew, alt = coords
    return sentence(f"GPGGA,{now:%H%M%S},{lat},{ns},{lon},{ew},1,08,1.0,{alt},M,0.0,M,,")


def gps_gga(line):
    """Return a checked GGA and its coordinates, or None for other sentences."""
    line = line.strip()
    if len(line) > 82 or len(line) < 10 or line.count("*") != 1 or len(line.rsplit("*", 1)[1]) != 2:
        return None
    if not nmea_ok(line):
        return None
    fields = line[1:line.index("*")].split(",")
    if len(fields) < 10 or len(fields[0]) != 5 or fields[0][2:] != "GGA":
        return None
    if fields[6] not in tuple("12345678"):
        return line, None
    try:
        for value, hemi, width, limit, directions in (
            (fields[2], fields[3], 2, 90, ("N", "S")),
            (fields[4], fields[5], 3, 180, ("E", "W")),
        ):
            if hemi not in directions or len(value) < width + 2:
                return None
            degrees = int(value[:width])
            minutes = float(value[width:])
            if not math.isfinite(minutes) or minutes < 0 or minutes >= 60 or degrees > limit or (
                degrees == limit and minutes != 0
            ):
                return None
    except ValueError:
        return None
    return line, (fields[2], fields[3], fields[4], fields[5])


def decimal_degrees(value, hemi, width):
    degrees = int(value[:width]) + float(value[width:]) / 60
    return -degrees if hemi in ("S", "W") else degrees


def gga_problem(text):
    """Why a received GGA line was not used, or None for other sentences."""
    text = text.strip()
    if len(text) < 6 or not text.startswith("$") or text[3:6] != "GGA":
        return None
    if gps_gga(text) is None:
        return f"GGA rejected (bad checksum or coordinates): {text[:60]}"
    if gps_gga(text)[1] is None:
        return "GGA received, but the receiver reports no satellite fix yet"
    return None


def describe_input(raw_bytes, last, gga_note=None):
    """What the GPS port has produced, for the status line while no GGA fix has arrived."""
    if not raw_bytes:
        return "No data from the GPS port: check the COM port, cable and baud rate"
    if last is None:
        return f"Receiving {raw_bytes} bytes but no NMEA text: check the GPS baud rate"
    if gga_note:
        return gga_note
    return f"Receiving {last}, but no GGA yet; sending PC UTC"


def radio_adapters():
    # Only the DHCP server of the identified USB radio adapter is eligible. Other 12.x addresses can transmit over RF.
    script = r"""
$ErrorActionPreference = 'Stop'
@(
  Get-CimInstance Win32_NetworkAdapterConfiguration -Filter 'IPEnabled = TRUE' | ForEach-Object {
    $a = Get-CimInstance Win32_NetworkAdapter -Filter ("InterfaceIndex = " + $_.InterfaceIndex)
    if ($_.DHCPEnabled -and $a.PNPDeviceID -match '^USB\\VID_1FC9&PID_0096') {
      [pscustomobject]@{index=$_.InterfaceIndex; name=$a.Name; dhcp=$_.DHCPServer; addresses=@($_.IPAddress)}
    }
  }
) | ConvertTo-Json -Compress -Depth 4
"""
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, check=True, timeout=15,
    )
    data = json.loads(proc.stdout or "[]")
    if isinstance(data, dict):
        data = [data]
    adapters = []
    for item in data:
        if not item.get("dhcp"):
            continue
        server = ipaddress.ip_address(item["dhcp"])
        if server.version != 4:
            continue
        for address in item.get("addresses", []):
            local = ipaddress.ip_address(address)
            if local.version == 4:
                adapters.append((int(item["index"]), str(local), str(server), item["name"]))
                break
    return adapters


class Helper:
    def __init__(self, adapter, mode, coords, port, baud, events):
        self.adapter, self.mode, self.coords = adapter, mode, coords
        self.port, self.baud, self.events = port, baud, events
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def run(self):
        serial_port = None
        try:
            index, local, server, _ = self.adapter
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", index))  # Windows IP_UNICAST_IF
                sock.bind((local, 0))
                if self.mode == "GPS":
                    import serial
                    serial_port = serial.Serial(self.port, self.baud, timeout=0.2)
                latest, latest_at, next_send = None, 0.0, 0.0
                raw_bytes, last_sentence, gga_note = 0, None, None
                while not self.stop_event.is_set():
                    if serial_port is not None:
                        raw = serial_port.readline(256)
                        if raw:
                            raw_bytes += len(raw)
                            text = raw.decode("ascii", "replace").strip()
                            if text.startswith("$") and len(text) >= 6 and text[1:6].isalpha():
                                last_sentence = text[:6]
                            result = gps_gga(text)
                            gga_note = gga_problem(text) or gga_note
                            if result is not None:
                                line, latest = result
                                latest_at = time.monotonic()
                                sock.sendto(kiss_encode(CMD_SETHW, bytes([TAG_NMEA]) + line.encode("ascii")),
                                            (server, 3334))
                                if latest:
                                    self.events.put("POS:%.6f,%.6f" % (
                                        decimal_degrees(latest[0], latest[1], 2),
                                        decimal_degrees(latest[2], latest[3], 3)))
                    now = time.monotonic()
                    if now >= next_send:
                        utc = datetime.datetime.now(datetime.timezone.utc)
                        coords = self.coords if self.mode == "Fixed" else latest if now - latest_at < 5 else None
                        lines = [rmc(utc, coords)]
                        if self.mode == "Fixed":
                            lines.insert(0, gga(utc, coords))
                        for line in lines:
                            sock.sendto(kiss_encode(CMD_SETHW, bytes([TAG_NMEA]) + line.encode("ascii")),
                                        (server, 3334))
                        self.events.put("Sent to USB adapter; delivery not confirmed" if coords else
                                        describe_input(raw_bytes, last_sentence, gga_note) if serial_port is not None else
                                        "Waiting for a valid GPS GGA fix; sending PC UTC")
                        next_send = now + 1
                    if serial_port is None:
                        self.stop_event.wait(0.1)
        except (OSError, ValueError, ImportError) as exc:
            self.events.put(f"ERROR: {exc}")
        finally:
            if serial_port is not None:
                serial_port.close()
            self.events.put("Stopped")


class App:
    def __init__(self, root):
        self.root, self.helper, self.adapters = root, None, []
        self.events = queue.Queue()
        root.title("RadioFoundry position and UTC")
        frame = ttk.Frame(root, padding=12)
        frame.grid(sticky="nsew")
        self.adapter = ttk.Combobox(frame, state="readonly", width=48)
        self.mode = ttk.Combobox(frame, state="readonly", values=("Fixed", "GPS"), width=12)
        self.mode.set("Fixed")
        self.lat, self.lon, self.alt = tk.StringVar(), tk.StringVar(), tk.StringVar(value="0")
        self.port, self.baud = tk.StringVar(), tk.StringVar(value="9600")
        self.status = tk.StringVar(value="Select the radio's USB network adapter.")
        widgets = [
            ("Radio adapter", self.adapter),
            ("Source", self.mode),
            ("Latitude (degrees)", ttk.Entry(frame, textvariable=self.lat)),
            ("Longitude (degrees)", ttk.Entry(frame, textvariable=self.lon)),
            ("Altitude (meters)", ttk.Entry(frame, textvariable=self.alt)),
            ("GPS COM port", ttk.Entry(frame, textvariable=self.port)),
            ("GPS baud", ttk.Entry(frame, textvariable=self.baud)),
        ]
        for row, (label, widget) in enumerate(widgets):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            widget.grid(row=row, column=1, sticky="ew", pady=3)
        ttk.Button(frame, text="Refresh adapters", command=self.refresh).grid(row=0, column=2, padx=4)
        self.start_button = ttk.Button(frame, text="Start", command=self.start)
        self.start_button.grid(row=7, column=0)
        ttk.Button(frame, text="Stop", command=self.stop).grid(row=7, column=1, sticky="w")
        ttk.Label(frame, textvariable=self.status, wraplength=500).grid(row=8, column=0, columnspan=3, sticky="w")
        self.refresh()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(250, self.poll)

    def refresh(self):
        try:
            self.adapters = radio_adapters()
            self.adapter["values"] = [f"{name} ({local}; radio {server})" for _, local, server, name in self.adapters]
            if self.adapters:
                self.adapter.current(0)
            else:
                self.adapter.set("")
                self.status.set("No DHCP-enabled RadioFoundry USB network adapter found.")
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            messagebox.showerror("Adapter discovery failed", str(exc))

    def start(self):
        try:
            selected = self.adapter.current()
            if selected < 0 or selected >= len(self.adapters):
                raise ValueError("Select the radio's USB network adapter")
            mode = self.mode.get()
            coords = fixed_fields(self.lat.get(), self.lon.get(), self.alt.get()) if mode == "Fixed" else None
            baud = int(self.baud.get()) if mode == "GPS" else 9600
            if mode == "GPS" and (not self.port.get().strip() or baud <= 0):
                raise ValueError("Enter a GPS COM port and a positive baud rate")
            self.helper = Helper(self.adapters[selected], mode, coords, self.port.get().strip(), baud, self.events)
            self.start_button.state(["disabled"])
            self.helper.start()
        except ValueError as exc:
            messagebox.showerror("Invalid settings", str(exc))

    def stop(self):
        if self.helper:
            self.helper.stop()

    def poll(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event.startswith("POS:"):
                self.lat.set(event[4:].split(",")[0])
                self.lon.set(event[4:].split(",")[1])
                continue
            self.status.set(event)
            if event.startswith("ERROR:"):
                messagebox.showerror("Position helper", event[7:])
            if event == "Stopped":
                self.helper = None
                self.start_button.state(["!disabled"])
        self.root.after(250, self.poll)

    def close(self):
        self.stop()
        self.root.destroy()


if __name__ == "__main__":
    App(tk.Tk()).root.mainloop()
