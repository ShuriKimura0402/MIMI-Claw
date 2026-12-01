#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: エージェント本来の口を開ける
======================================
OpenClaw は TTS を最初から持っているが、既定では無効になっている。
openclaw.json に tts ブロックを足して、xAI の鍵を渡す。

  tts.auto = "always"  返事が全部そのまま音声になる
  tts.provider = "xai" 前から使っている xAI TTS（voice=eve）

今までは zarigani_speak.py で mp3 を作ってエージェントに添付させていた。
それは回り道で、本来の口はここにある。

鍵は .xai_key から読む。画面には出さない。
設定は書き換える前に必ず控えを取る。壊れたら --undo で戻る。

使い方（サンドボックス内）:
  python3 zarigani_enable_tts.py          今の状態を見るだけ
  python3 zarigani_enable_tts.py --on     tts ブロックを入れる
  python3 zarigani_enable_tts.py --undo   いちばん新しい控えに戻す
"""

import os
import sys
import json
import glob
import time
import shutil

CONFIG = "/sandbox/.openclaw/openclaw.json"
KEY    = "/sandbox/.openclaw/workspace/.xai_key"

VOICE    = os.environ.get("ZARIGANI_VOICE", "eve")
LANGUAGE = os.environ.get("ZARIGANI_LANG", "ja")


def load():
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def backups():
    return sorted(glob.glob(CONFIG + ".bak.*"))


def show(d, note=""):
    tts = d.get("tts")
    print(f"設定        : {CONFIG}")
    print(f"トップレベル : {', '.join(sorted(d))}")
    if tts is None:
        print("tts        : 無し（エージェントは喋らない）")
    else:
        safe = json.loads(json.dumps(tts))
        # 鍵は伏せて表示する
        for p in safe.get("providers", {}).values():
            if isinstance(p, dict) and p.get("apiKey"):
                p["apiKey"] = "***（" + str(len(p["apiKey"])) + "文字）"
        print("tts        : " + json.dumps(safe, ensure_ascii=False))
    b = backups()
    print(f"控え        : {len(b)} 個" + (f"（最新 {os.path.basename(b[-1])}）" if b else ""))
    if note:
        print(note)


def turn_on():
    if not os.path.exists(KEY):
        print(f"✗ 鍵がありません: {KEY}")
        sys.exit(1)
    key = open(KEY, encoding="utf-8").read().strip()
    if not key:
        print("✗ 鍵が空です")
        sys.exit(1)

    d = load()

    # 控えを取る。書き換える前に必ず。
    bak = f"{CONFIG}.bak.{time.strftime('%m%d-%H%M%S')}"
    shutil.copy(CONFIG, bak)

    d["tts"] = {
        "auto": "always",          # 返事を全部そのまま音声にする
        "provider": "xai",
        "providers": {
            "xai": {
                "apiKey": key,
                "speakerVoice": VOICE,
                "lang": LANGUAGE,
            }
        },
    }

    # 一時ファイルに書いてから読み直し、壊れていないことを確かめて置き換える。
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    with open(tmp, encoding="utf-8") as f:
        json.load(f)               # ここで落ちれば本体は無傷のまま
    os.replace(tmp, CONFIG)

    print(f"✓ tts を入れました（控え: {os.path.basename(bak)}）")
    show(load())
    print()
    print("次: Telegram で /tts status を打つ。")
    print("    変わらなければ gateway を再起動してからもう一度。")
    print("    それでもダメなら python3 zarigani_enable_tts.py --undo で戻せます。")


def undo():
    b = backups()
    if not b:
        print("✗ 控えがありません")
        sys.exit(1)
    newest = b[-1]
    shutil.copy(newest, CONFIG)
    print(f"✓ {os.path.basename(newest)} に戻しました")
    show(load())


def main():
    if "--undo" in sys.argv:
        undo()
    elif "--on" in sys.argv:
        turn_on()
    else:
        show(load(), "\n入れるときは --on、戻すときは --undo")


if __name__ == "__main__":
    main()
