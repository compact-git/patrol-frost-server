"""Patrol Frost Server の確認:rspamd・Ollama・OpenAI 互換を模した HTTP サーバーと、偽の IMAP で動かす。"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import tempfile
os.environ["PFS_DATA"] = tempfile.mkdtemp()
os.environ["PFS_RSPAMD"] = "http://127.0.0.1:18901"
os.environ["PFS_RSPAMD_CTRL"] = "http://127.0.0.1:18901"
os.environ["PFS_AI_URL"] = "http://127.0.0.1:18901"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "patrol"))

CALLS = []


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, d):
        b = json.dumps(d).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/version":
            return self._send({"version": "0.40.26"})
        if self.path == "/api/tags":
            return self._send({"models": [{"name": "qwen3.5:2b"}]})
        self._send({})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        if self.path == "/checkv2":
            spammy = b"amaz0n" in body
            return self._send({"score": 2.5 if spammy else 0.3, "symbols": {"R_SPF_FAIL": {"score": 1.0}} if spammy else {"R_SPF_ALLOW": {"score": 0}}})
        if self.path in ("/api/chat", "/v1/chat"):
            d = json.loads(body)
            user = d["messages"][1]["content"]
            CALLS.append(("local", user[:80]))
            if "一覧" in d["messages"][0]["content"] or "まとめ" in d["messages"][0]["content"]:
                txt = "【大事そう・返事が要りそう】\n山田:会議の時間の確認\n【お知らせ・明細】なし\n【広告・メルマガ】なし"
            else:
                txt = json.dumps({"verdict": "spam" if "amaz0n" in user else "ok", "confidence": 90,
                                  "reason": "Amazon を名乗るが別ドメイン" if "amaz0n" in user else "知り合いからのふつうの連絡"}, ensure_ascii=False)
            time.sleep(0.2)
            return self._send({"message": {"content": txt}})
        self._send({})


srv = ThreadingHTTPServer(("127.0.0.1", 18901), Mock)
threading.Thread(target=srv.serve_forever, daemon=True).start()

import base64  # noqa: E402

PHISH = ("From: =?UTF-8?B?" + base64.b64encode("Amazon.co.jp".encode()).decode() + "?= <info@amaz0n-jp.com>\r\nTo: me@example.com\r\n"
         "Subject: =?UTF-8?B?" + base64.b64encode("アカウント停止のお知らせ".encode()).decode() + "?=\r\nMessage-ID: <p1@x>\r\n"
         "Content-Type: text/plain; charset=utf-8\r\n\r\n24時間以内に確認してください https://amaz0n-jp.com/login\r\n").encode()
HAM = ("From: Yamada <yamada@example.org>\r\nTo: me@example.com\r\nSubject: =?UTF-8?B?" + base64.b64encode("会議の件".encode()).decode() +
       "?=\r\nMessage-ID: <h1@x>\r\nDate: " + time.strftime("%a, %d %b %Y %H:%M:%S +0900") +
       "\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n明日の会議は 10 時からで大丈夫ですか。\r\n").encode()


class FakeImap:
    gmail = False
    store = {"INBOX": {1: HAM, 2: PHISH}, "Junk": {1: PHISH}}

    def __init__(self, acc, pw):
        self.cur = "INBOX"
        self.moved = []
        self.appended = []

    def select(self, f="INBOX", readonly=False):
        self.cur = f
        return 7

    def uids_after(self, last):
        return [u for u in sorted(self.store[self.cur]) if u > last]

    def all_uids(self):
        return sorted(self.store[self.cur])

    def max_uid(self):
        return 0

    def fetch_meta(self, uid):
        return {"size": len(self.store[self.cur][uid]), "flags": "", "date": '"' + time.strftime("%d-%b-%Y %H:%M:%S +0900") + '"'}

    def fetch(self, uid, size=None):
        return self.store[self.cur].get(uid), False

    def special(self, kind):
        return "Junk" if kind == "junk" else ""

    def folder_for(self, kind, pref=""):
        return "Junk"

    def flag_spam(self, uid):
        self.moved.append(("flag", uid))
        return True

    def append(self, folder, raw, flags, date):
        FakeImap.last_append = raw
        return True

    def close(self):
        pass

    class im:  # noqa: N801
        @staticmethod
        def uid(*a):
            return "OK", [b"1 2"]


import boxes  # noqa: E402
boxes.Imap = FakeImap
import store  # noqa: E402
import engine  # noqa: E402
import aitools  # noqa: E402
import ai  # noqa: E402
engine.Imap = FakeImap
aitools.Imap = FakeImap
import web  # noqa: E402

store.init()


import unittest  # noqa: E402


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.acc = store.x("INSERT INTO accounts(email,protocol,host,port,username,pw_enc,pw_hash,created,prefs,state) VALUES(?,?,?,?,?,?,?,?,?,?)",
                          ("me@example.com", "imap", "imap.example.com", 993, "me", store.enc("pw"), "x", int(time.time()),
                           json.dumps({"ai_mode": "local", "summary": True, "summary_mail": True}), json.dumps({"last": 0, "uv": 7})))
        store.set_setting("ai_local", True)

    def test_1_patrol(self):
        acc = store.account(self.acc)
        self.assertEqual(ai.active_mode(store.acc_prefs(acc)), "local")
        self.assertEqual(engine._patrol_imap(acc, "pw"), (2, 1))
        h = {x["subject"]: x for x in store.history(self.acc)}
        self.assertEqual(h["アカウント停止のお知らせ"]["action"], "flag")
        self.assertIn("AI:", h["アカウント停止のお知らせ"]["reason"])
        self.assertEqual(h["会議の件"]["action"], "none")
        self.assertLess(h["会議の件"]["score"], 0)

    def test_2_trial(self):
        aitools.start_trial(self.acc, "local", 10)
        for _ in range(50):
            if aitools.trial_state(self.acc)["state"] != "running":
                break
            time.sleep(0.2)
        t = aitools.trial_state(self.acc)
        self.assertEqual(t["state"], "done")
        self.assertEqual(t["total"], 3)
        self.assertEqual(sum(1 for i in t["items"] if i["spam_total"]), 2)

    def test_3_summary(self):
        d = aitools.make_summary(self.acc, manual=True)
        self.assertEqual(d["count"], 1)          # 迷惑メールとして処理したものは除く
        self.assertTrue(d["mailed"])
        self.assertIn(b"X-Patrol-Frost: summary", FakeImap.last_append)

    def test_4_consent(self):
        store.set_setting("ai_gemini", True)
        store.set_setting("ai_gemini_key", store.enc("k"))
        self.assertEqual(ai.active_mode({"ai_mode": "gemini"}), "off")
        self.assertEqual(ai.active_mode({"ai_mode": "gemini", "ai_consent": 1, "ai_consent_mode": "gemini"}), "gemini")

    def test_5_slot(self):
        t = time.mktime(time.strptime("2026-12-28 19:00", "%Y-%m-%d %H:%M"))
        self.assertEqual(aitools._slot_key("7:00,18:00", t), "2026-12-28 18:00")
        self.assertIsNone(aitools._slot_key("7:00", time.mktime(time.strptime("2026-12-28 06:00", "%Y-%m-%d %H:%M"))))

    def test_6_forward(self):
        from aiosmtpd.controller import Controller
        got = []

        class H:
            async def handle_DATA(self, server, session, envelope):
                got.append((envelope.rcpt_tos, envelope.content.decode("utf-8", "replace")))
                return "250 OK"
        c = Controller(H(), hostname="127.0.0.1", port=18925)
        c.start()
        try:
            smtp = {"host": "127.0.0.1", "port": 18925, "security": "none"}
            aitools.start_forward(self.acc, "me@gmail.example", smtp)
            import email as em
            m = em.message_from_string(got[-1][1])
            subj = str(em.header.make_header(em.header.decode_header(m["Subject"])))
            self.assertIn("[Patrol/要約]", subj)
            code = subj.split()[-1]
            with self.assertRaises(ValueError):
                aitools.finish_forward(self.acc, "000000" if code != "000000" else "111111")
            self.assertEqual(aitools.finish_forward(self.acc, code), "me@gmail.example")
            d = aitools.make_summary(self.acc, manual=True)
            self.assertEqual(d.get("sent_to"), "me@gmail.example")
            self.assertEqual(got[-1][0], ["me@gmail.example"])
            self.assertIn("X-Patrol-Frost: summary", got[-1][1])
            prefs = store.acc_prefs(store.account(self.acc))
            prefs.update(summary_from_name="うちのメール係", summary_subject_tag="【家のメール】")
            store.save_prefs(self.acc, prefs)
            aitools.make_summary(self.acc, manual=True)
            m = em.message_from_string(got[-1][1])
            self.assertTrue(str(em.header.make_header(em.header.decode_header(m["Subject"]))).startswith("【家のメール】 "))
            self.assertIn("うちのメール係", str(em.header.make_header(em.header.decode_header(m["From"]))))
            with self.assertRaises(ValueError):
                aitools.clean_label("x" * 61, "差出人の名前", 60)
        finally:
            c.stop()

    def test_7_own_key(self):
        store.set_setting("ai_groq", False)
        store.set_setting("ai_groq_key", "")
        self.assertFalse(ai.available(None, {}).get("groq"))
        prefs = {"ai_groq_key_own": store.enc("gsk_own"), "ai_mode": "groq", "ai_consent": 1, "ai_consent_mode": "groq"}
        self.assertEqual(ai.key_for("groq", prefs), "gsk_own")
        self.assertEqual(ai.key_source("groq", prefs), "own")
        self.assertEqual(ai.active_mode(prefs), "groq")
        store.set_setting("ai_groq", True)
        store.set_setting("ai_groq_key", store.enc("gsk_shared"))
        self.assertEqual(ai.key_for("groq", prefs), "gsk_own")        # 自分のキーが先
        self.assertEqual(ai.key_for("groq", {}), "gsk_shared")
        store.set_setting("ai_user_keys", False)
        self.assertEqual(ai.key_for("groq", prefs), "gsk_shared")     # 管理者が OFF にしたら共用だけ
        store.set_setting("ai_user_keys", True)


if __name__ == "__main__":
    unittest.main()


def test_summary_fits_groq_limit():
    """Groq の 1 分あたりのトークンの上限(413)に当たらないよう、要約の入力を小さくし、言われたら減らして送り直す。"""
    import ai
    items = [{"from": f"n{i}@example.jp", "from_name": "お知らせ", "subject": "ご利用明細" * 4, "body": "本文" * 2000} for i in range(60)]
    assert len(ai._sum_input("groq", items, ai.SUM_BUDGET["groq"])) <= ai.SUM_BUDGET["groq"]
    sent = []
    orig = ai.chat

    def fake(mode, system, user, json_out, s, max_tokens, key):
        sent.append(len(user))
        if len(user) > 2000:
            raise ai.TooLarge("too large", 8000, 14982)
        return "要約"
    ai.chat = fake
    try:
        assert ai.summarize("groq", items, {}, "k") == "要約"
    finally:
        ai.chat = orig
    assert len(sent) == 2 and sent[1] < 2000


def test_summary_blank_lines():
    import ai
    t = ai.tidy_summary("【大事そう】なし\n【お知らせ・明細】\nAmazon:【重要】お支払い\n【広告・メルマガ】3件")
    assert t == "【大事そう】なし\n\n【お知らせ・明細】\nAmazon:【重要】お支払い\n\n【広告・メルマガ】3件"
