#!/bin/bash
# Patrol Frost Server — 単体で入れる・更新するスクリプト(Debian / Raspberry Pi OS、arm64・x86_64)
# 使い方: curl -fsSL https://raw.githubusercontent.com/compact-git/patrol-frost-server/main/install.sh | sudo bash
#   オプション: --tag vX.Y.Z(入れる版。タグがまだ無いときは main の最新を入れる) --port 8585(画面のポート) --dir /opt/patrol-frost-server(置き場所)
# 2 回目以降に実行すると更新になります(データと .env はそのまま残します)。
# Copyright (c) compact — MIT License
set -euo pipefail

VERSION=0.1.0
REPO=compact-git/patrol-frost-server
TAG="v$VERSION"
PORT=""
DIR=/opt/patrol-frost-server

while [ $# -gt 0 ]; do
  case "$1" in
    --tag) TAG="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --dir) DIR="$2"; shift 2 ;;
    *) echo "知らないオプションです: $1" >&2; exit 2 ;;
  esac
done

say() { printf '\n[patrol-frost] %s\n' "$*"; }
die() { printf '\n[patrol-frost] 中止: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "root で実行してください(sudo bash ...)"
case "$(uname -m)" in aarch64|arm64|x86_64|amd64) ;; *) die "この CPU($(uname -m))には対応していません(arm64 か x86_64)" ;; esac

# ---- Docker ----
if ! command -v docker >/dev/null 2>&1; then
  say "Docker を入れます"
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io docker-compose || die "Docker を入れられませんでした"
  systemctl enable --now docker
fi
if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker-compose || true
  command -v docker-compose >/dev/null 2>&1 || die "docker compose が見つかりません"
  COMPOSE=(docker-compose)
fi

# ---- 取得 ----
say "$TAG を取得します"
mkdir -p "$DIR"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
if ! curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/tags/$TAG" -o "$TMP/src.tgz"; then
  say "$TAG のタグが見つからないので、main の最新を入れます"
  curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/heads/main" -o "$TMP/src.tgz" || die "取得できませんでした"
fi
tar xzf "$TMP/src.tgz" -C "$TMP"
SRC=$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n1)
# データ(data/)と設定(.env)は残して、それ以外を入れ替える
find "$DIR" -mindepth 1 -maxdepth 1 ! -name data ! -name .env -exec rm -rf {} +
cp -a "$SRC"/. "$DIR"/
cd "$DIR"

# ---- 設定 ----
if [ ! -f .env ]; then
  cp .env.example .env
  TZNAME=$(timedatectl show -p Timezone --value 2>/dev/null || echo Asia/Tokyo)
  sed -i "s#^TZ=.*#TZ=${TZNAME:-Asia/Tokyo}#" .env
fi
if [ -n "$PORT" ]; then
  sed -i "s#^PFS_PORT=.*#PFS_PORT=$PORT#" .env
fi
PORT=$(grep -E '^PFS_PORT=' .env | cut -d= -f2)
PORT=${PORT:-8585}

# ほかのソフトがそのポートを使っていないか(更新のときの自分のコンテナは除く)
PREFIX=$(grep -E '^PFS_PREFIX=' .env | cut -d= -f2 || true)
PREFIX=${PREFIX:-pfs}
if docker port "$PREFIX-app" 8585/tcp 2>/dev/null | grep -q ":$PORT\$"; then
  :
elif (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
  die "ポート $PORT はほかのソフトが使っています。--port で別の番号を指定してください(例: --port 8586)"
fi

# ---- 起動 ----
say "コンテナを作って起動します(はじめては数分かかります)"
"${COMPOSE[@]}" up -d --build --remove-orphans

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
say "完了しました"
echo "  個人用画面(利用者が登録する) : http://${IP:-<このマシンのIP>}:$PORT/"
echo "  管理者画面(はじめに管理パスワードを決める): http://${IP:-<このマシンのIP>}:$PORT/admin"
echo "  データ: $DIR/data(バックアップはこのフォルダごと)"
