#!/bin/bash
# Patrol Frost Server — 単体で入れる・更新するスクリプト(Debian / Raspberry Pi OS、arm64・x86_64)
# 使い方: curl -fsSL https://raw.githubusercontent.com/compact-git/patrol-frost-server/main/install.sh | sudo bash
#   オプション: --tag vX.Y.Z(入れる版。タグがまだ無いときは main の最新を入れる) --port 8585(画面のポート)
#               --dir /opt/patrol-frost-server(置き場所) --profile standard|lite(メモリの上限。ふつうは自動)
#               --force(メモリが少ない機種でも入れる) --no-updater(管理者画面からの更新を使わない)
#               --ai(Pi の上の AI を入れる。迷惑メールの判定と要約に使う) --no-ai(Pi の上の AI を外す)
#               --uninstall(取り外す。データフォルダは残す)
# 対応: 64bit(arm64・x86_64)と、32bit の ARM(armv7l / armhf。Pi 2 以降の 32bit 版 Raspberry Pi OS。動作未確認)
#       OS は Debian / Raspberry Pi OS 12(bookworm)以降、Ubuntu 22.04 以降
# 2 回目以降に実行すると更新になります(データと .env はそのまま残します)。
# Copyright (c) compact — MIT License
set -euo pipefail

VERSION=1.3.7
REPO=compact-git/patrol-frost-server
TAG="v$VERSION"
PORT=""
DIR=/opt/patrol-frost-server
PROFILE=""
FORCE=0
UPDATER=1
UNINSTALL=0
AI=""

while [ $# -gt 0 ]; do
  case "$1" in
    --tag) TAG="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --dir) DIR="$2"; shift 2 ;;
    --profile) PROFILE="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --no-updater) UPDATER=0; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --ai) AI=on; shift ;;
    --no-ai) AI=off; shift ;;
    *) echo "知らないオプションです: $1" >&2; exit 2 ;;
  esac
done

say() { printf '\n[patrol-frost] %s\n' "$*"; }
die() { printf '\n[patrol-frost] 中止: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "root で実行してください(sudo bash ...)"

# ---- 取り外し ----
if [ "$UNINSTALL" = 1 ]; then
  say "取り外します(データフォルダ $DIR/data は残します)"
  if command -v systemctl >/dev/null 2>&1; then
    systemctl disable --now patrol-frost-updater.path >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/patrol-frost-updater.path /etc/systemd/system/patrol-frost-updater.service
    systemctl daemon-reload 2>/dev/null || true
  fi
  rm -rf /usr/local/lib/patrol-frost-server
  if [ -f "$DIR/compose.yml" ]; then
    (cd "$DIR" && { docker compose down --rmi local 2>/dev/null || docker-compose down --rmi local 2>/dev/null || true; })
  fi
  find "$DIR" -mindepth 1 -maxdepth 1 ! -name data ! -name .env -exec rm -rf {} + 2>/dev/null || true
  say "取り外しました。データも消すときは、次を実行してください: sudo rm -rf $DIR"
  exit 0
fi
# ---- OS の版 ----
# Docker と、コンテナの土台(Debian 13)を動かすには、新しめの OS が要る
# (os-release を直接読み込むと、このスクリプトの変数を上書きするので、必要な項目だけ取り出す)
osr() { sed -n "s/^$1=//p" /etc/os-release 2>/dev/null | head -n1 | tr -d '"'; }
ID=$(osr ID); VERSION_ID=$(osr VERSION_ID); PRETTY_NAME=$(osr PRETTY_NAME)
OSV=${VERSION_ID%%.*}
OSV=${OSV:-0}
case "${ID:-}" in
  debian|raspbian) MIN=12 ;;
  ubuntu) MIN=22 ;;
  *) MIN=0 ;;
esac
if [ "$MIN" -gt 0 ] && [ "$OSV" -lt "$MIN" ]; then
  die "この OS(${PRETTY_NAME:-不明})は古すぎるため入れられません。
  Debian / Raspberry Pi OS は 12(bookworm)以降、Ubuntu は 22.04 以降が必要です。
  ・古い OS はサポートが終わっていて、Docker を入れるための配布元が使えません
  ・32bit の古い OS では、新しいコンテナが時刻まわりの制限で正しく動かないことが知られています
  Raspberry Pi Imager で新しい Raspberry Pi OS(できれば 64bit 版)を入れ直してから実行してください。"
fi

# ---- 機種の判定 ----
# OS の種類(dpkg)で判定する。64bit のカーネルで 32bit の OS を動かしている Pi も 32bit として扱う
ARCH=$(dpkg --print-architecture 2>/dev/null || uname -m)
MACH=$(uname -m)
MEM_MB=$(awk '/^MemTotal:/{print int($2/1024)}' /proc/meminfo)
AUTO=standard
case "$ARCH" in
  arm64|aarch64|amd64|x86_64) ;;
  armhf|armv7l)
    [ "$MACH" = armv6l ] && die "ARMv6 の機種(Pi Zero・Pi 1)には対応していません(Docker の土台のイメージが動きません)"
    AUTO=lite
    say "32bit の OS(armv7l / armhf)です。自動ではメモリの上限を下げた設定(lite)にします。32bit での動作は確かめていません(自己責任でお使いください)"
    say "32bit では迷惑メールの判定が 64bit より遅くなります。アカウントが多いときは、見回りの間隔を長めにしてください" ;;
  *) die "この OS($ARCH / $MACH)には対応していません(arm64・x86_64・armhf)" ;;
esac
# メモリが少ない機種(1.5GB 未満)は、64bit でも節約の設定にする
if [ "${MEM_MB:-0}" -lt 1500 ]; then
  AUTO=lite
  say "メモリが ${MEM_MB}MB なので、自動ではメモリの上限を下げた設定(lite)にします"
fi
if [ "${MEM_MB:-0}" -lt 900 ] && [ "$FORCE" != 1 ]; then
  die "メモリが ${MEM_MB}MB しかありません。1GB 以上を推奨します。それでも入れるときは --force を付けてください(ほかのソフトと同居すると、動かなくなることがあります)"
fi
case "$PROFILE" in ""|standard|lite) ;; *) die "--profile は standard か lite です" ;; esac

# ---- Docker ----
if ! command -v docker >/dev/null 2>&1; then
  say "Docker を入れます"
  apt-get update -q || die "ソフトの一覧(apt-get update)を取れませんでした。OS の配布元の設定(/etc/apt/sources.list)か、ネットワークを確かめてください"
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
FIRST=0
if [ ! -f .env ]; then
  FIRST=1
  cp .env.example .env
  TZNAME=$(timedatectl show -p Timezone --value 2>/dev/null || echo Asia/Tokyo)
  sed -i "s#^TZ=.*#TZ=${TZNAME:-Asia/Tokyo}#" .env
fi
set_env() {   # .env の KEY を VAL にする(無ければ足す)
  if grep -qE "^$1=" .env; then sed -i "s#^$1=.*#$1=$2#" .env; else echo "$1=$2" >> .env; fi
}
if [ -n "$PORT" ]; then
  set_env PFS_PORT "$PORT"
fi
# メモリの上限:--profile を付けたとき・はじめて入れるとき・前の版の .env で未設定のときに決める
if [ -n "$PROFILE" ] || ! grep -qE '^PFS_PROFILE=' .env || [ "${FIRST:-0}" = 1 ]; then
  P=${PROFILE:-$AUTO}
  set_env PFS_PROFILE "$P"
  if [ "$P" = lite ]; then
    set_env PFS_APP_MEM 160m; set_env PFS_FILTER_MEM 384m; set_env PFS_VALKEY_MEM 96mb
  else
    set_env PFS_APP_MEM 256m; set_env PFS_FILTER_MEM 640m; set_env PFS_VALKEY_MEM 192mb
  fi
fi
# Pi の上の AI(--ai / --no-ai を付けたときだけ変える。付けないときは前のまま)
if [ "$AI" = on ]; then
  if [ "${MEM_MB:-0}" -lt 3000 ] && [ "$FORCE" != 1 ]; then
    die "Pi の上の AI には、メモリが 4GB 以上要ります(この機種は ${MEM_MB}MB)。クラウドの AI(Gemini・Groq)なら、管理者画面の「AI」から使えます"
  fi
  [ "$(uname -m)" = armv7l ] && die "Pi の上の AI は 64bit の OS だけで使えます"
  set_env COMPOSE_PROFILES ai
  if [ "${MEM_MB:-0}" -ge 7000 ]; then set_env PFS_AI_MEM 5g; else set_env PFS_AI_MEM 3g; fi
  mkdir -p data/ai
elif [ "$AI" = off ]; then
  set_env COMPOSE_PROFILES ""
fi
say "メモリの設定: $(grep -E '^PFS_PROFILE=' .env | cut -d= -f2)(見回り $(grep -E '^PFS_APP_MEM=' .env | cut -d= -f2) / 判定エンジン $(grep -E '^PFS_FILTER_MEM=' .env | cut -d= -f2))"
PORT=$(grep -E '^PFS_PORT=' .env | cut -d= -f2)
PORT=${PORT:-8585}

# ほかのソフトがそのポートを使っていないか(更新のときの自分のコンテナは除く)
# 自分のコンテナが登録しているポートは、止まっていても読める(docker inspect)。
# 出力はいったん変数に受けてから調べる(パイプの途中で打ち切ると、pipefail で失敗扱いになるため)
PREFIX=$(grep -E '^PFS_PREFIX=' .env | cut -d= -f2 || true)
PREFIX=${PREFIX:-pfs}
OURS=0
MINE=$(docker inspect -f '{{range $p, $b := .HostConfig.PortBindings}}{{range $b}}{{.HostPort}} {{end}}{{end}}' "$PREFIX-app" 2>/dev/null || true)
case " $MINE " in *" $PORT "*) OURS=1 ;; esac
# Multi Frost Server に組み込まれた Patrol Frost Server(mfs-patrol-app)が動いている Pi では、単体の導入はしない
if [ "$OURS" = 0 ] && docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx 'mfs-patrol-app'; then
  die "この Pi では、Multi Frost Server に組み込まれた Patrol Frost Server(迷惑メール監視)が動いています。
  単体の Patrol Frost Server は入れずに、そのまま使ってください。
  更新は Multi Frost Server の更新に合わせて行われます(Multi Frost Server の管理画面から更新してください)。"
fi
if [ "$OURS" = 0 ] && (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
  die "ポート $PORT はほかのソフトが使っています。--port で別の番号を指定してください(例: --port 8586)"
fi

# ---- 管理者画面からの更新(Pi 側の更新係)----
if [ "$UPDATER" = 1 ] && [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1 && command -v flock >/dev/null 2>&1; then
  set_env PFS_UPDATER host
  mkdir -p "$DIR/data/app/update"
  chown 10001:10001 "$DIR/data/app" "$DIR/data/app/update" 2>/dev/null || true
  mkdir -p /usr/local/lib/patrol-frost-server
  # 実行中の更新係を壊さないよう、別名で書いてから入れ替える
  sed "s#__DIR__#$DIR#g" host/updater.sh > /usr/local/lib/patrol-frost-server/updater.sh.new
  chmod 755 /usr/local/lib/patrol-frost-server/updater.sh.new
  mv -f /usr/local/lib/patrol-frost-server/updater.sh.new /usr/local/lib/patrol-frost-server/updater.sh
  for u in patrol-frost-updater.path patrol-frost-updater.service; do
    sed "s#__DIR__#$DIR#g" "host/$u" > "/etc/systemd/system/$u.new"
    mv -f "/etc/systemd/system/$u.new" "/etc/systemd/system/$u"
  done
  systemctl daemon-reload
  systemctl enable patrol-frost-updater.path >/dev/null 2>&1 || true
  systemctl start patrol-frost-updater.path 2>/dev/null || true
else
  set_env PFS_UPDATER none
  [ "$UPDATER" = 1 ] && say "systemd が無いため、管理者画面からの更新は使えません(このスクリプトをもう一度実行すると更新できます)"
fi

# ---- 起動 ----
say "コンテナを作って起動します(はじめては数分かかります)"
if grep -qE '^COMPOSE_PROFILES=.*\bai\b' .env; then
  say "Pi の上の AI も入れます(はじめは数分〜十数分。モデルは、あとで管理者画面の「AI」から取得します)"
else
  # AI を外したときは、動いている AI のコンテナを止めて消す(取得したモデルは data/ai に残る)
  COMPOSE_PROFILES=ai "${COMPOSE[@]}" rm -sf ai >/dev/null 2>&1 || true
fi
"${COMPOSE[@]}" up -d --build --remove-orphans

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
say "完了しました"
echo "  個人用画面(利用者が登録する) : http://${IP:-<このマシンのIP>}:$PORT/"
echo "  管理者画面(はじめに管理パスワードを決める): http://${IP:-<このマシンのIP>}:$PORT/admin"
echo "  データ: $DIR/data(バックアップはこのフォルダごと)"
