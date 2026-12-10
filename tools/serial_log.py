#!/usr/bin/env python3
"""Read the ESP32 serial output for N seconds; print it and optionally save it.

Each line is prefixed with host time (epoch seconds). Run with the ESP-IDF venv python
(after `. ~/esp/esp-idf/export.sh`), which has pyserial.

  python tools/serial_log.py -s 30 -o logs/1m.log
  python tools/serial_log.py --reset -s 10      # reset the board first to see boot logs
"""
import argparse
import glob
import sys
import time

import serial

S3 = "/dev/serial/by-id/usb-1a86_USB_Single_Serial_*-if00"  # glob pattern allowed

p = argparse.ArgumentParser()
p.add_argument("-p", "--port", default=S3)
p.add_argument("-b", "--baud", type=int, default=115200)
p.add_argument("-s", "--seconds", type=float, default=10)
p.add_argument("-o", "--out")
p.add_argument("--reset", action="store_true", help="pulse EN via RTS before reading")
a = p.parse_args()

ser = serial.Serial((glob.glob(a.port) or [a.port])[0], a.baud, timeout=0.2)
# drop stale lines buffered (also inside the USB-UART chip) while the port was closed
ser.reset_input_buffer()
t0 = time.time()
while time.time() - t0 < 0.3:
    ser.read(4096)
if a.reset:
    ser.dtr = False
    ser.rts = True
    time.sleep(0.1)
    ser.rts = False
out = open(a.out, "w") if a.out else None
end = time.time() + a.seconds
try:
    while time.time() < end:
        line = ser.readline()
        if not line:
            continue
        s = f"{time.time():.3f} {line.decode(errors='replace').rstrip()}"
        print(s, flush=True)
        if out:
            out.write(s + "\n")
            out.flush()
except KeyboardInterrupt:
    pass
finally:
    if out:
        out.close()
sys.exit(0)
