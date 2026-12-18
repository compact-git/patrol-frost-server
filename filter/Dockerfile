# Patrol Frost Server — 判定エンジン(rspamd + Unbound + Valkey)
# Debian の公式パッケージだけで作る(arm64 / x86_64 どちらでも同じ)
FROM debian:trixie-slim
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      rspamd unbound dns-root-data valkey-server valkey-tools ca-certificates util-linux \
 && rm -rf /var/lib/apt/lists/*
COPY rspamd/local.d/ /etc/rspamd/local.d/
COPY rspamd/override.d/ /etc/rspamd/override.d/
COPY unbound.conf /etc/unbound/unbound.conf
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh
VOLUME /data
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
  CMD bash -c 'exec 3<>/dev/tcp/127.0.0.1/11333 && printf "GET /ping HTTP/1.0\r\n\r\n" >&3 && grep -q pong <&3'
ENTRYPOINT ["/entrypoint.sh"]
