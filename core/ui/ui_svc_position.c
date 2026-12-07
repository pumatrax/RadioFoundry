// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// The UI's Position screen over core/position (ui_svc.h): the board GPS or the selected computer fix.
#include "config.h"
#if CONFIG_POSITION
#include "ui_svc.h"
#include "position/position.h"
#include "board.h"
#include "hal_time.h"

#if CONFIG_GPS
// The board GPS, also used by the status strip independently of the selected position source
bool ui_svc_position(ui_position_t *out)
{
	position_gps_t g;
	if (!board_has_gps() || !position_gps(&g, hal_millis())) {
		return false;
	}
	out->computer = false;
	out->fix = g.fix;
	out->sats = g.sats;
	out->lat_e7 = g.lat;
	out->lon_e7 = g.lon;
	out->alt_ok = g.alt_m != POSITION_ALT_NONE;
	out->alt_m = out->alt_ok ? g.alt_m : 0;
	out->mode = g.mode;
	out->in_view = g.in_view;
	out->hdop10 = g.hdop10;
	out->speed_kmh = g.speed_kmh;
	out->course = g.course;
	out->utc_hms = g.utc_hms;
	return true;
}
#endif

bool ui_svc_position_screen(ui_position_t *out)
{
#if CONFIG_POSITION_HOST
	position_fix_t fix;
	position_cfg_t cfg;
	uint8_t src = position_fix(&fix, hal_millis());
	position_get_cfg(&cfg);
	if (src == POSITION_SRC_HOST || cfg.pref == POSITION_HOST) {
		*out = (ui_position_t){ 0 };
		out->computer = true;
		out->fix = src == POSITION_SRC_HOST;
		out->hdop10 = 0xFFFFu;
		out->speed_kmh = 0xFFFFu;
		out->course = 0xFFFFu;
		out->utc_hms = 0xFFFFFFFFu;
		if (out->fix) {
			out->lat_e7 = fix.lat;
			out->lon_e7 = fix.lon;
			out->alt_ok = fix.alt_m != POSITION_ALT_NONE;
			out->alt_m = out->alt_ok ? fix.alt_m : 0;
			out->speed_kmh = fix.speed_kmh;
			out->course = fix.course;
			out->utc_hms = fix.utc_hms;
		}
		return true;
	}
#endif
	return ui_svc_position(out);
}

#if CONFIG_GPS
#if CONFIG_GPS && CONFIG_POSITION && CONFIG_SATELLITE_TLE
bool ui_svc_position_save_gps(void)
{
	return board_has_gps() && position_save_gps(hal_millis());
}
#endif
// The status strip's GPS icon: what the position service was last told, so a change from the debug link counts too
uint8_t ui_svc_gps_power(void)
{
	return !board_has_gps() ? UI_GPS_POWER_NONE : position_gps_enabled() ? UI_GPS_POWER_ON : UI_GPS_POWER_OFF;
}

#if CONFIG_GPS_SKY
bool ui_svc_gps_sat(uint8_t i, ui_gps_sat_t *out)
{
	sky_sat_t k;
	bool used;
	if (!position_gps_sat(i, &k, &used)) {
		return false;
	}
	out->sys = (uint8_t)k.sys;	// SKY_* and UI_GNSS_* share their order
	out->num = (uint8_t)k.num;
	out->elev = k.elev == SKY_ELEV_NONE ? 0xFFu : (uint8_t)k.elev;
	out->snr = (uint8_t)k.snr;
	out->az = k.az2 == SKY_AZ_NONE ? 0xFFFFu : (uint16_t)(k.az2 * 2u);
	out->used = used;
	return true;
}
#endif
#endif
#endif
