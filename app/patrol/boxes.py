"""Patrol Frost Server — IMAP / POP の接続と操作。"""
import imaplib
import poplib
import re
import socket
import ssl

from mailutil import imap_quote, is_gmail_host, mutf7_decode, mutf7_encode, PARTIAL, SCAN_LIMIT

TIMEOUT = 40
for _c in ("MOVE", "UID"):
    imaplib.Commands.setdefault(_c, ("SELECTED",))


class AuthError(Exception):
    """ログインできない(パスワード違いなど)。"""


class NetError(Exception):
    """つながらない・途中で切れた。"""


AUTH_WORDS = re.compile(r"auth|login|password|credential|invalid|denied|incorrect|failed|認証|パスワード", re.I)


def _ctx(verify):
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _uname(acc):
    u = acc["username"]
    return u


def _pw(acc, pw):
    # Gmail のアプリパスワードは 4 文字ずつ空白入りで表示されるので、空白を取り除く
    if acc.get("provider") == "gmail" or is_gmail_host(acc.get("host")):
        return pw.replace(" ", "").replace("\u3000", "")
    return pw


# ================= IMAP =================
LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.*)$')


class Imap:
    def __init__(self, acc, pw):
        self.acc = acc
        self.gmail = acc.get("provider") == "gmail" or is_gmail_host(acc["host"])
        try:
            if acc["security"] == "ssl":
                self.im = imaplib.IMAP4_SSL(acc["host"], int(acc["port"]), ssl_context=_ctx(acc.get("verify_cert", 1)), timeout=TIMEOUT)
            else:
                self.im = imaplib.IMAP4(acc["host"], int(acc["port"]), timeout=TIMEOUT)
                if acc["security"] == "starttls":
                    self.im.starttls(ssl_context=_ctx(acc.get("verify_cert", 1)))
        except (OSError, ssl.SSLError, imaplib.IMAP4.error) as e:
            raise NetError(f"サーバーにつながりません({acc['host']}:{acc['port']}):{e}")
        try:
            self.im.login(_uname(acc), _pw(acc, pw))
        except imaplib.IMAP4.error as e:
            self.close()
            raise AuthError(_txt(e))
        except (OSError, ssl.SSLError) as e:
            raise NetError(str(e))
        self.caps = set(c.upper() for c in self.im.capabilities)
        try:
            self.caps |= set(c.upper() for c in self._capability())
        except Exception:
            pass
        self.delim = "/"
        self._folders = None

    def _capability(self):
        typ, data = self.im.capability()
        return data[0].decode("ascii", "replace").split() if typ == "OK" and data and data[0] else []

    def close(self):
        try:
            self.im.logout()
        except Exception:
            pass

    # ---- フォルダ ----
    def folders(self):
        if self._folders is not None:
            return self._folders
        typ, data = self.im.list()
        out = []
        for it in data or []:
            if it is None:
                continue
            if isinstance(it, tuple):
                head = re.sub(r"\{\d+\}\s*$", "", it[0].decode("utf-8", "replace"))
                line = head + imap_quote(it[1].decode("utf-8", "replace"))
            else:
                line = it.decode("utf-8", "replace")
                if line.strip() in ("", ")"):
                    continue
            m = LIST_RE.match(line.strip())
            if not m:
                continue
            flags = m.group("flags").lower()
            d = m.group("delim")
            if d != "NIL":
                self.delim = d.strip('"').replace("\\\\", "\\")
            name = m.group("name").strip()
            if name.startswith('"') and name.endswith('"'):
                name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            if "\\noselect" in flags or "\\nonexistent" in flags:
                continue
            out.append({"raw": name, "name": mutf7_decode(name), "flags": flags})
        self._folders = out
        return out

    def special(self, kind):
        """kind: junk / trash。特別用途の印 → よくある名前の順で探す。"""
        fl = self.folders()
        flag = "\\junk" if kind == "junk" else "\\trash"
        for f in fl:
            if flag in f["flags"]:
                return f["raw"]
        names = (["Junk", "Spam", "迷惑メール", "Junk E-mail", "Junk Email", "Bulk Mail"] if kind == "junk"
                 else ["Trash", "Deleted Items", "Deleted Messages", "ゴミ箱", "ごみ箱", "削除済みアイテム"])
        low = {f["name"].lower(): f["raw"] for f in fl}
        for n in names:
            for pre in ("", "INBOX.", "INBOX/"):
                k = (pre + n).lower()
                if k in low:
                    return low[k]
        return ""

    def folder_for(self, kind, preferred=""):
        if preferred and any(f["raw"] == preferred for f in self.folders()):
            return preferred
        f = self.special(kind)
        if f:
            return f
        # 無ければ作る(INBOX の下にしか作れないサーバーにも合わせる)
        base = "Junk" if kind == "junk" else "Trash"
        prefix = ""
        if any(x["raw"].upper().startswith("INBOX" + self.delim) for x in self.folders()) and \
           not any(x["raw"] in ("Sent", "Drafts") for x in self.folders()):
            prefix = "INBOX" + self.delim
        name = prefix + base
        typ, _ = self.im.create(imap_quote(mutf7_encode(name)))
        self._folders = None
        if typ == "OK":
            try:
                self.im.subscribe(imap_quote(mutf7_encode(name)))
            except Exception:
                pass
            return mutf7_encode(name)
        return ""

    def select(self, folder="INBOX", readonly=False):
        typ, data = self.im.select(imap_quote(folder), readonly=readonly)
        if typ != "OK":
            raise NetError(f"フォルダを開けません:{mutf7_decode(folder)}")
        uv = self.im.response("UIDVALIDITY")[1]
        un = self.im.response("UIDNEXT")[1]
        pf = self.im.response("PERMANENTFLAGS")[1]
        self.uidvalidity = int(uv[0]) if uv and uv[0] else 0
        self.uidnext = int(un[0]) if un and un[0] else 0
        self.permflags = (pf[0].decode("ascii", "replace") if pf and pf[0] else "")
        self.count = int(data[0]) if data and data[0] else 0
        return self.uidvalidity

    def uids_after(self, last):
        typ, data = self.im.uid("SEARCH", None, "UID", f"{last + 1}:*")
        if typ != "OK" or not data or not data[0]:
            return []
        return sorted(u for u in (int(x) for x in data[0].split()) if u > last)

    def all_uids(self):
        typ, data = self.im.uid("SEARCH", None, "ALL")
        if typ != "OK" or not data or not data[0]:
            return []
        return sorted(int(x) for x in data[0].split())

    def max_uid(self):
        u = self.all_uids()
        return u[-1] if u else max(0, self.uidnext - 1)

    def find_msgid(self, msgid):
        if not msgid:
            return []
        typ, data = self.im.uid("SEARCH", None, "HEADER", "Message-ID", imap_quote(msgid))
        if typ != "OK" or not data or not data[0]:
            return []
        return [int(x) for x in data[0].split()]

    def fetch_meta(self, uid):
        typ, data = self.im.uid("FETCH", str(uid), "(RFC822.SIZE FLAGS INTERNALDATE)")
        meta = {"size": 0, "flags": "", "date": None}
        for it in data or []:
            s = (it[0] if isinstance(it, tuple) else it or b"").decode("utf-8", "replace")
            m = re.search(r"RFC822\.SIZE (\d+)", s)
            if m:
                meta["size"] = int(m.group(1))
            m = re.search(r"FLAGS \(([^)]*)\)", s)
            if m:
                meta["flags"] = m.group(1)
            m = re.search(r'INTERNALDATE ("[^"]+")', s)
            if m:
                meta["date"] = m.group(1)
        return meta

    def fetch(self, uid, size=None):
        """メールを取り出す(既読にはしない)。大きいものは先頭だけ。戻り値 (bytes, partial)"""
        if size is None:
            size = self.fetch_meta(uid)["size"]
        part = size > SCAN_LIMIT
        spec = f"(BODY.PEEK[]<0.{PARTIAL}>)" if part else "(BODY.PEEK[])"
        typ, data = self.im.uid("FETCH", str(uid), spec)
        for it in data or []:
            if isinstance(it, tuple) and len(it) > 1:
                return it[1], part
        return None, part

    # ---- 動作 ----
    def keywords_ok(self):
        return "\\*" in self.permflags

    def flag_spam(self, uid):
        if self.gmail:
            typ, _ = self.im.uid("STORE", str(uid), "+X-GM-LABELS", '("[spam]")')
            return typ == "OK"
        flags = "(Junk $Junk)" if self.keywords_ok() else "(\\Flagged)"
        typ, _ = self.im.uid("STORE", str(uid), "+FLAGS", flags)
        return typ == "OK"

    def unflag_spam(self, uid):
        if self.gmail:
            typ, _ = self.im.uid("STORE", str(uid), "-X-GM-LABELS", '("[spam]")')
            return typ == "OK"
        if self.keywords_ok():
            self.im.uid("STORE", str(uid), "-FLAGS", "(Junk $Junk)")
            self.im.uid("STORE", str(uid), "+FLAGS", "(NonJunk $NotJunk)")
        else:
            self.im.uid("STORE", str(uid), "-FLAGS", "(\\Flagged)")
        return True

    def move(self, uid, dest):
        q = imap_quote(dest)
        if "MOVE" in self.caps:
            typ, _ = self.im.uid("MOVE", str(uid), q)
            return typ == "OK"
        typ, _ = self.im.uid("COPY", str(uid), q)
        if typ != "OK":
            return False
        return self.expunge_one(uid)

    def expunge_one(self, uid):
        typ, _ = self.im.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)")
        if typ != "OK":
            return False
        if "UIDPLUS" in self.caps:
            typ, _ = self.im.uid("EXPUNGE", str(uid))
        else:
            typ, _ = self.im.expunge()
        return typ == "OK"

    def delete(self, uid, trash=""):
        """完全に削除。Gmail は削除の印だけではアーカイブになるので、ゴミ箱へ移してからゴミ箱で消す。"""
        if self.gmail:
            trash = trash or self.special("trash")
            if trash:
                return self.move(uid, trash)
        return self.expunge_one(uid)

    def append(self, folder, raw, flags, date):
        fl = " ".join(f for f in (flags or "").split() if f.lower() != "\\recent")
        typ, data = self.im.append(imap_quote(folder), f"({fl})" if fl else None, date, raw)
        return typ == "OK"

    def retag(self, uid, folder, newraw, meta):
        """件名を書き換えた新しいメールを同じフォルダに保存し、元のメールを消す。"""
        if not self.append(folder, newraw, meta.get("flags"), meta.get("date")):
            return False
        if self.gmail:
            trash = self.special("trash")
            if trash:
                return self.move(uid, trash)
        return self.expunge_one(uid)


def _txt(e):
    s = e.args[0] if getattr(e, "args", None) else e
    if isinstance(s, bytes):
        s = s.decode("utf-8", "replace")
    return str(s)


# ================= POP =================
class Pop:
    def __init__(self, acc, pw):
        self.acc = acc
        try:
            if acc["security"] == "ssl":
                self.p = poplib.POP3_SSL(acc["host"], int(acc["port"]), context=_ctx(acc.get("verify_cert", 1)), timeout=TIMEOUT)
            else:
                self.p = poplib.POP3(acc["host"], int(acc["port"]), timeout=TIMEOUT)
                if acc["security"] == "starttls":
                    self.p.stls(context=_ctx(acc.get("verify_cert", 1)))
        except (OSError, ssl.SSLError, poplib.error_proto) as e:
            raise NetError(f"サーバーにつながりません({acc['host']}:{acc['port']}):{_txt(e)}")
        try:
            self.p.user(_uname(acc))
            self.p.pass_(_pw(acc, pw))
        except poplib.error_proto as e:
            msg = _txt(e)
            self.abort()
            if re.search(r"lock|in use|busy|使用中", msg, re.I):
                raise NetError("ほかのメールソフトが受信中のため、次の見回りでやり直します:" + msg)
            raise AuthError(msg)
        except (OSError, ssl.SSLError) as e:
            raise NetError(str(e))

    def uidl(self):
        """{uidl: 番号}"""
        resp, lines, _ = self.p.uidl()
        out = {}
        for ln in lines:
            parts = ln.decode("utf-8", "replace").split()
            if len(parts) >= 2:
                out[parts[1]] = int(parts[0])
        return out

    def sizes(self):
        resp, lines, _ = self.p.list()
        out = {}
        for ln in lines:
            parts = ln.split()
            if len(parts) >= 2:
                out[int(parts[0])] = int(parts[1])
        return out

    def fetch(self, num, size):
        if size > SCAN_LIMIT:
            resp, lines, _ = self.p.top(num, 3000)
            return b"\r\n".join(lines) + b"\r\n", True
        resp, lines, _ = self.p.retr(num)
        return b"\r\n".join(lines) + b"\r\n", False

    def dele(self, num):
        self.p.dele(num)

    def close(self):
        """QUIT で削除を確定する。"""
        try:
            self.p.quit()
        except Exception:
            self.abort()

    def abort(self):
        try:
            self.p.close()
        except Exception:
            pass


def connect(acc, pw):
    return Imap(acc, pw) if acc["protocol"] == "imap" else Pop(acc, pw)


def test_login(acc, pw):
    """ログインできるか。戻り値 (ok, kind, message) kind: ok / auth / net"""
    try:
        b = connect(acc, pw)
    except AuthError as e:
        return False, "auth", str(e)
    except NetError as e:
        return False, "net", str(e)
    except Exception as e:  # noqa: BLE001
        return False, "net", str(e)
    b.close()   # POP は QUIT で終える(何も消していないので、そのまま)
    return True, "ok", ""
