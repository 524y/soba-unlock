# ハードウェア・環境

## ESP32 ボード
| ボード | USB ブリッジ | ポート（by-id 推奨） | 用途 |
|---|---|---|---|
| ESP32-S3 | CH343 (1a86:55d3) | `/dev/serial/by-id/usb-1a86_USB_Single_Serial_<シリアル>-if00`（現在 ttyACM0） | 本命。BLE HID |
| ESP32 (original) | CP2102 (10c4:ea60) | `/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0`（現在 ttyUSB0） | 比較用 |

- ESP32-S3 の上記ポートは UART 側。ネイティブ USB 側も PC 直結済み（2026-12-08）：ファームの TinyUSB 複合デバイス（303a:4a20、CDC は `/dev/serial/by-id/usb-sobaunlock_soba_unlock_<MAC>-if01`）。TinyUSB 化する前は内蔵 USB-Serial-JTAG（303a:1001）
  - USB HID（PC wake）を TinyUSB で実装すると USB-Serial-JTAG は消える → 書き込み・ログは UART 側（CH343）を使う。開発中は両方接続
- PC の USB ポートは電源オフ／サスペンド中も給電継続（2026-12-08 確認）。ACPI で XHC からの wake が有効、mem_sleep=deep
- PC のマザーボードは ASRock H470M-STX（BIOS P1.22W）。BIOS の Advanced → ACPI Configuration → **USB Keyboard/Remote Power On = Enabled** で、ESP32 の USB HID から電源オフ（S5）状態でも起動できる（2026-12-08 確認）

## スマホ
- motorola edge 60（Android）。アプリはインストールしない。ペアリング操作は可。

## PC（このマシン、deskmini）
- Bluetooth: Intel AX200（BT 5.2, Classic+BLE）
- KDE Plasma / Wayland。ユーザーは dialout グループ所属。
- ESP-IDF v6.1.1: `~/esp/esp-idf`、ツール類は `~/.espressif`（sudo なしで導入）。
- PlatformIO も導入済み（現状不使用）。

## Jetson（`ssh jetson`）
- Jetson Orin Nano Super, JetPack R39, kernel 6.8
- Bluetooth: Realtek RTL8822CE（BT 5.1, Classic+BLE）、BlueZ 稼働中
- 有線 LAN（RTL8111）あり → PC への WoL 送信役の候補
