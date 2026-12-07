// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Battery-domain calendar. Dates and times use the position service's DDMMYY and HHMMSS fields.
#ifndef HAL_RTC_H
#define HAL_RTC_H

#include <stdbool.h>
#include <stdint.h>

typedef enum {
	HAL_RTC_ERROR,
	HAL_RTC_UNSET,
	HAL_RTC_VALID,
} hal_rtc_result_t;

typedef struct {
	hal_rtc_result_t (*read)(uint32_t *date, uint32_t *time);
	bool (*write)(uint32_t date, uint32_t time);
} hal_rtc_t;

#endif
