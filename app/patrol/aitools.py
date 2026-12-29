"""Patrol Frost Server — AI の「試す」(今の判定と AI の判定を並べる)と、毎日の要約。

試す:最近のメール(受信箱と迷惑メールフォルダ)を読み、何もせずに、点数だけの判定と AI の判定を並べる。
      学習も、履歴への記録も、メールへの動作もしない。
要約:決めた時刻(既定 7:00 と 18:00)に、前回からの「ふつうのメール」を AI がまとめる。
      個人用画面に出し、IMAP の人は受信箱にもメールとして入れる(送信の設定は要らない)。
"""
import email.utils
import json
import threading
import time
import traceback
from email.message import EmailMessage

import ai
import engine
import store
from boxes import Imap, Pop
from mailutil import Mail, rspamd_check

store.SCHEMA += """
CREATE TABLE IF NOT EXISTS summaries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS summaries_acc ON summaries(account_id, id);
"""

TRIAL_MAX = 30          # 1 つのフォルダから読む最大の通数
_trials = {}            # acc_id -> 状態
_trial_lock = threading.Lock()


# ================= 試す =================
def trial_state(acc_id):
    t = _trials.get(acc_id)
    return dict(t) if t else {"state": "none"}


def start_trial(acc_id, mode, n):
    acc = store.account(acc_id)
    prefs = store.acc_prefs(acc)
    s = ai.settings()
    if not ai.available(s, prefs).get(mode) or mode == "off":
        raise ValueError("その AI は使えません(管理者が使えるようにするか、自分の API キーを入れてください)")
    p = ai.prefs_of(prefs)
    if ai.is_cloud(mode) and not (p["ai_consent"] and p["ai_consent_mode"] == mode):
        raise ValueError("クラウドの AI を試すには、先に「メールの中身を送ること」への同意が要ります")
    n = max(5, min(int(n or 10), TRIAL_MAX))
    with _trial_lock:
        cur = _trials.get(acc_id)
        if cur and cur.get("state") == "running":
            raise ValueError("いま試しています。終わるまで待ってください")
        _trials[acc_id] = {"state": "running", "mode": mode, "done": 0, "total": 0, "items": [], "error": "",
                           "started": int(time.time()), "finished": 0, "phase": "メールを読んでいます"}
    threading.Thread(target=_trial_run, args=(acc_id, mode, n), daemon=True).start()


def _read_recent(acc, n):
    """[(フォルダ名, Mail)] を返す。IMAP は受信箱と迷惑メールフォルダ、POP はサーバーに残っている分。"""
    pw = store.dec(acc["pw_enc"])
    prefs = store.acc_prefs(acc)
    out = []
    lock = engine.acc_lock(acc["id"])
    if not lock.acquire(timeout=180):
        raise RuntimeError("見回り中です。少し待ってからやり直してください")
    try:
        if acc["protocol"] == "imap":
            box = Imap(acc, pw)
            try:
                folders = [("受信箱", "INBOX")]
                junk = box.folder_for("junk", prefs.get("junk_folder")) if prefs.get("junk_folder") else box.special("junk")
                if junk:
                    folders.append(("迷惑メール", junk))
                for label, f in folders:
                    box.select(f, readonly=True)
                    for uid in box.all_uids()[-n:]:
                        raw, partial = box.fetch(uid)
                        if raw:
                            m = Mail(raw, partial)
                            if not m.patrol_mark or m.patrol_mark in ("tagged", "restored"):
                                out.append((label, m))
            finally:
                box.close()
        else:
            box = Pop(acc, pw)
            try:
                sizes = box.sizes()
                for num in sorted(box.uidl().values())[-n:]:
                    raw, partial = box.fetch(num, sizes.get(num, 0))
                    out.append(("サーバー", Mail(raw, partial)))
            finally:
                box.abort()     # 何も消さない
    finally:
        lock.release()
    return out


def _trial_run(acc_id, mode, n):
    st = _trials[acc_id]
    try:
        acc = store.account(acc_id)
        prefs = store.acc_prefs(acc)
        th = engine.threshold(prefs)
        mails = _read_recent(acc, n)
        st.update(total=len(mails), phase="判定しています")
        s = ai.settings()
        key = ai.key_for(mode, prefs, s)
        for label, m in mails:
            it = {"folder": label, "from": m.from_addr, "from_name": m.from_name, "subject": m.subject[:200]}
            try:
                r = rspamd_check(m, acc["email"])
                it["score"], syms = r["score"], [[n, 0] for n in r.get("names", [])]
            except Exception as e:  # noqa: BLE001
                it["score"], syms = None, []
                it["err"] = f"判定エンジン:{e}"
            it["spam_score"] = it["score"] is not None and it["score"] >= th
            if ai.is_cloud(mode) and not ai.count_cloud(acc_id, mode, s):
                it["ai"] = {"error": "今日 AI に送れる通数の上限に達しました"}
            else:
                try:
                    it["ai"] = ai.judge(m, syms, mode, acc_id, s, key)
                except ai.AIError as e:
                    it["ai"] = {"error": str(e)}
            add, name = ai.adjust(it["ai"], prefs)
            if it["score"] is not None:
                it["total"] = round(it["score"] + add, 2)
                it["spam_total"] = it["total"] >= th
            st["items"].append(it)
            st["done"] += 1
        st.update(state="done", phase="", finished=int(time.time()), threshold=th)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        st.update(state="failed", error=str(e)[:300], finished=int(time.time()))


# ================= 要約 =================
# 要約の進み具合は、見回りの状態(accounts.state)とは別に持つ(見回りが状態を書き戻しても消えないように)
def _sstate(acc_id):
    return store.get_setting(f"sum_state_{acc_id}") or {}


def _save_sstate(acc_id, st):
    store.set_setting(f"sum_state_{acc_id}", st)


def summaries(acc_id, limit=14):
    out = []
    for r in store.q("SELECT id, ts, data FROM summaries WHERE account_id=? ORDER BY id DESC LIMIT ?", (acc_id, limit)):
        try:
            d = json.loads(r["data"])
        except ValueError:
            continue
        d.update(id=r["id"], ts=r["ts"])
        out.append(d)
    return out


def _save_summary(acc_id, d):
    store.x("INSERT INTO summaries(account_id,ts,data) VALUES(?,?,?)", (acc_id, int(time.time()), json.dumps(d, ensure_ascii=False)))
    store.x("DELETE FROM summaries WHERE account_id=? AND id NOT IN (SELECT id FROM summaries WHERE account_id=? ORDER BY id DESC LIMIT 60)",
            (acc_id, acc_id))


def _imap_since(box, since_ts, skip_ids=()):
    box.select("INBOX", readonly=True)
    day = time.strftime("%d-%b-%Y", time.localtime(since_ts - 86400))
    typ, data = box.im.uid("SEARCH", None, "SINCE", day)
    uids = sorted(int(x) for x in (data[0].split() if typ == "OK" and data and data[0] else []))
    items = []
    for uid in uids[-80:]:
        meta = box.fetch_meta(uid)
        try:
            ts = email.utils.mktime_tz(email.utils.parsedate_tz(meta["date"].strip('"'))) if meta["date"] else 0
        except (TypeError, ValueError):
            ts = 0
        if ts and ts <= since_ts:
            continue
        raw, partial = box.fetch(uid, meta["size"])
        if not raw:
            continue
        m = Mail(raw, partial)
        if m.patrol_mark == "summary" or (m.msgid and m.msgid in skip_ids):
            continue                      # 要約のメールと、迷惑メールとして処理・記録したもの(受信箱に残っていても)は除く
        items.append({"from": m.from_addr, "from_name": m.from_name, "subject": m.subject, "body": m.body[:1500]})
    return items


def _pop_since(box, acc_id, since_ts):
    hist = [h for h in store.history(acc_id, 300) if h.get("ts", 0) > since_ts and h.get("kind") in ("normal", "allowed")]
    on_server = box.uidl()
    sizes = box.sizes()
    items = []
    for h in reversed(hist):
        it = {"from": h.get("from"), "from_name": h.get("from_name"), "subject": h.get("subject"), "body": ""}
        num = on_server.get(h.get("uidl") or "")
        if num:
            try:
                raw, partial = box.fetch(num, sizes.get(num, 0))
                it["body"] = Mail(raw, partial).body[:1500]
            except Exception:  # noqa: BLE001
                pass
        items.append(it)
    return items


def make_summary(acc_id, manual=False):
    """要約を作って保存する(IMAP で「メールでも届ける」なら受信箱にも入れる)。戻り値 dict。"""
    acc = store.account(acc_id)
    prefs = store.acc_prefs(acc)
    s = ai.settings()
    mode = ai.active_mode(prefs, s)
    if mode == "off":
        raise ValueError("AI を使う設定になっていません(「AI」の画面で選んでください)")
    since = int(_sstate(acc_id).get("sum_ts") or time.time() - 86400)
    now = int(time.time())
    pw = store.dec(acc["pw_enc"])
    spam_ids = {h.get("msgid") for h in store.history(acc_id, 1000) if h.get("kind") in ("acted", "logged") and h.get("msgid")}
    lock = engine.acc_lock(acc_id)
    if not lock.acquire(timeout=300):
        raise RuntimeError("見回り中のため、あとでやり直します")
    try:
        if acc["protocol"] == "imap":
            box = Imap(acc, pw)
            try:
                items = _imap_since(box, since, spam_ids)
            finally:
                box.close()
        else:
            box = Pop(acc, pw)
            try:
                items = _pop_since(box, acc_id, since)
            finally:
                box.abort()
    finally:
        lock.release()
    acted = [h for h in store.history(acc_id, 300) if h.get("ts", 0) > since and h.get("kind") in ("acted", "logged")]
    if not items:
        text = "前回の要約から、新しいふつうのメールはありません。"
    else:
        if ai.is_cloud(mode) and not ai.count_cloud(acc_id, mode, s):
            raise RuntimeError("今日 AI に送れる通数の上限に達しました")
        try:
            text = ai.summarize(mode, items, s, ai.key_for(mode, prefs, s))
        except ai.AIError as e:
            raise RuntimeError(str(e)) from None
    if acted:
        text += f"\n\n(このほか、迷惑メールとして {len(acted)} 通を処理・記録しました。くわしくは履歴をご覧ください)"
    d = {"since": since, "count": len(items), "acted": len(acted), "mode": mode, "text": text, "manual": manual, "mailed": False}
    p = ai.prefs_of(prefs)
    if p["summary_mail"] and acc["protocol"] == "imap":
        try:
            d["mailed"] = _append_summary(acc, pw, d)
        except Exception as e:  # noqa: BLE001
            d["mail_error"] = str(e)[:200]
    try:
        d["sent_to"] = forward_summary(acc, prefs, d)
    except Exception as e:  # noqa: BLE001
        d["send_error"] = str(e)[:200]
    _save_summary(acc_id, d)
    st = _sstate(acc_id)
    st["sum_ts"] = now
    _save_sstate(acc_id, st)
    return d


def _append_summary(acc, pw, d):
    msg = EmailMessage()
    when = time.strftime("%m/%d %H:%M")
    prefs = store.acc_prefs(acc)
    msg["Subject"] = f"{subject_tag(prefs)} {when}(新しいメール {d['count']} 通)"
    msg["From"] = email.utils.formataddr((from_name(prefs), acc["email"]))
    msg["To"] = acc["email"]
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain="patrol-frost.local")
    msg["X-Patrol-Frost"] = "summary"
    msg.set_content(d["text"] + "\n\n--\nPatrol Frost Server が、AI でまとめました(" + ai.MODE_NAMES.get(d["mode"], "") +
                    ")。AI のまとめには間違いがあることがあります。大事なメールは元のメールで確かめてください。", charset="utf-8")
    box = Imap(acc, pw)
    try:
        return box.append("INBOX", msg.as_bytes(), "", None)
    finally:
        box.close()


def _slot_key(times, now=None):
    """今の時刻までに来た、いちばん新しい要約の時刻(「日付 HH:MM」)。"""
    now = now or time.time()
    lt = time.localtime(now)
    best = None
    for t in str(times or "").replace("、", ",").split(","):
        t = t.strip()
        try:
            h, m = (int(x) for x in t.split(":"))
        except ValueError:
            continue
        if not (0 <= h < 24 and 0 <= m < 60):
            continue
        if (h, m) <= (lt.tm_hour, lt.tm_min):
            k = time.strftime("%Y-%m-%d", lt) + f" {h:02d}:{m:02d}"
            best = max(best or k, k)
    return best


def scheduler():
    time.sleep(60)
    while True:
        try:
            s = ai.settings()
            key = _slot_key(s.get("ai_summary_times"))
            for acc in store.q("SELECT * FROM accounts WHERE enabled=1 AND paused=''"):
                prefs = store.acc_prefs(acc)
                if not ai.prefs_of(prefs)["summary"] or ai.active_mode(prefs, s) == "off":
                    continue
                st = _sstate(acc["id"])
                if not key or st.get("sum_key") == key:
                    continue
                if not st.get("sum_key"):
                    # はじめて有効にしたときは、次の時刻から作る
                    st["sum_key"] = key
                    st.setdefault("sum_ts", int(time.time()))
                    _save_sstate(acc["id"], st)
                    continue
                st["sum_key"] = key
                _save_sstate(acc["id"], st)
                try:
                    make_summary(acc["id"])
                except Exception as e:  # noqa: BLE001
                    _save_summary(acc["id"], {"error": str(e)[:300], "text": "", "count": 0, "acted": 0, "mode": ""})
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        time.sleep(30)


def start():
    threading.Thread(target=scheduler, name="summary", daemon=True).start()


# ================= 要約をほかのアドレスへ送る(本人のアカウントの送信サーバー=SMTP) =================
import hashlib  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
import smtplib  # noqa: E402
import ssl  # noqa: E402

from mailutil import domain_of, is_gmail_host  # noqa: E402

SUBJECT_TAG = "[Patrol/要約]"                # 件名の頭の既定(利用者ごとに変えられる:summary_subject_tag)
FROM_NAME = "Patrol Frost(メールの要約)"     # 差出人の名前の既定(summary_from_name)


def subject_tag(prefs):
    return (prefs or {}).get("summary_subject_tag") or SUBJECT_TAG


def from_name(prefs):
    return (prefs or {}).get("summary_from_name") or FROM_NAME


def clean_label(v, what, limit):
    """差出人の名前・件名の頭:改行や制御文字は入れさせない。空なら既定に戻す。"""
    v = re.sub(r"\s+", " ", str(v or "")).strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in v):
        raise ValueError(f"{what}に使えない文字があります")
    if len(v) > limit:
        raise ValueError(f"{what}は {limit} 文字までです")
    return v
EMAIL_RE = re.compile(r"^[^@\s]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
SMTP_TIMEOUT = 30
_pending = {}      # acc_id -> {"to", "smtp", "pw_enc", "hash", "exp", "tries"}


def smtp_guess(acc):
    """送信サーバーの候補(受信のサーバー名・メールのドメインから)。"""
    if acc["provider"] == "gmail" or is_gmail_host(acc["host"]):
        return {"host": "smtp.gmail.com", "port": 465, "security": "ssl"}
    h = acc["host"] or ""
    d = domain_of(acc["email"])
    for pre in ("imap.", "pop.", "pop3."):
        if h.startswith(pre):
            return {"host": "smtp." + h[len(pre):], "port": 587, "security": "starttls"}
    return {"host": f"smtp.{d}" if d else h, "port": 587, "security": "starttls"}


def clean_smtp(b, acc):
    host = str(b.get("host") or "").strip().lower()
    if not re.match(r"^[a-z0-9.-]+$", host or "-"):
        raise ValueError("送信サーバーの名前が正しくありません")
    try:
        port = int(b.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        raise ValueError("ポートは 1〜65535 の数字で入れてください")
    sec = b.get("security") if b.get("security") in ("ssl", "starttls", "none") else "starttls"
    user = str(b.get("username") or "").strip() or acc["username"] or acc["email"]
    return {"host": host, "port": port, "security": sec, "username": user[:200]}


def _smtp_send(acc, smtp, pw, msg):
    verify = bool(acc.get("verify_cert", 1))
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        if smtp["security"] == "ssl":
            s = smtplib.SMTP_SSL(smtp["host"], smtp["port"], timeout=SMTP_TIMEOUT, context=ctx)
        else:
            s = smtplib.SMTP(smtp["host"], smtp["port"], timeout=SMTP_TIMEOUT)
            s.ehlo()
            if smtp["security"] == "starttls":
                s.starttls(context=ctx)
                s.ehlo()
    except (OSError, smtplib.SMTPException) as e:
        raise RuntimeError(f"送信サーバー({smtp['host']}:{smtp['port']})につながりません:{e}") from None
    try:
        try:
            s.login(smtp["username"], pw)
        except smtplib.SMTPAuthenticationError as e:
            raise RuntimeError(f"送信サーバーにログインできません(ユーザー名・パスワードを確かめてください):{e.smtp_code}") from None
        except smtplib.SMTPNotSupportedError:
            pass        # ログインの要らないサーバー
        s.send_message(msg)
    except smtplib.SMTPException as e:
        raise RuntimeError(f"送れませんでした:{e}") from None
    finally:
        try:
            s.quit()
        except Exception:  # noqa: BLE001
            pass


def _mail(acc, to, subject, body, prefs=None):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = email.utils.formataddr((from_name(prefs if prefs is not None else store.acc_prefs(acc)), acc["email"]))
    msg["To"] = to
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain="patrol-frost.local")
    msg["X-Patrol-Frost"] = "summary"
    msg.set_content(body, charset="utf-8")
    return msg


def start_forward(acc_id, to, smtp_in, smtp_pw=""):
    """送り先の確認:送信サーバーでログインし、確認の番号を送る。"""
    acc = store.account(acc_id)
    to = str(to or "").strip()
    if not EMAIL_RE.match(to) or len(to) > 254:
        raise ValueError("送り先のメールアドレスが正しくありません")
    smtp = clean_smtp(smtp_in, acc)
    pw = smtp_pw or store.dec(acc["pw_enc"])
    code = f"{secrets.randbelow(1000000):06d}"
    msg = _mail(acc, to, f"{subject_tag(store.acc_prefs(acc))} 確認の番号 {code}",
                f"Patrol Frost Server の「メールの要約」の送り先に、このアドレスが登録されようとしています。\n\n"
                f"確認の番号:{code}\n\n個人用画面の「AI」タブに、この番号を入れてください(30 分で無効になります)。\n"
                f"心当たりがないときは、このメールを捨ててください(何も起きません)。\n\n登録しようとしているアカウント:{acc['email']}")
    _smtp_send(acc, smtp, pw, msg)
    _pending[acc_id] = {"to": to, "smtp": smtp, "pw_enc": store.enc(smtp_pw) if smtp_pw else "",
                        "hash": hashlib.sha256(code.encode()).hexdigest(), "exp": time.time() + 1800, "tries": 0}
    return {"to": to, "smtp": smtp}


def finish_forward(acc_id, code):
    p = _pending.get(acc_id)
    if not p or time.time() > p["exp"]:
        raise ValueError("確認の番号の期限が切れました。もう一度「確認の番号を送る」を押してください")
    p["tries"] += 1
    if p["tries"] > 5:
        _pending.pop(acc_id, None)
        raise ValueError("間違いが続いたため、やり直してください")
    if hashlib.sha256(str(code or "").strip().encode()).hexdigest() != p["hash"]:
        raise ValueError("確認の番号が違います")
    _pending.pop(acc_id, None)
    acc = store.account(acc_id)
    prefs = store.acc_prefs(acc)
    prefs.update(summary_to=p["to"], summary_smtp=p["smtp"], summary_smtp_pw=p["pw_enc"], summary_forward=True)
    store.save_prefs(acc_id, prefs)
    return p["to"]


def stop_forward(acc_id):
    _pending.pop(acc_id, None)
    acc = store.account(acc_id)
    prefs = store.acc_prefs(acc)
    for k in ("summary_to", "summary_smtp", "summary_smtp_pw"):
        prefs.pop(k, None)
    prefs["summary_forward"] = False
    store.save_prefs(acc_id, prefs)


def forward_summary(acc, prefs, d):
    """要約を、確認済みの送り先へ送る。"""
    to, smtp = prefs.get("summary_to"), prefs.get("summary_smtp")
    if not (prefs.get("summary_forward") and to and smtp):
        return None
    pw = store.dec(prefs["summary_smtp_pw"]) if prefs.get("summary_smtp_pw") else store.dec(acc["pw_enc"])
    when = time.strftime("%m/%d %H:%M")
    body = (d["text"] + f"\n\n--\n{acc['email']} に届いたメールを、Patrol Frost Server が AI でまとめました("
            + ai.MODE_NAMES.get(d["mode"], "") + ")。AI のまとめには間違いがあることがあります。大事なメールは元のメールで確かめてください。")
    _smtp_send(acc, smtp, pw, _mail(acc, to, f"{subject_tag(prefs)} {when}(新しいメール {d['count']} 通)", body, prefs))
    return to
