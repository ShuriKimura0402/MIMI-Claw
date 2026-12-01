#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: 同じ言葉を繰り返し覚える
==================================
正解のテキストが先に分かっている状態で、届いた音声をそのまま
訂正データとして記録する。

耳（ASR）は走らせない。正解が分かっているので聞き取る必要がなく、
モデルの読み込みも起きないため一瞬で終わる。

使い方（サンドボックス内）:
  PYTHONPATH=/tmp/.local/lib/python3.13/site-packages \
    python3 zarigani_collect.py "ザリガニこんにちは"
"""

import os
import sys

sys.path.insert(0, "/tmp/.local/lib/python3.13/site-packages")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zarigani_common as Z

import warnings
warnings.filterwarnings("ignore")


def main():
    if len(sys.argv) < 2 or not sys.argv[1].strip():
        Z.emit_error("覚えさせたい正しいテキストを引数に渡してください")
        sys.exit(1)

    # 「約定（やくじょう）」のように読みが付いていたら分ける。
    # 学習の正解は漢字だけ、読みは喋るときに使う。
    correct_text, reading = Z.split_reading(sys.argv[1])

    src = Z.latest_inbound()
    if not src or not os.path.exists(src):
        Z.emit_error("音声ファイルが見つかりません", inbox=Z.INBOX)
        sys.exit(1)

    # 同じ音声を二重に記録しないよう、直前に取り込んだものと照合する
    state = Z.get_state()
    if state.get("last_collected") == os.path.basename(src):
        Z.emit(
            added=0,
            total=Z.count_corrections(),
            note="この音声はもう記録済みです。もう一度話しかけてください",
        )
        return

    # 前の練習の記録を片付ける。練習 1 回につき 1 つの言葉だけを残す。
    # 積み上げるとゲートが遅くなり、しかも平均に効果が出なくなる
    # （詳しくは zarigani_common.keep_only_phrase のコメント）。
    kept, dropped = Z.keep_only_phrase(correct_text)

    wav, seconds = Z.to_wav16k(src)
    rec = Z.append_correction(wav, "", correct_text, reading)
    total = Z.count_corrections()

    # この言葉が何件たまったか
    same = sum(1 for r in Z.load_corrections() if r.get("text") == correct_text)

    Z.set_state(
        mode="listening",
        heard=None,
        correction=correct_text,
        corrections=total,
        last_collected=os.path.basename(src),
    )

    Z.emit(
        added=1,
        text=correct_text,
        reading=reading,          # 喋るときはこちらを使う（無ければ None）
        same_phrase=same,
        total=total,
        cleared=dropped,          # 前の練習から片付けた件数
        seconds=round(seconds, 2),
        source=os.path.basename(src),
    )


if __name__ == "__main__":
    main()
