"""Patrol Frost Server — 保存(SQLite)と暗号化。

パスワードは 2 通りで持つ:
- 見回り用:サーバーの鍵(/data/secret.key)で暗号化(Fernet)。見回りのたびに取り出してログインする
- 本人確認用:scrypt のハッシュ。メールサーバーにつながらないときだけ、ログインの確認に使う
"""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time

from cryptography.fernet import Fernet, InvalidToken

DATA = os.environ.get("PFS_DATA", "/data")
DB_PATH = os.path.join(DATA, "patrol.db")
KEY_PATH = os.path.join(DATA, "secret.key")

_lock = threading.RLock()
_conn = None
_fernet = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  provider TEXT NOT NULL DEFAULT 'generic',
  protocol TEXT NOT NULL,
  host TEXT NOT NULL, port INTEGER NOT NULL, security TEXT NOT NULL DEFAULT 'ssl',
  verify_cert INTEGER NOT NULL DEFAULT 1,
  username TEXT NOT NULL,
  pw_enc TEXT NOT NULL, pw_hash TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  paused TEXT NOT NULL DEFAULT '',
  interval_min INTEGER NOT NULL DEFAULT 1,
  prefs TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL DEFAULT '{}',
  created INTEGER NOT NULL,
  last_check INTEGER NOT NULL DEFAULT 0,
  last_ok INTEGER NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  fail_count INTEGER NOT NULL DEFAULT 0,
  stat_checked INTEGER NOT NULL DEFAULT 0,
  stat_acted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  pos INTEGER NOT NULL DEFAULT 0,
  data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS history_acc ON history(account_id, id);
CREATE TABLE IF NOT EXISTS pop_seen (account_id INTEGER NOT NULL, uidl TEXT NOT NULL, PRIMARY KEY(account_id, uidl));
CREATE TABLE IF NOT EXISTS skip_once (account_id INTEGER NOT NULL, msgid TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(account_id, msgid));
"""


def init():
    global _conn, _fernet
    os.makedirs(DATA, exist_ok=True)
    if not os.path.exists(KEY_PATH):
        fd = os.open(KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    with open(KEY_PATH, "rb") as f:
        _fernet = Fernet(f.read().strip())
    _conn = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA busy_timeout=5000")
    _conn.executescript(SCHEMA)
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, args).fetchall()]


def q1(sql, args=()):
    r = q(sql, args)
    return r[0] if r else None


def x(sql, args=()):
    with _lock:
        cur = _conn.execute(sql, args)
        return cur.lastrowid


# ---- 暗号化・ハッシュ ----
def enc(s):
    return _fernet.encrypt(s.encode("utf-8")).decode("ascii")


def dec(s):
    try:
        return _fernet.decrypt(s.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def pw_hash(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + h.hex()


def pw_check(pw, stored):
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), h)
    except (ValueError, TypeError):
        return False


# ---- 設定 ----
DEFAULTS = {
    "user_page": True,          # 個人用画面を使えるようにする
    "allowed_domains": "",      # 登録できるメールアドレスのドメイン(空=制限なし)
    "max_accounts": 0,          # 登録できるアカウント数の上限(0=制限なし)
    "history_max": 300,         # アカウントごとに残す履歴の件数
    "min_interval": 1,          # 見回り間隔の下限(分)
    "allow_plain": True,        # 暗号化なしの接続を許す
}


def get_setting(key):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    if r is None:
        return DEFAULTS.get(key)
    try:
        return json.loads(r["value"])
    except ValueError:
        return DEFAULTS.get(key)


def set_setting(key, value):
    x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
      (key, json.dumps(value, ensure_ascii=False)))


def all_settings():
    out = dict(DEFAULTS)
    for r in q("SELECT key, value FROM settings"):
        if r["key"] in DEFAULTS:
            try:
                out[r["key"]] = json.loads(r["value"])
            except ValueError:
                pass
    return out


# ---- アカウント ----
DEFAULT_PREFS = {
    "spam_enabled": True,     # 迷惑メールの判定(スコア)を使う
    "spam_level": "std",      # low / std / high / custom
    "spam_score": 6.0,        # custom のときの点数
    "spam_action": None,      # 既定は IMAP=flag、POP=log(登録時に入れる)
    "block_action": None,     # 拒否リストに当たったとき(既定は登録時に入れる)
    "allow_list": [],
    "block_list": [],
    "junk_folder": "",        # IMAP:迷惑メールフォルダ(空=自動で探す)
    "trash_folder": "",       # IMAP:ゴミ箱(空=自動で探す)
    "learn_junk": False,      # IMAP:自分で迷惑メールフォルダに入れたメールを学習する
    "log_normal": True,       # 何もしなかったメールも履歴に残す
}


def acc_prefs(acc):
    p = dict(DEFAULT_PREFS)
    try:
        p.update(json.loads(acc.get("prefs") or "{}"))
    except ValueError:
        pass
    if not p.get("spam_action"):
        p["spam_action"] = "flag" if acc["protocol"] == "imap" else "log"
    if not p.get("block_action"):
        p["block_action"] = "junk" if acc["protocol"] == "imap" else "delete"
    return p


def acc_state(acc):
    try:
        return json.loads(acc.get("state") or "{}")
    except ValueError:
        return {}


def save_prefs(acc_id, prefs):
    x("UPDATE accounts SET prefs=? WHERE id=?", (json.dumps(prefs, ensure_ascii=False), acc_id))


def save_state(acc_id, state):
    x("UPDATE accounts SET state=? WHERE id=?", (json.dumps(state, ensure_ascii=False), acc_id))


def account(acc_id):
    return q1("SELECT * FROM accounts WHERE id=?", (acc_id,))


def account_by_email(email):
    return q1("SELECT * FROM accounts WHERE email=?", (email.lower(),))


def delete_account(acc_id):
    for t in ("rules", "history", "pop_seen", "skip_once", "summaries"):
        x(f"DELETE FROM {t} WHERE account_id=?", (acc_id,))
    x("DELETE FROM settings WHERE key IN (?,?)", (f"sum_state_{acc_id}", f"ai_usage_{acc_id}"))
    x("DELETE FROM accounts WHERE id=?", (acc_id,))


# ---- ルール ----
def rules(acc_id):
    out = []
    for r in q("SELECT id, data FROM rules WHERE account_id=? ORDER BY pos, id", (acc_id,)):
        try:
            d = json.loads(r["data"])
        except ValueError:
            continue
        d["id"] = r["id"]
        out.append(d)
    return out


def save_rule(acc_id, rule):
    data = {k: v for k, v in rule.items() if k != "id"}
    if rule.get("id"):
        x("UPDATE rules SET data=? WHERE id=? AND account_id=?", (json.dumps(data, ensure_ascii=False), rule["id"], acc_id))
        return rule["id"]
    pos = (q1("SELECT MAX(pos) AS m FROM rules WHERE account_id=?", (acc_id,)) or {}).get("m") or 0
    return x("INSERT INTO rules(account_id,pos,data) VALUES(?,?,?)", (acc_id, pos + 1, json.dumps(data, ensure_ascii=False)))


def delete_rule(acc_id, rule_id):
    x("DELETE FROM rules WHERE id=? AND account_id=?", (rule_id, acc_id))


def reorder_rules(acc_id, ids):
    for i, rid in enumerate(ids):
        x("UPDATE rules SET pos=? WHERE id=? AND account_id=?", (i, int(rid), acc_id))


# ---- 履歴 ----
def add_history(acc_id, entry):
    entry = dict(entry)
    ts = int(entry.get("ts") or time.time())
    entry["ts"] = ts
    hid = x("INSERT INTO history(account_id,ts,data) VALUES(?,?,?)", (acc_id, ts, json.dumps(entry, ensure_ascii=False)))
    keep = int(get_setting("history_max") or 300)
    x("DELETE FROM history WHERE account_id=? AND id <= ?", (acc_id, hid - keep))
    return hid


def history(acc_id, limit=300, only_acted=False):
    out = []
    for r in q("SELECT id, data FROM history WHERE account_id=? ORDER BY id DESC LIMIT ?", (acc_id, limit)):
        try:
            d = json.loads(r["data"])
        except ValueError:
            continue
        if only_acted and d.get("kind") == "normal":
            continue
        d["id"] = r["id"]
        out.append(d)
    return out


def history_entry(acc_id, hid):
    r = q1("SELECT data FROM history WHERE id=? AND account_id=?", (hid, acc_id))
    if not r:
        return None
    d = json.loads(r["data"])
    d["id"] = hid
    return d


def update_history(acc_id, hid, entry):
    data = {k: v for k, v in entry.items() if k != "id"}
    x("UPDATE history SET data=? WHERE id=? AND account_id=?", (json.dumps(data, ensure_ascii=False), hid, acc_id))


def add_skip(acc_id, msgid):
    if msgid:
        x("INSERT OR REPLACE INTO skip_once(account_id,msgid,ts) VALUES(?,?,?)", (acc_id, msgid, int(time.time())))


def take_skip(acc_id, msgid):
    if not msgid:
        return False
    r = q1("SELECT 1 AS y FROM skip_once WHERE account_id=? AND msgid=?", (acc_id, msgid))
    if r:
        x("DELETE FROM skip_once WHERE account_id=? AND msgid=?", (acc_id, msgid))
        return True
    return False


def prune_skip():
    x("DELETE FROM skip_once WHERE ts < ?", (int(time.time()) - 7 * 86400,))
