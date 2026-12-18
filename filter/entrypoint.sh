#!/bin/bash
# Patrol Frost Server の判定エンジン:Unbound(DNS)・Valkey(学習データ)・rspamd(判定)を 1 つのコンテナで動かす。
# どれかが止まったらコンテナごと終了し、Docker が起動し直す(restart: unless-stopped)。
set -e
mkdir -p /data/valkey /data/rspamd /run/rspamd
chown -R _rspamd:_rspamd /data/rspamd /run/rspamd
chown -R valkey:valkey /data/valkey 2>/dev/null || true

# 家の回線で外への DNS(53 番)が止められているときだけ、PFS_DNS_FORWARD に転送先を入れる(例:192.168.1.1)
cp /etc/unbound/unbound.conf /run/unbound.conf
if [ -n "${PFS_DNS_FORWARD:-}" ]; then
  printf 'forward-zone:\n  name: "."\n' >> /run/unbound.conf
  for a in $(echo "$PFS_DNS_FORWARD" | tr ',' ' '); do printf '  forward-addr: %s\n' "$a" >> /run/unbound.conf; done
fi
unbound -d -c /run/unbound.conf &
runuser -u valkey -- valkey-server --bind 127.0.0.1 --port 6379 --dir /data/valkey \
  --save 300 10 --appendonly no --maxmemory "${PFS_VALKEY_MEM:-192mb}" --maxmemory-policy noeviction \
  --protected-mode yes --daemonize no --logfile "" &
for i in $(seq 1 30); do valkey-cli -p 6379 ping >/dev/null 2>&1 && break; sleep 1; done
rspamd -f -u _rspamd -g _rspamd &
wait -n
echo "[patrol-filter] 部品が止まったので終了します(Docker が起動し直します)" >&2
exit 1
