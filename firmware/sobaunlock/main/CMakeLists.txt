idf_component_register(SRCS "main.c" "usb.c"
                       PRIV_REQUIRES esp_hid bt nvs_flash esp_timer esp_driver_rmt)
