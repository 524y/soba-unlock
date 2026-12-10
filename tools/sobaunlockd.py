#!/usr/bin/env python3
"""soba unlock PC daemon (PoC): read RSSI from the ESP32 and lock / unlock the session.

Operation assumed: the phone lies on the desk while seated and is carried when leaving.
  ABSENT  : 5s median < --absent                             -> lock + monitor off (like Esc on
            the lock screen)
            (a BLE disconnect only clears the samples: no lock, no state change)
  PRESENT : 2s median > --present for --hold seconds, or 0.5s median > --strong (phone on the desk)
                                                             -> F24 tap via the ESP32 keyboard
            (screen on, idle timer reset; the lock screen gets it, not the apps) + unlock, only if WE
            locked it, or if a manual lock was followed by ABSENT (then treated like our lock);
            a manual lock while staying PRESENT is never auto-unlocked; --max-lock N limits
            it to N minutes
  approaching while our lock is up: 1s median > --screen     -> F24 once (monitor starts waking
            while the unlock is still being decided; nothing is unlocked); if no unlock follows and
            the 5s median of the samples since then drops below --absent -> monitor off again
  ESP32 key: a random key (--key file) is also kept in the ESP32's RAM, checked on every serial
            (re)connect and then replaced by a new one. The board stays powered while the PC is
            suspended or off, so only unplugging / swapping / reflashing it loses the key. On a
            mismatch, auto-unlock (and the early screen-on) stays off until trusted again: a
            dialog (kdialog) with trust buttons is shown while unlocked, or run `sobaunlockd.py --trust`.
            Never trusted automatically (the user may log in with the password after a swap).

Run inside the graphical session (needs WAYLAND_DISPLAY for kscreen-doctor):
  . ~/esp/esp-idf/export.sh >/dev/null; python tools/sobaunlockd.py --dry-run
Only phones whose pairing this daemon saw are used: a passkey request followed by a bonded
connection adds the peer's identity address to --peers; RSSI from any other phone, or from an
unencrypted connection, is ignored (a phone paired on another machine cannot lock/unlock here).
A passkey request (pairing) pops up a desktop notification (notify-send), closed when pairing ends.
Raw serial lines are appended to logs/sobaunlockd-YYYYMMDD.log (same format as serial_log.py).
"""
import argparse
import glob
import hmac
import os
import secrets
import statistics as st
import subprocess
import time
from collections import deque

import serial

# native USB CDC of the ESP32-S3 (the UART/CH343 port is for flashing only)
S3 = "/dev/serial/by-id/usb-sobaunlock_soba_unlock_*-if01"  # glob pattern allowed

p = argparse.ArgumentParser()
p.add_argument("--port", default=S3)
p.add_argument("--present", type=float, default=-55)
p.add_argument("--absent", type=float, default=-62)
p.add_argument("--hold", type=float, default=3, help="seconds PRESENT must hold before unlock")
p.add_argument("--strong", type=float, default=-45, help="0.5s median above this -> PRESENT at once")
p.add_argument("--screen", type=float, default=-60, help="1s median above this while locked -> screen on")
p.add_argument("--max-lock", type=float, default=0, help="minutes after which no auto-unlock (0 = no limit)")
p.add_argument("--session", help="logind session id (default: own graphical session)")
p.add_argument("--peers", default=os.path.expanduser("~/.config/sobaunlock/peers"),
               help="allowed phone identity addresses, one per line (pairings seen here are appended)")
p.add_argument("--key", default=os.path.expanduser("~/.config/sobaunlock/key"),
               help="key shared with the ESP32's RAM (rewritten on every check)")
p.add_argument("--trust", action="store_true", help="ask the running daemon to trust the connected ESP32")
p.add_argument("--dry-run", action="store_true", help="print actions, do not lock/unlock")
a = p.parse_args()
TRUST_REQ = a.key + ".trust"  # --trust: request file picked up by the running daemon
if a.trust:
    open(TRUST_REQ, "w").close()
    raise SystemExit("trust requested (see journalctl --user -u sobaunlockd)")


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def find_session():
    uid = str(os.getuid())
    out = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        f = line.split()
        if len(f) >= 4 and f[1] == uid and f[3].startswith("seat"):
            return f[0]
    raise SystemExit("no graphical session found; pass --session")


SID = a.session or find_session()
sim_locked = False


def is_locked():
    if a.dry_run:
        return sim_locked
    out = subprocess.run(["loginctl", "show-session", SID, "-p", "LockedHint", "--value"],
                         capture_output=True, text=True).stdout.strip()
    return out == "yes"


def run(cmd):
    log("ACTION " + " ".join(cmd) + (" (dry-run)" if a.dry_run else ""))
    if not a.dry_run:
        subprocess.run(cmd, capture_output=True)


def lock():
    global sim_locked
    sim_locked = True
    run(["loginctl", "lock-session", SID])
    # monitor off once the lock screen is up (turning it off earlier, the lock screen may wake it)
    for _ in range(20):
        if is_locked():
            break
        time.sleep(0.1)
    time.sleep(1)
    run(["kscreen-doctor", "--dpms", "off"])


def key_f24(why):
    # F24 (unassigned key) from the ESP32 keyboard: real input wakes the screen and resets the idle
    # timer; sent while still locked so it goes to the lock screen, not to an app
    log(f"ACTION key F24 (ESP32, {why})" + (" (dry-run)" if a.dry_run else ""))
    if not a.dry_run and ser is not None:
        try:
            ser.write(b"K")
        except (serial.SerialException, OSError) as e:
            log(f"key F24 failed ({e})")


def unlock():
    global sim_locked
    sim_locked = False
    key_f24("unlock")
    if not a.dry_run:
        time.sleep(0.2)
    run(["kscreen-doctor", "--dpms", "on"])
    run(["loginctl", "unlock-session", SID])


def load_peers():
    try:
        with open(a.peers) as fp:
            return {l.strip().lower() for l in fp if l.strip()}
    except FileNotFoundError:
        return set()


def add_peer(addr):
    os.makedirs(os.path.dirname(os.path.abspath(a.peers)), exist_ok=True)
    with open(a.peers, "a") as fp:
        fp.write(addr + "\n")
    peers.add(addr)


def save_key(k):
    os.makedirs(os.path.dirname(os.path.abspath(a.key)), exist_ok=True)
    tmp = a.key + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fp:
        fp.write(k + "\n")
    os.replace(tmp, a.key)


def load_key():
    try:
        with open(a.key) as fp:
            return fp.read().strip()
    except FileNotFoundError:
        return ""


def send_new_key(trust):
    global key_pending, key_trusting
    key_pending, key_trusting = secrets.token_hex(16), trust
    try:
        ser.write(b"S" + key_pending.encode())
    except (serial.SerialException, OSError) as e:
        log(f"key send failed ({e})")


def trust():
    if ser is None or key_q_t is not None:
        log("trust: ESP32 not connected / key not checked yet -> try again later")
        return
    log("trust requested -> new key to the ESP32")
    send_new_key(True)


def show_notify():
    global notify_proc
    try:
        last = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(a.key)))
        what = ("電源が切れた・抜き差し・書き換えのどれかが起きています。覚えがない場合は「信頼しない」を選び、"
                "ESP32 を確認してください。")
    except FileNotFoundError:
        last = "なし（初回）"
        what = "この PC にはまだ ESP32 のキーがありません。いま接続している ESP32 を信頼するか選んでください。"
    body = (f"前回のキー確認：{last}（ESP32 の起動から {key_dev_ms // 60000} 分）\n{what}\n"
            "スマホの Bluetooth 設定で \"soba unlock\" が「接続済み」になっているかも確認してください。\n"
            "それまで自動 unlock は止めています。")
    # kdialog, not notify-send -A: Ubuntu's AppArmor profile for notify-send denies GetCapabilities,
    # so its action buttons never show
    notify_proc = subprocess.Popen(["kdialog", "--title", "soba unlock：ESP32 を確認してください",
                                    "--yes-label", "この ESP32 を信頼する", "--no-label", "信頼しない",
                                    "--yesno", body])
    log("key mismatch notification shown")


peers = load_peers()
os.makedirs("logs", exist_ok=True)
raw = open(time.strftime("logs/sobaunlockd-%Y%m%d.log"), "a")
ser = None
log(f"session={SID} present>{a.present} absent<{a.absent} hold={a.hold}s "
    f"strong>{a.strong} screen>{a.screen} max_lock={a.max_lock}min dry_run={a.dry_run} peers={sorted(peers)}")

w2, w5 = deque(maxlen=20), deque(maxlen=50)  # 100ms samples
state = None          # "PRESENT" / "ABSENT"
auto_locked = False   # we locked the session and may unlock it
lock_t = 0.0
key_ok = False        # the ESP32 answered the key in --key: auto-unlock allowed
key_q_t = None        # time 'Q' was sent, until the key answer arrives
key_pending = None    # new key sent with 'S', saved to --key when the ESP32 acks it
key_trusting = False  # that new key comes from a trust (not a rotation)
key_dev_ms = 0        # ESP32 uptime at the key answer (for the notification)
need_notify = False   # key mismatch: show the trust notification while unlocked
notify_proc = None
present_since = None
screen_woken = False  # F24 already sent while approaching during this lock
last_poll = 0.0
popup_id = None       # passkey notification, closed when pairing ends (enc / disconnect)
peer = None           # identity address of the connected phone (from E,params)
enc_ok = False        # this connection is encrypted (bonded key or fresh pairing)
pairing = False       # passkey seen on this connection: the bonded peer will be added to peers
trusted = False       # peer in peers and encrypted: only then RSSI is used


def set_state(new, why):
    global state, auto_locked, lock_t, screen_woken, need_notify
    if new == state:
        return
    log(f"{state} -> {new} ({why})")
    state = new
    if new == "ABSENT":
        screen_woken = False
        if not is_locked():
            lock()
        elif not auto_locked:
            log("already locked (manual) -> adopt, may auto-unlock on return")
        auto_locked, lock_t = True, time.time()
    elif new == "PRESENT" and is_locked():
        if auto_locked and not key_ok:
            need_notify = True
            log("ESP32 key not confirmed -> no auto-unlock (trust it after unlocking by hand)")
        elif auto_locked and (a.max_lock <= 0 or time.time() - lock_t <= a.max_lock * 60):
            unlock()
        else:
            log("locked, but not by us or too long ago -> no auto-unlock")
        auto_locked = False


while True:
    if ser is None:
        try:
            ser = serial.Serial((glob.glob(a.port) or [a.port])[0], 115200, timeout=0.5)
            ser.reset_input_buffer()
            log("serial open")
            key_ok, key_q_t, key_pending = False, time.time() - 9, None  # 'Q' goes out below
        except (serial.SerialException, OSError):
            time.sleep(2)
            continue
    try:
        line = ser.readline()
    except (serial.SerialException, OSError) as e:
        # USB gone: forget samples, keep state (no lock/unlock on serial loss), retry open.
        # The device may be swapped or reflashed: no auto-unlock until the key is checked again.
        log(f"serial lost ({e}); retrying")
        key_ok = False
        ser.close(); ser = None
        w2.clear(); w5.clear(); present_since = None
        continue
    now = time.time()
    if key_q_t is not None and now - key_q_t > 3:  # ask (again: lines are dropped until the port is up)
        key_q_t = now
        try:
            ser.write(b"Q")
        except (serial.SerialException, OSError):
            pass
    if line:
        s = line.decode(errors="replace").rstrip()
        f = s.split(",")
        raw.write(f"{now:.3f} " + (",".join(f[:3]) + ",*" if len(f) > 3 and f[2] == "key" else s) + "\n")
        raw.flush()
        if f[0] == "E" and len(f) > 3 and f[2] == "key" and key_q_t is not None:
            key_q_t = None
            k = load_key()
            if k and hmac.compare_digest(f[3].encode(), k.encode()):
                key_ok, need_notify = True, False
                log("ESP32 key ok")
                send_new_key(False)
            else:
                key_dev_ms = int(f[1]) if f[1].isdecimal() else 0
                # "ESP32 has none" = the board lost power (unplugged / swapped / reflashed) since the last key
                log(f"ESP32 key mismatch (key file: {'yes' if k else 'none'}, ESP32: "
                    f"{'none' if f[3] == '-' else 'a key'}) -> no auto-unlock until trusted")
                need_notify = True
        elif f[0] == "E" and len(f) > 2 and f[2] == "key_set" and key_pending:
            save_key(key_pending)
            key_pending = None
            if key_trusting:
                key_ok, need_notify = True, False
                log("ESP32 trusted (new key saved)")
        if popup_id and f[0] == "E" and len(f) > 2 and f[2] in ("enc", "disconnect"):
            subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                            "--object-path", "/org/freedesktop/Notifications",
                            "--method", "org.freedesktop.Notifications.CloseNotification", popup_id],
                           capture_output=True)
            popup_id = None
        if f[0] == "E" and len(f) > 2 and f[2] in ("params", "enc", "disconnect", "connect"):
            if f[2] == "params":
                kv = dict(x.split("=", 1) for x in f[3:] if "=" in x)
                peer = kv.get("peer", "").lower() or None
                if kv.get("bonded") == "1":
                    enc_ok = True
                    if pairing and peer and peer not in peers:
                        add_peer(peer)
                        log(f"paired here -> peer {peer} allowed")
                    pairing = False
            elif f[2] == "enc":
                enc_ok = len(f) > 3 and f[3] == "0"
            else:
                peer, enc_ok, pairing = None, False, False
            t = enc_ok and peer in peers
            if peer and (t != trusted or (enc_ok and not t and f[2] == "enc")):
                log(f"peer {peer} " + ("trusted" if t else "not trusted: RSSI ignored"))
            trusted = t
        if f[0] == "E" and len(f) > 2 and f[2] == "disconnect":
            # no lock here: out-of-range disconnects (0x208) come after the RSSI already went ABSENT;
            # disconnects at desk level are BT off / re-pairing while seated (0x213). Idle lock covers the rest.
            w2.clear(); w5.clear(); present_since = None
            log(f"ble disconnect {f[3] if len(f) > 3 else ''} (state stays {state})")
        elif f[0] == "E" and len(f) > 2 and f[2] == "connect":
            log("ble connect")
        elif f[0] == "E" and len(f) > 3 and f[2] == "passkey":
            # popup also in --dry-run (it only shows the number); critical = stays until pairing ends
            log(f"passkey {f[3]}")
            pairing = True
            popup_id = subprocess.run(["notify-send", "-p", "-a", "soba unlock", "-u", "critical",
                                       "BLE ペアリング", f"パスキー: {f[3]}"],
                                      capture_output=True, text=True).stdout.strip() or None
        elif f[0] == "R" and trusted and len(f) == 3 and f[2].lstrip("-").isdecimal() and f[2].isascii():
            r = int(f[2]); w2.append(r); w5.append(r)
            m2 = st.median(w2) if len(w2) == w2.maxlen else None
            m5 = st.median(w5) if len(w5) == w5.maxlen else None
            m1 = st.median(list(w2)[-10:]) if len(w2) >= 10 else None
            m05 = st.median(list(w2)[-5:]) if len(w2) >= 5 else None
            if m5 is not None and m5 < a.absent:
                if state == "ABSENT" and screen_woken:
                    screen_woken = False  # came near but left again without unlocking
                    log(f"left again (med5s={m5:.0f}) -> monitor off")
                    run(["kscreen-doctor", "--dpms", "off"])
                set_state("ABSENT", f"med5s={m5:.0f}")
            if state == "ABSENT" and auto_locked and key_ok and not screen_woken and m1 is not None and m1 > a.screen:
                screen_woken = True
                w5.clear()  # judge "left again" only on samples after the screen came on
                key_f24(f"approaching, med1s={m1:.0f}")
            if m2 is not None and m2 > a.present:
                present_since = present_since or now
            else:
                present_since = None
            why = (f"med2s={m2:.0f} for {a.hold:g}s" if present_since and now - present_since >= a.hold
                   else f"med0.5s={m05:.0f}" if m05 is not None and m05 > a.strong else None)
            if why and state != "PRESENT":
                set_state("PRESENT", why)
                w5.clear()  # old far samples would re-lock right after the unlock
    # notice manual unlock (forget our lock) every 2s; skip right after our own lock
    if now - last_poll > 2 and now - lock_t > 5:
        last_poll = now
        locked = is_locked()
        if auto_locked and not locked:
            log("unlocked by user")
            auto_locked = False
        if os.path.exists(TRUST_REQ):
            os.remove(TRUST_REQ)
            trust()
        if need_notify and not key_ok and notify_proc is None and ser is not None and key_q_t is None and not locked:
            show_notify()
    if notify_proc is not None and notify_proc.poll() is not None:
        act = "trust" if notify_proc.returncode == 0 else "no"  # kdialog --yesno: 0 = yes
        notify_proc, need_notify = None, False
        log(f"notification answered: {act}")
        if act == "trust":
            trust()
