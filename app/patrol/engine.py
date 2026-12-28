"""Patrol Frost Server — 見回り(判定・動作・学習)と、その予定の管理。"""
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import ai
import store
from boxes import AuthError, Imap, NetError, Pop
from mailutil import Mail, mutf7_decode, rspamd_check, rspamd_learn, tag_subject, untag_subject

LEVELS = {"low": 10.0, "std": 6.0, "high": 4.0}
LEVEL_NAMES = {"low": "ゆるい", "std": "ふつう", "high": "きびしい", "custom": "点数を指定"}

# 動作: (表示名, IMAP で使える, POP で使える)
ACTIONS = {
    "allow":  ("通す(これより下のルールを使わない)", True, True),
    "log":    ("記録だけ(何もしない)", True, True),
    "flag":   ("[spam] フラグを付ける", True, False),
    "tag":    ("件名の先頭に [spam] を付ける", True, False),
    "junk":   ("迷惑メールフォルダへ移す", True, False),
    "trash":  ("ゴミ箱へ移す", True, False),
    "delete": ("すぐに削除する", True, True),
}
FIELDS = {"from_addr", "from_name", "from_domain", "to", "subject", "body", "attach", "score", "size_kb"}
TEXT_OPS = {"contains", "not_contains", "equals", "starts", "ends", "regex"}
NUM_OPS = {"ge", "lt"}
BATCH = 200            # 1 回の見回りで調べる最大の通数
MIN_LEARNS = 10        # 学習が判定に使われるまでの通数(filter/rspamd/local.d/classifier-bayes.conf の min_learns と同じ)
ACTED_KINDS = ("acted", "logged")
MAX_WORKERS = 4

_locks = {}
_locks_guard = threading.Lock()
_running = set()
_kick = set()


def acc_lock(acc_id):
    with _locks_guard:
        if acc_id not in _locks:
            _locks[acc_id] = threading.Lock()
        return _locks[acc_id]


def action_ok(action, protocol):
    a = ACTIONS.get(action)
    return bool(a) and (a[1] if protocol == "imap" else a[2])


def threshold(prefs):
    if prefs.get("spam_level") == "custom":
        try:
            return float(prefs.get("spam_score", 6))
        except (TypeError, ValueError):
            return 6.0
    return LEVELS.get(prefs.get("spam_level"), 6.0)


def list_match(entries, mail):
    for e in entries or []:
        e = (e or "").strip().lower()
        if not e or e.startswith("#"):
            continue
        if "@" in e and not e.startswith("@"):
            if mail.from_addr == e:
                return e
        else:
            d = e.lstrip("@").lstrip("*.").strip(".")
            if d and (mail.from_domain == d or mail.from_domain.endswith("." + d)):
                return e
    return None


def cond_match(c, mail, score):
    f, op, val = c.get("field"), c.get("op"), c.get("value", "")
    if f == "score":
        if score is None:
            return False
        try:
            v = float(val)
        except (TypeError, ValueError):
            return False
        return score >= v if op == "ge" else score < v
    if f == "size_kb":
        try:
            v = float(val)
        except (TypeError, ValueError):
            return False
        kb = len(mail.raw) / 1024
        return kb >= v if op == "ge" else kb < v
    text = {"from_addr": mail.from_addr, "from_name": mail.from_name, "from_domain": mail.from_domain,
            "to": mail.to, "subject": mail.subject, "body": mail.body, "attach": mail.attachments}.get(f, "")
    t, v = (text or "").lower(), str(val or "").lower()
    if op == "contains":
        return bool(v) and v in t
    if op == "not_contains":
        return v not in t
    if op == "equals":
        return t.strip() == v.strip()
    if op == "starts":
        return bool(v) and t.startswith(v)
    if op == "ends":
        return bool(v) and t.endswith(v)
    if op == "regex":
        try:
            return re.search(str(val), text or "", re.I) is not None
        except re.error:
            return False
    return False


def rule_match(rule, mail, score):
    conds = [c for c in rule.get("conds") or [] if c.get("field") in FIELDS]
    if not conds:
        return False
    res = [cond_match(c, mail, score) for c in conds]
    return any(res) if rule.get("match") == "any" else all(res)


def uses_score(rules):
    return any(c.get("field") == "score" for r in rules if r.get("enabled", True) for c in r.get("conds") or [])


def _first_rule(acc, rules, mail, score):
    """最初に当てはまるルールと、それより前に点数を使うルールがあったか。"""
    score_before = False
    for r in rules:
        if not r.get("enabled", True) or not action_ok(r.get("action"), acc["protocol"]):
            continue
        uses = any(c.get("field") == "score" for c in r.get("conds") or [])
        if rule_match(r, mail, score):
            return r, score_before or uses
        score_before = score_before or uses
    return None, True


def _ai_needed(acc, prefs, mail, out, ctx):
    """AI に聞くか(許可リスト・拒否リストに当たったものと、はっきりしているものは聞かない)。"""
    if not ctx or ctx.get("mode", "off") == "off":
        return False
    if out["score"] is None:
        return False                      # 判定エンジンが止まっているときは、AI だけで決めない
    if out["score"] >= ai.SKIP_SCORE:
        return False                      # もう十分に迷惑メール
    if mail.from_addr and mail.from_addr in ctx["ham_senders"]:
        return False                      # 本人が「ふつう」と教えた差出人
    if not prefs.get("spam_enabled", True) and not ctx.get("uses_score"):
        return False
    return True


def ai_context(acc, prefs, rules):
    """見回り 1 回分の、AI の準備(使わないときは None)。"""
    s = ai.settings()
    mode = ai.active_mode(prefs, s)
    if mode == "off":
        return None
    b = ai.Budget(mode)
    if mode == "local" and acc["protocol"] == "pop":
        b.left = 3      # POP は見回りのあいだサーバーにつなぎっぱなしなので、長く待たせない
    return {"mode": mode, "s": s, "budget": b, "ham_senders": ai.ham_senders(acc["id"]), "key": ai.key_for(mode, prefs, s),
            "uses_score": uses_score(rules)}


def apply_ai(acc, prefs, mail, out, ctx, force=False):
    """AI に聞いて、点数に足す。out を書き換える。"""
    if not force and not _ai_needed(acc, prefs, mail, out, ctx):
        return
    mode = ctx["mode"]
    if not force and not ctx["budget"].take():
        out["ai"] = {"skipped": "この見回りで AI に聞ける通数を超えたため、点数だけで判定しました"}
        return
    if ai.is_cloud(mode) and not ai.count_cloud(acc["id"], mode, ctx["s"]):
        out["ai"] = {"skipped": "今日 AI に送れる通数の上限に達したため、点数だけで判定しました"}
        return
    try:
        v = ai.judge(mail, [[n, 0] for n in out.get("names") or []] or out["symbols"], mode, acc["id"], ctx["s"], ctx.get("key"))
    except ai.AIError as e:
        out["ai"] = {"error": str(e)}
        return
    out["ai"] = v
    add, name = ai.adjust(v, prefs)
    if name:
        out["rspamd_score"] = out["score"]
        out["score"] = round(out["score"] + add, 2)
        out["symbols"] = [[name, add]] + [x for x in out["symbols"] if x[0] not in ("AI_SPAM", "AI_HAM")][:7]


def decide(acc, prefs, rules, mail, ctx=None):
    """戻り値 dict(action, reason, score, symbols, kind, ai)"""
    out = {"action": "none", "reason": "", "score": None, "symbols": [], "scan_error": ""}
    hit = list_match(prefs.get("allow_list"), mail)
    if hit:
        out.update(action="allow", reason=f"許可リスト({hit})")
        return out
    if prefs.get("spam_enabled", True) or uses_score(rules):
        try:
            r = rspamd_check(mail, acc["email"])
            out["score"], out["symbols"] = r["score"], r["symbols"]
            out["names"] = r.get("names", [])
        except Exception as e:  # noqa: BLE001
            out["scan_error"] = f"判定エンジンに問い合わせできません:{e}"
    hit = list_match(prefs.get("block_list"), mail)
    if hit:
        out.update(action=prefs["block_action"], reason=f"拒否リスト({hit})")
        return out
    rule, need_score = _first_rule(acc, rules, mail, out["score"])
    if need_score:
        # 点数を使うルール・点数の判定まで進むときだけ、AI に聞いて点数を決める
        apply_ai(acc, prefs, mail, out, ctx)
        rule, _ = _first_rule(acc, rules, mail, out["score"])
    if rule:
        out.update(action=rule["action"], reason=f"ルール「{rule.get('name') or '名前なし'}」")
        return out
    if prefs.get("spam_enabled", True) and out["score"] is not None and out["score"] >= threshold(prefs):
        why = f"迷惑メール判定({out['score']} 点 ≧ {threshold(prefs)} 点)"
        v = out.get("ai") or {}
        if v.get("verdict") == "spam" and "rspamd_score" in out:
            why += f"・AI:{v.get('reason') or '迷惑メールらしい'}"
        out.update(action=prefs["spam_action"], reason=why)
    return out


def _kind(action):
    if action == "none":
        return "normal"
    if action == "allow":
        return "allowed"
    if action == "log":
        return "logged"
    return "acted"


def _entry(mail, d, partial):
    return {"from": mail.from_addr, "from_name": mail.from_name, "subject": mail.subject[:300],
            "score": d["score"], "symbols": d["symbols"], "action": d["action"], "reason": d["reason"],
            "kind": _kind(d["action"]), "msgid": mail.msgid, "partial": partial, "ok": True,
            "err": d.get("scan_error", ""), "ai": d.get("ai"), "rspamd_score": d.get("rspamd_score")}


# ================= 見回り =================
def patrol(acc_id):
    lock = acc_lock(acc_id)
    if not lock.acquire(blocking=False):
        return
    try:
        acc = store.account(acc_id)
        if not acc or not acc["enabled"] or acc["paused"]:
            return
        pw = store.dec(acc["pw_enc"])
        now = int(time.time())
        try:
            if acc["protocol"] == "imap":
                n, acted = _patrol_imap(acc, pw)
            else:
                n, acted = _patrol_pop(acc, pw)
            store.x("UPDATE accounts SET last_check=?, last_ok=?, last_error='', fail_count=0, "
                    "stat_checked=stat_checked+?, stat_acted=stat_acted+? WHERE id=?", (now, now, n, acted, acc_id))
        except AuthError as e:
            cur = store.account(acc_id)
            if not cur or cur["pw_enc"] != acc["pw_enc"]:
                return      # 見回り中にパスワードが更新された。次の見回りで新しいパスワードを使う
            fc = cur["fail_count"] + 1
            paused = "auth" if fc >= 3 else ""
            msg = "ログインできません(パスワードが変わった可能性があります)。" + str(e)[:200]
            if paused:
                msg += " 3 回続けて失敗したので見回りを止めました。この画面に新しいパスワードでログインし直すと再開します。"
            store.x("UPDATE accounts SET last_check=?, last_error=?, fail_count=?, paused=? WHERE id=?",
                    (now, msg, fc, paused, acc_id))
        except (NetError, OSError) as e:
            store.x("UPDATE accounts SET last_check=?, last_error=?, fail_count=fail_count+1 WHERE id=?",
                    (now, str(e)[:300], acc_id))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            store.x("UPDATE accounts SET last_check=?, last_error=?, fail_count=fail_count+1 WHERE id=?",
                    (now, ("見回り中にエラー:" + repr(e))[:300], acc_id))
    finally:
        lock.release()
        _running.discard(acc_id)


def _patrol_imap(acc, pw):
    prefs, state, rules = store.acc_prefs(acc), store.acc_state(acc), store.rules(acc["id"])
    box = Imap(acc, pw)
    checked = acted = 0
    ctx = ai_context(acc, prefs, rules)
    try:
        uv = box.select("INBOX")
        if "last" not in state or state.get("uv") != uv:
            if "last" not in state and state.get("scan_existing"):
                state["last"] = 0
            else:
                state["last"] = box.max_uid()
            state["uv"] = uv
            store.save_state(acc["id"], state)
        uids = box.uids_after(state["last"])[:BATCH]
        junk = trash = None
        for uid in uids:
            meta = box.fetch_meta(uid)
            raw, partial = box.fetch(uid, meta["size"])
            state["last"] = uid
            if raw is None:
                continue
            mail = Mail(raw, partial)
            if mail.patrol_mark or store.take_skip(acc["id"], mail.msgid):
                store.save_state(acc["id"], state)
                continue
            checked += 1
            d = decide(acc, prefs, rules, mail, ctx)
            e = _entry(mail, d, partial)
            e["folder"] = "INBOX"
            a = d["action"]
            try:
                if a == "flag":
                    e["ok"] = box.flag_spam(uid)
                elif a == "tag":
                    e["ok"] = _retag_full(box, uid, meta) if partial else box.retag(uid, "INBOX", tag_subject(raw), meta)
                elif a == "junk":
                    junk = junk or box.folder_for("junk", prefs.get("junk_folder"))
                    e["ok"] = bool(junk) and box.move(uid, junk)
                    e["folder"] = junk
                elif a == "trash":
                    trash = trash or box.folder_for("trash", prefs.get("trash_folder"))
                    e["ok"] = bool(trash) and box.move(uid, trash)
                    e["folder"] = trash
                elif a == "delete":
                    e["ok"] = box.delete(uid, prefs.get("trash_folder"))
                    e["folder"] = (box.special("trash") if box.gmail else "")
            except Exception as ex:  # noqa: BLE001
                e["ok"], e["err"] = False, f"動作に失敗しました:{ex}"
            if not e["ok"] and not e["err"]:
                e["err"] = "サーバーが操作を受け付けませんでした"
            if a in ("flag", "tag", "junk", "trash", "delete") and e["ok"]:
                acted += 1
            if e["kind"] != "normal" or prefs.get("log_normal", True):
                store.add_history(acc["id"], e)
            store.save_state(acc["id"], state)
        if prefs.get("learn_junk"):
            _learn_junk(acc, box, prefs, state)
    finally:
        box.close()
    return checked, acted


def _retag_full(box, uid, meta):
    raw, _ = box.fetch(uid, 0)   # 大きくても書き換えには全体が要る
    if raw is None:
        return False
    return box.retag(uid, "INBOX", tag_subject(raw), meta)


def _learn_junk(acc, box, prefs, state):
    junk = box.folder_for("junk", prefs.get("junk_folder")) if prefs.get("junk_folder") else box.special("junk")
    if not junk:
        return
    uv = box.select(junk, readonly=True)
    if state.get("junk_uv") != uv:
        state["junk_uv"] = uv
        allu = box.all_uids()
        state["junk_last"] = allu[-50] - 1 if len(allu) > 50 else 0   # 初回は最近の 50 通だけ学習する
    ours = {h.get("msgid") for h in store.history(acc["id"], 1000) if h.get("action") == "junk"}
    for uid in box.uids_after(state.get("junk_last", 0))[:BATCH]:
        state["junk_last"] = uid
        raw, partial = box.fetch(uid)
        if not raw:
            continue
        mail = Mail(raw, partial)
        if mail.msgid and mail.msgid in ours:
            continue     # 見回りが入れたものは学習しない(誤判定を強めないため)
        ok, why = rspamd_learn(raw, acc["email"], True)
        if ok:
            count_learn(state, True, why)
    store.save_state(acc["id"], state)
    box.select("INBOX")


def _patrol_pop(acc, pw):
    prefs, state, rules = store.acc_prefs(acc), store.acc_state(acc), store.rules(acc["id"])
    box = Pop(acc, pw)
    checked = acted = 0
    ctx = ai_context(acc, prefs, rules)
    seen = {r["uidl"] for r in store.q("SELECT uidl FROM pop_seen WHERE account_id=?", (acc["id"],))}
    pending_hist, new_seen = [], []
    try:
        uidl = box.uidl()
        if not state.get("init"):
            state["init"] = True
            if not state.get("scan_existing"):
                for u in uidl:
                    store.x("INSERT OR IGNORE INTO pop_seen(account_id,uidl) VALUES(?,?)", (acc["id"], u))
                store.save_state(acc["id"], state)
                box.close()
                return 0, 0
            store.save_state(acc["id"], state)
        sizes = box.sizes()
        new = sorted((n, u) for u, n in uidl.items() if u not in seen)[:BATCH]
        for num, u in new:
            raw, partial = box.fetch(num, sizes.get(num, 0))
            new_seen.append(u)
            mail = Mail(raw, partial)
            if store.take_skip(acc["id"], mail.msgid) or mail.patrol_mark == "summary":
                continue
            checked += 1
            d = decide(acc, prefs, rules, mail, ctx)
            e = _entry(mail, d, partial)
            e["uidl"] = u
            if d["action"] == "delete":
                try:
                    box.dele(num)
                    acted += 1
                    e["deleted"] = True
                except Exception as ex:  # noqa: BLE001
                    e["ok"], e["err"] = False, f"削除できませんでした:{ex}"
            if e["kind"] != "normal" or prefs.get("log_normal", True):
                pending_hist.append(e)
    except Exception:
        box.abort()     # QUIT しない = 削除は取り消される。次の見回りでやり直す
        raise
    box.close()         # QUIT で削除を確定
    for u in new_seen:
        store.x("INSERT OR IGNORE INTO pop_seen(account_id,uidl) VALUES(?,?)", (acc["id"], u))
    for e in pending_hist:
        store.add_history(acc["id"], e)
    # サーバーから無くなったものは忘れる
    live = set(uidl) - {e["uidl"] for e in pending_hist if e.get("deleted")}
    for u in seen - live:
        store.x("DELETE FROM pop_seen WHERE account_id=? AND uidl=?", (acc["id"], u))
    return checked, acted


# ================= 学習の数 =================
def count_learn(state, spam, why=""):
    """学習した通数を数える(同じメールを 2 回学習したときは数えない)。state は呼び出し側が保存する。"""
    if why == "already":
        return
    k = "learned_spam" if spam else "learned_ham"
    state[k] = int(state.get(k, 0)) + 1


def learn_progress(acc):
    st = store.acc_state(acc)
    return {"spam": int(st.get("learned_spam", 0)), "ham": int(st.get("learned_ham", 0)), "min": MIN_LEARNS}


def _save_learn(acc_id, spam, ok, why, prev=None):
    """prev: このメールを前に学習した種類(反対の種類で学習し直したときは、前の数を 1 減らす)"""
    if not ok:
        return
    st = store.acc_state(store.account(acc_id))
    count_learn(st, spam, why)
    if prev in ("spam", "ham") and prev != ("spam" if spam else "ham"):
        k = "learned_" + prev
        st[k] = max(0, int(st.get(k, 0)) - 1)
    store.save_state(acc_id, st)


# ================= 履歴からの操作(学習・戻す) =================
def _imap_locate(box, entry, prefs):
    """履歴のメールが今どこにあるか。戻り値 (folder, uid) か (None, None)"""
    cands = [entry.get("folder") or "INBOX", "INBOX", box.special("junk"), box.special("trash")]
    seen = set()
    for f in cands:
        if not f or f in seen:
            continue
        seen.add(f)
        try:
            box.select(f)
        except NetError:
            continue
        uids = box.find_msgid(entry.get("msgid"))
        if uids:
            return f, uids[-1]
    return None, None


def history_op(acc_id, hid, op):
    """op: not_spam(学習して元に戻す) / spam(迷惑メールとして学習して動作) 戻り値 (ok, message)"""
    acc = store.account(acc_id)
    entry = store.history_entry(acc_id, hid)
    if not acc or not entry:
        return False, "見つかりません"
    if not entry.get("msgid") and acc["protocol"] == "imap":
        return False, "このメールには Message-ID が無いため、サーバー上で探せません"
    if entry.get("learned") == ("spam" if op == "spam" else "ham"):
        return True, "このメールはすでに学習済みです"
    prefs = store.acc_prefs(acc)
    pw = store.dec(acc["pw_enc"])
    lock = acc_lock(acc_id)
    if not lock.acquire(timeout=120):
        return False, "見回り中です。少し待ってからやり直してください"
    try:
        if acc["protocol"] == "imap":
            return _imap_op(acc, prefs, pw, entry, op)
        return _pop_op(acc, prefs, pw, entry, op)
    except AuthError:
        return False, "メールサーバーにログインできません"
    except (NetError, OSError) as e:
        return False, f"メールサーバーにつながりません:{e}"
    finally:
        lock.release()


def _imap_op(acc, prefs, pw, entry, op):
    box = Imap(acc, pw)
    try:
        folder, uid = _imap_locate(box, entry, prefs)
        if not uid:
            return False, "サーバー上にメールが見つかりません(すでに削除されたか、移動されています)"
        raw, _ = box.fetch(uid, 0)
        ok, why = rspamd_learn(untag_subject(raw) if op == "not_spam" else raw, acc["email"], op == "spam")
        _save_learn(acc["id"], op == "spam", ok, why, entry.get("learned"))
        msg = (("迷惑メールとして" if op == "spam" else "ふつうのメールとして") + "学習しました"
               + ("(前にも学習済みでした)" if why == "already" else "")) if ok else f"学習できませんでした({why})"
        if ok:
            entry["learned"] = "spam" if op == "spam" else "ham"
        was_acted = entry.get("kind") in ACTED_KINDS
        if op == "not_spam":
            a = entry.get("action") if was_acted else "none"
            if a == "flag":
                box.unflag_spam(uid)
                msg += "。[spam] の印を外しました"
            elif a == "tag" and raw:
                meta = box.fetch_meta(uid)
                if box.append(folder, untag_subject(raw), meta.get("flags"), meta.get("date")):
                    box.select(folder)
                    if box.gmail and box.special("trash"):
                        box.move(uid, box.special("trash"))
                    else:
                        box.expunge_one(uid)
                    msg += "。件名を元に戻しました"
            elif folder != "INBOX":
                store.add_skip(acc["id"], entry.get("msgid"))
                if box.move(uid, "INBOX"):
                    msg += "。受信箱に戻しました"
            if was_acted:
                entry.update(kind="restored", restored=int(time.time()))
        else:
            a = prefs["spam_action"]
            if a == "flag":
                box.flag_spam(uid)
            elif a == "tag":
                meta = box.fetch_meta(uid)
                box.retag(uid, folder, tag_subject(raw), meta)
            elif a in ("junk", "trash"):
                dest = box.folder_for(a, prefs.get(a + "_folder"))
                if dest and dest != folder:
                    box.move(uid, dest)
                    entry["folder"] = dest
            elif a == "delete":
                box.delete(uid, prefs.get("trash_folder"))
            if a not in ("log", "allow", "none"):
                msg += f"。「{ACTIONS[a][0]}」を行いました"
            entry.update(kind=_kind(a) if a != "none" else "logged", action=a, reason="手動で迷惑メールに指定")
        store.update_history(acc["id"], entry["id"], entry)
        return True, msg
    finally:
        box.close()


def _pop_op(acc, prefs, pw, entry, op):
    if entry.get("deleted"):
        return False, "このメールはすでにサーバーから削除されています(POP では元に戻せません)"
    box = Pop(acc, pw)
    try:
        num = box.uidl().get(entry.get("uidl"))
        if not num:
            box.close()
            return False, "サーバー上にメールが見つかりません(メールソフトが受信して消した可能性があります)"
        raw, _ = box.fetch(num, 0)
        ok, why = rspamd_learn(raw, acc["email"], op == "spam")
        _save_learn(acc["id"], op == "spam", ok, why, entry.get("learned"))
        msg = (("迷惑メールとして" if op == "spam" else "ふつうのメールとして") + "学習しました"
               + ("(前にも学習済みでした)" if why == "already" else "")) if ok else f"学習できませんでした({why})"
        if ok:
            entry["learned"] = "spam" if op == "spam" else "ham"
        if op == "spam" and prefs["spam_action"] == "delete":
            box.dele(num)
            entry["deleted"] = True
            msg += "。サーバーから削除しました"
        box.close()
        if op == "spam":
            entry.update(kind=_kind(prefs["spam_action"]), action=prefs["spam_action"], reason="手動で迷惑メールに指定")
        elif entry.get("kind") in ACTED_KINDS:
            entry.update(kind="restored")
        store.update_history(acc["id"], entry["id"], entry)
        return True, msg
    except Exception:
        box.abort()
        raise


def list_folders(acc_id):
    acc = store.account(acc_id)
    if acc["protocol"] != "imap":
        return []
    lock = acc_lock(acc_id)
    with lock:
        box = Imap(acc, store.dec(acc["pw_enc"]))
        try:
            out = [{"raw": f["raw"], "name": f["name"],
                    "special": "junk" if "\\junk" in f["flags"] else "trash" if "\\trash" in f["flags"] else ""}
                   for f in box.folders()]
            return {"folders": out, "junk": box.special("junk"), "trash": box.special("trash")}
        finally:
            box.close()


# ================= 予定 =================
_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="patrol")


def kick(acc_id):
    _kick.add(acc_id)


def _due(acc, now):
    if not acc["enabled"] or acc["paused"]:
        return False
    if acc["id"] in _kick:
        return True
    iv = max(int(acc["interval_min"] or 1), int(store.get_setting("min_interval") or 1)) * 60
    if acc["fail_count"]:
        iv *= min(acc["fail_count"] + 1, 10)    # 失敗が続くときは間隔をあける
    return now - acc["last_check"] >= iv - 5


def scheduler():
    last_prune = 0
    while True:
        try:
            now = int(time.time())
            for acc in store.q("SELECT id, enabled, paused, interval_min, fail_count, last_check FROM accounts"):
                if acc["id"] in _running:
                    continue
                if _due(acc, now):
                    _kick.discard(acc["id"])
                    _running.add(acc["id"])
                    _pool.submit(patrol, acc["id"])
            if now - last_prune > 3600:
                store.prune_skip()
                last_prune = now
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        time.sleep(5)


def start():
    threading.Thread(target=scheduler, name="scheduler", daemon=True).start()


def folder_label(raw):
    return mutf7_decode(raw or "")
