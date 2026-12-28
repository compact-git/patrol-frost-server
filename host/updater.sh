#!/bin/bash
# Patrol Frost Server — Pi 側の更新係(root で動く。systemd の patrol-frost-updater.path が起動する)
# 管理者画面の「更新する」ボタンは、データフォルダに「更新の札」(update/request)を置くだけ。
# この係は札を見つけたら、決まった導入スクリプト(GitHub の公式リポジトリ)で指定の版に更新し、結果を書き残す。
# 札の中身は版の名前(vX.Y.Z か latest)だけを受け付け、それ以外の内容は使わない。
# Copyright (c) compact — MIT License
set -uo pipefail

DIR="__DIR__"
REPO=compact-git/patrol-frost-server
UPD="$DIR/data/app/update"
REQ="$UPD/request"
ST="$UPD/status.json"
HIST="$UPD/history.jsonl"
LOG="$UPD/log.txt"
OWNER=10001          # コンテナの中で画面を動かすユーザー(読めるように持ち主を合わせる)

[ -f "$REQ" ] || exit 0
mkdir -p "$UPD"
exec 9>"$UPD/.lock"
flock -n 9 || exit 0                          # すでに更新中なら何もしない

RAW=$(head -c 40 "$REQ" 2>/dev/null | tr -cd 'A-Za-z0-9.')
rm -f "$REQ"
# Pi の上の AI を入れる・外す札(on / off だけ受け付ける)
AIOPT=()
if [ -f "$UPD/ai" ]; then
  case "$(head -c 4 "$UPD/ai" | tr -cd 'a-z')" in on) AIOPT=(--ai) ;; off) AIOPT=(--no-ai) ;; esac
  rm -f "$UPD/ai"
fi
FROM=$(tr -cd '0-9.' < "$DIR/VERSION" 2>/dev/null)
NOW=$(date +%s)

status() {   # status 状態 版 メッセージ(メッセージは決まった文だけ)
  local tmp="$ST.tmp"
  printf '{"state":"%s","from":"%s","to":"%s","started":%s,"finished":%s,"message":"%s"}\n' \
    "$1" "$FROM" "$2" "$NOW" "$( [ "$1" = running ] && echo 0 || date +%s)" "$3" > "$tmp"
  chown "$OWNER:$OWNER" "$tmp" 2>/dev/null; chmod 644 "$tmp"; mv -f "$tmp" "$ST"
  if [ "$1" != running ]; then
    printf '{"state":"%s","from":"%s","to":"%s","started":%s,"finished":%s,"message":"%s"}\n' \
      "$1" "$FROM" "$2" "$NOW" "$(date +%s)" "$3" >> "$HIST"
    tail -n 50 "$HIST" > "$HIST.tmp" && mv -f "$HIST.tmp" "$HIST"
    chown "$OWNER:$OWNER" "$HIST" 2>/dev/null; chmod 644 "$HIST"
  fi
}

: > "$LOG"; chown "$OWNER:$OWNER" "$LOG" 2>/dev/null; chmod 644 "$LOG"
echo "[$(date '+%F %T')] 更新を始めます(今の版 v$FROM、指定 $RAW)" >> "$LOG"

TAG="$RAW"
if [ "$TAG" = latest ]; then
  TAG=$(curl -fsSL "https://api.github.com/repos/$REPO/tags?per_page=100" 2>>"$LOG" \
        | grep -oE '"name": *"v[0-9]+\.[0-9]+\.[0-9]+"' | grep -oE 'v[0-9]+\.[0-9]+\.[0-9]+' | sort -V | tail -n1)
fi
if ! [[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  if [ "$RAW" = latest ]; then
    echo "最新の版を調べられませんでした" >> "$LOG"
    status failed "不明" "最新の版を調べられませんでした(インターネットにつながっているか確かめてください)"
  else
    echo "版の名前が正しくないため、受け付けませんでした" >> "$LOG"
    status failed "不明" "版の名前が正しくないため、受け付けませんでした"
  fi
  exit 1
fi

status running "$TAG" "更新しています"
SCRIPT=$(mktemp)
if ! curl -fsSL "https://raw.githubusercontent.com/$REPO/$TAG/install.sh" -o "$SCRIPT" 2>>"$LOG"; then
  rm -f "$SCRIPT"
  status failed "$TAG" "その版の導入スクリプトを取得できませんでした"
  exit 1
fi
if bash "$SCRIPT" --tag "$TAG" --dir "$DIR" "${AIOPT[@]}" >> "$LOG" 2>&1; then
  rm -f "$SCRIPT"
  echo "[$(date '+%F %T')] 完了しました" >> "$LOG"
  status done "$TAG" "更新しました"
else
  rm -f "$SCRIPT"
  echo "[$(date '+%F %T')] 失敗しました" >> "$LOG"
  status failed "$TAG" "更新に失敗しました。記録を確かめてください"
  exit 1
fi
