#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: Mac の耳と口
======================
Mac のマイクで聞き、箱の中の常駐した耳に送り、返事を mp3 で受け取って
Mac のスピーカーから鳴らす。ぬいぐるみのスピーカーはここに繋ぐ。

これが「2号機が空気越しに聞いて答える」仕組みの土台になる。
1号機（会社 Mac）が「おーいNemoClaw」と喋り、2号機がそれを拾って
「なあに、Sarashina?」と返す。ネットワークは両者の間に無い。

  Mac のマイク ──→ ssh トンネル ──→ 箱の中の耳（0.6 秒）
  Mac のスピーカー ←── エージェントが喋った音声を拾って鳴らす

エージェントが TTS で喋ると、箱の中に mp3 が置かれ、そのあと Telegram に
送られる。Mac はその置かれた瞬間に拾って鳴らすので、**再生ボタンを押さずに
済む**。口はエージェントのまま、Mac はスピーカーに徹する。

声を箱に作らせないのは、そのほうが素直だから。箱から外に出るには
OpenShell のネットワークポリシーを通す必要があり、Mac → brev → xAI と
ホップも 1 つ増える。耳と声が同じプロセスに乗ると、片方が壊れたとき
両方止まる。Mac から直接出せば、どれも起きない。

声は 2 通り。鍵があれば xAI、無ければ macOS の say。

  ~/.zarigani/xai_key があれば  xAI TTS（日本語が綺麗）
  無ければ                      say -v Kyoko（即座・無料・ネット不要）

先に別のタブでトンネルを張っておくこと:

  ssh -N -L 8900:172.18.0.3:8900 precise-salmon-grouse

必要なもの:
  pip install sounddevice numpy
  （再生は macOS 標準の afplay を使うので、入れるものは無い）

使い方:
  python3 zarigani_mac_loop4.py --check     箱まで届くか見るだけ
  python3 zarigani_mac_loop4.py --listen    聞き取った文字を出すだけ（調整用）
  python3 zarigani_mac_loop4.py --say "こんにちは"   声だけ試す
  python3 zarigani_mac_loop4.py --speaker   鳴らすだけ（マイクを使わない）
  python3 zarigani_mac_loop4.py             聞いて、合言葉なら答える
"""

import io
import os
import threading
import sys
import json
import time
import wave
import tempfile
import subprocess
import urllib.request
import urllib.error
import urllib.parse
import unicodedata
import re

EAR_URL = os.environ.get("ZARIGANI_EAR_URL", "http://127.0.0.1:8900")

SR         = 16000
BLOCK      = 1024                 # 64ms ごとに見る
START_HITS = 2                    # これだけ続けて大きければ「喋り始めた」
END_HITS   = 12                   # これだけ続けて静かなら「喋り終わった」(約0.8秒)
PREROLL    = 8                    # 喋り始めの前も少し残す（最初の音が切れないように）
MIN_SEC    = 0.3                  # これより短いものは物音として捨てる
MAX_SEC    = 12.0

# 合言葉と、その返事。ここを増やせば受け答えが増える。
# 耳は崩して聞き取るので、ぴったり一致は求めない（下の best_match を見ること）。
# 実測（しゅりの声・内蔵マイク）:
#   「おーいNemoClaw」 -> 耳は「おいでもくら」と書いた
# 正しい綴りのままだと誤り率 0.50 で拾えないので、実際に聞こえる形を
# 入れてある。崩れ方が変わってもいいように 2 つ登録して、近い方で判定する。
# 他の発話との距離は 0.75 以上あるので、取り違える心配は薄い。
#
# 1 号機（合成音声）の声で測り直すこと。話者が変われば聞こえ方も変わる。
TRIGGERS = [
    ("おいでもくら",     "なあに、Sarashina?"),
    ("おーいネモクロー", "なあに、Sarashina?"),
    ("ねえザリガニ",     "なあに?"),
]
THRESHOLD = 0.40                  # 文字誤り率がこれ以下なら合言葉とみなす


# =========================================================================
# 声でエージェントを動かす
# =========================================================================
# 上の TRIGGERS は Mac の中だけで完結する（決まった返事を返すだけ）。
# こちらは拾った言葉をエージェントに渡し、返ってきた言葉を喋る。
#
# なぜ ssh なのか:
#   箱の中のエージェントに話しかける口は、Telegram か nemoclaw の CLI しか
#   ない。Mac からは ssh で CLI を叩くのがいちばん短い。
#
# なぜ Mac が喋るのか:
#   CLI 経由で動かしたときだけ、エージェントは音声を作らない（実測）。
#   代わりに返事の中に [[tts:ここを喋る]] という印を入れてくるので、
#   その中身を Mac が読み上げる。声は同じ xAI の eve なので区別がつかない。

AGENT_TRIGGERS = [
    ("耳を鍛えて",           "耳を鍛えて"),
    ("みみをきたえて",       "耳を鍛えて"),
    ("覚えたか確かめて",     "覚えたか確かめて"),
    ("おぼえたかたしかめて", "覚えたか確かめて"),
    ("耳のお掃除",           "耳のお掃除"),
    ("みみのおそうじ",       "耳のお掃除"),
]


# --- スキルが走っている間は耳を閉じる ------------------------------------
# 本番では、学習が走っている 2 分ほどのあいだに、しゅりが観客へ口頭で
# 説明する。そのあいだ耳が拾うと、説明の言葉に反応して暴発する。
#
# 箱は今なにをしているかを /state に書き続けているので、それを見て
# 「作業中」のあいだだけ聞き流す。合言葉は要らない。
#
# 万一 /state が固まっても永久に聞こえなくならないよう、上限を設けて
# いる（実際に状態が固まったことがある）。上限を過ぎたら聞き始める。

# --- Mac 側の状態を書き出す --------------------------------------------
# 箱が /state に書くのは listening と training / evaluating だけで、
# 「考えている」「喋っている」は誰も書かない。胸のハートが 2 色しか
# 出なかったのはこのため。
#
# Mac は自分が今なにをしているかを知っているので、それを小さな
# ファイルに書き出す。ハートの側が、箱の状態と突き合わせて色を決める。
# 箱には何も足さない。壊れても、ハートが 2 色に戻るだけ。

MAC_STATE = os.path.expanduser(
    os.environ.get("MIMICLAW_MAC_STATE", "~/.zarigani/mac_state.json"))


MAC_BEAT = 20.0           # 同じ状態でも、これだけ経ったら書き直す（秒）

_last_mac_state = [None]


def _write_mac_state(mode):
    try:
        os.makedirs(os.path.dirname(MAC_STATE), exist_ok=True)
        tmp = MAC_STATE + ".part"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"mode": mode, "ts": time.time()}, f)
        os.replace(tmp, MAC_STATE)
        _last_mac_state[0] = mode
    except Exception:
        pass            # 書けなくても本筋は止めない


def set_mac_state(mode):
    # 同じ状態を何度も書かない。毎ブロック呼んでも実際に書くのは変わった時だけ。
    if _last_mac_state[0] == mode:
        return
    _write_mac_state(mode)


def beat_mac_state():
    """同じ状態のまま長く待つことがある（箱の返事は最長5分）。
    ブリッジは古い状態を捨てるので、変わらなくても書き直しておく。"""
    while True:
        time.sleep(MAC_BEAT)
        if _last_mac_state[0] is not None:
            _write_mac_state(_last_mac_state[0])


BUSY_MODES  = {"training", "evaluating"}   # この間は聞き流す
BUSY_POLL   = 1.0                          # 何秒ごとに見るか
BUSY_MAX    = 420                          # 作業中の上限（秒）。超えたら聞き始める

_busy = False
_busy_since = 0.0


def busy():
    return _busy


def watch_busy():
    """箱の状態を見て、作業中かどうかを持ち続ける。"""
    global _busy, _busy_since
    last = None
    while True:
        mode = None
        try:
            with urllib.request.urlopen(EAR_URL.rstrip("/") + "/state", timeout=2) as r:
                mode = (json.loads(r.read().decode("utf-8")) or {}).get("mode")
        except Exception:
            mode = None          # 届かないときは作業中とみなさない

        now = time.time()
        want = mode in BUSY_MODES

        # 上限を過ぎたら、状態がなんであれ聞き始める
        if want and _busy and (now - _busy_since) > BUSY_MAX:
            want = False
            if last != "timeout":
                print(f"\n  🔊 {BUSY_MAX} 秒を過ぎたので聞き始めます（状態: {mode}）\n", flush=True)
                last = "timeout"

        if want != _busy:
            _busy = want
            _busy_since = now
            if want:
                print(f"\n  🔇 {mode} 中です。終わるまで聞き流します\n", flush=True)
            else:
                print("\n  🔊 聞き始めます\n", flush=True)
            last = mode

        time.sleep(BUSY_POLL)


SSH_HOST     = os.environ.get("ZARIGANI_SSH_HOST", "precise-salmon-grouse")
NEMOCLAW     = os.environ.get("ZARIGANI_NEMOCLAW", "/home/ubuntu/.local/bin/nemoclaw")
SANDBOX      = os.environ.get("ZARIGANI_SANDBOX", "zarigani5")
SESSION_KEY  = os.environ.get("ZARIGANI_SESSION", "agent:main:main")
AGENT_ACK    = "わかった、やってみるね"      # 待たせる前に一言
AGENT_TIMEOUT = 300                          # 学習は 2 分ほどかかる

_TTS_MARK = re.compile(r"\[\[\s*tts\s*:(.*?)\]\]", re.S | re.I)

# nemoclaw が出す前置き。返事ではないので落とす。
_NOISE = (
    "ExperimentalWarning",
    "--trace-warnings",
    "Shared connection to",
)


def agent_reply_text(raw):
    """CLI の出力から、喋るべき言葉を取り出す。"""
    lines = [ln for ln in (raw or "").splitlines()
             if ln.strip() and not any(n in ln for n in _NOISE)]
    body = "\n".join(lines).strip()
    marks = _TTS_MARK.findall(body)
    if marks:
        return "\n".join(m.strip() for m in marks if m.strip())
    return _TTS_MARK.sub("", body).strip()


def ask_agent(message):
    """エージェントに渡して、返ってきた言葉を返す。失敗したら None。"""
    cmd = (f'{NEMOCLAW} {SANDBOX} agent '
           f'--session-key "{SESSION_KEY}" -m "{message}"')
    try:
        r = subprocess.run(["ssh", SSH_HOST, cmd],
                           capture_output=True, text=True,
                           timeout=AGENT_TIMEOUT)
    except subprocess.TimeoutExpired:
        print("  ✗ エージェントが時間内に返しませんでした")
        return None
    except Exception as e:
        print(f"  ✗ エージェントに届きません: {e}")
        return None
    if r.returncode != 0:
        print(f"  ✗ エージェントが失敗しました: {(r.stderr or '').strip()[:200]}")
        return None
    return agent_reply_text(r.stdout)


# =========================================================================
# 文字の比べ方 — 箱の中の zarigani_common と同じ考え方
# =========================================================================

_DROP = set("。、．，・！？!?,.…‥「」『』（）()[]【】〜~ 　\t\n\r")


def normalize(s):
    """句読点を落とし、カタカナをひらがなに寄せる。長音符は残す。"""
    s = unicodedata.normalize("NFKC", s or "")
    out = []
    for ch in s:
        if ch in _DROP:
            continue
        o = ord(ch)
        if 0x30A1 <= o <= 0x30F6:
            ch = chr(o - 0x60)
        out.append(ch)
    return "".join(out)


def edit_distance(a, b):
    m, n = len(a), len(b)
    if m == 0:
        return n
    if n == 0:
        return m
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        cur = [i] + [0] * n
        for j in range(1, n + 1):
            c = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + c)
        prev = cur
    return prev[n]


def best_match(heard, phrase):
    """聞き取った文のどこかに合言葉が入っていないか探す。

    「えーと、おーいネモクロー、聞こえる?」のように前後に言葉が付いても
    拾えるよう、長さの近い切れ端を順に当てて、いちばん近い誤り率を返す。
    """
    h, p = normalize(heard), normalize(phrase)
    if not p:
        return 1.0
    if not h:
        return 1.0
    best = edit_distance(p, h) / len(p)
    span = len(p)
    for width in (span - 2, span - 1, span, span + 1, span + 2):
        if width < 2 or width > len(h):
            continue
        for i in range(len(h) - width + 1):
            d = edit_distance(p, h[i:i + width]) / len(p)
            if d < best:
                best = d
    return best


# =========================================================================
# 箱の中とのやりとり
# =========================================================================

def post(path, data, headers=None, timeout=60):
    req = urllib.request.Request(
        EAR_URL.rstrip("/") + path, data=data, method="POST",
        headers=headers or {},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), dict(r.headers)


def health():
    with urllib.request.urlopen(EAR_URL.rstrip("/") + "/health", timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def to_wav_bytes(samples):
    """float32 の配列を 16kHz mono の wav バイト列にする。"""
    import numpy as np
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def listen_once(samples):
    raw = to_wav_bytes(samples)
    body, _ = post("/listen", raw, {
        "Content-Type": "application/octet-stream",
        "X-Audio-Format": "wav",
    })
    return json.loads(body.decode("utf-8"))


# =========================================================================
# 鳴らす — 鳴らしている間はマイクを閉じる
# =========================================================================

# 自分が出した音を自分のマイクで拾うと、聞き取りが暴発する。
# 鳴らしている間はこの旗を立てて、入力を捨てる。
PLAYING = threading.Event()


def play_bytes(audio, suffix=".mp3"):
    """音声の生バイトを鳴らす。鳴らし終わるまで待つ。"""
    path = os.path.join(tempfile.gettempdir(),
                        f"zarigani_{int(time.time()*1000)}{suffix}")
    with open(path, "wb") as f:
        f.write(audio)
    PLAYING.set()
    set_mac_state("speaking")       # 自動再生のぶんもここを通る
    try:
        subprocess.run(["afplay", path], check=False)
    finally:
        PLAYING.clear()
        set_mac_state("idle")
        try:
            os.remove(path)
        except OSError:
            pass


# =========================================================================
# エージェントの声を拾う — 再生ボタンを押さずに済ませる
# =========================================================================

def get_json(path, timeout=10):
    with urllib.request.urlopen(EAR_URL.rstrip("/") + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def get_bytes(path, timeout=30):
    with urllib.request.urlopen(EAR_URL.rstrip("/") + path, timeout=timeout) as r:
        return r.read()


def voice_poller(stop, after_mtime, every=0.5):
    """箱に新しい声が置かれていないか見て、あれば鳴らす。

    起動した時点のものは鳴らさない（過去の返事を蒸し返さないように）。
    """
    last = after_mtime
    while not stop.is_set():
        try:
            v = get_json("/voice/latest", timeout=5)
            if v.get("id") and v.get("mtime", 0) > last + 0.001:
                last = v["mtime"]
                audio = get_bytes("/voice/file?id=" + urllib.parse.quote(v["id"]))
                print(f"        🔊 エージェントの声（{v.get('bytes', 0) // 1024}KB）")
                play_bytes(audio)
        except Exception:
            pass                        # 届かない間は黙って待つ
        stop.wait(every)


# =========================================================================
# 声 — この Mac で作る（合言葉への返事など、こちらが喋る分）
# =========================================================================

XAI_KEY_FILE = os.path.expanduser("~/.zarigani/xai_key")
XAI_URL      = "https://api.x.ai/v1/tts"
XAI_VOICE    = os.environ.get("ZARIGANI_VOICE", "eve")
XAI_LANG     = os.environ.get("ZARIGANI_LANG", "ja")
MAC_VOICE    = os.environ.get("ZARIGANI_MAC_VOICE", "Kyoko")


def xai_key():
    key = os.environ.get("XAI_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(XAI_KEY_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def say_xai(text, key):
    """xAI で mp3 を作って鳴らす。鳴らし終わるまで待つ。"""
    body = json.dumps({"text": text, "voice": XAI_VOICE,
                       "language": XAI_LANG}).encode("utf-8")
    req = urllib.request.Request(
        XAI_URL, data=body, method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        audio = r.read()
    play_bytes(audio)


def say_mac(text):
    """macOS の say で喋る。ネットに出ないので、鍵が無くても止まらない。"""
    PLAYING.set()
    set_mac_state("speaking")
    try:
        r = subprocess.run(["say", "-v", MAC_VOICE, text],
                           capture_output=True, text=True)
        if r.returncode != 0:
            # Kyoko が入っていない Mac もある。声を指定せずにやり直す。
            subprocess.run(["say", text], check=False)
    finally:
        PLAYING.clear()
        set_mac_state("idle")


def say(text, prefer=None):
    """喋らせて、鳴らし終わるまで待つ。使った声の名前を返す。

    xAI が落ちていても say に落ちるので、デモの途中で黙ることはない。
    """
    set_mac_state("speaking")
    try:
        want = prefer or os.environ.get("ZARIGANI_TTS", "auto")
        key = xai_key()

        if want in ("auto", "xai") and key:
            try:
                say_xai(text, key)
                return "xai"
            except Exception as e:
                if want == "xai":
                    raise
                print(f"        （xAI が使えないので say に切り替え: {type(e).__name__}）")

        say_mac(text)
        return "say"
    finally:
        set_mac_state("idle")


# =========================================================================
# 聞き続ける
# =========================================================================

def run(reply=True):
    import numpy as np
    import sounddevice as sd

    print(f"箱の中の耳: {EAR_URL}")
    try:
        h = health()
    except Exception as e:
        print(f"✗ 耳に届きません: {e}")
        print("  別のタブでトンネルを張ってください:")
        print("  ssh -N -L 8900:172.18.0.3:8900 precise-salmon-grouse")
        sys.exit(1)
    print(f"✓ 耳は生きています（{h.get('loaded_at')} に読み込み）")
    print(f"✓ 声は {'xAI' if xai_key() else 'macOS の say（' + MAC_VOICE + '）'}")

    # 起動した時点で置かれている声は鳴らさない。これ以降のものだけ拾う。
    base = 0.0
    try:
        v = get_json("/voice/latest", timeout=5)
        base = float(v.get("mtime") or 0.0)
    except Exception:
        pass
    stop = threading.Event()
    threading.Thread(target=voice_poller, args=(stop, base), daemon=True).start()
    # スキルが走っている間は聞き流す。箱の状態を見張る。
    threading.Thread(target=watch_busy, daemon=True).start()
    # 長く待つあいだ、ハートの色が期限切れで戻らないように書き直す。
    threading.Thread(target=beat_mac_state, daemon=True).start()
    print("✓ エージェントの声を見張っています（置かれたら勝手に鳴らします）\n")

    stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32",
                            blocksize=BLOCK)
    stream.start()

    # まわりの音の大きさを測って、そこから話し声の線を引く。
    # 会場ごとにうるささが違うので、固定値にはしない。
    print("まわりの音を聞いています（1秒、静かにしてください）...")
    amb = []
    for _ in range(int(SR / BLOCK)):
        b, _of = stream.read(BLOCK)
        amb.append(float(np.sqrt((b[:, 0] ** 2).mean())))
    noise = sorted(amb)[len(amb) // 2]
    thr = max(noise * 4.0, 0.010)
    print(f"まわりの音 {noise:.4f} → 話し声の線 {thr:.4f}\n")
    print("話しかけてください（Ctrl+C でやめる）\n")
    set_mac_state("idle")

    pre, buf = [], []
    speaking, hits, quiet = False, 0, 0

    try:
        while True:
            block, _of = stream.read(BLOCK)

            # 鳴らしている間は聞かない。自分の声を拾って暴発するのを防ぐ。
            if PLAYING.is_set():
                pre, buf = [], []
                speaking, hits, quiet = False, 0, 0
                continue

            mono = block[:, 0]
            rms = float(np.sqrt((mono ** 2).mean()))

            if not speaking:
                set_mac_state("idle")
                pre.append(mono.copy())
                if len(pre) > PREROLL:
                    pre.pop(0)
                hits = hits + 1 if rms > thr else 0
                if hits >= START_HITS:
                    set_mac_state("listening")      # 誰かが喋り始めた
                    speaking, quiet = True, 0
                    buf = list(pre)          # 喋り始めの前も入れておく
                    pre = []
                continue

            buf.append(mono.copy())
            quiet = quiet + 1 if rms <= thr else 0
            too_long = len(buf) * BLOCK / SR > MAX_SEC

            if quiet < END_HITS and not too_long:
                continue

            speaking, hits = False, 0
            samples = np.concatenate(buf)
            buf = []
            seconds = len(samples) / SR
            if seconds < MIN_SEC:
                continue

            t0 = time.time()
            set_mac_state("thinking")               # 耳に送って返事を待つ
            try:
                res = listen_once(samples)
            except Exception as e:
                print(f"  ✗ 聞き取りに失敗: {e}")
                continue
            heard = res.get("heard", "")
            took = time.time() - t0
            mark = "  ↻ 耳を読み直した" if res.get("reloaded") else ""
            print(f"[{seconds:4.1f}秒] 「{heard}」  ({took:.2f}秒){mark}")

            if not reply:
                continue

            # スキルが走っている間は、何を聞いても反応しない。
            # しゅりが観客に説明している声を拾って暴発しないため。
            if busy():
                print("        （作業中なので聞き流します）")
                continue

            # まず、エージェントに渡す合言葉かどうかを見る
            a_best, a_msg = 1.0, None
            for phrase, message in AGENT_TRIGGERS:
                d = best_match(heard, phrase)
                if d < a_best:
                    a_best, a_msg = d, message

            if a_msg is not None and a_best <= THRESHOLD:
                print(f"        → エージェントへ（誤り率 {a_best:.2f}）「{a_msg}」")
                # 先に一言返す。ここから先は数十秒〜2分かかるので、
                # 黙って待たせると壊れたように見える。
                try:
                    say(AGENT_ACK)
                except Exception:
                    pass
                t1 = time.time()
                set_mac_state("thinking")           # 箱の返事を待つあいだ
                reply = ask_agent(a_msg)
                print(f"        （エージェント {time.time() - t1:.1f}秒）")
                if reply:
                    print(f"        「{reply[:60]}」")
                    try:
                        say(reply)
                    except Exception as e:
                        print(f"  ✗ 喋れませんでした: {e}")
                # 自分の声を拾い直さないよう、耳を空にしてから戻る
                time.sleep(0.3)
                while True:
                    b, of = stream.read(BLOCK)
                    if of or stream.read_available < BLOCK:
                        break
                pre = []
                continue

            # いちばん近い合言葉を探す
            best, best_reply = 1.0, None
            for phrase, answer in TRIGGERS:
                d = best_match(heard, phrase)
                if d < best:
                    best, best_reply = d, answer

            if best_reply is None or best > THRESHOLD:
                print(f"        （合言葉ではない。いちばん近くて {best:.2f}）")
                continue

            print(f"        → 合言葉（誤り率 {best:.2f}）。「{best_reply}」")
            t1 = time.time()
            try:
                used = say(best_reply)
            except Exception as e:
                print(f"  ✗ 喋れませんでした: {e}")
                continue
            print(f"        （声 {used} / {time.time() - t1:.2f}秒）\n")

            # 自分の声を拾い直さないよう、少しだけ耳を閉じる
            time.sleep(0.3)
            while True:
                b, of = stream.read(BLOCK)
                if of or stream.read_available < BLOCK:
                    break
            pre = []

    except KeyboardInterrupt:
        print("\nやめました")
    finally:
        stop.set()
        set_mac_state("off")        # ハートは待機の色に戻る
        stream.stop()
        stream.close()


def speaker_only():
    """マイクを使わず、エージェントの声を鳴らすだけ。

    Telegram でエージェントを動かしながら、音だけぬいぐるみから
    出したいときに使う。マイクの許可も sounddevice も要らない。
    """
    print(f"箱の中の耳: {EAR_URL}")
    try:
        get_json("/health")
    except Exception as e:
        print(f"✗ 届きません: {e}")
        print("  ssh -N -L 8900:172.18.0.3:8900 precise-salmon-grouse")
        sys.exit(1)
    try:
        base = float(get_json("/voice/latest", timeout=5).get("mtime") or 0.0)
    except Exception:
        base = 0.0
    print("✓ エージェントが喋ったら鳴らします（Ctrl+C でやめる）\n")
    stop = threading.Event()
    try:
        voice_poller(stop, base)
    except KeyboardInterrupt:
        stop.set()
        print("\nやめました")


def main():
    if "--speaker" in sys.argv:
        speaker_only()
        return

    if "--say" in sys.argv:
        i = sys.argv.index("--say")
        text = sys.argv[i + 1] if len(sys.argv) > i + 1 else "テスト、ザリガニだよ"
        t0 = time.time()
        used = say(text)
        print(f"{used} で喋りました（{time.time() - t0:.2f}秒）")
        return

    if "--check" in sys.argv:
        try:
            print(json.dumps(health(), ensure_ascii=False, indent=2))
        except Exception as e:
            print(f"✗ 届きません: {e}")
            sys.exit(1)
        return
    run(reply="--listen" not in sys.argv)


if __name__ == "__main__":
    main()
