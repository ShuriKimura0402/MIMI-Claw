#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: 耳を鍛える
====================
溜まった訂正データで ASR を追加学習し、候補の耳を作る。
この段階では、まだザリガニの耳は差し替えない（評価が通ってから）。

  入力: corrections.jsonl（聞き間違いを直したペア）
  出力: ear_candidate.nemo（まだ入れていない、新しい耳）

学習は GPU1 で行う。GPU0 の会話は止まらない。

使い方（サンドボックス内）:
  PYTHONPATH=/tmp/.local/lib/python3.13/site-packages \
    python3 zarigani_train_ear.py          # 既定 100 ステップ
  PYTHONPATH=... python3 zarigani_train_ear.py 200
"""

import os
import sys
import json

sys.path.insert(0, "/tmp/.local/lib/python3.13/site-packages")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zarigani_common as Z

Z.pin_gpu("train")          # torch を読み込む前に GPU1 に固定する

import logging
import warnings
logging.disable(logging.CRITICAL)
warnings.filterwarnings("ignore")

DEFAULT_STEPS = 100
BATCH_SIZE    = int(os.environ.get("ZARIGANI_BATCH", "4"))
LEARNING_RATE = float(os.environ.get("ZARIGANI_LR", "5e-5"))
MIN_CORRECTIONS = 3         # これ未満だと学習しても意味がないので止める


def build_manifest(rows, path):
    """訂正データを NeMo のマニフェスト形式で書き出す。"""
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({
                "audio_filepath": r["audio_filepath"],
                "duration": r["duration"],
                "text": r["text"],
            }, ensure_ascii=False) + "\n")
    return path


def make_progress_callback(total_steps, start_step, rows_out):
    """1 ステップごとに状態ファイルを更新し、進捗バーの行を組み立てる。

    Lightning の進捗バーは 1 エポック基準（分母が訓練データ件数）になるので、
    ここでは「鍛えたステップ数 / 目標ステップ数」に組み直す。
    """
    import lightning.pytorch as pl

    class Progress(pl.Callback):
        def on_train_batch_end(self, trainer, pl_module, outputs, batch, batch_idx):
            done = trainer.global_step - start_step
            if done < 1 or done > total_steps:
                return

            loss = None
            try:
                loss = float(trainer.callback_metrics.get("train_loss", float("nan")))
            except Exception:
                pass

            Z.set_state(
                mode="training",
                train_step=done,
                train_total=total_steps,
                **({"loss_end": round(loss, 4)} if loss == loss else {})   # NaN を弾く
            )

            pct = int(done / total_steps * 100)
            filled = int(done / total_steps * 20)
            bar = "█" * filled + " " * (20 - filled)
            gstep = trainer.global_step
            line = f"step {done:3d}/{total_steps} |{bar}| {pct:3d}%  global_step {gstep:,}"
            if loss == loss:
                line += f"  loss {loss:.4f}"
            rows_out.append(line)

            # 走りながら画面に流す（20 本くらいに間引いて）。
            # loss が下がっていくのが見えることが、「本当に学習している」
            # という唯一の証拠になる。終わってから JSON で返すだけだと、
            # それを見せるかどうかがエージェント任せになってしまう。
            every = max(1, total_steps // 20)
            if done % every == 0 or done == total_steps:
                print(line, flush=True)

    return Progress()


def thin(rows, keep=20):
    """進捗バーの行を keep 本に間引く。エージェントに渡すのはこの本数だけ。"""
    n = len(rows)
    if n == 0:
        return []
    if n <= keep:
        return rows
    idx = [round(i * (n - 1) / (keep - 1)) for i in range(keep)]
    seen, out = set(), []
    for i in idx:
        if i not in seen:
            seen.add(i)
            out.append(rows[i])
    return out


def main():
    try:
        steps = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_STEPS
    except ValueError:
        steps = DEFAULT_STEPS
    steps = max(10, min(steps, 2000))

    corrections = Z.load_corrections()
    if len(corrections) < MIN_CORRECTIONS:
        Z.emit_error(
            f"訂正データが {len(corrections)} 件しかありません。"
            f"{MIN_CORRECTIONS} 件以上たまってから鍛えてください",
            corrections=len(corrections),
        )
        sys.exit(1)

    if not os.path.exists(Z.EAR_CURRENT):
        Z.emit_error("今の耳が見つかりません", path=Z.EAR_CURRENT)
        sys.exit(1)

    Z.set_state(mode="training", train_step=0, train_total=steps,
                corrections=len(corrections), loss_start=None, loss_end=None)

    os.makedirs(Z.EAR_EXPDIR, exist_ok=True)

    # 水増し済みのデータがあればそちらで学習する。
    # 評価（zarigani_eval_ear.py）は水増ししていない本物の録音で測るので、
    # 「水増しで数字がよく見えているだけ」にはならない。
    aug_manifest = f"{Z.WS}/augmented_manifest.jsonl"
    if os.path.exists(aug_manifest) and os.path.getsize(aug_manifest) > 0:
        manifest = aug_manifest
        with open(aug_manifest, encoding="utf-8") as f:
            n_train = sum(1 for line in f if line.strip())
        used_augmented = True
    else:
        manifest = build_manifest(corrections, os.path.join(Z.EAR_EXPDIR, "train_manifest.json"))
        n_train = len(corrections)
        used_augmented = False

    # --- モデルを読み、訂正データで追加学習する ----------------------
    import torch
    import lightning.pytorch as pl
    import nemo.collections.asr as nemo_asr
    from nemo.utils import logging as nlog
    nlog.setLevel(logging.CRITICAL)

    asr = nemo_asr.models.ASRModel.restore_from(Z.EAR_CURRENT)

    # 要確認: streaming ASR 0.6B の訓練設定（batch_size・学習率）は
    # 実機で 1 度回してから詰める。少数データなので小さめに置いている。
    # --- 訂正データは数件しかないので、音声を加工して水増しする --------
    # 話速をずらす・音量をずらす・わずかに雑音を足す。テキストは変えない。
    # 同じ 1 件が毎回ちがう音で出てくるので、その録音そのものへの
    # 過学習を抑えつつ、言葉だけを覚えさせられる。
    augmentor = {
        "speed": {
            "prob": 0.8,
            "sr": Z.SAMPLE_RATE,
            "resample_type": "kaiser_fast",
            "min_speed_rate": 0.9,
            "max_speed_rate": 1.1,
            "num_rates": 5,
        },
        "gain": {
            "prob": 0.5,
            "min_gain_dbfs": -6.0,
            "max_gain_dbfs": 6.0,
        },
        "white_noise": {
            "prob": 0.3,
            "min_level": -90,
            "max_level": -46,
        },
    }
    if os.environ.get("ZARIGANI_NO_AUGMENT"):
        augmentor = None

    # 文字モデル（EncDecCTCModel）は、文字を数字に直す辞書を
    # 学習データ設定に渡さないと、正解の文字が全部落ちて長さ 0 になる。
    # BPE モデルはトークナイザを内蔵しているので要らない。
    #
    # これを渡し忘れると、空の正解に対して「何も言うな」を学習してしまう。
    # loss はほぼ 0 まで下がる（空の正解に blank を返す確率はほぼ 1 なので）が、
    # 推論すると空文字しか返らない。実測:
    #
    #   labels なし  正解の長さ [0, 0]  loss 0.04  -> 出力 ''
    #   labels あり  正解の長さ [6, 6]
    #
    # loss が下がっているのに聞き取れない、という形で壊れるので気づきにくい。
    # 学習率や凍結をいくら変えても直らなかったのはこれが理由。
    train_cfg = {
        "manifest_filepath": manifest,
        "sample_rate": Z.SAMPLE_RATE,
        "batch_size": BATCH_SIZE,
        "shuffle": True,
        "num_workers": 0,          # seccomp 下では multiprocessing が使えない
        "pin_memory": False,
        **({"augmentor": augmentor} if augmentor else {}),
    }

    vocab = getattr(getattr(asr, "decoder", None), "vocabulary", None)
    using_labels = False
    if vocab is not None and not getattr(asr, "tokenizer", None):
        train_cfg["labels"] = list(vocab)
        using_labels = True

    asr.setup_training_data(train_data_config=train_cfg)

    # 渡した正解がちゃんと文字になっているか、1 バッチだけ見て確かめる。
    # ここが 0 のまま学習を始めても、時間を捨てるだけなので止める。
    try:
        probe = next(iter(asr._train_dl))
        target_len = [int(x) for x in probe[3]]
    except Exception:
        target_len = None

    if target_len is not None and all(x == 0 for x in target_len):
        Z.emit_error(
            "学習データの正解が空です。このまま学習しても何も覚えません",
            model_class=type(asr).__name__,
            vocab_size=(len(vocab) if vocab is not None else None),
            labels_passed=using_labels,
        )
        sys.exit(1)

    # SpecAugment（周波数と時間のマスク）はモデル側に入っていれば学習時に効く。
    # 入っているかどうかを結果に出して、あとから判断できるようにする。
    spec_aug = getattr(asr, "spec_augmentation", None) is not None

    asr.setup_optimization(optim_config={
        "name": "adamw",
        "lr": LEARNING_RATE,
        "betas": [0.9, 0.999],
        "weight_decay": 1e-4,
    })

    start_step = 0
    rows = []
    cb = make_progress_callback(steps, start_step, rows)

    trainer = pl.Trainer(
        devices=1,
        accelerator="gpu",
        max_steps=steps,
        max_epochs=-1,
        enable_checkpointing=False,
        logger=False,
        enable_progress_bar=False,      # 自前の進捗だけを出す
        enable_model_summary=False,
        callbacks=[cb],
    )
    asr.set_trainer(trainer)

    loss_start = None
    trainer.fit(asr)

    # --- 候補として保存する（まだ差し替えない）----------------------
    asr.save_to(Z.EAR_CANDIDATE)
    del asr
    torch.cuda.empty_cache()

    state = Z.get_state()
    Z.set_state(mode="evaluating", train_step=steps, train_total=steps)

    Z.emit(
        progress_bar=thin(rows, 20),
        corrections=len(corrections),
        steps_trained=steps,
        augmented=bool(augmentor),
        train_samples=n_train,
        used_augmented_data=used_augmented,
        spec_augment=spec_aug,
        learning_rate=LEARNING_RATE,
        batch_size=BATCH_SIZE,
        labels_passed=using_labels,
        target_lengths=target_len,
        loss_end=state.get("loss_end"),
        candidate=Z.EAR_CANDIDATE,
        note="候補の耳ができました。品質ゲートを通してから入れ替えます",
    )


if __name__ == "__main__":
    main()
