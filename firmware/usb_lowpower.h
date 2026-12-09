/* SPDX-License-Identifier: MIT */

#ifndef CJTAG_USB_LOWPOWER_H
#define CJTAG_USB_LOWPOWER_H

#include <stdbool.h>

/* Set by TinyUSB suspend/resume callbacks (firmware/usb_lowpower.c). */
extern volatile bool cjtag_usb_suspended;
/* Armed by CLI "U sleep": when true and usb is suspended, main loop WFI-sleeps. */
extern volatile bool cjtag_usb_sleep_armed;
/* Test mode: "U force" enters WFI sleep immediately (no macOS suspend needed). */
extern volatile bool cjtag_usb_force_sleep;

#endif
