#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ザリガニ: 耳を常駐させる
========================
耳（ASR）を一度だけ読み込んで載せっぱなしにし、音声が来たら文字を返す。

今までは聞き取りのたびに restore_from でモデルを読み直していて、
1 回につき 20〜30 秒かかっていた。録音を 1 本ずつ扱うぶんには困らないが、
会話や「おーいNemoClaw」の聞き取りには使えない。

  読み直す  20〜30 秒 … Telegram でボイスメッセージを 1 本ずつ扱う形
  常駐する  1 秒未満  … 話しかけてすぐ返ってくる形

NemoClaw の CLI（nemoclaw exec）は 1 回あたり Node の起動に約 1 秒かかる。
会話のたびに 2 回叩くと配管だけで 2 秒溶けるので、ここは HTTP で待つ。
ホストからは docker bridge 越しに直接届く。

  GET  /health            生きているか、どの耳を抱えているか
  POST /listen            音声の生バイトを送ると、文字が返る
  GET  /voice/latest      エージェントが最後に喋った音声の情報
  GET  /voice/file?id=…   その音声の生バイト
  POST /say               テキストを送ると、音声（mp3）の生バイトが返る
  POST /reload            耳を読み直す（ふだんは自動）

声もここに置いてあるのは、xAI の鍵とネットワークポリシーが
箱の中にしか無いから。Mac 側に鍵を配らずに済む。

耳が差し替わったことに自分で気づく:
  品質ゲートが ear_current.nemo を入れ替えても、常駐したままだと
  古い耳を抱え続けてしまい「鍛えたのに変わらない」が起きる。
  更新時刻を毎回見て、変わっていたら読み直す。
  常駐にした瞬間に生まれる落とし穴なので、ここで塞いでおく。

使い方（サンドボックス内）:
  PYTHONPATH=/tmp/.local/lib/python3.13/site-packages \
    python3 zarigani_ear_server.py            # 既定 8900 番
  ZARIGANI_EAR_PORT=8901 python3 zarigani_ear_server.py
"""

import os
import sys
import json
import time
import uuid
import threading

sys.path.insert(0, "/tmp/.local/lib/python3.13/site-packages")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zarigani_common as Z

Z.pin_gpu("infer")          # torch を読み込む前に固定する

import logging
import warnings
logging.disable(logging.CRITICAL)
warnings.filterwarnings("ignore")

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT     = int(os.environ.get("ZARIGANI_EAR_PORT", "8900"))

# エージェントが TTS で喋ると、ここに mp3 が置かれる。
# Telegram に送られる前のものなので、Mac が先回りして鳴らせば
# 再生ボタンを押さずに済む。口はエージェントのまま、Mac は
# スピーカーに徹する。
VOICE_DIR = "/sandbox/.openclaw/media/tool-speech-synthesis"
TMP_DIR  = f"{Z.WS}/ear_server_tmp"
MAX_BODY = 32 * 1024 * 1024      # 32MB。これを超える音声は受けない

# NeMo のモデルは複数のリクエストから同時に触れない。1 件ずつ通す。
_lock  = threading.Lock()
_state = {"model": None, "mtime": None, "loaded_at": None, "requests": 0}


def load_ear(force=False):
    """耳を読み込む。更新されていれば読み直す。_lock の中で呼ぶこと。"""
    import nemo.collections.asr as nemo_asr
    from nemo.utils import logging as nlog
    nlog.setLevel(logging.CRITICAL)

    mtime = os.path.getmtime(Z.EAR_CURRENT)
    if not force and _state["model"] is not None and _state["mtime"] == mtime:
        return False                      # 読み直す必要なし

    t0 = time.time()
    model = nemo_asr.models.ASRModel.restore_from(Z.EAR_CURRENT)
    model.eval()

    # 初回の 1 件は CUDA のカーネル生成で遅くなる。
    # ここで無音を 1 本通して、その遅さを起動時に寄せておく。
    try:
        import numpy as np
        import soundfile as sf
        os.makedirs(TMP_DIR, exist_ok=True)
        warm = os.path.join(TMP_DIR, "warmup.wav")
        sf.write(warm, np.zeros(Z.SAMPLE_RATE, dtype="float32"), Z.SAMPLE_RATE, subtype="PCM_16")
        model.transcribe([warm], verbose=False)
    except Exception:
        pass

    old = _state["model"]
    _state.update(model=model, mtime=mtime, loaded_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
    if old is not None:
        del old
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:
            pass

    print(f"[ear] loaded in {time.time() - t0:.1f}s  mtime={mtime}", flush=True)
    return True


def latest_voice():
    """いちばん新しい音声の名前と時刻を返す。無ければ None。"""
    try:
        names = [n for n in os.listdir(VOICE_DIR)
                 if n.lower().endswith((".mp3", ".ogg", ".wav", ".opus"))]
    except OSError:
        return None
    if not names:
        return None
    best, best_m = None, -1.0
    for n in names:
        try:
            m = os.path.getmtime(os.path.join(VOICE_DIR, n))
        except OSError:
            continue
        if m > best_m:
            best, best_m = n, m
    if best is None:
        return None
    return {"id": best, "mtime": best_m,
            "bytes": os.path.getsize(os.path.join(VOICE_DIR, best))}


def voice_path(name):
    """名前からパスを作る。ディレクトリの外は指せないようにする。"""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    p = os.path.join(VOICE_DIR, name)
    if os.path.dirname(os.path.abspath(p)) != os.path.abspath(VOICE_DIR):
        return None
    return p if os.path.isfile(p) else None


def transcribe(raw_bytes, suffix):
    """音声の生バイトを文字にする。(文字, 秒数, 読み直したか) を返す。"""
    os.makedirs(TMP_DIR, exist_ok=True)
    src = os.path.join(TMP_DIR, f"in_{uuid.uuid4().hex}{suffix}")
    wav = os.path.join(TMP_DIR, f"in_{uuid.uuid4().hex}.wav")
    with open(src, "wb") as f:
        f.write(raw_bytes)
    try:
        _, seconds = Z.to_wav16k(src, wav)
        with _lock:
            reloaded = load_ear()
            out = _state["model"].transcribe([wav], verbose=False)[0]
            _state["requests"] += 1
        text = (out.text if hasattr(out, "text") else out).strip()
        return text, seconds, reloaded
    finally:
        for p in (src, wav):
            try:
                os.remove(p)
            except OSError:
                pass


# =========================================================================
# 声 — xAI TTS。鍵もポリシーも箱の中にあるので、ここで喋らせる
# =========================================================================

TTS_URL  = "https://api.x.ai/v1/tts"
KEY_FILE = f"{Z.WS}/.xai_key"
VOICE    = os.environ.get("ZARIGANI_VOICE", "eve")
LANGUAGE = os.environ.get("ZARIGANI_LANG", "ja")


def load_key():
    key = os.environ.get("XAI_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def synthesize(text):
    """テキストを mp3 の生バイトにする。"""
    import urllib.request

    key = load_key()
    if not key:
        raise RuntimeError(f"xAI の鍵が見つかりません: {KEY_FILE}")

    body = json.dumps({"text": text, "voice": VOICE,
                       "language": LANGUAGE}).encode("utf-8")
    req = urllib.request.Request(
        TTS_URL, data=body, method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass                                # 既定のアクセスログは出さない

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/voice/latest"):
            v = latest_voice()
            self._send(200, v or {"id": None})
            return

        if self.path.startswith("/voice/file"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            p = voice_path((q.get("id") or [""])[0])
            if not p:
                self._send(404, {"error": "そんな音声はありません"})
                return
            with open(p, "rb") as f:
                audio = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(audio)))
            self.end_headers()
            self.wfile.write(audio)
            return

        if self.path.startswith("/health"):
            self._send(200, {
                "ok": _state["model"] is not None,
                "ear": Z.EAR_CURRENT,
                "ear_mtime": _state["mtime"],
                "loaded_at": _state["loaded_at"],
                "requests": _state["requests"],
            })
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path.startswith("/reload"):
            t0 = time.time()
            with _lock:
                load_ear(force=True)
            self._send(200, {"reloaded": True, "seconds": round(time.time() - t0, 2),
                             "ear_mtime": _state["mtime"]})
            return

        if self.path.startswith("/say"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            text = self.rfile.read(n).decode("utf-8").strip() if n > 0 else ""
            if not text:
                self._send(400, {"error": "テキストが空です"})
                return
            t0 = time.time()
            try:
                audio = synthesize(text)
            except Exception as e:
                self._send(502, {"error": f"{type(e).__name__}: {e}"})
                return
            # 文字ではなく音声そのものを返す。Mac はこれをそのまま鳴らす。
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(audio)))
            self.send_header("X-Took", str(round(time.time() - t0, 3)))
            self.end_headers()
            self.wfile.write(audio)
            return

        if not self.path.startswith("/listen"):
            self._send(404, {"error": "not found"})
            return

        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            self._send(400, {"error": "音声が空です"})
            return
        if n > MAX_BODY:
            self._send(413, {"error": "音声が大きすぎます", "bytes": n})
            return

        raw = self.rfile.read(n)
        # 拡張子は librosa が形式を見分ける助けになる程度。既定は ogg。
        suffix = "." + (self.headers.get("X-Audio-Format") or "ogg").strip().lstrip(".")

        t0 = time.time()
        try:
            text, seconds, reloaded = transcribe(raw, suffix)
        except Exception as e:
            self._send(500, {"error": f"{type(e).__name__}: {e}"})
            return

        self._send(200, {
            "heard": text,
            "seconds": round(seconds, 2),
            "took": round(time.time() - t0, 3),
            "reloaded": reloaded,          # 耳が差し替わっていたら true
        })


def main():
    if not os.path.exists(Z.EAR_CURRENT):
        print(f"耳が見つかりません: {Z.EAR_CURRENT}", file=sys.stderr)
        sys.exit(1)

    print(f"[ear] loading {Z.EAR_CURRENT} ...", flush=True)
    with _lock:
        load_ear(force=True)

    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    print(f"[ear] listening on 0.0.0.0:{PORT}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
