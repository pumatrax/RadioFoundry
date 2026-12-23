# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
# Copyright (c) 2026 pumatrax
"""Satellite tracking observability through the debug-link core view."""
import time
import datetime

import pytest

import struct

from rfoundry_hil import LONG, as_int, skip
from rfoundry_debug import DebugLinkError
from satellite_tle import OP_INFO, SATELLITE_COMMAND
from test_task_stacks import HEAP_MIN_FREE, tasks_section


def installed_tle_count(radio):
    """TLEs in the radio's store, from the satellite INFO command; None if the store can't be read."""
    try:
        _, reply = radio.link.request(SATELLITE_COMMAND, bytes([OP_INFO]))
    except DebugLinkError:
        return None
    if len(reply) != 5:
        return None
    return struct.unpack("<BHH", reply)[2]


@pytest.mark.feature(
    "satellite_tle",
    optional=True,
    owner="turn GPS off and leave the radio idle; this test sets its clock from the computer",
)
def test_satellite_clock_runs_after_host_sync(radio):
    view = radio.view(["aprs", "aprs_set"])
    if "pos.utc_valid" not in view or view.get("pos.host_built") != "1":
        skip("not_built", "satellite clock or host position input not built")
    if view.get("pos.gps_on") == "1":
        skip("state", "turn the board GPS off before setting UTC from the host")
    now = datetime.datetime.now(datetime.timezone.utc)
    radio.link.aprs_nmea(f"$GPRMC,{now:%H%M%S},V,,,,,,,{now:%d%m%y},,,N")
    time.sleep(2)
    view = radio.view(["aprs"])
    assert view.get("pos.utc_valid") == "1", view
    clock = datetime.datetime.strptime(view["pos.utc_date"] + view["pos.utc_time"], "%d%m%y%H%M%S")
    delta = (clock.replace(tzinfo=datetime.timezone.utc) - now).total_seconds()
    assert 1 <= delta <= 10, view


@pytest.mark.feature(
    "rtc",
    optional=True,
    owner="turn GPS off and stop other host position senders; this test sets UTC and restarts the radio",
)
@pytest.mark.reboot
def test_rtc_survives_restart(radio):
    view = radio.view(["aprs", "aprs_set"])
    if "pos.rtc" not in view or view.get("pos.host_built") != "1":
        skip("not_built", "RTC or host position input not built")
    if view.get("pos.gps_on") == "1":
        skip("state", "turn the board GPS off before testing RTC")
    now = datetime.datetime.now(datetime.timezone.utc)
    radio.link.aprs_nmea(f"$GPRMC,{now:%H%M%S},V,,,,,,,{now:%d%m%y},,,N")
    time.sleep(1)
    radio.wait_for(lambda v: v.get("pos.rtc") == "ready", timeout=10, sections=("aprs_set",),
                   what="RTC synchronization")
    radio.link.reboot(0, radio.link.chip()["token"])
    radio.link.close()
    time.sleep(2)
    radio.reconnect(20)
    view = radio.view(["aprs", "aprs_set"])
    assert view.get("pos.gps_on") != "1", view
    assert view.get("pos.rtc") == "ready" and view.get("pos.utc_valid") == "1", view
    clock = datetime.datetime.strptime(view["pos.utc_date"] + view["pos.utc_time"], "%d%m%y%H%M%S")
    difference = (clock.replace(tzinfo=datetime.timezone.utc) - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
    assert abs(difference) <= 10, (difference, view)


@pytest.mark.feature(
    "satellite_tle",
    optional=True,
    owner="load a current TLE, provide position and UTC, then start tracking on Tools > Satellite",
)
def test_satellite_tracking_view(radio):
    view = radio.view(["core"])
    if "satellite.tracking" not in view:
        skip("not_built", "firmware without CONFIG_SATELLITE_TLE")
    if as_int(view["satellite.tracking"]) != 1:
        skip("state", "start satellite tracking with a valid TLE, position and UTC")
    assert 0 <= as_int(view["satellite.index"]) < 10, view
    assert as_int(view["satellite.status"]) in (1, 2, 3), view


@pytest.mark.feature(
    "satellite_tle",
    optional=True,
    owner="load a current TLE, provide position and UTC, then start tracking on Tools > Satellite",
)
def test_satellite_tracking_heap(radio):
    view = radio.view(["core"])
    if "satellite.tracking" not in view:
        skip("not_built", "firmware without CONFIG_SATELLITE_TLE")
    if as_int(view["satellite.tracking"]) != 1:
        skip("state", "start satellite tracking with a valid TLE, position and UTC")
    tasks = tasks_section(radio)
    if tasks is None or tasks.get("tasks.built") == "0" or "tasks.heap_min_free" not in tasks:
        skip("not_built", "firmware without task heap reporting")
    least = as_int(tasks["tasks.heap_min_free"])
    assert least >= HEAP_MIN_FREE, f"RTOS heap down to {least} bytes free (want {HEAP_MIN_FREE})"


@pytest.mark.feature(
    "satellite_tle",
    optional=True,
    owner="load current TLEs and profiles, provide position and UTC, and leave the radio idle on Home",
)
def test_satellite_exit_restores_channel(radio):
    radio.ensure_awake()
    radio.unlock()
    if "SATELLITE_TLE" not in radio.features():
        skip("not_built", "firmware without CONFIG_SATELLITE_TLE")
    if radio.screen() != "home":
        skip("state", "leave the radio on Home before the test")
    before = radio.view(["core", "channel"])
    if before.get("state") != "idle" or before.get("satellite.tracking") != "0":
        skip("state", "the radio must be idle and not tracking")
    keys = ("vfo", "vfo_index", "zone_index", "zone_pos", "channel_number", "channel_name",
            "mode", "rx_hz", "tx_hz", "ch.bw", "ch.rx_tone", "ch.tx_tone")
    # An empty store never yields a pass, so the focus wait below would only run out its 120 s. Loading TLEs
    # is the owner's step (tools/satellite_tle.py sync): a TLE file in the tree would expire and could not
    # be written to the radio's flash from a test.
    if installed_tle_count(radio) == 0:
        skip("state", "no TLEs in the radio's store: load them with tools/satellite_tle.py sync")
    try:
        for key in ("ok", "6", "9"):
            radio.press(key)
        radio.wait_for(lambda v: v.get("ui.screen") == "satellite-passes", sections=("link",),
                       what="satellite pass list")
        end = time.monotonic() + 120
        while time.monotonic() < end:
            if as_int(radio.view(["link"]).get("ui.focus"), 0) > 0:
                break
            time.sleep(0.5)
        else:
            skip("state", "no predicted satellite pass is available")
        radio.press("ok")
        radio.wait_for(lambda v: v.get("ui.screen") == "satellite", sections=("link",),
                       what="satellite detail")
        radio.wait_for(lambda v: v.get("satellite.tracking") == "1", what="satellite tracking")
        radio.press("back", LONG)
        after = radio.wait_for(lambda v: v.get("satellite.tracking") == "0" and
                               all(v.get(k) == before.get(k) for k in keys),
                               sections=("core", "channel"), what="restored channel or VFO")
        assert all(after.get(k) == before.get(k) for k in keys), after
    finally:
        radio.go_home()     # not a held Back: on Home that locks the keys on a board with lock_on_back
