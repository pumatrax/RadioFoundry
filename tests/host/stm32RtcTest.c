// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The RadioFoundry Authors
// Register model for the RTC driver; it does not model the backup power circuit.
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "hal_rtc.h"

typedef struct { uint32_t APB1ENR, BDCR; } fake_rcc_t;
typedef struct { uint32_t CR; } fake_pwr_t;
typedef struct { uint32_t WPR, ISR, PRER, CR, TR, DR, BKP16R, BKP18R, BKP19R; } fake_rtc_t;
static fake_rcc_t rcc;
static fake_pwr_t pwr;
static fake_rtc_t rtc;
#define RCC (&rcc)
#define PWR (&pwr)
#define RTC (&rtc)
#define RCC_APB1ENR_PWREN (1u << 28)
#define RCC_BDCR_LSERDY (1u << 1)
#define RCC_BDCR_RTCSEL (3u << 8)
#define RCC_BDCR_RTCSEL_0 (1u << 8)
#define RCC_BDCR_RTCEN (1u << 15)
#define PWR_CR_DBP (1u << 8)
#define RTC_ISR_INIT (1u << 7)
#define RTC_ISR_INITF (1u << 6)
#define RTC_ISR_RSF (1u << 5)
#define RTC_CR_FMT (1u << 6)
#define RTC_CR_BYPSHAD (1u << 5)
#define PLATFORM_STM32F4_H
static bool advance_flags = true;
static uint32_t tick;
uint32_t hal_millis(void)
{
	if (advance_flags) {
		rtc.ISR |= RTC_ISR_RSF;
		if (rtc.ISR & RTC_ISR_INIT)
			rtc.ISR |= RTC_ISR_INITF;
	}
	return tick++;
}
#include "platform/stm32f4/rtc.c"

static int checks, failures;
#define CHECK(x) do { checks++; if (!(x)) { failures++; printf("FAIL line %d: %s\n", __LINE__, #x); } } while (0)

int main(void)
{
	uint32_t date, time;
	rcc.BDCR = RCC_BDCR_LSERDY;
	rtc.BKP18R = 0x1234u;
	rtc.BKP19R = 0x5678u;
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_UNSET);
	CHECK(stm32_rtc.write(290224u, 235959u));
	CHECK(rtc.BKP18R == 0x1234u && rtc.BKP19R == 0x5678u);
	CHECK(rtc.PRER == ((127u << 16) | 255u));
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_VALID && date == 290224u && time == 235959u);
	CHECK(!stm32_rtc.write(290223u, 0));
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_VALID);
	rtc.DR = (rtc.DR & ~(0xFFu << 16)) | (0x80u << 16);
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_ERROR);
	CHECK(stm32_rtc.write(311299u, 235959u));
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_VALID && date == 311299u);
	rtc.DR = 0x00002101u;
	rtc.TR = 0;
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_VALID && date == 10100u && rtc.BKP16R == RTC_MARKER);
	rtc.DR = (rtc.DR & ~(0xFFu << 16)) | (0x80u << 16);
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_ERROR);
	rtc.DR = 0x00002101u;
	rtc.TR = 0x006A0000u;
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_ERROR);
	rtc.BKP16R = 0;
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_UNSET);
	rcc.BDCR = RCC_BDCR_LSERDY | (2u << 8) | RCC_BDCR_RTCEN;
	CHECK(!stm32_rtc.write(10126u, 120000u));
	CHECK((rcc.BDCR & RCC_BDCR_RTCSEL) == (2u << 8));
	rcc.BDCR = 0;
	CHECK(stm32_rtc.read(&date, &time) == HAL_RTC_ERROR);
	rcc.BDCR = RCC_BDCR_LSERDY | RCC_BDCR_RTCSEL_0 | RCC_BDCR_RTCEN;
	rtc.ISR = 0;
	advance_flags = false;
	CHECK(!stm32_rtc.write(10126u, 120000u));
	CHECK(rtc.BKP16R == 0 && (rtc.ISR & RTC_ISR_INIT) == 0);
	CHECK(rtc.WPR == 0xFFu);
	printf("# stm32RtcTest: %d checks, %s\n", checks, failures ? "FAILED" : "PASSED");
	return failures != 0;
}
