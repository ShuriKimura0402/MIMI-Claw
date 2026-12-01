#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: 品質ゲート
====================
新しく鍛えた耳（候補）が、今の耳より良くなっているかを確かめ、
合格したときだけザリガニに入れ替える。

2 つを測る:
  1. 狙った改善 — 訂正した言葉を、ちゃんと聞き取れるようになったか
  2. 劣化していないか — もともと聞けていた言葉を、聞けなくなっていないか

両方を満たしたときだけ合格。片方でも欠ければ、今の耳のまま残す。

評価と差し替えは GPU1 で行う。GPU0 の会話は止まらない。

使い方（サンドボックス内）:
  PYTHONPATH=/tmp/.local/lib/python3.13/site-packages \
    python3 zarigani_eval_ear.py
"""

import os
import sys
import json
import shutil

sys.path.insert(0, "/tmp/.local/lib/python3.13/site-packages")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zarigani_common as Z

Z.pin_gpu("train")          # torch を読み込む前に GPU1 に固定する

import logging
import warnings
logging.disable(logging.CRITICAL)
warnings.filterwarnings("ignore")

# 劣化の許容幅。もともと聞けていた言葉の CER がこれ以上悪化したら不合格。
REGRESSION_TOLERANCE = 0.02      # 2 ポイント


def bar(pct, width=24):
    """誤り率を棒にする。0% なら空、100% なら満タン。"""
    n = max(0, min(int(round(pct / 100 * width)), width))
    return "#" * n + " " * (width - n)


def show(line=""):
    """走りながら画面に流す。

    終わってから JSON で返すだけだと、それを画面に出すかどうかが
    エージェント任せになる。ここで直接流せば、ツールの出力として
    そのまま見える。数字が並ぶより、棒で見えた方が伝わる。
    """
    print(line, flush=True)


def transcribe_all(model_path, rows):
    """1 つのモデルで、評価用の音声をまとめて文字起こしする。"""
    import torch
    import nemo.collections.asr as nemo_asr
    from nemo.utils import logging as nlog
    nlog.setLevel(logging.CRITICAL)

    asr = nemo_asr.models.ASRModel.restore_from(model_path)
    asr.eval()

    results = []
    for i, r in enumerate(rows, 1):
        show(f"  聞き比べています {i}/{len(rows)}")
        out = asr.transcribe([r["audio_filepath"]], verbose=False)[0]
        hyp = (out.text if hasattr(out, "text") else out).strip()
        results.append({"ref": r["text"], "hyp": hyp})

    del asr
    torch.cuda.empty_cache()
    return results


def mean_cer(pairs):
    if not pairs:
        return None
    return sum(Z.cer(p["ref"], p["hyp"]) for p in pairs) / len(pairs)


def load_holdout():
    """劣化チェック用の評価セット。無ければ空で返す（その場合は改善だけ見る）。"""
    if not os.path.exists(Z.EVAL_MANIFEST):
        return []
    rows = []
    with open(Z.EVAL_MANIFEST, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main():
    if not os.path.exists(Z.EAR_CANDIDATE):
        Z.emit_error("候補の耳がありません。先に耳を鍛えてください", path=Z.EAR_CANDIDATE)
        sys.exit(1)
    if not os.path.exists(Z.EAR_CURRENT):
        Z.emit_error("今の耳が見つかりません", path=Z.EAR_CURRENT)
        sys.exit(1)

    corrections = Z.load_corrections()
    if not corrections:
        Z.emit_error("訂正データがありません")
        sys.exit(1)

    Z.set_state(mode="evaluating")

    # --- 1. 狙った改善: 訂正した言葉を聞き取れるようになったか -------
    show("今の耳で聞いています...")
    before = transcribe_all(Z.EAR_CURRENT, corrections)
    show("鍛えた耳で聞いています...")
    after = transcribe_all(Z.EAR_CANDIDATE, corrections)
    before_fix = mean_cer(before)
    after_fix  = mean_cer(after)
    improved   = after_fix < before_fix

    # --- 2. 劣化していないか ----------------------------------------
    holdout = load_holdout()
    before_hold = after_hold = None
    kept = True
    if holdout:
        before_hold = mean_cer(transcribe_all(Z.EAR_CURRENT, holdout))
        after_hold  = mean_cer(transcribe_all(Z.EAR_CANDIDATE, holdout))
        kept = (after_hold - before_hold) <= REGRESSION_TOLERANCE

    passed = bool(improved and kept)

    # --- 3. 合格したときだけ入れ替える ------------------------------
    swapped = False
    if passed:
        shutil.copy(Z.EAR_CURRENT, Z.EAR_BACKUP)   # 元に戻せるよう退避
        shutil.move(Z.EAR_CANDIDATE, Z.EAR_CURRENT)
        swapped = True

    pct = lambda v: None if v is None else round(v * 100, 2)

    Z.set_state(
        mode="listening",
        cer_before=pct(before_fix),
        cer_after=pct(after_fix),
        gate_passed=passed,
    )

    reason = (
        "訂正した言葉を聞き取れるようになり、他の言葉も聞けたままでした"
        if passed else
        ("訂正した言葉の聞き取りが良くなりませんでした" if not improved
         else "訂正した言葉は良くなりましたが、他の言葉の聞き取りが落ちました")
    )

    # --- 画面に出す -------------------------------------------------
    b, a = pct(before_fix) or 0.0, pct(after_fix) or 0.0
    show()
    show("=" * 44)
    show(f"  覚えさせた言葉  {corrections[0]['text']}")
    show("=" * 44)
    show(f"  鍛える前  {b:5.1f}%  |{bar(b)}|")
    show(f"  鍛えた後  {a:5.1f}%  |{bar(a)}|")
    show()
    for p0, p1 in zip(before, after):
        mark = "○" if Z.cer(p1["ref"], p1["hyp"]) < Z.cer(p0["ref"], p0["hyp"]) else " "
        show(f"  {mark} 前: {p0['hyp']}")
        show(f"    後: {p1['hyp']}")
    show()
    show(f"  {'合格 — 新しい耳に入れ替えました' if passed else '不合格 — 耳は前のままです'}")
    show("=" * 44)
    show()

    Z.emit(
        passed=passed,
        swapped=swapped,
        corrections=len(corrections),
        fix_cer_before=pct(before_fix),
        fix_cer_after=pct(after_fix),
        holdout_cer_before=pct(before_hold),
        holdout_cer_after=pct(after_hold),
        holdout_samples=len(holdout),
        reason=reason,
    )


if __name__ == "__main__":
    main()
