# STATUS

最終更新: 2026-12-10（セッション 5、信頼確認を kdialog に変更、GitHub で公開）

## 現在のフェーズ
**試用運用中**：lock / unlock / wake（サスペンド・電源オフから）が一通り動作。開発は一旦区切り、日常運用でログを見ながら様子見。

## 運用方法
- 構成：ESP32-S3 をネイティブ USB 1 本で PC に直結（電源・データ・wake）。COM 側（CH343）はファーム書き込み時だけ接続
- PC デーモン `sobaunlockd` は systemd ユーザーサービスで自動起動（`tools/sobaunlockd.service`、graphical-session.target、Restart=always）
  - ログ：`journalctl --user -u sobaunlockd -f`／生ログ `logs/sobaunlockd-YYYYMMDD.log`
  - 手動で試すとき：`systemctl --user stop sobaunlockd` → `. ~/esp/esp-idf/export.sh >/dev/null; python tools/sobaunlockd.py [--dry-run]`
- ESP32 のブレッドボード上の位置は固定（ずれただけで机上 RSSI が -34 → -52 に低下した。ブレッドボードがアンテナの補助になっている）
- ペアリングし直し：スマホで登録解除 → "soba unlock" をペアリング → パスキーは PC 画面のポップアップに出る（ペアリング完了・切断で自動で消える。ロック画面中は出ないので unlock してから。予備：`grep passkey logs/sobaunlockd-$(date +%Y%m%d).log | tail -1` の最新の行）
- BIOS（ASRock H470M-STX）：ACPI Configuration → USB Keyboard/Remote Power On = Enabled（電源オフからの起動に必要）

## 動作仕様（sobaunlockd 既定値）
- lock：5 秒中央値 < -62 → lock の約 1 秒後に `kscreen-doctor --dpms off`（ロック画面で Esc を押したときと同じ。自動 lock のときのみ）。BLE 切断では lock しない（2026-12-09 変更。圏外の切断 0x208 は 7 回とも先に RSSI で lock 済み、机上での切断 0x213 は 11 回とも BT off/on・再ペアリング。机上で切断したまま離席した場合は KDE のアイドルロックに任せる）
- unlock：自分が自動 lock した場合、または手動 lock 後に lock 条件を満たした場合のみ。机上レベル（2 秒中央値 > -55）が 3 秒継続、またはスマホを机に置いたレベル（0.5 秒中央値 > -45、`--strong`）ですぐに、ESP32 から F24 を 1 回送信（ロック中に送るのでロック画面が受け取る。実際の入力なので画面点灯・アイドルタイマーもリセット）→ 0.2 秒後に `--dpms on`＋unlock。unlock 時に 5 秒窓をクリア（離席中の古いサンプルで再 lock しないため）。時間制限なし（`--max-lock N` で復活可）
- 画面の先出し：自動 lock 中に近づいて 1 秒中央値 > -60（`--screen`）で F24 を 1 回送り、unlock 判定中にモニターを起こす（unlock はしない）。その後 unlock せずに離れたら（点灯後のサンプルの 5 秒中央値 < -62）画面を消す
- wake（ファーム側）：PC がサスペンド中（電源オフ含む）、スマホが遠く（切断 or 2 秒中央値 < -75）→ -75 超に近づいたら USB remote wakeup。USB サスペンドの開始から 120 分間は wake しない（2026-12-10、電源を切って離れたあと忘れ物で戻ったときに起動しないため。ESP32 からは S3 と S5 を区別できないのでサスペンドも同じ。ESP32 を抜き差しすると経過時間の記録は消える）
- シリアル切断時は 2 秒ごとに再接続、切断中は lock/unlock しない
- ESP32 のキー（2026-12-09、電源オフ中の差し替え対策）：sobaunlockd が乱数のキーを `~/.config/sobaunlock/key`（0600）と ESP32 の RAM に置き、シリアルの接続・再接続のたびに照合して新しいキーにローテーションする。ESP32 はサスペンド・電源オフ中も USB の待機電源で動き続けるのでキーは残り、抜く・差し替える・書き換えると消える
  - 不一致（キーファイルなしを含む）の間は自動 unlock と画面の先出しをしない（lock は通常どおり）
  - 再信頼：ロック解除中にダイアログ（kdialog、ボタン「この ESP32 を信頼する」「信頼しない」）。閉じた場合は、次に自動 unlock を見送ったあと手で unlock したときにもう一度出す。予備：`python tools/sobaunlockd.py --trust`（稼働中のデーモンに依頼）。自動では信頼しない（差し替え後に本人がパスワードでログインすることがあるため）
  - キーが一致すれば、USB 切断・サスペンド・電源オフの後も自動 unlock する（以前の「ロック中の USB 切断後は自動 unlock しない」を置き換え）
  - 残る弱点：抜かずに CH343 側から download モードで RAM を読む（Secure Download Mode の eFuse で防げるが不可逆）。flash のボンド情報はコピーできるので、スマホと接続できることは本物の証明にならない（Secure Boot ＋ Flash 暗号化なら別）
- 許可するスマホ：この PC の sobaunlockd がペアリングを見届けたスマホのみ（passkey → `bonded=1` の peer を `~/.config/sobaunlock/peers` に自動追加。edge 60 は登録済み）。許可リスト外、または暗号化前の接続の RSSI は無視（lock も unlock もしない）。別マシンでペアリングして ESP32 を戻す攻撃を防ぐ。ファーム書き換え・デバイス差し替えは、ESP32 のキーの不一致で検知して自動 unlock を止める（上記。sobaunlockd 停止中・電源オフ中も検知できる）。identity address の偽装は防げない。sobaunlockd 停止中にペアリングしたスマホは手で追加する

## 完了
- GitHub で公開（2026-12-10、github.com/524y/soba-unlock、MIT）：識別情報（MAC・USB シリアル番号・LAN 構成）を消した 1 コミットで公開。開発はこのリポジトリで行い、差分の反映は CLAUDE.md の手順で（このコミット以降は未反映）
- 方式検討・決定（docs/design.md）。ESP-IDF v6.1.1（~/esp/esp-idf）
- `firmware/sobaunlock/`：BLE HID（Consumer Control のみ）＋接続 RSSI 100ms 出力、ネイティブ USB（ブートキーボード＋CDC）、状態 LED。広告名 "soba unlock"
- edge 60 とペアリング済み（接続間隔 110ms、passkey＋ボンディング）。画面キーボードへの影響なし
- 計測（docs/experiments/2026-12-08-initial-rssi.md）→ **運用前提「スマホは机上、離席時は持ち出す」**（docs/design.md）
- 実地試験（2026-12-08）
  - ✅ お茶くみ往復：RSSI 低下開始から約 8 秒で lock（切断なし・離席中 -60〜-75）、机に戻して unlock（-31〜-37）
  - ✅ 昼食で圏外往復（46 分）：lock → 戻って unlock
  - ✅ 手動 lock（Meta+L）＋ Bluetooth off/on → 自動 unlock されない（その後の変更で「手動 lock 後に ABSENT」は unlock 対象になった。下記 未検証）
  - ✅ 机上作業中の誤 lock なし（11:15〜13:16、ABSENT 4 回はすべてお茶くみ・BT off/on・昼食。机上連続は最長約 45 分）
  - ✅ 机上 RSSI：ESP32 をスマホ寄りに移して -34〜-42（しきい値 -55 との余裕 13〜20dB）。間に手を置いても数 dB 低下のみ。着席で手持ちは -45〜-50
  - ✅ USB HID でサスペンド（S3）から wake（BT off/on で確認、13:49:06 → 13:49:25）
  - ✅ 電源オフ（S5）からも起動（BIOS 設定のみ、ファーム変更なし）、起動後 sobaunlockd も自動起動
  - ✅ シリアル抜き差しからの自動復帰
  - ✅ lock 後の画面オフ・unlock 前の F24 送信（2026-12-09 14:59、離席 30 秒）：lock → 1 秒後に画面オフ → 戻って F24 → unlock・画面点灯
  - ✅ unlock の高速化（2026-12-09 15:26）：近づいて F24 で画面点灯 → 5 秒後に机に置いて即 unlock（med0.5s=-38）。ログ再生（14 回の帰着）では強い側の条件で中央値 1.4 秒短縮、現行にない unlock・再 lock の増加なし。-48〜-50 は手持ち着席レベルと重なるので採らない。「unlock せずに離れたら画面オフ」は dry-run のみ確認
  - ✅ 切断で lock しない変更後（2026-12-09）：unlock 中の BT off/on で lock されない（10:31:43）、手動 lock 中の BT off/on で自動 unlock されない（10:32:30）
- 試験から決めたこと
  - 接近時の画面点灯は削除：出発直後に圏の端で一瞬再接続して点灯を消費、帰りは 2F 滞在中に圏の端で接続・切断を 4 回反復。-75 を超えたのは unlock の 7 秒前。画面点灯は unlock 時のみ
  - unlock の 30 分制限は撤廃：46 分の昼食で実害、30 分以内でも同じ攻撃が成立し防げるものがほぼない
  - Wake-on-LAN は不要（USB HID でサスペンド・電源オフの両方から起こせたため）
- M5Stamp S3 との比較（2026-12-09、docs/experiments/2026-12-09-m5stamp-compare.md）：少し離れると M5Stamp は約 20 dB 低く、置き方の影響も大きい → 現行ボードのまま。M5Stamp 用ビルドは `sdkconfig.stamp`（ファイル冒頭にコマンド。書き込み後はボタン押下で USB 接続しないと再書き込みできない）
- 道具：`tools/serial_log.py`（ログ取得）、`tools/rssi_stats.py`（集計）、`tools/sobaunlock_sim.py`（ログを状態機械で再生）、`tools/rssi_svg.py`（1 日分の RSSI と lock / unlock を SVG に）
- RSSI の単発の落ち込み（机上で 1 サンプルだけ -90〜-128、約 4.5%）と、判定を上下を捨てた平均に変える比較（docs/experiments/2026-12-09-rssi-outliers-trim.md）：精度・時間とも変わらず → 中央値のまま

## 次にやること（セッション 5）
0. ✅ ESP32 のキーの初回の信頼（2026-12-10）：notify-send のボタンが出なかった（Ubuntu の AppArmor プロファイル `/etc/apparmor.d/notify-send` が `GetCapabilities` を拒否）→ kdialog に変更して「信頼する」→ `ESP32 trusted (new key saved)`。ESP32 は前夜の書き込みから 739 分、電源が切れずにキーを保持していた（不一致はキーファイルがなかったため）
1. 日常運用のログ確認：誤 lock・unlock 失敗がないか（`journalctl --user -u sobaunlockd`）
2. 画面オフ一晩放置での接続維持（Doze）：翌朝 journal に夜間の disconnect / ABSENT がないか
3. 手動 lock → 離席 → 戻る で unlock されること（6803912、**未検証**）
4. ESP32 のキー（実機は dry-run・`--trust` のみ確認）：
   - 最初のログインで不一致の通知が出る → 「信頼する」→ 以後 `ESP32 key ok`
   - 電源オフ（S5）・PC の起動中も ESP32 の電源が切れないか（POST で USB の電源が一度切れると、起動のたびに不一致になる）
     - ✅ 電源オフ（S5）→ Wake-on-LAN で起動（2026-12-09 21:40）：起動直後に `Q` で確認、ESP32 の起動からの経過時間 2805 秒（書き込み時から継続）、キーあり → 電源オフ中も BIOS の POST 中も ESP32 の電源は切れない（電源ボタンでの起動・サスペンドは未確認だが、同じ待機電源なので同様と見込む）
     - ✅ 初回の信頼のあと電源オフ → 起動（2026-12-10 09:20 → 09:25）：ダイアログなしで `ESP32 key ok`、09:37 に自動 unlock
   - 離席中に ESP32 を抜き差し → 戻っても unlock されない → 手で unlock → 通知 →「信頼する」→ 次の離席から unlock される
5. 画面が点いたあと unlock せずに離れたら画面が消えること（dry-run のみ確認）
6. 別のスマホを新規ペアリングして peers に自動追加されること（dry-run では確認済み、実機は未確認）
7. wake の 120 分の保留（2026-12-10 13:43 に書き込み・再信頼済み、**未検証**）：電源オフ → 離れて戻る → 起動しない（UART に `E,...,suspend`）→ 120 分後以降に離れて戻ると起動する
8. 未計測の距離条件（d1_back, d3_hand, d5_hand, next_room）は運用前提の変更で優先度低

## 未解決・要確認
- unlock の安全性（リレー攻撃）。現状の安全策：自動 lock 時（または手動 lock 後に ABSENT になった時）のみ・机上レベル 3 秒継続
- スマホを机に置き忘れて離席した場合は検知不可 → PC 標準のアイドルロック併用
- 着席中にスマホをポケットに入れたままだと誤 lock する（2026-12-08 14:52:41・14:57:01、33 秒・13 秒後に unlock）。14:52 は 5 秒間の全サンプルが -63 以下
  - 当日の生ログ再生で比較：ABSENT 窓 2 秒（離席検知は約 2 秒早まるだけで、一瞬の落ち込みによる誤 lock が増える）、しきい値 -65〜-70、5 秒窓の max 側 k 番目（k=1〜10）。いずれも 14:52 は防げず、短い離席（11:07）を検知できなくなり、他の離席の lock も 3〜11 秒遅れる → 現行（5 秒中央値 < -62）のまま
  - 上下 10〜40% を捨てた平均（2026-12-09、2 日分の再生）：lock・unlock の時刻は中央値と同じで、ポケットの誤 lock も残る → 中央値のまま
  - 2026-12-10 朝も、ポケットに入れたまま着席して lock（09:25:44 ログイン直後、手で unlock）。ポケット中は -53〜-64 で、しきい値 -62 付近を上下する
  - 当面は運用前提（着席中は机上）を守る。ポケットが多いようなら「RSSI による lock は直近 N 秒 PC 入力なしのときだけ」を検討（lock 側のみの変更で unlock の安全性に影響なし。KDE Wayland でのアイドル時間取得は要調査）

## ファームウェア出力形式（firmware/sobaunlock）
- 出力はネイティブ USB の CDC（運用用、`/dev/serial/by-id/usb-sobaunlock_soba_unlock_<MAC>-if01`）に R・E 行すべて。UART（CH343、書き込み・開発用）には E 行と起動・TinyUSB のログのみ（R 行は出さない）。パスキーは両方に出る
- ネイティブ USB = TinyUSB 複合（303a:4a20）：ブートキーボード（remote wakeup 用。Linux は wakeup=enabled。remote wakeup はキー入力ではなく USB の resume 信号。キーは CDC の `K` で F24 のみ）＋ CDC。内蔵 USB-Serial-JTAG は消える → 書き込みは UART 側
- `R,<ms>,<rssi>` … 接続 RSSI（100ms 周期、USB のみ）
- `E,<ms>,<event>,...` … addr / adv / connect / disconnect / enc / passkey / upd_req / conn_update / params / repeat_pairing（params は接続中 5 秒ごとにも出力。sobaunlockd 再起動後に peer と bonded を知るため）
- PC → ESP32（CDC）：`Q` → `E,<ms>,key,<32 桁の hex | ->`（キーの行は UART に出さない。sobaunlockd の生ログでは `*` に置き換え）。`S<32 桁の hex>` → キーを RAM に保存して `E,<ms>,key_set`
- PC → ESP32（CDC）：`K` を受けると HID キーボードで F24 を 1 回押して離す（送るキーは F24 のみ。F24 はこの環境で xkb・KDE・keyd とも未割り当て）
- `E,<ms>,wake,<med2s>,<ok>` … サスペンド中の PC を起こした（ok=0 はホストが remote wakeup を許可していない）
- 切断 reason：0x208 = supervision timeout（圏外）、0x213 = スマホ側から切断（BT off など）
- セキュリティ：LE Secure Connections + passkey（ESP32 が乱数 6 桁を表示、スマホで入力）＋ボンディング（NVS 保存）。同じスマホの再ペアリングは古いボンドを消して受け付ける
- 状態 LED（WS2812, GPIO48, 明るさ 10/255, remkm と同じ RMT 直接駆動）：白 = 起動直後の 1 秒未満／紫点滅 = passkey ペアリング中／消灯 = 未接続／接続中は 1 秒中央値で 緑 = 机上（> -55）・青 = 中間・赤 = 離席（< -62）。しきい値はファームに固定（sobaunlockd の既定値と同じ）
- 注意：ESP32-S3 の ROM が `usb_write` などを定義しており、同名の関数はリンク時に黙って ROM 側に置き換わる（自作関数は `pusb_` 接頭辞）
