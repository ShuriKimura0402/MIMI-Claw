#!/usr/bin/env bash
# zarigani5 を丸ごと控える
# ========================
# brev の **ホスト側** で走らせる。
#
#   bash ~/backup_zarigani5.sh
#
# できたフォルダを Mac に降ろせば、インスタンスが消えても戻せる。
#
# 前回 zarigani4 を失ったとき、唯一戻せなかったのが openclaw.json（TTS の設定）
# だった。workspace の外にあるので tar に入っていなかった。今回は入れる。

set -euo pipefail

SB=zarigani5
WS=/sandbox/.openclaw/workspace
STAMP=$(date +%Y%m%d-%H%M)
OUT=~/zarigani_backup/$STAMP

say() { printf '\n=== %s\n' "$*"; }

mkdir -p "$OUT"/{box,host,policies}

# --- 1. 箱の中（設定）------------------------------------------------
say "設定を取り出す"
for f in /sandbox/.openclaw/openclaw.json; do
  nemoclaw "$SB" download "$f" "$OUT/box/$(basename "$f")" || echo "  （$f は取れず）"
done
ls -l "$OUT/box/" || true

# --- 2. 箱の中（workspace 一式。耳は別に扱う）------------------------
say "workspace を固める（耳と水増し音声は除く）"
# download は /sandbox の中しか取れないので、workspace の中に作る。
# 自分自身を巻き込まないよう、作る先も除外する。
nemoclaw "$SB" exec -- bash -lc "cd $WS && rm -f _backup_ws.tgz && tar czf _backup_ws.tgz \
  --exclude=augmented_audio --exclude='*.nemo' --exclude=ear_exp \
  --exclude=__pycache__ --exclude=_backup_ws.tgz . 2>/dev/null; ls -l _backup_ws.tgz"
nemoclaw "$SB" download "$WS/_backup_ws.tgz" "$OUT/box/workspace.tgz"
nemoclaw "$SB" exec -- bash -lc "rm -f $WS/_backup_ws.tgz"

# --- 2b. エージェントが喋った音声と、受け取った音声 ------------------
say "media を固める"
nemoclaw "$SB" exec -- bash -lc "cd /sandbox/.openclaw && tar czf $WS/_backup_media.tgz media 2>/dev/null; ls -l $WS/_backup_media.tgz" || true
nemoclaw "$SB" download "$WS/_backup_media.tgz" "$OUT/box/media.tgz" || echo "  （media は取れず）"
nemoclaw "$SB" exec -- bash -lc "rm -f $WS/_backup_media.tgz" || true

# --- 3. 耳 -----------------------------------------------------------
say "耳を取り出す（443MB x 2。数分かかる）"
for e in ear_current.nemo ear_pristine.nemo; do
  echo "  $e"
  nemoclaw "$SB" download "$WS/$e" "$OUT/box/$e" || echo "  （$e は取れず）"
done

# --- 4. ホスト側のもの -----------------------------------------------
say "ホスト側を集める"
cp -a ~/zarigani_scripts "$OUT/host/" 2>/dev/null || true
# 大物は控えから外す（箱から取り直せるので二重に持たない）
rm -f "$OUT/host/zarigani_scripts/"*.nemo "$OUT/host/zarigani_scripts/zg_ws.tgz" 2>/dev/null || true
for y in ~/xai-policy.yaml ~/host-relay-policy.yaml; do
  [ -f "$y" ] && cp "$y" "$OUT/policies/"
done

# --- 5. 今の姿を書き留める -------------------------------------------
say "今の姿を書き留める"
{
  echo "# zarigani5 の控え  $STAMP"
  echo
  echo "## policy list"
  nemoclaw "$SB" policy list 2>&1 || true
  echo
  echo "## inference get"
  nemoclaw inference get 2>&1 || true
  echo
  echo "## sessions list"
  nemoclaw "$SB" sessions list 2>&1 || true
  echo
  echo "## 箱の版"
  nemoclaw "$SB" exec -- bash -lc 'python3 --version; PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 -c "import nemo,torch;print(\"NeMo\",nemo.__version__);print(\"torch\",torch.__version__,torch.version.cuda)"' 2>&1 || true
  echo
  echo "## ホストの版"
  cat /etc/os-release | head -2
  uname -r
  nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
  docker --version
} > "$OUT/STATE.txt" 2>&1
cat "$OUT/STATE.txt" | head -20

# --- 6. 設定の書き出し -----------------------------------------------
say "nemoclaw config export"
nemoclaw config export "$SB" --output "$OUT/zarigani5.yaml" 2>&1 || echo "  （export は取れず）"

say "できあがり"
du -sh "$OUT"
ls -lR "$OUT" | head -40
echo
echo "Mac に降ろすには（Mac 側で）:"
echo "  rsync -avP precise-salmon-grouse:$OUT/ ~/zarigani/archive/$STAMP/"
