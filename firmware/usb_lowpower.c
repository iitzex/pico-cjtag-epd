/* SPDX-License-Identifier: MIT */

#include <stdbool.h>

#include "pico/stdlib.h"
#include "tusb.h"

/*
 * USB suspend/resume callbacks for low-power mode.
 *
 * When the host (macOS) suspends the CDC device, tud_suspend_cb() fires.
 * The main CLI loop can then use __wfi() to save power until resume or other
 * IRQ activity.  Wake is driven by USB resume / host reopening the port.
 *
 * Note: macOS may not suspend an idle CDC device aggressively; this gives a
 * cooperative low-power path when it does.  For guaranteed zero draw, unplug
 * USB power.
 */
volatile bool cjtag_usb_suspended = false;
volatile bool cjtag_usb_sleep_armed = false;
volatile bool cjtag_usb_force_sleep = false;

void tud_suspend_cb(bool remote_wakeup_en)
{
	(void)remote_wakeup_en;
	cjtag_usb_suspended = true;
}

void tud_resume_cb(void)
{
	cjtag_usb_suspended = false;
}
