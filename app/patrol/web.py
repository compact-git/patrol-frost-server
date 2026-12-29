"""Patrol Frost Server — 画面と API(標準ライブラリの HTTP サーバー)。

個人用画面   /       … メールアドレスとパスワードで入り、自分のアカウントだけを設定する
管理者画面   /admin  … 管理パスワードで入り、全体の設定と利用者の一覧(メールの中身は見えない)
"""
import json
import mimetypes
import os
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import ai
import aitools
import engine
import store
import updates
from boxes import test_login
from mailutil import GMAIL, GMAIL_DOMAINS, detect, domain_of, is_gmail_host, is_microsoft, rspamd_status

VERSION = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")).read().strip() \
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")) else "dev"
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
ENV_ADMIN = os.environ.get("PFS_ADMIN_PASSWORD", "")
TRUST_PROXY = os.environ.get("PFS_TRUST_PROXY", "") == "1"
SESSION_SEC = 12 * 3600
EMAIL_RE = re.compile(r"^[^@\s]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

SUM_RUNNING = set()  # 要約を作っているアカウント
SECRET_PREFS = ("summary_smtp_pw", "ai_gemini_key_own", "ai_groq_key_own")   # 画面には出さない(暗号化して保存)
KEY_RE = re.compile(r"^[A-Za-z0-9_\-.]+$")
SESS = {}          # token → {"kind": "user"/"admin", "id": .., "exp": ..}
SESS_LOCK = threading.Lock()
FAILS = {}         # key → [時刻, ...]
FAILS_LOCK = threading.Lock()

MS_MSG = ("Microsoft のアカウント(Outlook.com・Hotmail・Live・Microsoft 365)には対応していません。"
          "Microsoft はパスワードでの IMAP / POP ログインを廃止していて、サーバー管理者側で追加の登録作業が必要になるためです。")


class ApiError(Exception):
    def __init__(self, status, msg, **extra):
        super().__init__(msg)
        self.status, self.msg, self.extra = status, msg, extra


def limited(key, limit, window=900):
    now = time.time()
    with FAILS_LOCK:
        lst = [t for t in FAILS.get(key, []) if now - t < window]
        FAILS[key] = lst
        return len(lst) >= limit


def note_fail(key):
    with FAILS_LOCK:
        FAILS.setdefault(key, []).append(time.time())


def new_session(kind, ident):
    tok = secrets.token_urlsafe(32)
    with SESS_LOCK:
        now = time.time()
        for k in [k for k, v in SESS.items() if v["exp"] < now]:
            SESS.pop(k, None)
        SESS[tok] = {"kind": kind, "id": ident, "exp": now + SESSION_SEC}
    return tok


def drop_sessions(kind, ident):
    with SESS_LOCK:
        for k in [k for k, v in SESS.items() if v["kind"] == kind and v["id"] == ident]:
            SESS.pop(k, None)


# ---------------- 表示用 ----------------
def acc_view(acc):
    prefs = store.acc_prefs(acc)
    iv = max(int(acc["interval_min"]), int(store.get_setting("min_interval") or 1))
    nxt = acc["last_check"] + iv * 60 if acc["last_check"] else int(time.time())
    return {
        "email": acc["email"], "protocol": acc["protocol"], "provider": acc["provider"],
        "host": acc["host"], "port": acc["port"], "security": acc["security"], "verify_cert": bool(acc["verify_cert"]),
        "username": acc["username"], "enabled": bool(acc["enabled"]), "paused": acc["paused"],
        "interval_min": acc["interval_min"], "min_interval": int(store.get_setting("min_interval") or 1),
        "last_check": acc["last_check"], "last_ok": acc["last_ok"], "last_error": acc["last_error"],
        "fail_count": acc["fail_count"], "next_check": nxt, "running": acc["id"] in engine._running,
        "stat_checked": acc["stat_checked"], "stat_acted": acc["stat_acted"], "created": acc["created"],
        "prefs": {k: v for k, v in prefs.items() if k not in SECRET_PREFS}, "threshold": engine.threshold(prefs), "learned": engine.learn_progress(acc),
    }


def meta():
    return {
        "actions": {k: {"label": v[0], "imap": v[1], "pop": v[2]} for k, v in engine.ACTIONS.items()},
        "levels": {k: {"label": engine.LEVEL_NAMES[k], "score": engine.LEVELS.get(k)} for k in engine.LEVEL_NAMES},
    }


# ---------------- 値の確かめ ----------------
def clean_server(body, protocol):
    host = str(body.get("host") or "").strip().rstrip(".")
    if not re.match(r"^[A-Za-z0-9.-]+$", host):
        raise ApiError(400, "サーバー名が正しくありません")
    try:
        port = int(body.get("port"))
    except (TypeError, ValueError):
        raise ApiError(400, "ポート番号が正しくありません")
    if not 1 <= port <= 65535:
        raise ApiError(400, "ポート番号が正しくありません")
    sec = body.get("security") or "ssl"
    if sec not in ("ssl", "starttls", "none"):
        raise ApiError(400, "暗号化の方式が正しくありません")
    if sec == "none" and not store.get_setting("allow_plain"):
        raise ApiError(400, "このサーバーでは、暗号化なしの接続は管理者が禁止しています")
    if is_microsoft(host=host):
        raise ApiError(400, MS_MSG)
    return host, port, sec, 1 if body.get("verify_cert", True) else 0


def check_domain(email):
    allowed = [d.strip().lower().lstrip("@") for d in re.split(r"[\s,]+", store.get_setting("allowed_domains") or "") if d.strip()]
    if not allowed:
        return
    d = domain_of(email)
    if not any(d == a or d.endswith("." + a) for a in allowed):
        raise ApiError(403, "このサーバーでは、そのメールアドレスのドメインは登録できません(管理者が登録できるドメインを決めています)。")


def clean_rule(rule, protocol):
    name = str(rule.get("name") or "").strip()[:60] or "名前なし"
    action = rule.get("action")
    if not engine.action_ok(action, protocol):
        raise ApiError(400, "この受信方式では使えない動作です")
    conds = []
    for c in (rule.get("conds") or [])[:10]:
        f, op = c.get("field"), c.get("op")
        if f not in engine.FIELDS:
            continue
        numeric = f in ("score", "size_kb")
        if (numeric and op not in engine.NUM_OPS) or (not numeric and op not in engine.TEXT_OPS):
            raise ApiError(400, "条件の比べ方が正しくありません")
        val = str(c.get("value") or "")[:500]
        if numeric:
            try:
                float(val)
            except ValueError:
                raise ApiError(400, "数の条件には数字を入れてください")
        if op == "regex":
            try:
                re.compile(val)
            except re.error:
                raise ApiError(400, "正規表現の書き方が正しくありません:" + val)
        conds.append({"field": f, "op": op, "value": val})
    if not conds:
        raise ApiError(400, "条件を 1 つ以上入れてください")
    out = {"name": name, "enabled": bool(rule.get("enabled", True)), "match": "any" if rule.get("match") == "any" else "all",
           "conds": conds, "action": action}
    if rule.get("id"):
        out["id"] = int(rule["id"])
    return out


def clean_list(v):
    if isinstance(v, str):
        v = v.splitlines()
    out = []
    for e in v or []:
        e = str(e).strip().lower()
        if e and e not in out and len(out) < 2000:
            out.append(e[:200])
    return out


# ---------------- ハンドラー ----------------
class H(BaseHTTPRequestHandler):
    server_version = "PatrolFrost"
    sys_version = ""

    def log_message(self, fmt, *args):   # アクセスの記録は出さない(メールアドレスが残らないように)
        pass

    def ip(self):
        if TRUST_PROXY:
            f = self.headers.get("X-Forwarded-For") or self.headers.get("CF-Connecting-IP")
            if f:
                return f.split(",")[0].strip()
        return self.client_address[0]

    def sess(self, kind):
        c = SimpleCookie(self.headers.get("Cookie") or "")
        name = "pfs_a" if kind == "admin" else "pfs_u"
        tok = c[name].value if name in c else ""
        with SESS_LOCK:
            s = SESS.get(tok)
            if s and s["kind"] == kind and s["exp"] > time.time():
                s["exp"] = time.time() + SESSION_SEC
                return s
        return None

    def send(self, status, body, ctype="application/json; charset=utf-8", cookies=()):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'")
        for c in cookies:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def cookie(self, name, val, maxage=SESSION_SEC):
        return f"{name}={val}; Path=/; HttpOnly; SameSite=Strict; Max-Age={maxage}"

    # ---- GET ----
    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        try:
            if p in ("/", "/index.html"):
                return self.static("index.html")
            if p in ("/admin", "/admin/"):
                return self.static("admin.html")
            if p.startswith("/static/"):
                return self.static(p[len("/static/"):])
            if p == "/healthz":
                return self.send(200, {"ok": True})
            if p.startswith("/api/"):
                return self.send(200, self.api_get(p, parse_qs(u.query)))
            self.send(404, {"error": "見つかりません"})
        except ApiError as e:
            self.send(e.status, {"error": e.msg, **e.extra})
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.send(500, {"error": f"内部エラー:{e}"})

    def static(self, rel):
        path = os.path.normpath(os.path.join(STATIC, rel))
        if not path.startswith(STATIC + os.sep) or not os.path.isfile(path):
            return self.send(404, {"error": "見つかりません"})
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            self.send(200, f.read(), ctype)

    def api_get(self, p, qs):
        if p == "/api/info":
            return {"version": VERSION, "user_page": bool(store.get_setting("user_page")),
                    "allowed_domains": store.get_setting("allowed_domains") or "", "allow_plain": bool(store.get_setting("allow_plain")),
                    **meta()}
        if p.startswith("/api/admin/"):
            return self.admin_get(p)
        s = self.user()
        acc = store.account(s["id"])
        if p == "/api/me":
            return {"account": acc_view(acc), "rules": store.rules(acc["id"]), **meta()}
        if p == "/api/history":
            only = qs.get("all", ["0"])[0] != "1"
            return {"items": store.history(acc["id"], 300, only_acted=only), "protocol": acc["protocol"]}
        if p == "/api/ai":
            return self.ai_view(acc)
        if p == "/api/ai/trial":
            return aitools.trial_state(acc["id"])
        if p == "/api/folders":
            try:
                return engine.list_folders(acc["id"]) or {"folders": []}
            except Exception as e:  # noqa: BLE001
                raise ApiError(502, f"フォルダの一覧を読めません:{e}")
        raise ApiError(404, "見つかりません")

    def user(self):
        if not store.get_setting("user_page"):
            raise ApiError(403, "個人用画面は、管理者が止めています", closed=True)
        s = self.sess("user")
        if not s or not store.account(s["id"]):
            raise ApiError(401, "ログインしてください", login=True)
        return s

    def admin(self):
        s = self.sess("admin")
        if not s:
            raise ApiError(401, "管理者としてログインしてください", login=True)
        return s

    # ---- POST ----
    def do_POST(self):
        p = urlparse(self.path).path
        try:
            if self.headers.get("X-PFS") != "1":
                raise ApiError(403, "不正な要求です")
            n = int(self.headers.get("Content-Length") or 0)
            if n > 256 * 1024:
                raise ApiError(413, "大きすぎます")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
            if not isinstance(body, dict):
                raise ApiError(400, "形式が正しくありません")
            res = self.api_post(p, body)
            if isinstance(res, tuple):
                self.send(200, res[0], cookies=res[1])
            else:
                self.send(200, res)
        except ApiError as e:
            self.send(e.status, {"error": e.msg, **e.extra})
        except json.JSONDecodeError:
            self.send(400, {"error": "形式が正しくありません"})
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.send(500, {"error": f"内部エラー:{e}"})

    def api_post(self, p, b):
        if p.startswith("/api/admin/"):
            return self.admin_post(p, b)
        if p == "/api/login":
            return self.login(b)
        if p == "/api/detect":
            return self.detect(b)
        if p == "/api/register":
            return self.register(b)
        if p == "/api/logout":
            return {"ok": True}, [self.cookie("pfs_u", "", 0)]
        s = self.user()
        acc = store.account(s["id"])
        aid = acc["id"]
        proto = acc["protocol"]
        if p == "/api/prefs":
            prefs = store.acc_prefs(acc)
            if "spam_enabled" in b:
                prefs["spam_enabled"] = bool(b["spam_enabled"])
            if "spam_level" in b:
                if b["spam_level"] not in engine.LEVEL_NAMES:
                    raise ApiError(400, "厳しさが正しくありません")
                prefs["spam_level"] = b["spam_level"]
            if "spam_score" in b:
                try:
                    v = float(b["spam_score"])
                except (TypeError, ValueError):
                    raise ApiError(400, "点数は数字で入れてください")
                if not -50 <= v <= 100:
                    raise ApiError(400, "点数は -50〜100 の間で入れてください")
                prefs["spam_score"] = v
            for k in ("spam_action", "block_action"):
                if k in b:
                    if not engine.action_ok(b[k], proto) or b[k] == "allow":
                        raise ApiError(400, "この受信方式では使えない動作です")
                    prefs[k] = b[k]
            for k in ("allow_list", "block_list"):
                if k in b:
                    prefs[k] = clean_list(b[k])
            for k in ("junk_folder", "trash_folder"):
                if k in b and proto == "imap":
                    prefs[k] = str(b[k] or "")[:300]
            if "learn_junk" in b and proto == "imap":
                prefs["learn_junk"] = bool(b["learn_junk"])
            if "log_normal" in b:
                prefs["log_normal"] = bool(b["log_normal"])
            store.save_prefs(aid, prefs)
            if "interval_min" in b:
                try:
                    iv = int(b["interval_min"])
                except (TypeError, ValueError):
                    raise ApiError(400, "間隔が正しくありません")
                iv = max(int(store.get_setting("min_interval") or 1), min(iv, 1440))
                store.x("UPDATE accounts SET interval_min=? WHERE id=?", (iv, aid))
            if "enabled" in b:
                store.x("UPDATE accounts SET enabled=? WHERE id=?", (1 if b["enabled"] else 0, aid))
            return {"ok": True, "account": acc_view(store.account(aid))}
        if p.startswith("/api/ai/"):
            return self.ai_post(p, b, acc)
        if p == "/api/rules/save":
            rid = store.save_rule(aid, clean_rule(b.get("rule") or {}, proto))
            return {"ok": True, "id": rid, "rules": store.rules(aid)}
        if p == "/api/rules/delete":
            store.delete_rule(aid, int(b.get("id") or 0))
            return {"ok": True, "rules": store.rules(aid)}
        if p == "/api/rules/order":
            store.reorder_rules(aid, [int(i) for i in b.get("ids") or []])
            return {"ok": True, "rules": store.rules(aid)}
        if p == "/api/history/op":
            op = b.get("op")
            if op not in ("not_spam", "spam"):
                raise ApiError(400, "操作が正しくありません")
            ok, msg = engine.history_op(aid, int(b.get("id") or 0), op)
            if not ok:
                raise ApiError(409, msg)
            return {"ok": True, "message": msg}
        if p == "/api/history/list":
            entry = store.history_entry(aid, int(b.get("id") or 0))
            if not entry or not entry.get("from"):
                raise ApiError(404, "見つかりません")
            kind = "allow_list" if b.get("list") == "allow" else "block_list"
            val = domain_of(entry["from"]) if b.get("scope") == "domain" else entry["from"]
            if not val:
                raise ApiError(400, "差出人のドメインが分かりません")
            prefs = store.acc_prefs(acc)
            other = "block_list" if kind == "allow_list" else "allow_list"
            prefs[other] = [e for e in prefs[other] if e != val]
            if val not in prefs[kind]:
                prefs[kind].append(val)
            store.save_prefs(aid, prefs)
            return {"ok": True, "value": val, "account": acc_view(store.account(aid))}
        if p == "/api/patrol-now":
            if acc["paused"]:
                raise ApiError(409, "見回りが止まっています。下のエラーを確かめてください")
            engine.kick(aid)
            return {"ok": True}
        if p == "/api/server":
            host, port, sec, verify = clean_server(b, proto)
            pw = b.get("password") or store.dec(acc["pw_enc"])
            uname = str(b.get("username") or acc["username"]).strip() or acc["email"]
            trial = dict(acc, host=host, port=port, security=sec, verify_cert=verify, username=uname)
            ok, kind, msg = test_login(trial, pw)
            if not ok:
                raise ApiError(400, ("ログインできませんでした:" if kind == "auth" else "つながりませんでした:") + msg)
            prov = "gmail" if is_gmail_host(host) else acc["provider"]
            store.x("UPDATE accounts SET host=?, port=?, security=?, verify_cert=?, username=?, provider=?, pw_enc=?, pw_hash=?, "
                    "paused='', fail_count=0, last_error='' WHERE id=?",
                    (host, port, sec, verify, uname, prov, store.enc(pw), store.pw_hash(pw), aid))
            return {"ok": True, "account": acc_view(store.account(aid))}
        if p == "/api/delete-account":
            if str(b.get("confirm") or "").strip().lower() != acc["email"]:
                raise ApiError(400, "確認のため、メールアドレスを正しく入れてください")
            store.delete_account(aid)
            drop_sessions("user", aid)
            return {"ok": True}, [self.cookie("pfs_u", "", 0)]
        raise ApiError(404, "見つかりません")

    # ---- AI(個人用) ----
    def ai_view(self, acc):
        s = ai.settings()
        prefs = store.acc_prefs(acc)
        av = ai.available(s, prefs)
        loc = ai.local_status() if s["ai_local"] else {}
        return {"prefs": ai.prefs_of(prefs), "active": ai.active_mode(prefs, s), "available": av,
                "names": ai.MODE_NAMES, "protocol": acc["protocol"],
                "cloud": {k: {"name": v["name"], "privacy": v["privacy"], "key_url": v["key_url"],
                              "own": bool(ai.own_key(k, prefs)), "shared": ai.shared_ok(k, s), "source": ai.key_source(k, prefs, s)}
                          for k, v in ai.CLOUD.items()},
                "user_keys": bool(s.get("ai_user_keys", True)),
                "local": {"ready": bool(loc.get("ready")), "running": bool(loc.get("running")),
                          "model": s["ai_local_model"], "label": ai.LOCAL_MODELS.get(s["ai_local_model"], {}).get("label", "")},
                "summary_times": s["ai_summary_times"], "daily": s["ai_cloud_daily"],
                "summaries": aitools.summaries(acc["id"]), "summary_running": acc["id"] in SUM_RUNNING,
                "trial": aitools.trial_state(acc["id"]), "weights": {"skip": ai.SKIP_SCORE, "conf": ai.CONF_MIN},
                "forward": {"to": prefs.get("summary_to") or "", "on": bool(prefs.get("summary_forward") and prefs.get("summary_to")),
                            "smtp": prefs.get("summary_smtp") or aitools.smtp_guess(acc), "tag": aitools.subject_tag(prefs),
                            "tag_default": aitools.SUBJECT_TAG, "from_name": aitools.from_name(prefs), "from_default": aitools.FROM_NAME,
                            "pending": aitools._pending.get(acc["id"], {}).get("to", "") if aitools._pending.get(acc["id"], {}).get("exp", 0) > time.time() else "",
                            "username": acc["username"] or acc["email"]}}

    def ai_post(self, p, b, acc):
        aid = acc["id"]
        if p == "/api/ai/prefs":
            prefs = store.acc_prefs(acc)
            s = ai.settings()
            if "ai_mode" in b:
                m = b["ai_mode"]
                if m not in ai.MODES:
                    raise ApiError(400, "AI の選び方が正しくありません")
                if m != "off" and not ai.available(s, prefs).get(m):
                    raise ApiError(400, "その AI は使えません(管理者が使えるようにするか、自分の API キーを入れてください)")
                if ai.is_cloud(m):
                    if b.get("consent") is True:
                        prefs["ai_consent"], prefs["ai_consent_mode"] = int(time.time()), m
                    elif not (prefs.get("ai_consent") and prefs.get("ai_consent_mode") == m):
                        raise ApiError(400, "クラウドの AI を使うには、メールの中身を送ることへの同意が要ります")
                else:
                    prefs["ai_consent"], prefs["ai_consent_mode"] = 0, ""     # クラウドをやめたら、同意も取り消す
                prefs["ai_mode"] = m
            for k, lo, hi in (("ai_weight", 0, 30), ("ai_ham_weight", 0, 30)):
                if k in b:
                    try:
                        prefs[k] = max(lo, min(hi, float(b[k])))
                    except (TypeError, ValueError):
                        raise ApiError(400, "点数は数字で入れてください")
            if "summary" in b:
                prefs["summary"] = bool(b["summary"])
            try:
                if "summary_from_name" in b:
                    prefs["summary_from_name"] = aitools.clean_label(b["summary_from_name"], "差出人の名前", 60)
                if "summary_subject_tag" in b:
                    prefs["summary_subject_tag"] = aitools.clean_label(b["summary_subject_tag"], "件名の頭", 40)
            except ValueError as e:
                raise ApiError(400, str(e))
            if "summary_mail" in b:
                prefs["summary_mail"] = bool(b["summary_mail"]) and acc["protocol"] == "imap"
            store.save_prefs(aid, prefs)
            return {"ok": True, **self.ai_view(store.account(aid))}
        if p == "/api/ai/key":
            name = str(b.get("name") or "")
            if name not in ai.CLOUD:
                raise ApiError(400, "サービスの選び方が正しくありません")
            if not ai.settings().get("ai_user_keys", True):
                raise ApiError(403, "このサーバーでは、自分の API キーは使えない設定です(管理者に聞いてください)")
            prefs = store.acc_prefs(acc)
            k = f"ai_{name}_key_own"
            if b.get("clear"):
                prefs[k] = ""
            else:
                v = str(b.get("key") or "").strip()
                if not v or len(v) > 300 or not KEY_RE.match(v):
                    raise ApiError(400, "API キーの形が正しくありません(コピーした文字列をそのまま貼り付けてください)")
                prefs[k] = store.enc(v)
            store.save_prefs(aid, prefs)
            if b.get("clear") and prefs.get("ai_mode") == name and not ai.key_for(name, prefs):
                prefs.update(ai_mode="off", ai_consent=0, ai_consent_mode="")     # 使えるキーが無くなったら、AI を使わない判定に戻す
                store.save_prefs(aid, prefs)
            return {"ok": True, **self.ai_view(store.account(aid))}
        if p == "/api/ai/test":
            mode = str(b.get("mode") or "")
            prefs = store.acc_prefs(acc)
            key = ai.key_for(mode, prefs)
            if mode not in ai.CLOUD or not key:
                raise ApiError(409, "API キーがありません")
            try:
                v = ai.judge(sample_mail(), [["R_SPF_FAIL", 1]], mode, None, None, key)
            except ai.AIError as e:
                raise ApiError(502, str(e))
            return {"ok": True, "result": v, "source": ai.key_source(mode, prefs)}
        if p == "/api/ai/forward-start":
            try:
                r = aitools.start_forward(aid, b.get("to"), b.get("smtp") or {}, str(b.get("smtp_password") or ""))
            except ValueError as e:
                raise ApiError(400, str(e))
            except RuntimeError as e:
                raise ApiError(502, str(e))
            return {"ok": True, **r}
        if p == "/api/ai/forward-verify":
            try:
                to = aitools.finish_forward(aid, b.get("code"))
            except ValueError as e:
                raise ApiError(400, str(e))
            return {"ok": True, "to": to, **self.ai_view(store.account(aid))}
        if p == "/api/ai/forward-stop":
            aitools.stop_forward(aid)
            return {"ok": True, **self.ai_view(store.account(aid))}
        if p == "/api/ai/trial":
            try:
                aitools.start_trial(aid, str(b.get("mode") or ""), b.get("n") or 10)
            except ValueError as e:
                raise ApiError(409, str(e))
            return {"ok": True}
        if p == "/api/ai/summary-now":
            if aid in SUM_RUNNING:
                raise ApiError(409, "いま要約を作っています")
            if ai.active_mode(store.acc_prefs(acc)) == "off":
                raise ApiError(409, "AI を使う設定になっていません")
            SUM_RUNNING.add(aid)

            def run():
                try:
                    aitools.make_summary(aid, manual=True)
                except Exception as e:  # noqa: BLE001
                    aitools._save_summary(aid, {"error": str(e)[:300], "text": "", "count": 0, "acted": 0, "mode": ""})
                finally:
                    SUM_RUNNING.discard(aid)
            threading.Thread(target=run, daemon=True).start()
            return {"ok": True}
        raise ApiError(404, "見つかりません")

    # ---- ログイン・登録 ----
    def login(self, b):
        if not store.get_setting("user_page"):
            raise ApiError(403, "個人用画面は、管理者が止めています", closed=True)
        email = str(b.get("email") or "").strip().lower()
        pw = str(b.get("password") or "")
        if not EMAIL_RE.match(email) or not pw:
            raise ApiError(400, "メールアドレスとパスワードを入れてください")
        ip = self.ip()
        if limited("ip:" + ip, 10) or limited("em:" + email, 8):
            raise ApiError(429, "失敗が続いたため、15 分ほど待ってからやり直してください")
        if is_microsoft(email):
            raise ApiError(400, MS_MSG, microsoft=True)
        acc = store.account_by_email(email)
        if not acc:
            check_domain(email)
            return {"need_register": True, "gmail": domain_of(email) in GMAIL_DOMAINS,
                    "username": email}
        ok, kind, msg = test_login(acc, pw)
        note = ""
        if not ok and kind == "net":
            if store.pw_check(pw, acc["pw_hash"]):
                ok, note = True, "メールサーバーにつながらないため、前に登録したパスワードで確認しました。"
        if not ok:
            note_fail("ip:" + ip)
            note_fail("em:" + email)
            raise ApiError(401, "ログインできませんでした。パスワードを確かめてください。" +
                           ("(Gmail はアプリパスワードを使います)" if acc["provider"] == "gmail" else ""),
                           gmail=acc["provider"] == "gmail")
        if kind == "ok":
            store.x("UPDATE accounts SET pw_enc=?, pw_hash=?, paused='', fail_count=0, "
                    "last_error=CASE WHEN paused='auth' THEN '' ELSE last_error END WHERE id=?",
                    (store.enc(pw), store.pw_hash(pw), acc["id"]))
        tok = new_session("user", acc["id"])
        return {"ok": True, "note": note}, [self.cookie("pfs_u", tok)]

    def detect(self, b):
        email = str(b.get("email") or "").strip().lower()
        proto = b.get("protocol")
        if not EMAIL_RE.match(email) or proto not in ("imap", "pop"):
            raise ApiError(400, "メールアドレスと受信方式を選んでください")
        if limited("det:" + self.ip(), 20, 600):
            raise ApiError(429, "少し待ってからやり直してください")
        note_fail("det:" + self.ip())
        if domain_of(email) in GMAIL_DOMAINS:
            h, po, sec = GMAIL[proto]
            return {"found": True, "host": h, "port": po, "security": sec}
        r = detect(email, proto)
        return {"found": bool(r), **(r or {})}

    def register(self, b):
        if not store.get_setting("user_page"):
            raise ApiError(403, "個人用画面は、管理者が止めています", closed=True)
        email = str(b.get("email") or "").strip().lower()
        pw = str(b.get("password") or "")
        proto = b.get("protocol")
        if not EMAIL_RE.match(email) or not pw:
            raise ApiError(400, "メールアドレスとパスワードを入れてください")
        if proto not in ("imap", "pop"):
            raise ApiError(400, "受信方式(IMAP / POP)を選んでください")
        if is_microsoft(email):
            raise ApiError(400, MS_MSG, microsoft=True)
        check_domain(email)
        if store.account_by_email(email):
            raise ApiError(409, "このメールアドレスは登録済みです。ログインしてください")
        mx = int(store.get_setting("max_accounts") or 0)
        if mx and (store.q1("SELECT COUNT(*) AS n FROM accounts") or {}).get("n", 0) >= mx:
            raise ApiError(403, "このサーバーに登録できるアカウントの数がいっぱいです(管理者に相談してください)")
        ip = self.ip()
        if limited("ip:" + ip, 10):
            raise ApiError(429, "失敗が続いたため、15 分ほど待ってからやり直してください")
        host, port, sec, verify = clean_server(b, proto)
        uname = str(b.get("username") or "").strip() or email
        prov = "gmail" if (is_gmail_host(host) or domain_of(email) in GMAIL_DOMAINS) else "generic"
        trial = {"protocol": proto, "host": host, "port": port, "security": sec, "verify_cert": verify,
                 "username": uname, "provider": prov}
        ok, kind, msg = test_login(trial, pw)
        if not ok:
            note_fail("ip:" + ip)
            if kind == "auth":
                raise ApiError(401, "ログインできませんでした。パスワード(Gmail はアプリパスワード)とログイン名を確かめてください。"
                               f"(サーバーの返事:{msg[:150]})", gmail=prov == "gmail")
            raise ApiError(502, f"メールサーバーにつながりませんでした。サーバー名・ポート・暗号化を確かめてください。({msg[:200]})")
        aid = store.x("INSERT INTO accounts(email,provider,protocol,host,port,security,verify_cert,username,pw_enc,pw_hash,"
                      "interval_min,created,state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (email, prov, proto, host, port, sec, verify, uname, store.enc(pw), store.pw_hash(pw),
                       max(1, int(store.get_setting("min_interval") or 1)), int(time.time()),
                       json.dumps({"scan_existing": bool(b.get("scan_existing"))})))
        engine.kick(aid)
        tok = new_session("user", aid)
        return {"ok": True}, [self.cookie("pfs_u", tok)]

    # ---- 管理者 ----
    def admin_get(self, p):
        if p == "/api/admin/state":
            return {"has_password": bool(ENV_ADMIN or store.get_setting("admin_pw")), "env_locked": bool(ENV_ADMIN),
                    "logged_in": bool(self.sess("admin")), "version": VERSION}
        self.admin()
        if p == "/api/admin/overview":
            accs = []
            for a in store.q("SELECT * FROM accounts ORDER BY email"):
                accs.append({"id": a["id"], "email": a["email"], "protocol": a["protocol"], "provider": a["provider"],
                             "host": a["host"], "enabled": bool(a["enabled"]), "paused": a["paused"],
                             "last_check": a["last_check"], "last_ok": a["last_ok"], "last_error": a["last_error"],
                             "interval_min": a["interval_min"], "stat_checked": a["stat_checked"],
                             "stat_acted": a["stat_acted"], "created": a["created"],
                             "rules": (store.q1("SELECT COUNT(*) AS n FROM rules WHERE account_id=?", (a["id"],)) or {}).get("n", 0)})
            import platform
            lat = updates.cached()
            return {"settings": store.all_settings(), "accounts": accs, "filter": rspamd_status(), "version": VERSION,
                    "updater": updates.ENABLED, "updater_mode": updates.MODE, "latest": lat, "newer": bool(lat) and updates.vkey(lat) > updates.vkey(VERSION),
                    "profile": os.environ.get("PFS_PROFILE", "standard"), "mem": os.environ.get("PFS_MEM_INFO", ""),
                    "arch": platform.machine()}
        if p == "/api/admin/ai":
            return admin_ai_view()
        if p.startswith("/api/admin/update"):
            return {**updates.state(VERSION, force="force=1" in (urlparse(self.path).query or "")), "mode": updates.MODE}
        raise ApiError(404, "見つかりません")

    def admin_post(self, p, b):
        ip = self.ip()
        if p == "/api/admin/setup":
            if ENV_ADMIN or store.get_setting("admin_pw"):
                raise ApiError(409, "管理パスワードは設定済みです")
            pw = str(b.get("password") or "")
            if len(pw) < 8:
                raise ApiError(400, "管理パスワードは 8 文字以上にしてください")
            store.set_setting("admin_pw", store.pw_hash(pw))
            tok = new_session("admin", 0)
            return {"ok": True}, [self.cookie("pfs_a", tok)]
        if p == "/api/admin/login":
            if limited("adm:" + ip, 8):
                raise ApiError(429, "失敗が続いたため、15 分ほど待ってからやり直してください")
            pw = str(b.get("password") or "")
            good = (ENV_ADMIN and secrets.compare_digest(pw, ENV_ADMIN)) or \
                   (not ENV_ADMIN and store.get_setting("admin_pw") and store.pw_check(pw, store.get_setting("admin_pw")))
            if not good:
                note_fail("adm:" + ip)
                raise ApiError(401, "管理パスワードが違います")
            tok = new_session("admin", 0)
            return {"ok": True}, [self.cookie("pfs_a", tok)]
        if p == "/api/admin/logout":
            return {"ok": True}, [self.cookie("pfs_a", "", 0)]
        self.admin()
        if p == "/api/admin/settings":
            s = store.all_settings()
            if "user_page" in b:
                store.set_setting("user_page", bool(b["user_page"]))
            if "allow_plain" in b:
                store.set_setting("allow_plain", bool(b["allow_plain"]))
            if "allowed_domains" in b:
                doms = [d.strip().lower().lstrip("@") for d in re.split(r"[\s,]+", str(b["allowed_domains"] or "")) if d.strip()]
                for d in doms:
                    if not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", d):
                        raise ApiError(400, f"ドメインの書き方が正しくありません:{d}")
                store.set_setting("allowed_domains", "\n".join(doms))
            for k, lo, hi in (("max_accounts", 0, 10000), ("history_max", 50, 5000), ("min_interval", 1, 60)):
                if k in b:
                    try:
                        v = int(b[k])
                    except (TypeError, ValueError):
                        raise ApiError(400, "数字で入れてください")
                    store.set_setting(k, max(lo, min(hi, v)))
            return {"ok": True, "settings": store.all_settings(), "before": s}
        if p == "/api/admin/account":
            aid, op = int(b.get("id") or 0), b.get("op")
            if not store.account(aid):
                raise ApiError(404, "見つかりません")
            if op == "stop":
                store.x("UPDATE accounts SET enabled=0 WHERE id=?", (aid,))
            elif op == "start":
                store.x("UPDATE accounts SET enabled=1, paused='', fail_count=0 WHERE id=?", (aid,))
            elif op == "delete":
                store.delete_account(aid)
                drop_sessions("user", aid)
            else:
                raise ApiError(400, "操作が正しくありません")
            return {"ok": True}
        if p == "/api/admin/ai":
            s = ai.settings()
            for k in ("ai_local", "ai_gemini", "ai_groq", "ai_user_keys"):
                if k in b:
                    store.set_setting(k, bool(b[k]))
            if "ai_local_model" in b:
                if b["ai_local_model"] not in ai.LOCAL_MODELS:
                    raise ApiError(400, "そのモデルは選べません")
                store.set_setting("ai_local_model", b["ai_local_model"])
            for name in ("gemini", "groq"):
                k = f"ai_{name}_key"
                if b.get(k + "_clear"):
                    store.set_setting(k, "")
                elif str(b.get(k) or "").strip():
                    v = str(b[k]).strip()
                    if len(v) > 300 or not re.match(r"^[A-Za-z0-9_\-.]+$", v):
                        raise ApiError(400, "API キーの形が正しくありません")
                    store.set_setting(k, store.enc(v))
                mk = f"ai_{name}_model"
                if mk in b:
                    v = str(b[mk] or "").strip() or ai.CLOUD[name]["model"]
                    if len(v) > 100 or not re.match(r"^[A-Za-z0-9_\-./:]+$", v):
                        raise ApiError(400, "モデルの名前が正しくありません")
                    store.set_setting(mk, v)
            if "ai_cloud_daily" in b:
                try:
                    store.set_setting("ai_cloud_daily", max(10, min(5000, int(b["ai_cloud_daily"]))))
                except (TypeError, ValueError):
                    raise ApiError(400, "数字で入れてください")
            if "ai_summary_times" in b:
                ts = [t.strip() for t in re.split(r"[,、\s]+", str(b["ai_summary_times"] or "")) if t.strip()]
                for t in ts:
                    if not re.match(r"^([01]?\d|2[0-3]):[0-5]\d$", t):
                        raise ApiError(400, f"時刻の書き方が正しくありません:{t}(例 7:00,18:00)")
                if len(ts) > 6:
                    raise ApiError(400, "要約の時刻は 6 つまでです")
                store.set_setting("ai_summary_times", ",".join(ts))
            _ = s
            return {"ok": True, **admin_ai_view()}
        if p == "/api/admin/dnsbl-test":
            return dnsbl_test()
        if p == "/api/admin/ai/pull":
            try:
                ai.pull(str(b.get("model") or ""))
            except ValueError as e:
                raise ApiError(409, str(e))
            return {"ok": True}
        if p == "/api/admin/ai/delete-model":
            m = str(b.get("model") or "")
            if m not in ai.LOCAL_MODELS:
                raise ApiError(400, "そのモデルは選べません")
            try:
                ai.delete_model(m)
            except OSError as e:
                raise ApiError(502, f"消せませんでした:{e}")
            return {"ok": True, **admin_ai_view()}
        if p == "/api/admin/ai/test":
            mode = str(b.get("mode") or "")
            if mode not in ("local", "gemini", "groq"):
                raise ApiError(400, "AI の選び方が正しくありません")
            if mode != "local" and not ai.key_of(mode):
                raise ApiError(409, "API キーが設定されていません")
            try:
                v = ai.judge(sample_mail(), [["R_SPF_FAIL", 1]], mode)
            except ai.AIError as e:
                raise ApiError(502, str(e))
            return {"ok": True, "result": v}
        if p == "/api/admin/update":
            try:
                updates.request(str(b.get("tag") or "latest"), True if b.get("ai") is True else None)
            except ValueError as e:
                raise ApiError(409, str(e))
            return {"ok": True}
        if p == "/api/admin/password":
            if ENV_ADMIN:
                raise ApiError(409, "管理パスワードは、組み込み先(Multi Frost Server など)の設定で決まっています")
            if not store.pw_check(str(b.get("old") or ""), store.get_setting("admin_pw") or ""):
                raise ApiError(401, "今の管理パスワードが違います")
            new = str(b.get("new") or "")
            if len(new) < 8:
                raise ApiError(400, "管理パスワードは 8 文字以上にしてください")
            store.set_setting("admin_pw", store.pw_hash(new))
            return {"ok": True}
        raise ApiError(404, "見つかりません")


def admin_ai_view():
    s = ai.settings()
    out = {k: v for k, v in s.items() if not k.endswith("_key")}
    out.update(has_gemini_key=bool(ai.key_of("gemini", s)), has_groq_key=bool(ai.key_of("groq", s)),
               local=ai.local_status(), models=ai.LOCAL_MODELS, cloud=ai.CLOUD, hint=ai.AI_HINT, local_user_name=ai.LOCAL_USER_NAME,
               users={m: (store.q1("SELECT COUNT(*) AS n FROM accounts WHERE json_extract(prefs,'$.ai_mode')=?", (m,)) or {}).get("n", 0)
                      for m in ("local", "gemini", "groq")},
               summary_users=(store.q1("SELECT COUNT(*) AS n FROM accounts WHERE json_extract(prefs,'$.summary')=1") or {}).get("n", 0),
               own_keys={m: (store.q1(f"SELECT COUNT(*) AS n FROM accounts WHERE COALESCE(json_extract(prefs,'$.ai_{m}_key_own'),'')<>''") or {}).get("n", 0)
                         for m in ("gemini", "groq")})
    return out


def dnsbl_test():
    """ブラックリスト(DNSBL)の問い合わせが外に届いているか。Spamhaus の試験用ドメイン dbltest.com を本文に入れて判定させる。"""
    from mailutil import Mail, rspamd_check
    raw = (b"From: test <test@example.com>\r\nTo: you@example.com\r\nSubject: dnsbl test\r\nMessage-ID: <dnsbl-test@patrol>\r\n"
           b"Content-Type: text/plain\r\n\r\nhttp://dbltest.com/ http://test.uribl.com/\r\n")
    try:
        r = rspamd_check(Mail(raw), "you@example.com")
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, f"判定エンジンに問い合わせできません:{e}")
    names = r.get("names", [])
    hit = [n for n in names if re.search(r"DBL|URIBL|SURBL|RBL|SPAMHAUS", n)]
    blocked = [n for n in hit if "BLOCKED" in n or "OPENRESOLVER" in n]
    if blocked:
        state, msg = "blocked", ("ブラックリストの提供元に断られています(" + ", ".join(blocked) + ")。"
                                 "公開 DNS(8.8.8.8 など)を経由すると断られます。.env の PFS_DNS_FORWARD を空にして、Pi から直接問い合わせてください。")
    elif any(n.startswith("DBL") or "URIBL" in n for n in hit):
        state, msg = "ok", "ブラックリストの問い合わせは届いています(試験用のドメインが「載っている」と判定されました)。"
    else:
        state, msg = "none", ("ブラックリストの答えが返ってきません。判定用の DNS から外へ問い合わせできていない可能性があります"
                              "(家の回線で 53 番が止められているときは、.env の PFS_DNS_FORWARD にルーターの IP を入れてください)。")
    return {"state": state, "message": msg, "symbols": hit}


def sample_mail():
    """「AI を確かめる」用の見本(よくあるフィッシング)。"""
    from mailutil import Mail
    raw = ("From: =?UTF-8?B?" + __import__("base64").b64encode("Amazon.co.jp".encode()).decode() + "?= <info@amaz0n-security-jp.com>\r\n"
           "To: you@example.com\r\nSubject: =?UTF-8?B?" + __import__("base64").b64encode("【重要】アカウントが一時停止されました".encode()).decode() + "?=\r\n"
           "Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n"
           "お客様のアカウントに不正なアクセスが検出されたため、ご利用を一時停止しました。24時間以内に下記より本人確認を行わない場合、"
           "アカウントは永久に停止されます。\r\nhttps://amaz0n-security-jp.com/login/verify\r\n").encode("utf-8")
    return Mail(raw)


def serve(host, port):
    srv = ThreadingHTTPServer((host, port), H)
    srv.daemon_threads = True
    srv.serve_forever()
