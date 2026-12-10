/*
 * Native USB: composite of a boot keyboard (exists so the host lets us remote-wake it from suspend;
 * Linux enables wakeup for boot keyboards by default) and a CDC-ACM port that carries the same R/E
 * lines as the UART console. In operation only this cable is needed.
 * The only key ever sent is F24 (unassigned), once per 'K' received on the CDC port: the PC daemon
 * uses it before unlocking so the screen wakes and the idle timer resets like real input.
 * Key (Q / S<32 hex>): a random value from the PC daemon kept in RAM only. The board stays powered
 * while the PC is suspended or off (USB standby power), so the key survives those but is lost when the
 * board is unplugged, swapped or reflashed: the daemon then stops auto-unlocking until trusted again.
 */
#include "sdkconfig.h"
#include "usb.h"

#include <ctype.h>
#include <stdio.h>
#include <string.h>
#include "esp_log.h"
#include "esp_mac.h"
#include "tinyusb.h"
#include "tinyusb_cdc_acm.h"
#include "class/hid/hid_device.h"
#include "class/cdc/cdc_device.h"

static const char *TAG = "usb";

enum { ITF_HID = 0, ITF_CDC, ITF_CDC_DATA, ITF_TOTAL };
#define EP_HID      0x81
#define EP_CDC_NOTIF 0x82
#define EP_CDC_OUT  0x03
#define EP_CDC_IN   0x83

static const uint8_t s_hid_report[] = {TUD_HID_REPORT_DESC_KEYBOARD()};

static const tusb_desc_device_t s_dev = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0200,
    .bDeviceClass = TUSB_CLASS_MISC,          /* IAD composite (CDC uses 2 interfaces) */
    .bDeviceSubClass = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = 0x303A,
    .idProduct = 0x4A20,
    .bcdDevice = 0x0100,
    .iManufacturer = 1,
    .iProduct = 2,
    .iSerialNumber = 3,
    .bNumConfigurations = 1,
};

#define CFG_LEN (TUD_CONFIG_DESC_LEN + TUD_HID_DESC_LEN + TUD_CDC_DESC_LEN)
static const uint8_t s_cfg[] = {
    TUD_CONFIG_DESCRIPTOR(1, ITF_TOTAL, 0, CFG_LEN, TUSB_DESC_CONFIG_ATT_REMOTE_WAKEUP, 100),
    TUD_HID_DESCRIPTOR(ITF_HID, 4, HID_ITF_PROTOCOL_KEYBOARD, sizeof(s_hid_report), EP_HID, 8, 10),
    TUD_CDC_DESCRIPTOR(ITF_CDC, 5, EP_CDC_NOTIF, 8, EP_CDC_OUT, EP_CDC_IN, 64),
};

static char s_serial[13];
static const char *s_strings[] = {
    (const char[]){0x09, 0x04},  /* English */
    "sobaunlock",                /* 1 manufacturer */
    CONFIG_SOBA_NAME,            /* 2 product */
    s_serial,                    /* 3 serial (MAC) */
    CONFIG_SOBA_NAME " Wake",    /* 4 HID */
    CONFIG_SOBA_NAME " Serial",  /* 5 CDC */
};

/* TinyUSB HID callbacks (host's LED reports are ignored) */
uint8_t const *tud_hid_descriptor_report_cb(uint8_t instance) { return s_hid_report; }
uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t id, hid_report_type_t type, uint8_t *buf, uint16_t len)
{
    return 0;
}
void tud_hid_set_report_cb(uint8_t instance, uint8_t id, hid_report_type_t type, uint8_t const *buf, uint16_t len) {}

/* F24 tap: press here, release when the press report has gone out (both in the TinyUSB task) */
static bool s_release;

void tud_hid_report_complete_cb(uint8_t instance, uint8_t const *report, uint16_t len)
{
    if (s_release) {
        s_release = false;
        tud_hid_keyboard_report(0, 0, NULL);
    }
}

static char s_key[33];      /* 32 hex chars from the PC, "" = none (RAM only) */
static char s_new[33];
static int s_new_n = -1;    /* >= 0: collecting the hex chars after 'S' */
static volatile int s_key_req;  /* 1 = report key, 2 = report key_set */

int pusb_key_take(char out[33])
{
    int r = s_key_req;
    if (r) {
        memcpy(out, s_key, 33);
        s_key_req = 0;
    }
    return r;
}

static void cdc_rx_cb(int itf, cdcacm_event_t *event)
{
    uint8_t buf[64];
    size_t n = 0;
    if (tinyusb_cdcacm_read(itf, buf, sizeof(buf), &n) != ESP_OK) {
        return;
    }
    for (size_t i = 0; i < n; i++) {
        if (s_new_n >= 0) {
            if (isxdigit(buf[i])) {
                s_new[s_new_n++] = buf[i];
                if (s_new_n == 32) {
                    s_new[32] = 0;
                    memcpy(s_key, s_new, sizeof(s_key));
                    s_new_n = -1;
                    s_key_req = 2;
                }
                continue;
            }
            s_new_n = -1;  /* malformed: keep the old key */
        }
        if (buf[i] == 'Q') {
            s_key_req = 1;
        } else if (buf[i] == 'S') {
            s_new_n = 0;
        } else if (buf[i] == 'K' && !s_release && tud_hid_ready()) {
            uint8_t keys[6] = {HID_KEY_F24};
            s_release = tud_hid_keyboard_report(0, 0, keys);
            ESP_LOGI(TAG, "key F24 %s", s_release ? "sent" : "failed");
        }
    }
}

static void event_cb(tinyusb_event_t *ev, void *arg)
{
    static const char *const names[] = {
        [TINYUSB_EVENT_ATTACHED] = "attached", [TINYUSB_EVENT_DETACHED] = "detached",
        [TINYUSB_EVENT_SUSPENDED] = "suspended", [TINYUSB_EVENT_RESUMED] = "resumed",
    };
    if (ev->id < sizeof(names) / sizeof(names[0]) && names[ev->id]) {
        ESP_LOGI(TAG, "%s", names[ev->id]);
    }
}

void pusb_start(void)
{
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(s_serial, sizeof(s_serial), "%02X%02X%02X%02X%02X%02X", mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    tinyusb_config_t cfg = {
        .port = TINYUSB_PORT_FULL_SPEED_0,
        .task = {.size = 4096, .priority = 5, .xCoreID = 1},
        .descriptor = {
            .device = &s_dev,
            .string = s_strings,
            .string_count = sizeof(s_strings) / sizeof(s_strings[0]),
            .full_speed_config = s_cfg,
        },
        .event_cb = event_cb,
    };
    esp_err_t err = tinyusb_driver_install(&cfg);
    if (err == ESP_OK) {
        const tinyusb_config_cdcacm_t cdc = {.cdc_port = TINYUSB_CDC_ACM_0, .callback_rx = cdc_rx_cb};
        err = tinyusb_cdcacm_init(&cdc);
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "init failed: %s", esp_err_to_name(err));
    }
}

void pusb_write(const char *buf, size_t len)
{
    /* nothing is queued while the port is closed or the bus is suspended, so no stale lines after resume */
    if (!tud_cdc_n_connected(0) || tud_suspended() || tud_cdc_n_write_available(0) < len) {
        return;
    }
    tud_cdc_n_write(0, buf, len);
    tud_cdc_n_write_flush(0);
}

bool pusb_suspended(void) { return tud_suspended(); }

bool pusb_remote_wakeup(void) { return tud_remote_wakeup(); }
