#!/usr/bin/env bash
# 分段续传单个 APK 到 /test/，每段独立 SSH 连接，断线后从实际断点继续。
# 用法：UPLOAD_CHUNK_MB=128 bash qa/resume_apk_stream.sh
set -u

LOCAL="E:/游戏本体.apk"
HOST="root@175.24.230.58"
REMOTE="/www/wwwroot/dorm-app-web/test/game-body.apk"
CHUNK_MB="${UPLOAD_CHUNK_MB:-128}"
CHUNK=$((CHUNK_MB * 1024 * 1024))
SSH_OPTS="-o StrictHostKeyChecking=no -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=3"

export SSH_ASKPASS=/tmp/askpass.sh
export SSH_ASKPASS_REQUIRE=force
export DISPLAY=:0

rsh() { ssh $SSH_OPTS "$HOST" "$@" 2>/dev/null; }
rsize() { rsh "stat -c%s $REMOTE"; }

TOTAL=$(stat -c%s "$LOCAL")
echo "== 本地 $TOTAL B, 分段 ${CHUNK_MB} MB =="

size=$(rsize)
echo "== 起始断点 $size =="
stall=0
start=$(date +%s)
LIMIT="${UPLOAD_MAX_SECONDS:-0}"

while [ "$size" -lt "$TOTAL" ]; do
  if [ "$LIMIT" -gt 0 ] 2>/dev/null && [ $(( $(date +%s) - start )) -ge "$LIMIT" ]; then
    echo "== 本批时间到，断点 $size，可继续 =="
    exit 0
  fi
  remain=$((TOTAL - size))
  n=$CHUNK
  if [ "$n" -gt "$remain" ]; then n=$remain; fi
  off=$((size + 1))

  tail -c +"$off" "$LOCAL" | head -c "$n" | rsh "cat >> $REMOTE" || true

  new=$(rsize)
  if [ "$new" -le "$size" ]; then
    stall=$((stall + 1))
    if [ "$stall" -ge 12 ]; then echo "连续 $stall 次无进展，终止"; exit 1; fi
  else
    stall=0
  fi
  size=$new
  pct=$(awk "BEGIN {printf \"%.1f\", $size * 100 / $TOTAL}")
  echo "  进度 ${pct}%  $size / $TOTAL B  耗时 $(( $(date +%s) - start ))s"
done

echo "== 校验（md5 需约 30s）=="
rsh "md5sum $REMOTE; ls -l $REMOTE; chown nginx:nginx $REMOTE"
echo "== 本地 =="
md5sum "$LOCAL"
echo "== Range =="
rsh "curl -s -o /dev/null -w '%{http_code} %{size_download} %{content_type}' -r 0-1023 https://175.24.230.58/test/game-body.apk --resolve 175.24.230.58:443:127.0.0.1 -k"
echo
echo "https://www.wuxianshitu.icu/test/game-body.apk"
