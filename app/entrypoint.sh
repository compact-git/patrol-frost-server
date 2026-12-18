#!/bin/sh
# データフォルダの持ち主を合わせてから、一般ユーザー(patrol)で動かす
set -e
mkdir -p /data
chown -R patrol:patrol /data
chmod 700 /data
exec setpriv --reuid=10001 --regid=10001 --clear-groups python3 /opt/patrol/main.py
