# Patrol Frost Server — 見回りと画面(Python 標準ライブラリ + cryptography)
# Debian の公式パッケージだけで作る(arm64 / x86_64 どちらでも同じ)
FROM debian:trixie-slim
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 python3-cryptography ca-certificates tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --home-dir /data --shell /usr/sbin/nologin patrol
COPY patrol/ /opt/patrol/
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh && python3 -m compileall -q /opt/patrol
ENV PFS_DATA=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8585
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
  CMD python3 -c "import urllib.request,sys;urllib.request.urlopen('http://127.0.0.1:8585/healthz',timeout=5)" || exit 1
ENTRYPOINT ["/entrypoint.sh"]
