#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ共通モジュール
======================
パス定義・状態ファイルの更新・結果出力を、全スクリプトで共有する。

構成: H200 1 枚（141GB）にすべてを載せる。

  耳       Nemotron 3.5 ASR Streaming 0.6B
  頭脳と会話 Sarashina2.2-3b-instruct   ホスト側 vLLM :8000
  声       Magpie TTS (ja-JP)
  学習     耳の追加学習と品質ゲート

サンドボックスから使えるローカル vLLM は 8000 番の 1 つだけなので、
エージェントの頭脳（スキルの判断）とザリガニの返事を、同じ Sarashina が兼ねる。

vLLM の取り分を 0.15（約 21GB）に抑えてあるので、残り約 120GB が
耳・声・学習に使える。耳を鍛えている間も会話は止まらない。
"""

import os
import io
import json
import glob
import time

WS = "/sandbox/.openclaw/workspace"

# --- 状態・データ ---------------------------------------------------------
STATE_FILE   = f"{WS}/zarigani_state.json"
CORRECTIONS  = f"{WS}/corrections.jsonl"      # 訂正データ（1行1件）
TRAIN_LOG    = f"{WS}/ear_train.log"

# --- 音声 -----------------------------------------------------------------
INBOX        = "/sandbox/.openclaw/media/inbound"   # Telegram が音声を置く場所
VOICE_IN     = f"{WS}/voice_in"                     # 16kHz mono に変換した入力
VOICE_OUT    = f"{WS}/voice_out"                    # TTS が作った出力
SAMPLE_RATE  = 16000

# --- 耳（ASR）------------------------------------------------------------
EAR_CURRENT   = f"{WS}/ear_current.nemo"    # 今ザリガニに入っている耳
EAR_CANDIDATE = f"{WS}/ear_candidate.nemo"  # 学習したばかりの、まだ入れていない耳
EAR_BACKUP    = f"{WS}/ear_backup.nemo"     # 差し替え前の退避
EAR_EXPDIR    = f"{WS}/ear_experiments"     # 学習の作業場所

# --- 頭脳と会話（Sarashina）---------------------------------------------
# 経路は常に 8000 番。サンドボックスから叩けるローカル推論口はここだけなので、
# 「8000 の先に何が居るか」をホスト側で差し替えることで、モデルを切り替える。
#
#   既定                       ホスト側 vLLM の Sarashina2.2-3b-instruct
#   ZARIGANI_CHAT=sarashina3   Mac 経由のトンネルで社内 API の Sarashina3
#
# どちらに切り替えてもスクリプトは変わらない。
# ただし「今どちらで喋ったか」は必ず結果に出すこと（取り違えるとデモで事故る）。

CHAT_BASE_URL = "http://host.openshell.internal:8000/v1"

if os.environ.get("ZARIGANI_CHAT") == "sarashina3":
    CHAT_MODEL = os.environ.get("ZARIGANI_CHAT_MODEL", "sbint-instruct-2025-11-25:70b-sft")
    CHAT_LABEL = "Sarashina3（社内API）"
else:
    CHAT_MODEL = "sbintuitions/sarashina2.2-3b-instruct-v0.1"
    CHAT_LABEL = "Sarashina2.2-3b-instruct（ローカル）"

# --- 評価 -----------------------------------------------------------------
EVAL_MANIFEST = f"{WS}/ear_eval_manifest.json"   # 品質ゲート用の固定評価セット
CER_THRESHOLD = 0.0   # 「改善していれば合格」。絶対値で縛りたいならここを使う

# H200 1 枚構成。推論も学習も同じ GPU0 を使う。
# vLLM の取り分を 42GB（0.20 + 0.10）に抑えてあるので、
# 残り約 99GB で耳の学習が回り、会話は止まらない。
GPU_INFER = "0"
GPU_TRAIN = "0"


# =========================================================================
# 状態ファイル — モニターがこれを 1 秒ごとに読む
# =========================================================================

VALID_MODES = ("listening", "thinking", "speaking", "training", "evaluating", "idle")


def set_state(**kw):
    """状態ファイルを部分更新する。既存のキーは残す。"""
    try:
        cur = json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:
        cur = {}
    cur.update(kw)
    cur["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)   # 書きかけを読まれないよう原子的に置き換える


def get_state():
    try:
        return json.load(open(STATE_FILE, encoding="utf-8"))
    except Exception:
        return {}


# =========================================================================
# 結果出力 — エージェントはこの 1 行だけを読む
# =========================================================================

def emit(**result):
    """###RESULT### を 1 行で出力する。これ以外は標準出力に出さない。"""
    print("###RESULT###" + json.dumps(result, ensure_ascii=False))


def emit_error(message, **extra):
    emit(error=message, **extra)


# =========================================================================
# 音声の取り回し
# =========================================================================

def latest_inbound():
    """Telegram が置いた中から、いちばん新しい音声ファイルを返す。"""
    files = []
    for ext in ("*.ogg", "*.oga", "*.opus", "*.wav", "*.mp3", "*.m4a"):
        files += glob.glob(os.path.join(INBOX, ext))
    if not files:
        return None
    return max(files, key=os.path.getmtime)


def to_wav16k(src, dst=None):
    """任意の音声を 16kHz mono の wav にして、そのパスを返す。"""
    import warnings
    warnings.filterwarnings("ignore")
    import librosa
    import soundfile as sf

    os.makedirs(VOICE_IN, exist_ok=True)
    if dst is None:
        dst = os.path.join(VOICE_IN, "live.wav")
    y, _ = librosa.load(src, sr=SAMPLE_RATE, mono=True)
    sf.write(dst, y, SAMPLE_RATE, subtype="PCM_16")
    return dst, len(y) / SAMPLE_RATE


# =========================================================================
# 訂正データ
# =========================================================================

def split_reading(s):
    """「約定（やくじょう）」を ("約定", "やくじょう") に分ける。

    なぜ分けるか:
      学習の正解に読みを入れてはいけない。耳に「約定やくじょう」と
      書けと教えることになる。正解はあくまで「約定」。

      一方、エージェントは返事を音声にする。「約定」をそのまま TTS に
      渡すと「やくどう」と読んでしまう。壇上で、覚えたばかりの言葉を
      ザリガニが読み違えるのは痛い。喋るときは読みを使う。

        学習の正解   約定          耳に出力させたいもの
        喋り・表示   やくじょう     人に聞かせるもの

    読みが付いていなければ reading は None。
    """
    s = (s or "").strip()
    for lo, hi in (("（", "）"), ("(", ")"), ("【", "】"), ("[", "]")):
        if lo in s and s.endswith(hi):
            i = s.index(lo)
            word, reading = s[:i].strip(), s[i + 1:-1].strip()
            if word and reading:
                return word, reading
    return s, None


def append_correction(audio_path, wrong_text, correct_text, reading=None):
    """訂正を 1 件追記する。学習はこのファイルだけを読む。"""
    os.makedirs(os.path.dirname(CORRECTIONS), exist_ok=True)

    # 音声は inbound から退避しておく（Telegram 側が消しても学習できるように）
    keep_dir = f"{WS}/corrections_audio"
    os.makedirs(keep_dir, exist_ok=True)
    kept = os.path.join(keep_dir, f"{int(time.time()*1000)}.wav")
    import shutil
    shutil.copy(audio_path, kept)

    import soundfile as sf
    info = sf.info(kept)

    rec = {
        "audio_filepath": kept,
        "duration": round(info.frames / info.samplerate, 3),
        "text": correct_text,          # NeMo マニフェストと同じ形にしておく
        "heard": wrong_text,           # 何と聞き間違えたか（学習には使わない、記録用）
        "reading": reading,            # 読み。喋るときに使う（学習には使わない）
        "added_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    with open(CORRECTIONS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def keep_only_phrase(text):
    """今練習している言葉だけを残し、前の練習の記録を片付ける。

    ここを片付けないと、練習するたびに記録が積み上がる。困るのは 2 つ。

      1. 品質ゲートが全件を 2 つのモデルで文字起こしするので、
         件数に比例して時間が伸びる（13 件で約 3 分、60 件なら約 10 分）。
         本番で「耳を鍛えて」と言ってから十分黙ることになる。

      2. ゲートは全件の平均を見るので、溜まるほど 1 つの言葉を直した
         効果が平均に出なくなる。30 件のうち 3 件を完璧に直しても
         平均は 1 割しか動かない。リハを重ねるほどデモが弱くなる。

    返すのは (残した件数, 消した件数)。
    """
    rows = load_corrections()
    keep = [r for r in rows if r.get("text") == text]
    drop = [r for r in rows if r.get("text") != text]
    if not drop:
        return len(keep), 0

    # 音声も一緒に片付ける（corrections_audio/ が溜まり続けないように）
    for r in drop:
        p = r.get("audio_filepath", "")
        if p and p.startswith(f"{WS}/corrections_audio/") and os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass

    tmp = CORRECTIONS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in keep:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, CORRECTIONS)
    return len(keep), len(drop)


def load_corrections():
    """訂正データを全件読む。"""
    if not os.path.exists(CORRECTIONS):
        return []
    rows = []
    with open(CORRECTIONS, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def count_corrections():
    return len(load_corrections())


# =========================================================================
# CER（文字誤り率）— 品質ゲートの物差し
# =========================================================================
#
# 生の文字列をそのまま比べると、聞き取りの中身と関係ないところで
# 数字が大きく動いてしまう。実測した例:
#
#   正解 'こんばんは'   認識 'こんばんは。'  -> 生の CER 20%（末尾の 。 だけ）
#   正解 'ざりがにくん'  認識 'ザリガニく。'  -> 生の CER 83%（ほぼカナの種類違い）
#
# どちらも聞き取りは合っている。これを数えてしまうと、本当の改善が
# 句読点と表記ゆれに埋もれて見えなくなる。実際、この 2 つのせいで
# ベースラインが 96% と出ていたが、正規化して測ると 17% だった。
#
# そこで比べる前に、句読点を落とし、カタカナをひらがなに寄せる。
# 「ひらがなでもカタカナでも正解」「句読点はあってもなくても正解」になる。
#
# 生の文字列で比べたいときは cer(ref, hyp, raw=True)。

# 読みに関係ない記号。落としてから比べる。
_DROP_CHARS = set("。、．，・！？!?,.…‥「」『』（）()[]【】〜~ 　\t\n\r")


def normalize_text(s):
    """CER を測る前の下ごしらえ。

    1. Unicode 正規化（全角英数などを揃える）
    2. 句読点・空白・かぎかっこを落とす
    3. カタカナをひらがなに寄せる（ザリガニ と ざりがに を同じに扱う）

    長音符『ー』は残す。伸ばすかどうかは聞き取りの中身なので、
    これを消すと本当の間違いが隠れてしまう。
    """
    import unicodedata
    s = unicodedata.normalize("NFKC", s or "")
    out = []
    for ch in s:
        if ch in _DROP_CHARS:
            continue
        o = ord(ch)
        # カタカナ（ァ〜ヶ）をひらがなへ。長音符 ー(30FC) は対象外。
        if 0x30A1 <= o <= 0x30F6:
            ch = chr(o - 0x60)
        out.append(ch)
    return "".join(out)


def edit_distance(ref, hyp):
    m, n = len(ref), len(hyp)
    if m == 0:
        return n
    if n == 0:
        return m
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        cur = [i] + [0] * n
        for j in range(1, n + 1):
            c = 0 if ref[i - 1] == hyp[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + c)
        prev = cur
    return prev[n]


def cer(ref, hyp, raw=False):
    """1 件分の文字誤り率（0.0〜）。

    既定では normalize_text() を通してから比べるので、句読点と
    ひらがな／カタカナの違いは誤りに数えない。
    """
    if raw:
        ref, hyp = (ref or "").strip(), (hyp or "").strip()
    else:
        ref, hyp = normalize_text(ref), normalize_text(hyp)
    if not ref:
        return 0.0
    return edit_distance(ref, hyp) / len(ref)


# =========================================================================
# GPU の指定 — 推論と学習を別の GPU に固定する
# =========================================================================

def pin_gpu(which):
    """'infer' か 'train' を渡す。import torch より前に呼ぶこと。"""
    os.environ["CUDA_VISIBLE_DEVICES"] = GPU_INFER if which == "infer" else GPU_TRAIN
