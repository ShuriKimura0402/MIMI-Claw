#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: 数回の録音を水増しする
================================
訂正データに入っている「同じ言葉」の録音を読み、話速・音量・雑音・前後の間を
振って大量の変種を作る。テキストは変えない。

  3 回の録音  ->  3000 件の学習データ

作ったものは augmented_manifest.jsonl に書き出す。
学習（zarigani_train_ear.py）はこれがあればこちらを使う。
評価（zarigani_eval_ear.py）は水増ししていない本物の録音で測るので、
「水増しで数字がよく見えているだけ」にはならない。

使い方（サンドボックス内）:
  PYTHONPATH=/tmp/.local/lib/python3.13/site-packages \
    python3 zarigani_augment_syns.py "こんばんは"
  PYTHONPATH=... python3 zarigani_augment_syns.py "こんばんは" 3000
"""

import os
import sys
import json
import math
import random
import shutil

sys.path.insert(0, "/tmp/.local/lib/python3.13/site-packages")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zarigani_common as Z

import warnings
warnings.filterwarnings("ignore")

DEFAULT_N = 3000
AUG_DIR      = f"{Z.WS}/augmented_audio"
AUG_MANIFEST = f"{Z.WS}/augmented_manifest.jsonl"

SR = Z.SAMPLE_RATE


def speed_perturb(y, rate):
    """リサンプリングで話速を変える。声の高さも一緒に動くので、
    話者のゆれに近い変化になる。位相ボコーダより桁違いに速い。"""
    import numpy as np
    n_out = int(round(len(y) / rate))
    if n_out < 2:
        return y
    # 線形補間だけで済ませる（1件あたり数ミリ秒）
    idx = np.linspace(0, len(y) - 1, n_out)
    return np.interp(idx, np.arange(len(y)), y).astype("float32")


def apply_gain(y, db):
    return (y * (10.0 ** (db / 20.0))).astype("float32")


def add_noise(y, snr_db):
    import numpy as np
    rms = float(np.sqrt((y ** 2).mean()) + 1e-9)
    noise_rms = rms / (10.0 ** (snr_db / 20.0))
    noise = np.random.randn(len(y)).astype("float32") * noise_rms
    return (y + noise).astype("float32")


def pad_edges(y, head_ms, tail_ms):
    import numpy as np
    head = np.zeros(int(SR * head_ms / 1000.0), dtype="float32")
    tail = np.zeros(int(SR * tail_ms / 1000.0), dtype="float32")
    return np.concatenate([head, y, tail])


def make_bar(done, total, width=20):
    pct = int(done / total * 100)
    filled = int(done / total * width)
    bar = "#" * filled + " " * (width - filled)
    return f"{done:5d}/{total} |{bar}| {pct:3d}%"


def main():
    import numpy as np
    import soundfile as sf

    if len(sys.argv) < 2 or not sys.argv[1].strip():
        Z.emit_error("水増ししたい言葉を引数に渡してください")
        sys.exit(1)

    text = sys.argv[1].strip()
    try:
        n_target = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_N
    except ValueError:
        n_target = DEFAULT_N
    n_target = max(10, min(n_target, 20000))

    sources = [r for r in Z.load_corrections() if r.get("text") == text]
    if not sources:
        Z.emit_error(
            f"「{text}」の録音が見つかりません",
            hint="先に『練習』で何回か録音してください",
            available=sorted({r.get("text", "") for r in Z.load_corrections()})[:10],
        )
        sys.exit(1)

    # 読み込み（数件なのでメモリに載せてしまう）
    waves = []
    for r in sources:
        p = r["audio_filepath"]
        if not os.path.exists(p):
            continue
        y, sr = sf.read(p, dtype="float32")
        if y.ndim > 1:
            y = y.mean(axis=1)
        waves.append(y)

    if not waves:
        Z.emit_error("録音ファイルが読めませんでした")
        sys.exit(1)

    # 作り直し（前回の残骸を消す）
    shutil.rmtree(AUG_DIR, ignore_errors=True)
    os.makedirs(AUG_DIR, exist_ok=True)

    random.seed()
    np.random.seed()

    rows = []
    bar_rows = []
    mark_every = max(1, n_target // 10)

    with open(AUG_MANIFEST, "w", encoding="utf-8") as mf:
        for i in range(n_target):
            y = waves[i % len(waves)]

            y = speed_perturb(y, random.uniform(0.85, 1.15))
            y = apply_gain(y, random.uniform(-8.0, 8.0))
            if random.random() < 0.6:
                y = add_noise(y, random.uniform(10.0, 40.0))
            y = pad_edges(y, random.uniform(0, 200), random.uniform(0, 200))

            peak = float(np.max(np.abs(y)) + 1e-9)
            if peak > 0.99:
                y = (y / peak * 0.99).astype("float32")

            out = os.path.join(AUG_DIR, f"aug_{i:06d}.wav")
            sf.write(out, y, SR, subtype="PCM_16")

            mf.write(json.dumps({
                "audio_filepath": out,
                "duration": round(len(y) / SR, 3),
                "text": text,
            }, ensure_ascii=False) + "\n")

            if (i + 1) % mark_every == 0 or i + 1 == n_target:
                bar = make_bar(i + 1, n_target)
                bar_rows.append(bar)
                # 走りながら画面に流す。
                # 終わってから JSON でまとめて返すだけだと、それを画面に
                # 出すかどうかがエージェント任せになる。実際、出さなく
                # なった。ここで直接流せば、ツールの出力としてそのまま
                # 見える。貼り直しより生々しいし、誰の判断も挟まらない。
                print(bar, flush=True)
                # 状態ファイルの更新は節目だけ（毎回書くと遅くなる）
                Z.set_state(mode="training", train_step=i + 1, train_total=n_target)

    total_bytes = sum(
        os.path.getsize(os.path.join(AUG_DIR, f)) for f in os.listdir(AUG_DIR)
    )

    Z.set_state(mode="listening")

    Z.emit(
        progress_bar=bar_rows,
        text=text,
        source_recordings=len(waves),
        generated=n_target,
        manifest=AUG_MANIFEST,
        megabytes=round(total_bytes / 1024 / 1024, 1),
    )


if __name__ == "__main__":
    main()
