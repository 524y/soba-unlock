#pragma once
/* "pusb_" prefix: the ESP32-S3 ROM already defines usb_write() etc. and silently wins at link time */
#include <stdbool.h>
#include <stddef.h>

void pusb_start(void);
void pusb_write(const char *buf, size_t len);  /* CDC; dropped unless the port is open and the bus awake */
bool pusb_suspended(void);
bool pusb_remote_wakeup(void);                 /* false if the host has not enabled remote wakeup */
int pusb_key_take(char out[33]);               /* 0, or 1 = 'Q' / 2 = 'S' received; out = current key */
