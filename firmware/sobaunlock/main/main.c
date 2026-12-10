/*
 * sobaunlock PoC: BLE HID (consumer control only, never sends input) that the phone
 * bonds with and keeps connected; prints the connection RSSI periodically.
 *
 * Output lines on the native USB CDC port (operation); E lines also on the UART console (dev / flashing):
 *   R,<ms>,<rssi>          connection RSSI sample (USB only)
 *   E,<ms>,<event>[,...]   events (adv, connect, disconnect, enc, passkey, params)
 *
 * Native USB (usb.c) is also a boot keyboard that never types; while the PC is suspended, if the phone
 * was far (disconnected or 2s median < WAKE_RSSI) and then comes closer than WAKE_RSSI, it remote-wakes the PC
 * (E,<ms>,wake,<med>,<ok>). Suspending with the phone on the desk therefore does not wake immediately.
 * No wake for WAKE_HOLD_MS after the bus suspends (S3 and S5 look the same here), so coming back for
 * something forgotten after shutting down does not power the PC on.
 *
 * Status LED (WS2812 on CONFIG_SOBA_LED_GPIO, driven like remkm): white = booting, magenta blink = passkey
 * pairing, off = not connected, connected: green = desk (>-55) / blue = between / red = away
 * (<-62), by the 1s median RSSI (same thresholds as sobaunlockd defaults).
 */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "nvs_flash.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "host/ble_hs.h"
#include "host/util/util.h"
#include "services/gap/ble_svc_gap.h"
#include "esp_hidd.h"
#include "driver/rmt_tx.h"
#include "freertos/semphr.h"
#include "usb.h"

#define DEVICE_NAME     CONFIG_SOBA_NAME
#define RSSI_PERIOD_MS  100
/* requested connection parameters (phone decides the final values) */
#define CONN_ITVL_MIN   80   /* x1.25ms = 100ms */
#define CONN_ITVL_MAX   96   /* x1.25ms = 120ms */
#define CONN_TIMEOUT    400  /* x10ms = 4s */

#define LED_GPIO        CONFIG_SOBA_LED_GPIO
#define LED_B           10   /* max per color, of 255 */
#define LED_PRESENT     (-55)
#define LED_ABSENT      (-62)
#define MED_N           20   /* 2s of 100ms samples */
#define LED_N           10   /* LED uses the last 1s */
#define WAKE_RSSI       (-75)
#define WAKE_HOLD_MS    (120LL * 60 * 1000)  /* no wake this long after the PC suspends / powers off */

static const char *TAG = "sobaunlock";
static volatile uint16_t s_conn = BLE_HS_CONN_HANDLE_NONE;
static volatile bool s_synced, s_pairing;
static rmt_channel_handle_t s_led;
static rmt_encoder_handle_t s_led_enc;
static esp_hidd_dev_t *s_hid;

/* Consumer control only (no alphabetic keys -> Android keeps its on-screen keyboard). */
static const uint8_t s_report_map[] = {
    0x05, 0x0C,  // Usage Page (Consumer)
    0x09, 0x01,  // Usage (Consumer Control)
    0xA1, 0x01,  // Collection (Application)
    0x85, 0x01,  //   Report ID (1)
    0x15, 0x00,  //   Logical Minimum (0)
    0x25, 0x01,  //   Logical Maximum (1)
    0x75, 0x01,  //   Report Size (1)
    0x95, 0x04,  //   Report Count (4)
    0x09, 0xE9,  //   Usage (Volume Increment)
    0x09, 0xEA,  //   Usage (Volume Decrement)
    0x09, 0xE2,  //   Usage (Mute)
    0x09, 0xCD,  //   Usage (Play/Pause)
    0x81, 0x02,  //   Input (Data,Var,Abs)
    0x95, 0x04,  //   Report Count (4)
    0x81, 0x01,  //   Input (Const) padding
    0xC0,        // End Collection
};

static esp_hid_raw_report_map_t s_maps[] = {{.data = s_report_map, .len = sizeof(s_report_map)}};

static esp_hid_device_config_t s_hid_cfg = {
    .vendor_id = 0x16C0,
    .product_id = 0x05DF,
    .version = 0x0100,
    .device_name = DEVICE_NAME,
    .manufacturer_name = "sobaunlock",
    .serial_number = "0001",
    .report_maps = s_maps,
    .report_maps_len = 1,
};

static int64_t now_ms(void) { return esp_timer_get_time() / 1000; }

static SemaphoreHandle_t s_out_lock;

/* one output line (no trailing newline in fmt) to USB CDC; also to UART except R (RSSI) and key lines */
static void emit(const char *fmt, ...)
{
    char b[192];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(b, sizeof(b) - 1, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if (n > (int)sizeof(b) - 2) n = sizeof(b) - 2;
    b[n++] = '\n';
    xSemaphoreTake(s_out_lock, portMAX_DELAY);
    if (b[0] != 'R' && !strstr(b, ",key,")) {
        fwrite(b, 1, n, stdout);
        fflush(stdout);
    }
    pusb_write(b, n);
    xSemaphoreGive(s_out_lock);
}

static int gap_event(struct ble_gap_event *ev, void *arg);

static void adv_start(void)
{
    struct ble_hs_adv_fields f = {0};
    static const ble_uuid16_t hid_uuid = BLE_UUID16_INIT(0x1812);
    f.flags = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP;
    f.appearance = ESP_HID_APPEARANCE_GENERIC;
    f.appearance_is_present = 1;
    f.name = (uint8_t *)DEVICE_NAME;
    f.name_len = strlen(DEVICE_NAME);
    f.name_is_complete = 1;
    f.uuids16 = &hid_uuid;
    f.num_uuids16 = 1;
    f.uuids16_is_complete = 1;
    int rc = ble_gap_adv_set_fields(&f);
    if (rc) {
        ESP_LOGE(TAG, "adv_set_fields rc=%d", rc);
        return;
    }
    struct ble_gap_adv_params p = {
        .conn_mode = BLE_GAP_CONN_MODE_UND,
        .disc_mode = BLE_GAP_DISC_MODE_GEN,
        .itvl_min = BLE_GAP_ADV_ITVL_MS(100),
        .itvl_max = BLE_GAP_ADV_ITVL_MS(150),
    };
    rc = ble_gap_adv_start(BLE_OWN_ADDR_PUBLIC, NULL, BLE_HS_FOREVER, &p, gap_event, NULL);
    emit("E,%lld,adv,%d", now_ms(), rc);
}

static void print_params(uint16_t h)
{
    struct ble_gap_conn_desc d;
    if (ble_gap_conn_find(h, &d) == 0) {
        emit("E,%lld,params,itvl_ms=%.2f,latency=%u,timeout_ms=%u,peer=%02x:%02x:%02x:%02x:%02x:%02x,bonded=%d",
               now_ms(), d.conn_itvl * 1.25, d.conn_latency, d.supervision_timeout * 10,
               d.peer_id_addr.val[5], d.peer_id_addr.val[4], d.peer_id_addr.val[3],
               d.peer_id_addr.val[2], d.peer_id_addr.val[1], d.peer_id_addr.val[0], d.sec_state.bonded);
    }
}

static int gap_event(struct ble_gap_event *ev, void *arg)
{
    struct ble_gap_conn_desc d;
    switch (ev->type) {
    case BLE_GAP_EVENT_CONNECT:
        emit("E,%lld,connect,%d", now_ms(), ev->connect.status);
        if (ev->connect.status == 0) {
            s_conn = ev->connect.conn_handle;
            print_params(s_conn);
        } else {
            adv_start();
        }
        break;
    case BLE_GAP_EVENT_DISCONNECT:
        emit("E,%lld,disconnect,0x%x", now_ms(), ev->disconnect.reason);
        s_conn = BLE_HS_CONN_HANDLE_NONE;
        s_pairing = false;
        adv_start();
        break;
    case BLE_GAP_EVENT_ENC_CHANGE:
        emit("E,%lld,enc,%d", now_ms(), ev->enc_change.status);
        s_pairing = false;
        if (ev->enc_change.status == 0) {
            struct ble_gap_upd_params u = {
                .itvl_min = CONN_ITVL_MIN, .itvl_max = CONN_ITVL_MAX,
                .latency = 0, .supervision_timeout = CONN_TIMEOUT,
            };
            int rc = ble_gap_update_params(ev->enc_change.conn_handle, &u);
            emit("E,%lld,upd_req,%d", now_ms(), rc);
        }
        break;
    case BLE_GAP_EVENT_CONN_UPDATE:
        emit("E,%lld,conn_update,%d", now_ms(), ev->conn_update.status);
        print_params(ev->conn_update.conn_handle);
        break;
    case BLE_GAP_EVENT_ADV_COMPLETE:
        emit("E,%lld,adv_complete,%d", now_ms(), ev->adv_complete.reason);
        if (s_conn == BLE_HS_CONN_HANDLE_NONE) {
            adv_start();
        }
        break;
    case BLE_GAP_EVENT_REPEAT_PAIRING:
        /* phone forgot us and pairs again: drop the old bond and accept */
        if (ble_gap_conn_find(ev->repeat_pairing.conn_handle, &d) == 0) {
            ble_store_util_delete_peer(&d.peer_id_addr);
        }
        emit("E,%lld,repeat_pairing", now_ms());
        return BLE_GAP_REPEAT_PAIRING_RETRY;
    case BLE_GAP_EVENT_PASSKEY_ACTION:
        if (ev->passkey.params.action == BLE_SM_IOACT_DISP) {
            struct ble_sm_io io = {.action = BLE_SM_IOACT_DISP, .passkey = esp_random() % 1000000};
            emit("E,%lld,passkey,%06lu", now_ms(), (unsigned long)io.passkey);
            s_pairing = true;
            ble_sm_inject_io(ev->passkey.conn_handle, &io);
        }
        break;
    default:
        break;
    }
    return 0;
}

static void on_sync(void)
{
    ble_hs_util_ensure_addr(0);
    uint8_t a[6];
    ble_hs_id_copy_addr(BLE_ADDR_PUBLIC, a, NULL);
    emit("E,%lld,addr,%02x:%02x:%02x:%02x:%02x:%02x", now_ms(), a[5], a[4], a[3], a[2], a[1], a[0]);
    s_synced = true;
    adv_start();
}

static void hidd_event(void *h, esp_event_base_t b, int32_t id, void *data)
{
    ESP_LOGI(TAG, "hidd event %ld", (long)id);
}

static void host_task(void *p)
{
    nimble_port_run();
    nimble_port_freertos_deinit();
}

static void led_init(void)
{
    rmt_tx_channel_config_t cc = {
        .gpio_num = LED_GPIO, .clk_src = RMT_CLK_SRC_DEFAULT, .resolution_hz = 10000000,
        .mem_block_symbols = 48, .trans_queue_depth = 2,
    };
    /* WS2812: 0 = 0.3us H + 0.9us L, 1 = 0.9us H + 0.3us L, GRB, MSB first */
    rmt_bytes_encoder_config_t ec = {
        .bit0 = {.level0 = 1, .duration0 = 3, .level1 = 0, .duration1 = 9},
        .bit1 = {.level0 = 1, .duration0 = 9, .level1 = 0, .duration1 = 3},
        .flags.msb_first = 1,
    };
    if (rmt_new_tx_channel(&cc, &s_led) != ESP_OK || rmt_new_bytes_encoder(&ec, &s_led_enc) != ESP_OK ||
        rmt_enable(s_led) != ESP_OK) {
        ESP_LOGE(TAG, "LED init failed");
        s_led = NULL;
    }
}

static void led_set(uint8_t r, uint8_t g, uint8_t b)
{
    static uint32_t last = 0xFFFFFFFF;
    uint32_t v = r << 16 | g << 8 | b;
    if (!s_led || v == last) return;
    last = v;
    uint8_t grb[3] = {g, r, b};
    rmt_transmit_config_t tc = {.loop_count = 0};
    if (rmt_transmit(s_led, s_led_enc, grb, sizeof(grb), &tc) == ESP_OK) {
        rmt_tx_wait_all_done(s_led, 100);
    }
}

static int median(const int8_t *v, int n)
{
    int8_t t[MED_N];
    memcpy(t, v, n);
    for (int i = 1; i < n; i++)  /* insertion sort, n <= 20 */
        for (int j = i; j > 0 && t[j - 1] > t[j]; j--) { int8_t x = t[j]; t[j] = t[j - 1]; t[j - 1] = x; }
    return t[n / 2];
}

static void rssi_task(void *p)
{
    int8_t win[MED_N];
    int n = 0, pos = 0;
    bool armed = false;  /* phone was far since the PC suspended (and the hold passed) */
    long long susp_at = -1;  /* when the bus suspended, -1 while not suspended */
    long long last_params = 0;
    for (;;) {
        uint16_t h = s_conn;
        int8_t rssi;
        bool ok = h != BLE_HS_CONN_HANDLE_NONE && ble_gap_conn_rssi(h, &rssi) == 0;
        if (ok) {
            emit("R,%lld,%d", now_ms(), rssi);
            win[pos] = rssi; pos = (pos + 1) % MED_N; if (n < MED_N) n++;
        }
        if (h == BLE_HS_CONN_HANDLE_NONE) n = pos = 0;

        /* repeat params every 5s: a restarted PC daemon learns the peer and bond state */
        if (h != BLE_HS_CONN_HANDLE_NONE && now_ms() - last_params >= 5000) {
            last_params = now_ms();
            print_params(h);
        }

        char key[33];
        int kr = pusb_key_take(key);
        if (kr == 1) emit("E,%lld,key,%s", now_ms(), key[0] ? key : "-");
        if (kr == 2) emit("E,%lld,key_set", now_ms());

        int med = n == MED_N ? median(win, n) : 0;
        if (!pusb_suspended()) {
            armed = false;
            susp_at = -1;
        } else if (susp_at < 0) {
            susp_at = now_ms();
            emit("E,%lld,suspend", susp_at);
        } else if (now_ms() - susp_at < WAKE_HOLD_MS) {
            /* hold: do not arm */
        } else if (h == BLE_HS_CONN_HANDLE_NONE || (n == MED_N && med < WAKE_RSSI)) {
            armed = true;
        } else if (armed && n == MED_N && med > WAKE_RSSI) {
            armed = false;
            bool ok = pusb_remote_wakeup();
            emit("E,%lld,wake,%d,%d", now_ms(), med, ok);
        }

        if (!s_synced) {
            led_set(LED_B / 2, LED_B / 2, LED_B / 2);                 /* white: booting */
        } else if (s_pairing) {
            if ((now_ms() / 250) & 1) led_set(0, 0, 0); else led_set(LED_B, 0, LED_B);  /* magenta 2Hz */
        } else if (h == BLE_HS_CONN_HANDLE_NONE || n == 0) {
            led_set(0, 0, 0);                                          /* off: not connected */
        } else {
            int k = n < LED_N ? n : LED_N;
            int8_t last[LED_N];
            for (int i = 0; i < k; i++) last[i] = win[(pos - 1 - i + MED_N) % MED_N];
            int m = median(last, k);
            if (m > LED_PRESENT) led_set(0, LED_B, 0);                 /* green: desk */
            else if (m < LED_ABSENT) led_set(LED_B, 0, 0);             /* red: away */
            else led_set(0, 0, LED_B);                                 /* blue: between */
        }
        vTaskDelay(pdMS_TO_TICKS(RSSI_PERIOD_MS));
    }
}

void ble_store_config_init(void);

void app_main(void)
{
    esp_err_t r = nvs_flash_init();
    if (r == ESP_ERR_NVS_NO_FREE_PAGES || r == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        r = nvs_flash_init();
    }
    ESP_ERROR_CHECK(r);
    s_out_lock = xSemaphoreCreateMutex();
    pusb_start();
    led_init();
    led_set(LED_B / 2, LED_B / 2, LED_B / 2);
    esp_log_level_set("NimBLE", ESP_LOG_WARN);

    ESP_ERROR_CHECK(nimble_port_init());

    /* passkey shown on serial, entered on the phone; bonded + LE Secure Connections */
    ble_hs_cfg.sm_io_cap = BLE_SM_IO_CAP_DISP_ONLY;
    ble_hs_cfg.sm_bonding = 1;
    ble_hs_cfg.sm_mitm = 1;
    ble_hs_cfg.sm_sc = 1;
    ble_hs_cfg.sm_our_key_dist = BLE_SM_PAIR_KEY_DIST_ENC | BLE_SM_PAIR_KEY_DIST_ID;
    ble_hs_cfg.sm_their_key_dist = BLE_SM_PAIR_KEY_DIST_ENC | BLE_SM_PAIR_KEY_DIST_ID;
    ble_hs_cfg.sync_cb = on_sync;
    ble_hs_cfg.store_status_cb = ble_store_util_status_rr;

    ESP_ERROR_CHECK(esp_hidd_dev_init(&s_hid_cfg, ESP_HID_TRANSPORT_BLE, hidd_event, &s_hid));
    ble_svc_gap_device_name_set(DEVICE_NAME);
    ble_store_config_init();

    nimble_port_freertos_init(host_task);
    xTaskCreate(rssi_task, "rssi", 4096, NULL, 5, NULL);
}
