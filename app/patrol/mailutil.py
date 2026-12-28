"""Patrol Frost Server — メールの解析、サービスの判別、rspamd への問い合わせ。"""
import base64
import ipaddress
import json
import re
import socket
import ssl
import urllib.error
import urllib.request
from email import message_from_bytes, policy
from email.header import Header, decode_header, make_header
from email.utils import getaddresses, parseaddr

import os

RSPAMD = os.environ.get("PFS_RSPAMD", "http://filter:11333")
RSPAMD_CTRL = os.environ.get("PFS_RSPAMD_CTRL", "http://filter:11334")

SCAN_LIMIT = 2 * 1024 * 1024      # これより大きいメールは先頭だけ調べる
PARTIAL = 256 * 1024

# ---- サービスの判別 ----
GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}
MS_DOMAINS = {"outlook.com", "outlook.jp", "outlook.co.jp", "hotmail.com", "hotmail.co.jp", "hotmail.co.uk",
              "hotmail.fr", "hotmail.de", "hotmail.it", "hotmail.es", "live.com", "live.jp", "live.co.uk",
              "live.fr", "live.de", "msn.com", "passport.com", "windowslive.com"}
MS_HOST_RE = re.compile(r"(^|\.)(outlook\.com|office365\.com|outlook\.office\.com|hotmail\.com|live\.com)$", re.I)

GMAIL = {"imap": ("imap.gmail.com", 993, "ssl"), "pop": ("pop.gmail.com", 995, "ssl")}


def domain_of(email):
    return email.rsplit("@", 1)[-1].lower().strip() if "@" in email else ""


def is_microsoft(email="", host=""):
    d = domain_of(email)
    if d in MS_DOMAINS or re.match(r"^(hotmail|live|outlook)\.[a-z.]+$", d or ""):
        return True
    return bool(host and MS_HOST_RE.search(host.strip().rstrip(".")))


def is_gmail_host(host):
    return (host or "").lower().rstrip(".") in ("imap.gmail.com", "pop.gmail.com")


def candidates(email, protocol):
    """サーバー名の候補(よくある名前の順)。"""
    d = domain_of(email)
    if d in GMAIL_DOMAINS:
        return [GMAIL[protocol]]
    if protocol == "imap":
        names = [f"imap.{d}", f"mail.{d}", d]
        return [(n, 993, "ssl") for n in names] + [(n, 143, "starttls") for n in names]
    names = [f"pop.{d}", f"pop3.{d}", f"mail.{d}", d]
    return [(n, 995, "ssl") for n in names] + [(n, 110, "starttls") for n in names]


def probe(host, port, security, timeout=6):
    """つながるか(あいさつが返るか)だけを確かめる。"""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return False
    try:
        if security == "ssl":
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(sock, server_hostname=host)
        sock.settimeout(timeout)
        greet = sock.recv(256)
        return greet.startswith(b"* OK") or greet.startswith(b"+OK")
    except (OSError, ssl.SSLError):
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def detect(email, protocol):
    for host, port, sec in candidates(email, protocol):
        if probe(host, port, sec):
            return {"host": host, "port": port, "security": sec}
    return None


# ---- IMAP のフォルダ名(修正 UTF-7) ----
def mutf7_encode(s):
    out, buf = [], []

    def flush():
        if buf:
            b = "".join(buf).encode("utf-16-be")
            out.append("&" + base64.b64encode(b).decode("ascii").rstrip("=").replace("/", ",") + "-")
            buf.clear()
    for ch in s:
        if 0x20 <= ord(ch) <= 0x7e:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def mutf7_decode(s):
    def rep(m):
        t = m.group(1)
        if t == "":
            return "&"
        t = t.replace(",", "/")
        t += "=" * (-len(t) % 4)
        try:
            return base64.b64decode(t).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            return m.group(0)
    return re.sub(r"&([A-Za-z0-9+,]*)-", rep, s)


def imap_quote(name):
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---- メールの解析 ----
def _bytes_text(b, cs=None):
    for c in ([cs] if cs and cs != "unknown-8bit" else []) + ["utf-8", "cp932", "euc-jp", "iso-2022-jp"]:
        try:
            return b.decode(c)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("latin-1")


def hdecode(v):
    """ヘッダーの値を文字に直す(=?UTF-8?B?…?= の形と、生の 8 ビット文字の両方)。"""
    if not v:
        return ""
    if isinstance(v, Header):           # 生の 8 ビット文字があると compat32 は Header で返す
        out = []
        for part, cs in decode_header(v):
            out.append(part if isinstance(part, str) else _bytes_text(part, cs))
        txt = "".join(out)
        if "=?" in txt:
            try:
                txt = str(make_header(decode_header(txt)))
            except (ValueError, UnicodeDecodeError, LookupError):
                pass
        return txt
    v = str(v)
    try:
        return str(make_header(decode_header(v)))
    except (ValueError, UnicodeDecodeError, LookupError):
        return v


class Mail:
    """解析済みのメール(ルールの判定に使う値)。"""

    def __init__(self, raw, partial=False):
        self.raw = raw
        self.partial = partial
        self.msg = message_from_bytes(raw, policy=policy.compat32)
        m = self.msg
        name, addr = parseaddr(hdecode(m.get("From", "")))
        self.from_name = name
        self.from_addr = addr.lower()
        self.from_domain = domain_of(self.from_addr)
        self.to = ", ".join(a for _, a in getaddresses([hdecode(m.get("To", "")), hdecode(m.get("Cc", ""))]) if a).lower()
        self.subject = hdecode(m.get("Subject", ""))
        self.msgid = (m.get("Message-ID") or m.get("Message-Id") or "").strip()
        self.return_path = parseaddr(m.get("Return-Path", ""))[1]
        self.patrol_mark = (m.get("X-Patrol-Frost") or "").strip()
        self._body = None
        self._attach = None
        self.ip, self.helo = received_ip(m)

    @property
    def body(self):
        if self._body is None:
            self._body = extract_text(self.msg)[:20000]
        return self._body

    @property
    def attachments(self):
        if self._attach is None:
            names = []
            for part in self.msg.walk():
                fn = part.get_filename()
                if fn:
                    names.append(hdecode(fn))
            self._attach = ", ".join(names)
        return self._attach


def extract_text(msg):
    plain, html = [], []
    for part in msg.walk():
        if part.is_multipart() or part.get_filename():
            continue
        ct = part.get_content_type()
        if ct not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            cs = part.get_content_charset() or "utf-8"
            try:
                txt = payload.decode(cs, errors="replace")
            except LookupError:
                txt = payload.decode("utf-8", errors="replace")
        except (ValueError, AssertionError):
            continue
        (plain if ct == "text/plain" else html).append(txt)
    if plain:
        return "\n".join(plain)
    t = "\n".join(html)
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t)


RECV_RE = re.compile(r"^from\s+(\S+)\s+\(([^)]*?)\[(?:IPv6:)?([0-9A-Fa-f:.]+)\]", re.I | re.S)


def received_ip(msg):
    """受け取ったメールサーバーが記録した、送信元の IP とあいさつ名(いちばん上の from 付き Received)。"""
    for v in msg.get_all("Received") or []:
        v = re.sub(r"\s+", " ", str(v)).strip()
        m = RECV_RE.match(v)
        if not m:
            continue
        try:
            ip = ipaddress.ip_address(m.group(3))
        except ValueError:
            continue
        if ip.is_global:
            return str(ip), m.group(1)
    return "", ""


def tag_subject(raw, tag="[spam] "):
    """件名の先頭に [spam] を付け、見回り済みの印のヘッダーを足した新しいメールを作る。"""
    sep = re.search(rb"\r?\n\r?\n", raw)
    head, rest = (raw[:sep.start()], raw[sep.start():]) if sep else (raw, b"\r\n\r\n")
    nl = b"\r\n" if b"\r\n" in head else b"\n"
    lines = head.split(nl)
    out, found = [], False
    for ln in lines:
        if not found and re.match(rb"(?i)^subject:", ln):
            val = ln.split(b":", 1)[1].lstrip()
            if not val.lower().startswith(tag.strip().lower().encode()):
                ln = b"Subject: " + tag.encode() + val
            found = True
        out.append(ln)
    if not found:
        out.append(b"Subject: " + tag.strip().encode())
    out.insert(0, b"X-Patrol-Frost: tagged")
    return nl.join(out) + rest


def untag_subject(raw, tag="[spam] "):
    sep = re.search(rb"\r?\n\r?\n", raw)
    head, rest = (raw[:sep.start()], raw[sep.start():]) if sep else (raw, b"")
    nl = b"\r\n" if b"\r\n" in head else b"\n"
    out = []
    for ln in head.split(nl):
        if re.match(rb"(?i)^subject:", ln):
            val = ln.split(b":", 1)[1].lstrip()
            if val.lower().startswith(tag.encode().lower()):
                val = val[len(tag):]
            elif val.lower().startswith(tag.strip().encode().lower()):
                val = val[len(tag.strip()):].lstrip()
            ln = b"Subject: " + val
        elif re.match(rb"(?i)^x-patrol-frost:", ln):
            ln = b"X-Patrol-Frost: restored"
        out.append(ln)
    return nl.join(out) + rest


# ---- rspamd ----
def _post(url, data, headers, timeout=30):
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def _headers(mail, rcpt):
    h = {"Deliver-To": rcpt, "Rcpt": rcpt, "Content-Type": "message/rfc822"}
    if mail.ip:
        h["IP"] = mail.ip
    if mail.helo:
        h["Helo"] = mail.helo
    if mail.return_path:
        h["From"] = mail.return_path
    return h


def rspamd_check(mail, rcpt):
    r = _post(RSPAMD + "/checkv2", mail.raw, _headers(mail, rcpt))
    syms = r.get("symbols") or {}
    top = sorted(((k, v.get("score", 0)) for k, v in syms.items()), key=lambda t: -abs(t[1]))
    return {"score": round(float(r.get("score", 0.0)), 2), "symbols": [[k, round(s, 2)] for k, s in top[:8] if s],
            "names": sorted(syms)}      # 点数が 0 の項目(認証の合格など)も含めた名前(AI に渡す)


def rspamd_learn(raw, rcpt, spam):
    mail = Mail(raw)
    path = "/learnspam" if spam else "/learnham"
    try:
        r = _post(RSPAMD_CTRL + path, raw, _headers(mail, rcpt))
        return bool(r.get("success", True)), ""
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8", "replace")).get("error", "")
        except ValueError:
            msg = str(e)
        if "already learned" in msg.lower() or e.code == 208:
            return True, "already"
        return False, msg
    except (OSError, ValueError) as e:
        return False, str(e)


def rspamd_status():
    try:
        with urllib.request.urlopen(RSPAMD_CTRL + "/stat", timeout=5) as r:
            st = json.loads(r.read().decode("utf-8", "replace"))
        return {"ok": True, "version": st.get("version", ""), "scanned": st.get("scanned", 0),
                "learned": st.get("learned", 0), "uptime": st.get("uptime", 0)}
    except (OSError, ValueError) as e:
        return {"ok": False, "error": str(e)}
