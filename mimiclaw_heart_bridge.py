#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MIMIClaw: ハートと箱をつなぐ
============================
ザリガニの状態（箱の /state）を 0.5 秒ごとに読んで、
ATOM Lite に 1 文字送る。胸のハートが状態どおりに光る。

  待機        b  桃
  聞いている  l  水色
  考えている  t  橙
  話している  p  緑
  覚えている  r  紫
  測っている  e  白
  合格        g  緑に3回       （1 度だけ送る）
  不合格      x  赤に2回       （1 度だけ送る）

先にトンネルを張っておくこと:
  ssh -N -L 8900:172.18.0.3:8900 precise-salmon-grouse

使い方（個人 Mac）:
  python3 mimiclaw_heart_bridge.py
  python3 mimiclaw_heart_bridge.py --port /dev/cu.usbserial-89524B2B4F
"""

import os
import sys
import json
import time
import glob
import argparse
import urllib.request

try:
    import serial
except ImportError:
    print("pyserial が要ります:  pip install pyserial")
    sys.exit(1)

URL   = os.environ.get("ZARIGANI_EAR_URL", "http://127.0.0.1:8900")
EVERY = 0.5
BAUD  = 115200

# 箱の mode を、ハートの文字に移す
LETTER = {
    "idle":       b"b",
    "listening":  b"l",
    "thinking":   b"t",
    "speaking":   b"p",
    "training":   b"r",
    "evaluating": b"e",
}


def find_port():
    """挿してある ATOM Lite を探す。"""
    for pat in ("/dev/cu.usbserial-*", "/dev/cu.wchusbserial-*", "/dev/cu.SLAB_USBtoUART*"):
        found = sorted(glob.glob(pat))
        if found:
            return found[0]
    return None


def fetch():
    try:
        with urllib.request.urlopen(URL.rstrip("/") + "/state", timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    port = args.port or find_port()
    if not port:
        print("ATOM Lite が見つかりません。USB を挿してから、もう一度。")
        sys.exit(1)

    ser = serial.Serial(port, BAUD, timeout=0.2)
    time.sleep(2.0)          # ESP32 が立ち上がるまで待つ（挿した直後はリセットがかかる）
    print(f"つながりました: {port}")

    last_letter = None
    last_gate = None         # 合否は変わった瞬間に 1 度だけ送る
    silent_since = None      # 箱に届かなくなってからの秒数

    while True:
        st = fetch()

        if st is None:
            # 箱に届かない。待機の色のまま置いておく（消すと壊れたように見える）
            if silent_since is None:
                silent_since = time.time()
            letter = b"b"
            gate = None
        else:
            silent_since = None
            letter = LETTER.get(st.get("mode") or "idle", b"b")
            gate = st.get("gate_passed")

        # 合否が出たら、そちらを優先して 1 度だけ送る
        if gate is not None and gate != last_gate:
            flash = b"g" if gate else b"x"
            ser.write(flash)
            if not args.quiet:
                print(f"{'合格' if gate else '不合格'} -> {flash.decode()}")
            last_gate = gate
            last_letter = None          # 光り終わったら待機に戻るので、次で送り直す
            time.sleep(1.2)
            continue

        if gate is None:
            last_gate = None

        if letter != last_letter:
            ser.write(letter)
            if not args.quiet:
                print(f"{(st or {}).get('mode', '—')} -> {letter.decode()}")
            last_letter = letter

        time.sleep(EVERY)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
