"""Patrol Frost Server — AI(言語モデル)で迷惑メールを見分ける・メールを要約する。

使える AI(利用者ごとに選ぶ。管理者が使えるようにしたものだけ):
- local : Pi の上の AI(Ollama。compose の ai サービス、Docker の内部だけ)。メールを外に出さない
- gemini: Google の Gemini API(無料枠)。本人の同意が要る(メールの中身が Google に送られる)
- groq  : Groq の API(無料枠)。本人の同意が要る(メールの中身が Groq に送られる)

AI は今の判定に「足す」だけ:迷惑と言えば加点、ふつうと言えば減点(点数の内訳に AI_SPAM / AI_HAM と出る)。
許可リスト → 拒否リスト → 自分のルール → 点数、の流れは変えない。
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

import store

OLLAMA = os.environ.get("PFS_AI_URL", "http://ai:11434")
AI_HINT = os.environ.get("PFS_AI_HINT", "")       # multi = Multi Frost Server のカードで入れる

# Pi の AI のモデル(Ollama のライブラリ。どれも Apache-2.0)
LOCAL_MODELS = {
    "qwen3.5:0.8b": {"label": "小(Qwen3.5 0.8B)", "size": "約 1GB", "min_mb": 3000,
                     "note": "メモリ 4GB の Pi 向け。速いが、見分ける力は控えめ"},
    "qwen3.5:2b":   {"label": "標準(Qwen3.5 2B)", "size": "約 2.7GB", "min_mb": 3500,
                     "note": "おすすめ。Pi 5 で 1 通 20〜60 秒ほど"},
    "qwen3.5:4b":   {"label": "大(Qwen3.5 4B)", "size": "約 3.4GB", "min_mb": 7000,
                     "note": "メモリ 8GB 以上の Pi 向け。賢いが、1 通 1〜2 分かかる"},
}
CLOUD = {
    "gemini": {"name": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               "model": "gemini-flash-lite-latest", "key_url": "https://aistudio.google.com/apikey",
               "privacy": "無料枠では、送ったメールの中身が Google のサービス改善(人による確認を含む)に使われることがあります。"},
    "groq":   {"name": "Groq", "url": "https://api.groq.com/openai/v1/chat/completions",
               "model": "openai/gpt-oss-120b", "key_url": "https://console.groq.com/keys",
               "privacy": "メールの中身が Groq(米国の会社)のサーバーに送られます。"},
}
MODES = ("off", "local", "gemini", "groq")
# 利用者の画面の呼び方(利用者は Pi を知らないので「巡回サーバーのローカル AI」)。管理者の画面は「ローカル AI(この Pi の上)」と書き、利用者の呼び方も添える
MODE_NAMES = {"off": "使わない", "local": "巡回サーバーのローカル AI", "gemini": "Google Gemini(クラウド)", "groq": "Groq(クラウド)"}
LOCAL_USER_NAME = MODE_NAMES["local"]

SETTINGS = {
    "ai_local": False,                 # Pi の AI を使えるようにする
    "ai_local_model": "qwen3.5:2b",
    "ai_gemini": False, "ai_gemini_key": "", "ai_gemini_model": CLOUD["gemini"]["model"],
    "ai_groq": False, "ai_groq_key": "", "ai_groq_model": CLOUD["groq"]["model"],
    "ai_user_keys": True,              # 利用者が自分の API キー(Gemini・Groq)を使えるようにする
    "ai_cloud_daily": 300,             # クラウドに送る通数の上限(1 人 1 日)
    "ai_summary_times": "07:00,18:00",  # 要約を作る時刻
}
PREFS = {
    "ai_mode": "off",
    "ai_consent": 0,          # クラウドに送ることに同意した時刻(0 = まだ)
    "ai_consent_mode": "",    # 同意したサービス
    "ai_weight": 6.0,         # AI が「迷惑」と言ったときに足す点数
    "ai_ham_weight": 3.0,     # AI が「ふつう」と言ったときに引く点数
    "summary": False,         # 毎日の要約を作る
    "summary_mail": False,    # 要約をメールでも届ける(IMAP:受信箱に入れる)
    "ai_gemini_key_own": "",   # 本人の API キー(暗号化。あれば共用のキーより先に使う)
    "ai_groq_key_own": "",
    "summary_forward": False,  # 要約をほかのアドレスへ送る(確認済みの summary_to へ、本人の送信サーバーで)
}

SKIP_SCORE = 15.0      # これ以上の点数は、AI に聞かなくても迷惑メール
CONF_MIN = 60          # これより自信がない答えは使わない
PER_PATROL = {"local": 8, "cloud": 40}    # 1 回の見回りで AI に聞く最大の通数(残りは次の見回りで…ではなく、点数だけで判定)
BODY_CHARS = {"local": 900, "cloud": 3000}
TIMEOUT = {"local": 240, "cloud": 40}

# 外への問い合わせには必ず名乗りを付ける(Groq などの入口の Cloudflare は、名乗りのない Python からの問い合わせを 403 で断る)
UA = {"User-Agent": "patrol-frost-server (+https://github.com/compact-git/patrol-frost-server)"}

_local_lock = threading.Lock()   # Pi の AI は 1 通ずつ(同時に聞くと、全部が遅くなる)
_usage_lock = threading.Lock()
_pull = {"model": "", "state": "", "done": 0, "total": 0, "error": "", "at": 0}


# ================= 設定 =================
def settings():
    s = dict(SETTINGS)
    for k in SETTINGS:
        v = store.get_setting(k)
        if v is not None:
            s[k] = v
    return s


def key_of(name, s=None):
    s = s or settings()
    enc = s.get(f"ai_{name}_key") or ""
    return store.dec(enc) if enc else ""


def mem_mb():
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for ln in f:
                if ln.startswith("MemTotal:"):
                    return int(ln.split()[1]) // 1024
    except OSError:
        pass
    return 0


def prefs_of(prefs):
    p = dict(PREFS)
    p.update({k: prefs[k] for k in PREFS if k in prefs})
    return p


def shared_ok(name, s=None):
    """管理者の共用のキーで使えるか。"""
    s = s or settings()
    return bool(s[f"ai_{name}"] and key_of(name, s))


def own_key(name, prefs):
    enc = (prefs or {}).get(f"ai_{name}_key_own") or ""
    return store.dec(enc) if enc else ""


def key_for(mode, prefs=None, s=None):
    """この人が使うキー:本人のキーがあればそれ、なければ共用のキー。"""
    if mode not in CLOUD:
        return ""
    s = s or settings()
    if s.get("ai_user_keys", True):
        k = own_key(mode, prefs)
        if k:
            return k
    return key_of(mode, s) if s[f"ai_{mode}"] else ""


def key_source(mode, prefs=None, s=None):
    s = s or settings()
    if mode in CLOUD and s.get("ai_user_keys", True) and own_key(mode, prefs):
        return "own"
    return "shared" if mode in CLOUD and shared_ok(mode, s) else ""


def available(s=None, prefs=None):
    """利用者が選べる AI(管理者が使えるようにしたもの・本人のキーがあるもの)。"""
    s = s or settings()
    out = {"off": True}
    out["local"] = bool(s["ai_local"])
    for name in CLOUD:
        out[name] = bool(key_for(name, prefs, s))
    return out


def is_cloud(mode):
    return mode in CLOUD


def active_mode(prefs, s=None):
    """この人が今使える AI(使えないとき off)。クラウドは同意が要る。"""
    p = prefs_of(prefs)
    m = p["ai_mode"]
    if m not in MODES or m == "off":
        return "off"
    if not available(s, prefs).get(m):
        return "off"
    if is_cloud(m) and not (p["ai_consent"] and p["ai_consent_mode"] == m):
        return "off"
    return m


# ================= Pi の AI(Ollama) =================
def _get(url, timeout=5):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def local_status():
    """Pi の AI が動いているか、モデルが入っているか。"""
    s = settings()
    out = {"running": False, "version": "", "models": [], "model": s["ai_local_model"], "ready": False,
           "pull": dict(_pull), "mem_mb": mem_mb(), "hint": AI_HINT}
    try:
        out["version"] = _get(OLLAMA + "/api/version", 3).get("version", "")
        out["running"] = True
        out["models"] = [m.get("name", "") for m in _get(OLLAMA + "/api/tags", 5).get("models", [])]
        out["ready"] = s["ai_local_model"] in out["models"]
    except (OSError, ValueError):
        pass
    return out


def pull(model):
    """モデルを取得する(画面の「モデルを取得」)。進み具合は _pull に入れる。"""
    if model not in LOCAL_MODELS:
        raise ValueError("そのモデルは選べません")
    if _pull["state"] == "running":
        raise ValueError("ほかのモデルを取得しています。終わるまで待ってください")
    _pull.update(model=model, state="running", done=0, total=0, error="", at=int(time.time()))

    def run():
        try:
            req = urllib.request.Request(OLLAMA + "/api/pull", data=json.dumps({"model": model, "stream": True}).encode(),
                                         headers={"Content-Type": "application/json", **UA}, method="POST")
            with urllib.request.urlopen(req, timeout=3600) as r:
                for ln in r:
                    try:
                        d = json.loads(ln.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if d.get("error"):
                        raise RuntimeError(d["error"])
                    if d.get("total"):
                        _pull.update(done=int(d.get("completed") or 0), total=int(d["total"]))
                    if d.get("status") == "success":
                        _pull.update(state="done")
            if _pull["state"] != "done":
                _pull.update(state="done")
        except Exception as e:  # noqa: BLE001
            _pull.update(state="failed", error=str(e)[:300])
    threading.Thread(target=run, daemon=True).start()


def delete_model(model):
    req = urllib.request.Request(OLLAMA + "/api/delete", data=json.dumps({"model": model}).encode(),
                                 headers={"Content-Type": "application/json"}, method="DELETE")
    with urllib.request.urlopen(req, timeout=30):
        pass


# ================= 問い合わせ =================
class AIError(Exception):
    pass


class TooLarge(AIError):
    """一度に送れる量(トークン)を超えた。limit / requested が分かれば入れる。"""
    def __init__(self, msg, limit=0, requested=0):
        super().__init__(msg)
        self.limit, self.requested = limit, requested


def _post(url, body, headers, timeout):
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json", **UA, **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = e.read().decode("utf-8", "replace")[:300]
        except OSError:
            msg = ""
        big = re.search(r"Limit (\d+), Requested (\d+)", msg)
        if e.code == 413 or (big and re.search(r"too large|reduce your message", msg, re.I)):
            raise TooLarge("一度に AI へ送れる量を超えました(メールが多いか長すぎます)",
                           int(big.group(1)) if big else 0, int(big.group(2)) if big else 0) from None
        if e.code == 429:
            raise AIError("回数の上限に達しました(しばらく待つと戻ります)") from None
        if e.code == 401 or (e.code == 403 and re.search(r"api.?key|invalid|unauthori|permission", msg, re.I)):
            raise AIError("API キーが使えません(キーを確かめてください)") from None
        if e.code == 403:
            raise AIError(f"AI のサービスに断られました(403。キー以外の理由:地域・アカウントの制限など){msg[:160]}") from None
        raise AIError(f"AI がエラーを返しました({e.code}){msg}") from None
    except (OSError, ValueError) as e:
        raise AIError(f"AI につながりません:{e}") from None


def chat(mode, system, user, json_out=True, s=None, max_tokens=400, key=None):
    """戻り値: 文字列(AI の答え)。key を渡さないときは共用のキー。"""
    s = s or settings()
    if mode == "local":
        body = {"model": s["ai_local_model"], "stream": False, "think": False, "keep_alive": "10m",
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"temperature": 0.1, "num_ctx": 4096, "num_predict": max_tokens}}
        if json_out:
            body["format"] = "json"
        if not _local_lock.acquire(timeout=TIMEOUT["local"]):
            raise AIError("ローカル AI が混んでいます(ほかのメールを判定中)")
        try:
            r = _post(OLLAMA + "/api/chat", body, {}, TIMEOUT["local"] * 2)
        finally:
            _local_lock.release()
        if r.get("error"):
            raise AIError(str(r["error"])[:300])
        return ((r.get("message") or {}).get("content") or "").strip()
    c = CLOUD.get(mode)
    if not c:
        raise AIError("AI が選ばれていません")
    key = key or key_of(mode, s)
    if not key:
        raise AIError("API キーが設定されていません")
    body = {"model": s.get(f"ai_{mode}_model") or c["model"], "temperature": 0.1, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if json_out:
        body["response_format"] = {"type": "json_object"}
    if mode == "groq" and "gpt-oss" in body["model"]:
        body["reasoning_effort"] = "low"
        body["max_tokens"] = max_tokens + 600       # 考える分も含めた上限
    r = _post(c["url"], body, {"Authorization": "Bearer " + key}, TIMEOUT["cloud"])
    try:
        return (r["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError):
        raise AIError("AI の答えを読めませんでした") from None


def count_cloud(acc_id, mode, s=None):
    """クラウドに送った通数を数え、上限を超えていたら False。"""
    s = s or settings()
    day = time.strftime("%Y-%m-%d")
    key = f"ai_usage_{acc_id}"
    with _usage_lock:
        u = store.get_setting(key) or {}
        if u.get("day") != day:
            u = {"day": day, "n": 0}
        if u["n"] >= int(s.get("ai_cloud_daily") or 300):
            return False
        u["n"] += 1
        store.set_setting(key, u)
    return True


# ================= 迷惑メールの判定 =================
SYSTEM_JUDGE = """あなたは日本の家庭向けの迷惑メール判定係です。届いたメール 1 通を読み、迷惑メールかどうかを判断します。
迷惑メール(spam)とは:フィッシング(銀行・カード会社・通販・宅配・携帯会社・役所などを名乗って、偽サイトでログインや支払いをさせようとするもの)、
詐欺(当選・未払い・請求・副業・投資・出会い・脅迫など)、受け取った覚えのない一方的な宣伝、ウイルスつきのもの。
ふつうのメール(ok)とは:本人が登録したサービスからの本物のお知らせ・明細・広告メール、知り合い・仕事の相手からのメール。
見分けるときの手がかり:
- 差出人の名前と、実際のアドレスのドメインが合っているか(「Amazon」と名乗るのに amazon.co.jp 以外のドメイン、など)
- 本文の URL のドメインが、名乗っている会社のものか
- 「アカウントが停止」「24 時間以内に」など、急がせたり不安をあおる言い方
- 送信元の確認(SPF・DKIM・DMARC)に失敗しているか
- 不自然な日本語
本物の会社のお知らせを迷惑メールと決めつけないこと。迷ったときは confidence を低くすること。
答えは次の JSON だけを返す:{"verdict": "spam" または "ok", "confidence": 0〜100 の数, "reason": "日本語で 40 文字くらいの理由"}"""

URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)


def _url_domains(mail):
    raw_text = mail.body or ""
    try:
        html = mail.raw.decode("utf-8", "replace") if len(mail.raw) < 600000 else ""
    except (AttributeError, UnicodeDecodeError):
        html = ""
    doms = []
    for u in URL_RE.findall(raw_text + " " + html):
        try:
            h = (urlparse(u).hostname or "").lower()
        except ValueError:
            continue
        if h and h not in doms:
            doms.append(h)
        if len(doms) >= 12:
            break
    return doms


def _auth(symbols):
    names = {s for s, _ in symbols or []}
    out = []
    for label, ok, ng in (("SPF", ("R_SPF_ALLOW",), ("R_SPF_FAIL", "R_SPF_SOFTFAIL")),
                          ("DKIM", ("R_DKIM_ALLOW",), ("R_DKIM_REJECT",)),
                          ("DMARC", ("DMARC_POLICY_ALLOW",), ("DMARC_POLICY_REJECT", "DMARC_POLICY_QUARANTINE"))):
        out.append(f"{label}: " + ("失敗" if names & set(ng) else "合格" if names & set(ok) else "不明"))
    return "、".join(out)


def examples(acc_id, n=4):
    """本人が教えた見本(件名と差出人だけ)。"""
    spam, ham = [], []
    for h in store.history(acc_id, 400):
        line = f"- {h.get('from_name') or ''} <{h.get('from') or ''}> 件名「{(h.get('subject') or '')[:60]}」"
        if h.get("learned") == "spam" and len(spam) < n:
            spam.append(line)
        elif h.get("learned") == "ham" and len(ham) < n:
            ham.append(line)
    return spam, ham


def ham_senders(acc_id):
    """本人が「ふつうのメール」と教えた差出人(AI に回さない)。"""
    return {h.get("from") for h in store.history(acc_id, 1000) if h.get("learned") == "ham" and h.get("from")}


def mail_prompt(mail, symbols, mode, ex=None):
    body = re.sub(r"\s+", " ", mail.body or "").strip()[:BODY_CHARS["local" if mode == "local" else "cloud"]]
    reply_to = ""
    try:
        reply_to = (mail.msg.get("Reply-To") or "").strip()[:120]
    except AttributeError:
        pass
    parts = [f"差出人の名前: {mail.from_name}", f"差出人のアドレス: {mail.from_addr}"]
    if mail.return_path and mail.return_path.lower() != mail.from_addr:
        parts.append(f"返送先(Return-Path): {mail.return_path}")
    if reply_to:
        parts.append(f"返信先(Reply-To): {reply_to}")
    parts += [f"件名: {mail.subject}", f"送信元の確認: {_auth(symbols)}",
              "本文の URL のドメイン: " + (", ".join(_url_domains(mail)) or "なし")]
    if mail.attachments:
        parts.append(f"添付ファイル: {mail.attachments[:200]}")
    parts.append(f"本文(先頭):\n{body or '(本文なし)'}")
    if ex:
        spam, ham = ex
        if spam:
            parts.append("\n参考:この人が以前「迷惑メール」と判断したメール\n" + "\n".join(spam))
        if ham:
            parts.append("参考:この人が以前「ふつうのメール」と判断したメール\n" + "\n".join(ham))
    return "\n".join(parts)


def parse_verdict(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise AIError("AI の答えを読めませんでした")
    try:
        d = json.loads(m.group(0))
    except ValueError:
        raise AIError("AI の答えを読めませんでした") from None
    v = str(d.get("verdict", "")).lower()
    if v not in ("spam", "ok"):
        v = "spam" if "spam" in v or "迷惑" in v else "ok" if v else ""
    if not v:
        raise AIError("AI の答えを読めませんでした")
    try:
        conf = max(0, min(100, int(float(d.get("confidence", 50)))))
    except (TypeError, ValueError):
        conf = 50
    return {"verdict": v, "confidence": conf, "reason": str(d.get("reason") or "")[:120]}


def judge(mail, symbols, mode, acc_id=None, s=None, key=None):
    """1 通を AI に判定させる。戻り値 dict(verdict, confidence, reason, mode, sec)。"""
    t = time.time()
    ex = examples(acc_id) if acc_id else None
    text = chat(mode, SYSTEM_JUDGE, mail_prompt(mail, symbols, mode, ex), True, s, 200, key)
    out = parse_verdict(text)
    out.update(mode=mode, sec=round(time.time() - t, 1))
    return out


def adjust(verdict, prefs):
    """AI の答えから、点数に足す値(と内訳の名前)。"""
    p = prefs_of(prefs)
    if not verdict or verdict.get("confidence", 0) < CONF_MIN:
        return 0.0, ""
    if verdict["verdict"] == "spam":
        return float(p["ai_weight"]), "AI_SPAM"
    return -float(p["ai_ham_weight"]), "AI_HAM"


class Budget:
    """1 回の見回りで AI に聞ける通数。"""

    def __init__(self, mode):
        self.mode = mode
        self.left = PER_PATROL["local" if mode == "local" else "cloud"]

    def take(self):
        if self.left <= 0:
            return False
        self.left -= 1
        return True


# ================= 要約 =================
SYSTEM_SUM = """あなたは家族のメール係です。届いたメールの一覧(差出人・件名・本文の先頭)を読み、本人向けに日本語で短くまとめます。
次の形の、ふつうの文章(Markdown の記号は使わない)で書く:
【大事そう・返事が要りそう】…(無ければ「なし」)
【お知らせ・明細】…
【広告・メルマガ】…(件数と主な差出人だけ)
【】の見出しのあいだには空の行を 1 行入れる。1 通ごとに「差出人:要点」を 1 行で。全体で 600 文字以内。迷惑メールらしいものには「(あやしい)」と付ける。"""


# 要約で AI に渡す文字数の目安(日本語はおよそ 1 文字 = 1 トークン)。
# Groq の無料枠は 1 分あたりのトークン(gpt-oss-120b は 8,000。答えの分も数える)があるので小さめに。
SUM_BUDGET = {"local": 2600, "gemini": 24000, "groq": 3800}
SUM_MAX_MAILS = {"local": 15, "gemini": 40, "groq": 25}
SUM_MAX_BODY = {"local": 250, "gemini": 600, "groq": 400}


def _sum_input(mode, items, budget):
    """決まった文字数に収まるように、通数と本文の長さを減らして一覧を作る。"""
    one = lambda it: f"差出人: {(it.get('from_name') or '')[:40]} <{(it.get('from') or '')[:60]}>\n   件名: {(it.get('subject') or '')[:80]}\n   本文: "
    limit = min(len(items), SUM_MAX_MAILS.get(mode, 40))
    while limit > 1 and sum(len(one(it)) + 8 for it in items[:limit]) > budget * 0.7:
        limit -= 1          # 差出人と件名だけで目安の 7 割を超えるなら、通数を減らす
    head = sum(len(one(it)) + 8 for it in items[:limit])
    chars = max(0, min(SUM_MAX_BODY.get(mode, 600), (budget - head) // max(limit, 1)))
    lines = []
    for i, it in enumerate(items[:limit], 1):
        body = re.sub(r"\s+", " ", it.get("body") or "").strip()[:chars]
        lines.append(f"{i}. {one(it)}{body}")
    more = ""
    if len(items) > limit:
        room = max(0, budget - sum(len(x) + 1 for x in lines) - 40)
        subs = []
        for x in items[limit:]:
            t = (x.get("subject") or "")[:30]
            if sum(len(y) + 1 for y in subs) + len(t) > room:
                break
            subs.append(t)
        more = f"\n(ほかに {len(items) - limit} 通あります。" + (("件名だけ:" + "、".join(subs)) if subs else "件名は省きます") + ")"
    return "\n".join(lines) + more


def tidy_summary(text):
    """【大事そう…】【お知らせ…】【広告…】の見出しの前に空の行を 1 行ずつ入れて、読みやすくする。"""
    text = (text or "").replace("\r\n", "\n").strip()
    text = re.sub(r"[ \t]*\n*[ \t]*(?=【(?:大事|お知らせ|広告))", "\n\n", text).strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def summarize(mode, items, s=None, key=None):
    """items: [{from, from_name, subject, body}] 戻り値: 要約の文章。
    一度に送れる量を超えたと言われたら、言われた上限に合わせて減らしてもう一度だけ送る。"""
    budget = SUM_BUDGET.get(mode, 8000)
    for attempt in range(3):
        try:
            return tidy_summary(chat(mode, SYSTEM_SUM, _sum_input(mode, items, budget), False, s, 900, key))
        except TooLarge as e:
            if attempt == 2 or budget < 600:
                raise AIError("メールが多すぎて、この AI では一度に要約できませんでした"
                              "(AI の「要約」で Gemini かローカル AI を選ぶと、まとめられることがあります)") from None
            if e.limit and e.requested > e.limit:
                budget = int(budget * e.limit / e.requested * 0.75)
            else:
                budget //= 2
