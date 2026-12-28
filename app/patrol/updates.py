"""Patrol Frost Server — 管理者画面からの更新(最新の版の確認と、Pi 側の更新係への「更新の札」)。

画面(コンテナ)ができるのは、データフォルダの update/request に版の名前を書くことだけ。
実際の更新は、次のどちらかが行い、結果を update/ に書き残す(画面はそれを読むだけ):
- 単体版(PFS_UPDATER=host):Pi 側の更新係(host/updater.sh、systemd)
- Multi Frost Server に組み込んだとき(PFS_UPDATER=multi):Multi Frost Server の管理画面(Multi の設定のまま入れ直す)
"""
import json
import os
import re
import threading
import time
import urllib.request

import store

REPO = "compact-git/patrol-frost-server"
MODE = os.environ.get("PFS_UPDATER", "none")
ENABLED = MODE in ("host", "multi")
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
_cache = {"at": 0, "latest": "", "error": ""}
_lock = threading.Lock()


def _dir():
    return os.path.join(store.DATA, "update")


def vkey(v):
    m = TAG_RE.match(v if v.startswith("v") else "v" + v)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def latest(force=False):
    """GitHub のタグから、いちばん新しい版を調べる(6 時間ごと。force で今すぐ)。"""
    with _lock:
        if not force and _cache["at"] and time.time() - _cache["at"] < 6 * 3600:
            return _cache["latest"], _cache["error"]
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/tags?per_page=100",
                                         headers={"Accept": "application/vnd.github+json", "User-Agent": "patrol-frost-server"})
            with urllib.request.urlopen(req, timeout=15) as r:
                tags = [t.get("name", "") for t in json.loads(r.read().decode("utf-8"))]
            tags = [t for t in tags if TAG_RE.match(t)]
            _cache.update(at=time.time(), latest=max(tags, key=vkey) if tags else "", error="")
        except Exception as e:  # noqa: BLE001
            _cache.update(at=time.time(), error=f"最新の版を調べられませんでした({e})")
        return _cache["latest"], _cache["error"]


def cached():
    return _cache["latest"]


def start():
    """起動のあと、6 時間ごとに最新の版を調べておく(画面を開いたときに待たせないため)。"""
    if not ENABLED:
        return

    def loop():
        time.sleep(30)
        while True:
            latest(force=True)
            time.sleep(6 * 3600)
    threading.Thread(target=loop, name="update-check", daemon=True).start()


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def state(current, force=False):
    d = _dir()
    st = _read_json(os.path.join(d, "status.json")) or {"state": "idle"}
    if os.path.exists(os.path.join(d, "request")) and st.get("state") != "running":
        st = {"state": "requested"}
    hist = []
    try:
        with open(os.path.join(d, "history.jsonl"), encoding="utf-8") as f:
            for ln in f.readlines()[-20:]:
                try:
                    hist.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    log = ""
    try:
        with open(os.path.join(d, "log.txt"), encoding="utf-8", errors="replace") as f:
            log = "".join(f.readlines()[-60:])
    except OSError:
        pass
    lat, err = latest(force)
    return {"enabled": ENABLED, "current": current, "latest": lat, "latest_error": err,
            "newer": bool(lat) and vkey(lat) > vkey(current), "status": st, "history": list(reversed(hist)), "log": log}


def request(tag, ai=None):
    if not ENABLED:
        raise ValueError("このサーバーでは、管理者画面からの更新は使えません")
    if tag != "latest" and not TAG_RE.match(tag or ""):
        raise ValueError("版の名前が正しくありません")
    d = _dir()
    os.makedirs(d, exist_ok=True)
    st = _read_json(os.path.join(d, "status.json")) or {}
    if st.get("state") == "running" or os.path.exists(os.path.join(d, "request")):
        raise ValueError("すでに更新中です")
    if ai is not None and MODE == "host":
        with open(os.path.join(d, "ai"), "w", encoding="ascii") as f:
            f.write("on" if ai else "off")
    tmp = os.path.join(d, "request.tmp")
    with open(tmp, "w", encoding="ascii") as f:
        f.write(tag)
    os.replace(tmp, os.path.join(d, "request"))
