// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
#include "config.h"
#if CONFIG_RTC
#include "platform.h"
#include "hal_time.h"
#include "position/utc.h"

#define RTC_MARKER 0x52464331u
#define RTC_MARKER_1900 0x52464332u
#define RTC_WAIT_MS 5u
#define RTC_SPINS 2000000u

static bool wait_flag(volatile uint32_t *reg, uint32_t flag)
{
	uint32_t start = hal_millis();
	for (uint32_t i = 0; i < RTC_SPINS; i++) {
		if ((*reg & flag) != 0)
			return true;
		if ((uint32_t)(hal_millis() - start) >= RTC_WAIT_MS)
			break;
	}
	return false;
}

static bool prepare(void)
{
	RCC->APB1ENR |= RCC_APB1ENR_PWREN;
	(void)RCC->APB1ENR;
	PWR->CR |= PWR_CR_DBP;
	if (!wait_flag(&PWR->CR, PWR_CR_DBP) || (RCC->BDCR & RCC_BDCR_LSERDY) == 0)
		return false;
	uint32_t source = RCC->BDCR & RCC_BDCR_RTCSEL;
	if (source != 0 && source != RCC_BDCR_RTCSEL_0)
		return false;
	RCC->BDCR |= RCC_BDCR_RTCSEL_0 | RCC_BDCR_RTCEN;
	return (RCC->BDCR & (RCC_BDCR_RTCSEL | RCC_BDCR_RTCEN)) ==
		(RCC_BDCR_RTCSEL_0 | RCC_BDCR_RTCEN);
}

static uint32_t bcd(uint32_t n)
{
	return (n / 10u << 4) | n % 10u;
}

static bool unbcd(uint32_t b, uint32_t *n)
{
	if ((b & 15u) > 9u || (b >> 4) > 9u)
		return false;
	*n = (b >> 4) * 10u + (b & 15u);
	return true;
}

static void unlock(void)
{
	RTC->WPR = 0xCAu;
	RTC->WPR = 0x53u;
}

static hal_rtc_result_t read_calendar(uint32_t *date, uint32_t *time)
{
	if (!prepare())
		return HAL_RTC_ERROR;
	uint32_t marker = RTC->BKP16R;
	if (marker != RTC_MARKER && marker != RTC_MARKER_1900)
		return HAL_RTC_UNSET;
	if (RTC->PRER != ((127u << 16) | 255u) || (RTC->CR & (RTC_CR_FMT | RTC_CR_BYPSHAD)) != 0)
		return HAL_RTC_ERROR;
	unlock();
	RTC->ISR &= ~RTC_ISR_RSF;
	bool synchronized = wait_flag(&RTC->ISR, RTC_ISR_RSF);
	RTC->WPR = 0xFFu;
	if (!synchronized)
		return HAL_RTC_ERROR;
	uint32_t tr = RTC->TR;
	uint32_t dr = RTC->DR;
	uint32_t d, m, y, h, min, sec;
	int64_t seconds;
	if (!unbcd((dr >> 16) & 0xFFu, &y) || !unbcd((dr >> 8) & 0x1Fu, &m) ||
	    !unbcd(dr & 0x3Fu, &d) || !unbcd((tr >> 16) & 0x3Fu, &h) ||
	    !unbcd((tr >> 8) & 0x7Fu, &min) || !unbcd(tr & 0x7Fu, &sec))
		return HAL_RTC_ERROR;
	*date = d * 10000u + m * 100u + y;
	*time = h * 10000u + min * 100u + sec;
	if ((marker == RTC_MARKER && y >= 80u) || !utc_from_fields(*date, *time, &seconds))
		return HAL_RTC_ERROR;
	if (marker == RTC_MARKER_1900 && y < 80u) {
		RTC->BKP16R = RTC_MARKER;
		if (RTC->BKP16R != RTC_MARKER)
			return HAL_RTC_ERROR;
	}
	return HAL_RTC_VALID;
}

static bool write_calendar(uint32_t date, uint32_t time)
{
	int64_t seconds;
	if (!utc_from_fields(date, time, &seconds) || !prepare())
		return false;
	RTC->BKP16R = 0;
	if (RTC->BKP16R != 0)
		return false;
	unlock();
	RTC->ISR |= RTC_ISR_INIT;
	if (!wait_flag(&RTC->ISR, RTC_ISR_INITF)) {
		RTC->ISR &= ~RTC_ISR_INIT;
		RTC->WPR = 0xFFu;
		return false;
	}
	RTC->CR &= ~(RTC_CR_FMT | RTC_CR_BYPSHAD);
	RTC->PRER = (RTC->PRER & (127u << 16)) | 255u;
	RTC->PRER = (127u << 16) | 255u;
	uint32_t weekday = (uint32_t)((seconds / 86400 + 3) % 7) + 1u;
	uint32_t dr = bcd(date % 100u) << 16 | weekday << 13 |
		bcd(date / 100u % 100u) << 8 | bcd(date / 10000u);
	uint32_t tr = bcd(time / 10000u) << 16 |
		bcd(time / 100u % 100u) << 8 | bcd(time % 100u);
	RTC->TR = tr;
	RTC->DR = dr;
	bool ok = RTC->TR == tr && RTC->DR == dr && RTC->PRER == ((127u << 16) | 255u);
	RTC->ISR &= ~RTC_ISR_INIT;
	RTC->WPR = 0xFFu;
	if (!ok)
		return false;
	uint32_t marker = date % 100u >= 80u ? RTC_MARKER_1900 : RTC_MARKER;
	RTC->BKP16R = marker;
	return RTC->BKP16R == marker;
}

const hal_rtc_t stm32_rtc = { .read = read_calendar, .write = write_calendar };
#endif
