// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Copyright (c) 2026 pumatrax
// NMEA two-digit UTC dates use 1980-2079.
#ifndef RFOUNDRY_POSITION_UTC_H
#define RFOUNDRY_POSITION_UTC_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

static inline bool utc_leap(uint32_t y)
{
	return y % 4u == 0u && (y % 100u != 0u || y % 400u == 0u);
}

static inline uint32_t utc_month_days(uint32_t y, uint32_t m)
{
	static const uint8_t days[] = { 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31 };
	return days[m - 1u] + (m == 2u && utc_leap(y) ? 1u : 0u);
}

static inline bool utc_from_fields(uint32_t date, uint32_t time, int64_t *seconds)
{
	if (seconds == NULL || date > 999999u || time > 999999u) return false;
	uint32_t d = date / 10000u, m = date / 100u % 100u, y = date % 100u;
	y += y >= 80u ? 1900u : 2000u;
	uint32_t h = time / 10000u, min = time / 100u % 100u, sec = time % 100u;
	if (m < 1u || m > 12u || d < 1u || d > utc_month_days(y, m) || h > 23u || min > 59u || sec > 59u)
		return false;
	int64_t days = 0;
	for (uint32_t i = 1970u; i < y; i++) days += utc_leap(i) ? 366 : 365;
	for (uint32_t i = 1u; i < m; i++) days += utc_month_days(y, i);
	*seconds = (days + d - 1u) * 86400 + h * 3600u + min * 60u + sec;
	return true;
}

static inline bool utc_to_fields(int64_t seconds, uint32_t *date, uint32_t *time)
{
	if (seconds < 0 || date == NULL || time == NULL) return false;
	int64_t days = seconds / 86400;
	uint32_t rem = (uint32_t)(seconds % 86400);
	uint32_t y = 1970u;
	while (y <= 2079u && days >= (utc_leap(y) ? 366 : 365)) {
		days -= utc_leap(y) ? 366 : 365;
		y++;
	}
	if (y < 1980u || y > 2079u) return false;
	uint32_t m = 1u;
	while (days >= utc_month_days(y, m)) {
		days -= utc_month_days(y, m);
		m++;
	}
	*date = (uint32_t)(days + 1) * 10000u + m * 100u + y % 100u;
	*time = (rem / 3600u) * 10000u + (rem / 60u % 60u) * 100u + rem % 60u;
	return true;
}

#endif
