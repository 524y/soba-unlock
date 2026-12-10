# sobaunlock

スマホ（Android / motorola edge 60）との推定距離で、この PC を wake / unlock / lock する。
現在は **試用運用中**（PoC の機能は一通り動作、日常運用で様子見）。

## 構成（決定済み・理由は docs/design.md）
- ESP32-S3 が **BLE HID（メディアキーのみ、入力は送らない）** としてスマホとボンディング → Android OS が接続を維持 → ESP32 が接続 RSSI を測定。
- スマホにアプリは入れない（ユーザー要望）。
- ESP32-S3 のネイティブ USB（ブートキーボード＋CDC）1 本で PC に直結：RSSI を PC へ送り、サスペンド・電源オフから remote wakeup で起こす。
- lock/unlock は PC 側デーモン `tools/sobaunlockd.py`（systemd ユーザーサービス）が `loginctl lock-session` / `unlock-session`（KDE Wayland）。
- ファームは `firmware/sobaunlock/`。書き込みは COM 側（CH343）。

## ドキュメント
- @docs/STATUS.md — 進捗・次にやること（**セッション開始時に読む／終了時に更新する**）
- docs/design.md — 方式比較と決定理由
- docs/hardware.md — ボード・ポート・スマホ・PC/Jetson 環境
- docs/experiments/ — 計測の条件と結果（1 実験 1 ファイル）

## ビルド・書き込み（ESP-IDF v6.1.1, ~/esp/esp-idf）
```sh
. ~/esp/esp-idf/export.sh >/dev/null
cd firmware/<project>
idf.py set-target esp32s3   # 初回のみ
idf.py build
idf.py -p /dev/serial/by-id/usb-1a86_USB_Single_Serial_<シリアル>-if00 flash
```
- `idf.py monitor` は対話型なので **使わない**。シリアル出力は `tools/serial_log.py` で読む（export.sh 後の `python` で実行。pyserial は IDF の venv に入っている）。
- ポートは `/dev/ttyACM0` などの番号ではなく `/dev/serial/by-id/...` で指定する。

## ルール
- コードは最小・シンプルに。PoC のうちは汎用化しない。
- unlock 関連は安全側に倒す（誤 unlock より誤 lock のほうがまし）。
- 計測の生ログは `logs/`（git 管理外）、結論は docs/experiments/ に要約して残す。
