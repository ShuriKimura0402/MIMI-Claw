#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: 覚えたか確かめる
==========================
鍛えたばかりの言葉を、**学習に使っていない新しい発話**で聞き取れるか試す。

品質ゲート（zarigani_eval_ear.py）は、学習の種にした 3 回の録音そのもので
測っている。あれが証明するのは「その 3 つの音声を覚えた」ことまでで、
「その言葉を聞き取れるようになった」ことではない。暗記と理解の区別がつかない。

ここでは、今しゃべったばかりの音声で測る。学習に一度も使っていないので、
通れば暗記ではない。別の人（合成音声など）の声で通れば、なお強い。

狙う言葉は corrections.jsonl から自動で分かる（直前に練習した言葉）。

使い方（サンドボックス内）:
  PYTHONPATH=/tmp/.local/lib/python3.13/site-packages \
    python3 zarigani_verify.py              直近に鍛えた言葉で測る
  PYTHONPATH=... python3 zarigani_verify.py 建玉    言葉を指定する
"""

import os
import sys
import json
import collections

sys.path.insert(0, "/tmp/.local/lib/python3.13/site-packages")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zarigani_common as Z

EAR_URL = os.environ.get("ZARIGANI_EAR_URL", "http://127.0.0.1:8900")
PASS_CER = float(os.environ.get("ZARIGANI_VERIFY_CER", "0.20"))


def target_word():
    """直近に練習した言葉と、その読み。corrections.jsonl から拾う。"""
    rows = Z.load_corrections()
    if not rows:
        return None, None
    word = collections.Counter(r["text"] for r in rows).most_common(1)[0][0]
    reading = next((r.get("reading") for r in rows
                    if r.get("text") == word and r.get("reading")), None)
    return word, reading


def ask_server(path):
    import urllib.request
    with open(path, "rb") as f:
        raw = f.read()
    req = urllib.request.Request(
        EAR_URL.rstrip("/") + "/listen", data=raw, method="POST",
        headers={"Content-Type": "application/octet-stream",
                 "X-Audio-Format": os.path.splitext(path)[1].lstrip(".") or "ogg"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def ask_self(path):
    Z.pin_gpu("infer")
    import logging, warnings
    logging.disable(logging.CRITICAL)
    warnings.filterwarnings("ignore")
    import nemo.collections.asr as nemo_asr
    from nemo.utils import logging as nlog
    nlog.setLevel(logging.CRITICAL)

    wav, seconds = Z.to_wav16k(path)
    asr = nemo_asr.models.ASRModel.restore_from(Z.EAR_CURRENT)
    asr.eval()
    out = asr.transcribe([wav], verbose=False)[0]
    return {"heard": (out.text if hasattr(out, "text") else out).strip(),
            "seconds": round(seconds, 2)}


def main():
    if len(sys.argv) > 1:
        want, reading = Z.split_reading(sys.argv[1])
    else:
        want, reading = target_word()
    if not want:
        Z.emit_error("確かめる言葉が分かりません",
                     hint="先に『耳を鍛えて』で何か覚えさせてください")
        sys.exit(1)

    src = Z.latest_inbound()
    if not src or not os.path.exists(src):
        Z.emit_error("音声が見つかりません", inbox=Z.INBOX)
        sys.exit(1)

    # この音声が学習に使われていないことを確かめる。
    # 練習で録った音声は corrections_audio に退避してあるので、
    # inbound のいちばん新しいものは必ず「今しゃべったもの」になる。
    used = {os.path.basename(r.get("audio_filepath", "")) for r in Z.load_corrections()}

    res = ask_server(src)
    via = "常駐"
    if res is None:
        res = ask_self(src)
        via = "自前"

    heard = res.get("heard", "")
    cer = Z.cer(want, heard)
    ok = cer <= PASS_CER

    Z.set_state(mode="listening", heard=heard)

    Z.emit(
        target=want,
        reading=reading,          # 喋るときはこちらを使う（無ければ None）
        heard=heard,
        cer=round(cer * 100, 2),
        ok=ok,
        fresh=os.path.basename(src) not in used,   # 学習に使っていない音声か
        seconds=res.get("seconds"),
        took=res.get("took"),
        via=via,
        note=("学習に使っていない新しい発話で聞き取れました。暗記ではありません"
              if ok else
              "まだ聞き取れていません。もう一度鍛えるか、言い方を変えて試してください"),
    )


if __name__ == "__main__":
    main()
