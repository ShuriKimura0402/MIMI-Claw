#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: 練習の記録を片付ける
==============================
練習の記録（corrections.jsonl）と、そこから作った水増しデータを片付ける。

ふだんは zarigani_collect.py が練習のたびに自動で片付けるので、
これを使うのは次の 2 つの場面だけ。

  1. すでに溜まってしまった記録を、1 つの言葉に絞りたいとき
  2. リハの前に、まるごと空にしたいとき

使い方（サンドボックス内）:
  PYTHONPATH=/tmp/.local/lib/python3.13/site-packages \\
    python3 zarigani_reset.py                     # 今の中身を見るだけ
  PYTHONPATH=... python3 zarigani_reset.py 'ザリガニくん'   # この言葉だけ残す
  PYTHONPATH=... python3 zarigani_reset.py --all            # 練習の記録を全部消す
  PYTHONPATH=... python3 zarigani_reset.py --factory        # 耳ごと出荷状態に戻す
"""

import os
import sys
import json
import shutil
import collections

sys.path.insert(0, "/tmp/.local/lib/python3.13/site-packages")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zarigani_common as Z

AUG_DIR      = f"{Z.WS}/augmented_audio"
AUG_MANIFEST = f"{Z.WS}/augmented_manifest.jsonl"

# 一度も鍛えていない、50 万件そのままの耳。本番前にここへ戻す。
EAR_PRISTINE = f"{Z.WS}/ear_pristine.nemo"

# 音声が溜まる場所。inbound と staged は実体が別なので、両方消さないと残る。
AUDIO_DIRS = (
    ("inbound",   Z.INBOX),
    ("staged",    f"{Z.WS}/media/inbound"),
    ("voice_in",  Z.VOICE_IN),
    ("voice_out", Z.VOICE_OUT),
)


def clear_augmented():
    """水増しデータを消す。残しておくと、前の言葉のまま学習してしまう。"""
    n = 0
    if os.path.isdir(AUG_DIR):
        n = len(os.listdir(AUG_DIR))
        shutil.rmtree(AUG_DIR, ignore_errors=True)
    if os.path.exists(AUG_MANIFEST):
        os.remove(AUG_MANIFEST)
    return n


def clear_audio_folders():
    """やりとりした音声を片付ける。消した件数を返す。

    ディスクのためではなく、取り違えを防ぐため。

    zarigani_listen.py などは latest_inbound() で「いちばん新しい音声」を
    読む。古い音声が残っていると、録音していないのに前の音声を読んでしまい、
    「さっき話していないのに聞き取り結果が出る」という形で間を取られる。
    空にしておけば、次に吹き込んだものが必ず 1 件目になる。

      inbound   Telegram から届いた音声（聞き取りが読むのはここ）
      staged    OpenClaw が自分用に控えた同じ音声。実体が別なので
                inbound を消しても残る。私たちのスクリプトは読まないが、
                誰も消さないので音声を送るたびに増え続ける
      voice_in  16kHz に変換した入力
      voice_out TTS が作った返事
    """
    counts = {}
    for key, d in AUDIO_DIRS:
        n = 0
        if os.path.isdir(d):
            for name in os.listdir(d):
                p = os.path.join(d, name)
                try:
                    if os.path.isdir(p):
                        shutil.rmtree(p)      # staged- は中にファイルを抱えている
                    else:
                        os.remove(p)
                    n += 1
                except OSError:
                    pass
        counts[key] = n
    return counts


def wipe_practice(rows):
    """練習の記録・水増しデータ・やりとりした音声を消す。"""
    if os.path.exists(Z.CORRECTIONS):
        shutil.copy(Z.CORRECTIONS, Z.CORRECTIONS + ".bak")
        os.remove(Z.CORRECTIONS)
    shutil.rmtree(f"{Z.WS}/corrections_audio", ignore_errors=True)
    n_aug = clear_augmented()
    if os.path.exists(Z.EAR_CANDIDATE):
        os.remove(Z.EAR_CANDIDATE)      # 古い候補が入れ替わる事故を防ぐ

    # 学習の作業場所。中のマニフェストは、消した音声を指したまま残る。
    # 容量は数 KB だが、古いマニフェストを読んでしまう事故を防ぐために消す。
    # 学習は enable_checkpointing=False で回しているので、
    # ここに .ckpt は書かれない（残るのは json だけ）。
    shutil.rmtree(Z.EAR_EXPDIR, ignore_errors=True)
    audio = clear_audio_folders()
    return n_aug, audio


def main():
    rows = Z.load_corrections()
    counts = collections.Counter(r["text"] for r in rows)

    # --- 引数なし: 今の中身を見せるだけ -----------------------------
    if len(sys.argv) < 2:
        n_audio = {k: (len(os.listdir(d)) if os.path.isdir(d) else 0)
                   for k, d in AUDIO_DIRS}
        Z.emit(
            total=len(rows),
            phrases=[{"text": t, "count": n} for t, n in counts.most_common()],
            augmented=(sum(1 for _ in open(AUG_MANIFEST, encoding="utf-8"))
                       if os.path.exists(AUG_MANIFEST) else 0),
            audio=n_audio,
            note="残す言葉を渡すとその言葉だけになります。--all で記録を消し、--factory で耳ごと戻します",
        )
        return

    arg = sys.argv[1].strip()

    # --- 出荷状態に戻す（耳ごと）------------------------------------
    #
    # リハを繰り返すと、鍛えるたびに耳が少しずつ上書きされていく。
    # 10 回リハをすれば 10 回分の変形が積み上がったまま本番に出る。
    # 学習の強さをいじらずに、本番を毎回同じ条件から始めるための口。
    if arg == "--factory":
        if not os.path.exists(EAR_PRISTINE):
            Z.emit_error(
                "綺麗な耳の控えがありません",
                path=EAR_PRISTINE,
                hint="ホストから ear_pristine.nemo を入れてください",
            )
            sys.exit(1)

        before_mb = round(os.path.getsize(Z.EAR_CURRENT) / 1024 / 1024, 1) \
            if os.path.exists(Z.EAR_CURRENT) else None
        n_aug, audio = wipe_practice(rows)
        shutil.copy(EAR_PRISTINE, Z.EAR_CURRENT)

        # last_collected も消す。残っていると、次の録音が
        # 「もう記録済みです」と弾かれることがある。
        Z.set_state(mode="listening", corrections=0, correction=None,
                    heard=None, reply=None, cer_before=None, cer_after=None,
                    gate_passed=None, last_collected=None)
        Z.emit(
            restored_ear=True,
            cleared=len(rows),
            augmented_cleared=n_aug,
            audio_cleared=audio,
            freed_megabytes=round(n_aug * 0.055, 1),   # wav 1 件あたり約 55KB
            total=0,
            note="耳を出荷状態に戻し、練習の記録とやりとりした音声を空にしました",
        )
        return

    # --- まるごと空にする（耳はそのまま）----------------------------
    if arg == "--all":
        n_aug, audio = wipe_practice(rows)
        Z.set_state(mode="listening", corrections=0, correction=None,
                    last_collected=None)
        Z.emit(cleared=len(rows), augmented_cleared=n_aug, audio_cleared=audio,
               total=0, restored_ear=False,
               note="練習の記録とやりとりした音声を空にしました（耳はそのままです）")
        return

    # --- 1 つの言葉だけ残す -----------------------------------------
    if arg not in counts:
        Z.emit_error(f"「{arg}」の録音がありません",
                     available=[{"text": t, "count": n} for t, n in counts.most_common()])
        sys.exit(1)

    shutil.copy(Z.CORRECTIONS, Z.CORRECTIONS + ".bak")
    kept, dropped = Z.keep_only_phrase(arg)

    # 水増しが前の言葉のままだと、学習が噛み合わなくなる
    n_aug = clear_augmented()

    Z.set_state(mode="listening", corrections=kept, correction=arg)
    Z.emit(
        text=arg,
        kept=kept,
        cleared=dropped,
        augmented_cleared=n_aug,
        backup=Z.CORRECTIONS + ".bak",
        note="水増しも消したので、作り直してから学習してください",
    )


if __name__ == "__main__":
    main()
