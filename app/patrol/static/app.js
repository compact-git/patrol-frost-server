// Patrol Frost Server — 個人用画面。Copyright (c) compact
"use strict";
let INFO = null, ME = null, RULES = [], TAB = "status", HIST_ALL = false, FOLDERS = null, REG = null;

const GMAIL_RE = /@(gmail|googlemail)\.com$/i;
// 多くの人が使う無料メールのドメイン(ドメインごと許可・拒否するときに確かめる)
const FREE_RE = /^(gmail\.com|googlemail\.com|yahoo\.co\.jp|ymail\.ne\.jp|yahoo\.com|icloud\.com|me\.com|mac\.com|outlook\.(com|jp)|hotmail\.(com|co\.jp)|live\.(com|jp)|msn\.com|aol\.com|docomo\.ne\.jp|ezweb\.ne\.jp|au\.com|softbank\.ne\.jp|i\.softbank\.jp|ymobile\.ne\.jp|rakuten\.jp|proton\.me|protonmail\.com|gmx\.(com|net)|mail\.ru|qq\.com|163\.com)$/i;
const MS_RE = /@(outlook|hotmail|live|msn|passport|windowslive)\.[a-z.]+$/i;
const FIELD_NAMES = {
  from_addr: "差出人のアドレス", from_name: "差出人の名前", from_domain: "差出人のドメイン", to: "宛先(To・Cc)",
  subject: "件名", body: "本文", attach: "添付ファイルの名前", score: "迷惑メールの点数", size_kb: "大きさ(KB)",
};
const TEXT_OPS = { contains: "を含む", not_contains: "を含まない", equals: "と一致する", starts: "で始まる", ends: "で終わる", regex: "に当てはまる(正規表現)" };
const NUM_OPS = { ge: "以上", lt: "より小さい" };
const SYM = {
  BAYES_SPAM: "学習結果:迷惑メールに似ている", BAYES_HAM: "学習結果:ふつうのメールに似ている",
  R_SPF_FAIL: "送信元の確認(SPF)に失敗", R_SPF_SOFTFAIL: "送信元の確認(SPF)があやしい", R_SPF_ALLOW: "送信元の確認(SPF)に成功",
  R_DKIM_REJECT: "電子署名(DKIM)が不正", R_DKIM_ALLOW: "電子署名(DKIM)が正しい",
  DMARC_POLICY_REJECT: "なりすまし対策(DMARC)で拒否されるべきメール", DMARC_POLICY_QUARANTINE: "なりすまし対策(DMARC)で隔離されるべきメール",
  DMARC_POLICY_ALLOW: "なりすまし対策(DMARC)に合格", FORGED_SENDER: "差出人が偽装されている可能性",
  RBL_SPAMHAUS_ZEN: "送信元 IP がブラックリスト(Spamhaus)に載っている", RBL_SPAMCOP: "送信元 IP がブラックリスト(SpamCop)に載っている",
  RBL_MAILSPIKE_BAD: "送信元 IP の評判が悪い", RECEIVED_SPAMHAUS_XBL: "途中の IP がブラックリストに載っている",
  DBL_SPAM: "本文の URL のドメインがブラックリストに載っている", URIBL_BLACK: "本文の URL がブラックリストに載っている",
  SURBL_BLOCKED: "本文の URL がブラックリストに載っている", PHISHING: "フィッシング(偽サイトへの誘導)の疑い",
  FUZZY_DENIED: "よく出回っている迷惑メールとよく似ている", MIME_HTML_ONLY: "HTML だけで本文の文字が無い",
  HFILTER_HOSTNAME_UNKNOWN: "送信元のホスト名が分からない", MISSING_MID: "Message-ID が無い", MISSING_DATE: "日付が無い",
  AI_SPAM: "AI が迷惑メールと判断", AI_HAM: "AI がふつうのメールと判断",
  FROM_NEQ_ENVFROM: "差出人と返送先が違う", SUBJ_ALL_CAPS: "件名が大文字ばかり", R_SUSPICIOUS_URL: "あやしい URL",
};

function actLabel(a) { return a === "none" ? "何もしない" : (INFO.actions[a] || {}).label || a; }
function proto() { return ME ? ME.account.protocol : "imap"; }
function actOptions(sel, { exclude = [] } = {}) {
  return Object.entries(INFO.actions).filter(([k]) => !exclude.includes(k)).map(([k, v]) => {
    const ok = proto() === "imap" ? v.imap : v.pop;
    return `<option value="${k}" ${k === sel ? "selected" : ""} ${ok ? "" : "disabled"}>${esc(v.label)}${ok ? "" : "(IMAP 専用)"}</option>`;
  }).join("");
}

async function boot() {
  $("#logo").innerHTML = LOGO + `<div>Patrol Frost<small>メールの見回り</small></div>`;
  try { INFO = await api("/api/info"); } catch (e) { $("#app").innerHTML = `<div class="card"><p class="tip ng">${esc(e.message)}</p></div>`; return; }
  footer(INFO.version);
  $("#logout").onclick = async () => { await api("/api/logout", {}); ME = null; location.reload(); };
  if (!INFO.user_page) return closedView();
  await loadMe();
}

async function loadMe() {
  try {
    const r = await api("/api/me");
    ME = r; RULES = r.rules;
    $("#who").textContent = ME.account.email;
    $("#logout").classList.remove("hidden");
    render();
  } catch (e) {
    if (e.status === 401) return loginView();
    if (e.status === 403) return closedView();
    $("#app").innerHTML = `<div class="card"><p class="tip ng">${esc(e.message)}</p></div>`;
  }
}

function closedView() {
  $("#app").innerHTML = `<div class="card"><h2>個人用画面は止まっています</h2>
  <p class="lead">このサーバーの管理者が、個人用画面を使えないようにしています。見回りの設定を変えたいときは、管理者に相談してください。</p></div>`;
}

// ================= ログイン =================
function loginView(prefill = "") {
  $("#who").textContent = ""; $("#logout").classList.add("hidden");
  $("#app").innerHTML = `
  <div class="card">
    <h2>メールの見回りにログイン</h2>
    <p class="lead">このサーバー(Patrol Frost Server)が、あなたのメールボックスを数分おきに見回り、迷惑メールに印を付けたり、迷惑メールフォルダへ移したり、削除したりします。メールソフトやスマホの設定は変えずに使えます。</p>
    <label for="em">メールアドレス</label>
    <input type="email" id="em" autocomplete="username" placeholder="例:taro@example.com" value="${esc(prefill)}">
    <label for="pw">パスワード <span class="muted">(メールソフトに入れているものと同じ。Gmail はアプリパスワード)</span></label>
    <input type="password" id="pw" autocomplete="current-password">
    <div id="logintips"></div>
    <div class="actions"><button class="primary" id="go">ログイン(はじめての方は登録へ進みます)</button></div>
    <div class="tip">
      <b>パスワードの扱い</b>:このサーバーは、入れたパスワードで<b>あなたのメールサーバーに実際にログインできるか</b>を確かめて本人と判断します。見回りにも同じパスワードを使うので、サーバーの中に暗号化して保存します。メールのパスワードを変えたら、この画面に新しいパスワードでログインし直してください(見回りも新しいパスワードに切り替わります)。
    </div>
    ${INFO.allowed_domains ? `<div class="tip">このサーバーに登録できるのは、次のドメインのメールアドレスだけです:<b>${esc(INFO.allowed_domains.split("\n").join("、"))}</b></div>` : ""}
  </div>`;
  const tips = () => {
    const v = $("#em").value.trim();
    $("#logintips").innerHTML = MS_RE.test(v) ? msTip() : GMAIL_RE.test(v) ? gmailTip("imap") : "";
  };
  $("#em").oninput = tips; tips();
  const go = async () => {
    const email = $("#em").value.trim(), password = $("#pw").value;
    if (!email || !password) return toast("メールアドレスとパスワードを入れてください", true);
    $("#go").disabled = true;
    try {
      const r = await api("/api/login", { email, password });
      if (r.need_register) return registerView(email, password, r);
      if (r.note) toast(r.note);
      await loadMe();
    } catch (e) {
      toast(e.message, true);
      if (e.data && e.data.gmail) $("#logintips").innerHTML = gmailTip("imap");
    } finally { const b = $("#go"); if (b) b.disabled = false; }
  };
  $("#go").onclick = go;
  $("#pw").onkeydown = (ev) => { if (ev.key === "Enter") go(); };
}

function msTip() {
  return `<div class="tip warn"><b>Microsoft のアカウント(Outlook.com・Hotmail・Live・Microsoft 365)には対応していません。</b><br>
  Microsoft はパスワードでの IMAP / POP ログインを廃止していて、サーバーの管理者側で追加の登録作業が必要になるためです。ほかのメールアドレスでご利用ください。</div>`;
}

function gmailTip(p) {
  return `<div class="tip"><b>Gmail をお使いの方へ:ふだんのパスワードではなく「アプリパスワード」を使います</b>
  <ol>
    <li>パソコンかスマホのブラウザで Google アカウントの「セキュリティ」を開き、<b>2 段階認証プロセス</b>をオンにします(オンになっていないと、アプリパスワードを作れません)。</li>
    <li>ブラウザで <b>myaccount.google.com/apppasswords</b> を開きます(Google アカウントの検索欄で「アプリ パスワード」と探しても出ます)。</li>
    <li>アプリの名前に「Patrol Frost」など分かりやすい名前を入れて「作成」を押します。</li>
    <li>表示された <b>16 文字</b>を、この画面のパスワード欄に入れます(空白は入れても入れなくても構いません)。この 16 文字は一度しか表示されないので、ここに入れたら閉じて大丈夫です。</li>
    ${p === "pop" ? `<li><b>POP で使う場合だけ</b>:Gmail の「設定 → すべての設定を表示 → メール転送と POP/IMAP」で「すべてのメールで POP を有効にする」か「今後受信するメールで POP を有効にする」を選び、「POP でメールにアクセスする場合」を<b>「Gmail のメールを削除する」</b>にして保存します。ここが「Gmail のメールを受信トレイに残す」のままだと、見回りが削除しても Gmail に残ります。</li>` : ""}
  </ol>
  <span class="muted">アプリパスワードが作れないとき:2 段階認証がオフ、セキュリティキーだけで 2 段階認証している、高度な保護機能を使っている、会社・学校のアカウントで管理者が禁止している、のどれかです。不要になったら、同じページからいつでも削除できます(削除すると見回りは止まります)。</span></div>`;
}

// ================= 登録 =================
function registerView(email, password, r) {
  REG = { email, password, gmail: !!r.gmail };
  $("#app").innerHTML = `
  <div class="card">
    <h2>はじめての登録</h2>
    <p class="lead"><b>${esc(email)}</b> はまだ登録されていません。3 つの手順で見回りを始めます。</p>
    <ol class="steps">
      <li><b>受信方式を選びます</b>(あとから変えるときは、登録を削除して登録し直します)
        <div class="choice">
          <label><input type="radio" name="proto" value="imap" checked>IMAP(おすすめ)
            <small>メールをサーバーに置いたまま読む方式です。スマホとパソコンで同じ受信箱が見えているなら、たいていこちらです。印を付ける・件名に [spam] を付ける・迷惑メールフォルダへ移す・削除など、<b>すべての動作</b>が使えます。</small></label>
          <label><input type="radio" name="proto" value="pop">POP
            <small>メールソフトがメールを受け取って、パソコンやスマホに保存する方式です。プロバイダーのメールで IMAP が使えない(有料)場合など。POP ではサーバー上のメールに印を付けたり移したりできないため、使える動作は<b>「すぐに削除する」と「記録だけ」</b>です。</small></label>
        </div>
      </li>
      <li><b>メールサーバーを確かめます</b>
        <div id="gm"></div>
        <div class="actions" style="margin-top:4px"><button id="det" type="button">サーバーを自動で探す</button><span class="muted" id="detmsg" style="align-self:center"></span></div>
        <div class="row">
          <div><label>受信サーバー</label><input type="text" id="host" placeholder="例:imap.example.com"></div>
          <div class="narrow"><label>ポート</label><input type="number" id="port" value="993"></div>
          <div><label>暗号化</label><select id="sec">
            <option value="ssl">SSL/TLS(おすすめ。IMAP は 993、POP は 995)</option>
            <option value="starttls">STARTTLS(IMAP は 143、POP は 110)</option>
            <option value="none" ${INFO.allow_plain ? "" : "disabled"}>暗号化なし(おすすめしません)</option></select></div>
        </div>
        <details><summary>ログイン名がメールアドレスと違う場合・証明書の確認</summary>
          <label>ログイン名(プロバイダーによっては「ユーザー ID」「アカウント名」など。空ならメールアドレス)</label>
          <input type="text" id="uname" placeholder="${esc(email)}">
          <label class="switch"><input type="checkbox" id="verify" checked>サーバーの証明書を確認する(ふつうはオン。自分で建てたサーバーで、正式な証明書が無いときだけオフ)</label>
        </details>
        <p class="tip">受信サーバーの名前は、メールソフトの「アカウント設定」や、プロバイダー・レンタルサーバーの「メールの設定方法」のページに書いてあります。自動で見つからないときは、そこからそのまま写してください。</p>
      </li>
      <li><b>今ある受信箱のメールをどうするか決めます</b>
        <label class="switch"><input type="checkbox" id="scan">登録したときに受信箱にあるメールも調べる</label>
        <p class="muted" style="margin:0;font-size:13px">オフ(おすすめ)にすると、登録したあとに届いたメールだけを見回ります。オンにすると、今ある受信箱のメール(最大 200 通ずつ)も調べて、ルールに当てはまれば動作します。</p>
      </li>
    </ol>
    <div class="actions"><button class="primary" id="reg">接続を確かめて登録する</button><button id="back" type="button">戻る</button></div>
  </div>`;
  const setDefaults = () => {
    const p = $("input[name=proto]:checked").value;
    const sec = $("#sec").value;
    $("#port").value = p === "imap" ? (sec === "ssl" ? 993 : 143) : (sec === "ssl" ? 995 : 110);
    $("#gm").innerHTML = REG.gmail ? gmailTip(p) : "";
    if (REG.gmail) { $("#host").value = p === "imap" ? "imap.gmail.com" : "pop.gmail.com"; $("#sec").value = "ssl"; $("#port").value = p === "imap" ? 993 : 995; }
  };
  $$("input[name=proto]").forEach((r) => (r.onchange = () => { $("#host").value = ""; $("#detmsg").textContent = ""; setDefaults(); if (!REG.gmail) detect(); }));
  $("#sec").onchange = setDefaults;
  $("#back").onclick = () => loginView(email);
  const detect = async () => {
    const p = $("input[name=proto]:checked").value;
    $("#det").disabled = true; $("#detmsg").textContent = "探しています(最大 1 分ほど)…";
    try {
      const d = await api("/api/detect", { email, protocol: p });
      if (d.found) {
        $("#host").value = d.host; $("#port").value = d.port; $("#sec").value = d.security;
        $("#detmsg").textContent = "見つかりました。合っているか確かめてください。";
      } else $("#detmsg").textContent = "見つかりませんでした。受信サーバーの名前を入れてください。";
    } catch (e) { $("#detmsg").textContent = e.message; }
    finally { $("#det").disabled = false; }
  };
  $("#det").onclick = detect;
  setDefaults();
  if (!REG.gmail) detect();
  $("#reg").onclick = async () => {
    const body = {
      email, password, protocol: $("input[name=proto]:checked").value, host: $("#host").value.trim(), port: +$("#port").value,
      security: $("#sec").value, username: $("#uname").value.trim(), verify_cert: $("#verify").checked, scan_existing: $("#scan").checked,
    };
    if (!body.host) return toast("受信サーバーの名前を入れてください", true);
    $("#reg").disabled = true; $("#reg").textContent = "確かめています…";
    try {
      await api("/api/register", body);
      toast("登録しました。見回りを始めます");
      TAB = "status";
      await loadMe();
    } catch (e) {
      toast(e.message, true);
      if (e.data && e.data.gmail) $("#gm").innerHTML = gmailTip(body.protocol);
      const b = $("#reg"); if (b) { b.disabled = false; b.textContent = "接続を確かめて登録する"; }
    }
  };
}

// ================= メイン =================
const TABS = [["status", "状況"], ["spam", "迷惑メールの判定"], ["ai", "AI"], ["rules", "自分のルール"], ["lists", "許可・拒否リスト"], ["history", "履歴"], ["account", "アカウント設定"]];

function render() {
  $("#app").innerHTML = `<div class="tabs">${TABS.map(([k, n]) => `<button data-t="${k}" class="${TAB === k ? "on" : ""}">${n}</button>`).join("")}</div><div id="pane"></div>`;
  $$(".tabs button").forEach((b) => (b.onclick = () => { TAB = b.dataset.t; render(); }));
  clearTimeout(AITIMER);
  ({ status: paneStatus, spam: paneSpam, ai: paneAI, rules: paneRules, lists: paneLists, history: paneHistory, account: paneAccount })[TAB]();
}

async function savePrefs(patch, msg = "保存しました") {
  try {
    const r = await api("/api/prefs", patch);
    ME.account = r.account;
    toast(msg);
    return true;
  } catch (e) { toast(e.message, true); return false; }
}

function orderTip() {
  return `<div class="tip"><b>メールが届いたときの調べる順番</b>:① 許可リスト → ② 拒否リスト → ③ 自分のルール(上から順に) → ④ 迷惑メールの判定(点数)。<b>最初に当てはまったものの動作だけ</b>を行い、そこで終わります。</div>`;
}

// ---- 学習の進み具合 ----
function learnBox() {
  const l = ME.account.learned, ok = l.spam >= l.min && l.ham >= l.min;
  const bar = (n, label) => `<div style="flex:1 1 220px"><div style="display:flex;justify-content:space-between;font-size:13px"><span>${label}</span><b>${n} / ${l.min} 通${n >= l.min ? " ✓" : ""}</b></div>
    <div style="height:8px;border-radius:99px;background:var(--soft2);overflow:hidden;margin-top:4px"><div style="height:100%;width:${Math.min(100, (n / l.min) * 100)}%;background:${n >= l.min ? "var(--ok)" : "var(--accent)"}"></div></div></div>`;
  return `<div class="tip ${ok ? "" : "warn"}"><b>学習の進み具合</b> ${ok ? '<span class="badge ok">判定に使われています</span>' : '<span class="badge warn">まだ判定に使われていません</span>'}
    <div class="row" style="margin:8px 0 6px;gap:16px">${bar(l.spam, "迷惑メール")}${bar(l.ham, "ふつうのメール")}</div>
    ${ok ? "学習した内容が、あなたのメールの判定に使われています。見逃しや間違いがあれば、履歴から教え続けると精度が上がります。"
    : `学習は、<b>迷惑メールとふつうのメールの両方を、それぞれ ${l.min} 通以上</b>教えると判定に使われ始めます。「履歴」で「何もしなかったメールも表示する」をオンにして、迷惑メールには「迷惑メールとして学習」、ふつうのメールには「ふつうのメールとして学習」を押してください。`}
    ${ME.account.protocol === "imap" ? "" : '<br><span class="muted">POP では、サーバーに残っているメールだけ学習できます(メールソフトが受信して消したものは学習できません)。</span>'}</div>`;
}

// ---- 状況 ----
function paneStatus() {
  const a = ME.account;
  const err = a.paused === "auth" ? `<div class="tip ng"><b>見回りが止まっています</b>:${esc(a.last_error)}<br>メールのパスワードを変えた場合は、いったんログアウトして、新しいパスワードでログインし直してください。</div>`
    : a.last_error ? `<div class="tip warn"><b>前回の見回りでエラー</b>(${ago(a.last_check)}):${esc(a.last_error)}<br><span class="muted">つながらないなどの一時的なエラーなら、次の見回りで自動的にやり直します。続くときは、少しずつ間隔をあけて試します。</span></div>` : "";
  $("#pane").innerHTML = `
  <div class="card">
    <h2>見回りの状況 ${a.enabled ? (a.paused ? '<span class="badge ng">停止中</span>' : '<span class="badge ok">見回り中</span>') : '<span class="badge warn">オフ</span>'}</h2>
    <p class="lead">${esc(a.email)}(${a.protocol.toUpperCase()}・${esc(a.host)})を ${a.interval_min} 分おきに見回っています。</p>
    ${err}
    <div class="stats">
      <div class="stat"><span>前回の見回り</span><b>${ago(a.last_check)}</b></div>
      <div class="stat"><span>次の見回り</span><b>${a.enabled && !a.paused ? (a.running ? "見回り中" : a.next_check <= Date.now() / 1000 ? "まもなく" : ago(a.next_check)) : "—"}</b></div>
      <div class="stat"><span>これまでに調べたメール</span><b>${a.stat_checked.toLocaleString()} 通</b></div>
      <div class="stat"><span>動作したメール(印・移動・削除)</span><b>${a.stat_acted.toLocaleString()} 通</b></div>
    </div>
    <label class="switch"><input type="checkbox" id="en" ${a.enabled ? "checked" : ""}>見回りをする(オフにすると、このアカウントの見回りだけ止めます。設定は残ります)</label>
    <div class="actions"><button id="now" ${a.enabled && !a.paused ? "" : "disabled"}>今すぐ見回る</button><button id="reload">表示を更新</button></div>
    ${learnBox()}
  </div>
  <div class="card">
    <h2>しくみ</h2>
    <p class="lead">このサーバーは、あなたのメールボックスに${a.protocol === "imap" ? " IMAP " : " POP "}でログインして、新しく届いたメールを 1 通ずつ調べます。</p>
    ${orderTip()}
    ${a.protocol === "imap" ? `<div class="tip">IMAP では、調べたメールを<b>既読にしません</b>。迷惑メールと判断したら、選んだ動作(印・件名・迷惑メールフォルダ・ゴミ箱・削除)を行います。</div>`
    : `<div class="tip warn"><b>POP の注意</b>:POP では、メールソフトがこのサーバーより先にメールを受信すると、迷惑メールも受け取ってしまいます。<b>メールソフトの自動受信の間隔を、見回りの間隔(${a.interval_min} 分)より長く</b>(5〜10 分など)しておくと、ほとんど防げます。また、見回り中はメールソフトの受信が一瞬「使用中」になることがあります(次の受信で取れます)。</div>`}
    <div class="tip">迷惑メールの判定には、オープンソースの迷惑メールフィルター <b>rspamd</b> を使います。送信元の評判(ブラックリスト)、なりすましの確認(SPF・DKIM・DMARC)、よく出回っている迷惑メールとの照合、あなたが教えた内容の学習などを組み合わせて<b>点数</b>を付けます。点数が高いほど迷惑メールらしいという意味です。<br>
    なお、送信元の確認に<b>合格しただけでは点数を下げません</b>(迷惑メール業者も自分のドメインで合格するため)。確認に<b>失敗した</b>ときは、なりすましの疑いとして点数を上げます。</div>
  </div>`;
  $("#en").onchange = async (e) => { if (await savePrefs({ enabled: e.target.checked }, e.target.checked ? "見回りを再開しました" : "見回りを止めました")) paneStatus(); };
  $("#now").onclick = async () => { try { await api("/api/patrol-now", {}); toast("見回りを始めます。少ししてから「表示を更新」を押してください"); } catch (e) { toast(e.message, true); } };
  $("#reload").onclick = loadMe;
}

// ---- 迷惑メールの判定 ----
function paneSpam() {
  const p = ME.account.prefs, pop = proto() === "pop";
  $("#pane").innerHTML = `
  <div class="card">
    <h2>迷惑メールの判定(点数)</h2>
    <p class="lead">届いたメールに迷惑メールらしさの点数を付け、決めた点数以上なら動作します。ルールやリストに当てはまらなかったメールに使います。</p>
    <label class="switch"><input type="checkbox" id="spen" ${p.spam_enabled ? "checked" : ""}>点数で迷惑メールを判定する</label>
    <h3>厳しさ</h3>
    <div class="choice">
      ${Object.entries(INFO.levels).map(([k, v]) => `<label><input type="radio" name="lv" value="${k}" ${p.spam_level === k ? "checked" : ""}>${esc(v.label)}${v.score != null ? `(${v.score} 点以上)` : ""}
        <small>${{ low: "はっきり迷惑メールと分かるものだけ。ふつうのメールが巻き込まれることはまずありません。", std: "おすすめ。多くの迷惑メールを拾い、ふつうのメールはほとんど巻き込みません。", high: "グレーなもの(広告メールなど)も拾います。必要なメールが巻き込まれることがあるので、最初は「記録だけ」で様子を見てください。", custom: "点数を自分で決めます(低いほど厳しい)。" }[k]}</small></label>`).join("")}
    </div>
    <div id="custom" class="${p.spam_level === "custom" ? "" : "hidden"}"><label>この点数以上を迷惑メールとする</label><input type="number" step="0.5" id="score" value="${p.spam_score}" style="max-width:160px"></div>
    <h3>迷惑メールと判定したときの動作</h3>
    <select id="act">${actOptions(p.spam_action, { exclude: ["allow"] })}</select>
    ${actionHelp(pop)}
    <div class="actions"><button class="primary" id="save">保存</button></div>
  </div>`;
  $$("input[name=lv]").forEach((r) => (r.onchange = () => $("#custom").classList.toggle("hidden", r.value !== "custom" || !r.checked)));
  $("#save").onclick = async () => {
    await savePrefs({ spam_enabled: $("#spen").checked, spam_level: $("input[name=lv]:checked").value, spam_score: +$("#score").value, spam_action: $("#act").value });
  };
}

function actionHelp(pop) {
  const gm = ME.account.provider === "gmail";
  const li = (k, t) => {
    const v = INFO.actions[k], ok = pop ? v.pop : v.imap;
    return `<li class="${ok ? "" : "imaponly"}"><b>${esc(v.label)}</b>${ok ? "" : '<span class="lockmsg">IMAP 専用</span>'}:${t}</li>`;
  };
  return `<div class="tip"><b>動作の意味</b><ul>
    ${li("log", "何もせず、履歴に記録だけ残します。設定を始めたばかりのときに、どんなメールが当てはまるか確かめるのに使います。")}
    ${li("flag", gm ? "Gmail では「[spam]」というラベルを付けます(受信トレイには残ります)。" : "メールに迷惑メールの印(Junk)を付けます。Thunderbird など印に対応したメールソフトでは迷惑メールとして表示されます。印に対応していないサーバーでは「スター(フラグ)」を付けます。受信箱には残ります。")}
    ${li("tag", "件名の先頭に「[spam] 」を付けます。どのメールソフトでも見て分かり、件名で振り分けもできます。(しくみ上、元のメールを書き換えた新しいメールに置き換えます)")}
    ${li("junk", gm ? "Gmail の「迷惑メール」へ移します(30 日後に Gmail が自動で消します)。" : "迷惑メールフォルダへ移します。フォルダが無ければ「Junk」を作ります。")}
    ${li("trash", "ゴミ箱へ移します。サーバーやメールソフトの設定に従って、いずれ消えます。")}
    ${li("delete", pop ? "サーバーからすぐに削除します。<b>元に戻せません</b>。" : gm ? "Gmail ではゴミ箱へ移します(Gmail が 30 日後に消します)。" : "サーバーからすぐに削除します。<b>元に戻せません</b>。")}
  </ul>${pop ? '<span class="muted">POP では、サーバー上のメールに印を付けたり移したりできないため、「記録だけ」と「すぐに削除する」だけが使えます。</span>' : ""}</div>`;
}

// ---- 自分のルール ----
function ruleDesc(r) {
  const parts = (r.conds || []).map((c) => {
    const ops = ["score", "size_kb"].includes(c.field) ? NUM_OPS : TEXT_OPS;
    return `${FIELD_NAMES[c.field] || c.field} が「${c.value}」${ops[c.op] || c.op}`;
  });
  return `${parts.join(r.match === "any" ? " または " : " かつ ")} → ${actLabel(r.action)}`;
}

function paneRules() {
  $("#pane").innerHTML = `
  <div class="card">
    <h2>自分のルール</h2>
    <p class="lead">差出人・件名・本文などの条件で、決まったメールに決まった動作をさせます。たとえば「件名に『当選』を含む → 迷惑メールフォルダへ移す」「差出人のドメインが example.co.jp → 通す」など。</p>
    ${orderTip()}
    <div id="rlist"></div>
    <div class="actions"><button class="primary" id="add">ルールを追加</button></div>
  </div>`;
  const list = $("#rlist");
  if (!RULES.length) list.innerHTML = `<p class="muted">まだルールはありません。ルールが無くても、迷惑メールの判定(点数)と許可・拒否リストは働きます。</p>`;
  RULES.forEach((r, i) => {
    const bad = !(proto() === "imap" ? INFO.actions[r.action]?.imap : INFO.actions[r.action]?.pop);
    const d = document.createElement("div");
    d.className = "rule" + (r.enabled ? "" : " off");
    d.innerHTML = `<div class="body"><div class="name">${i + 1}. ${esc(r.name)} ${r.enabled ? "" : '<span class="badge">オフ</span>'}${bad ? '<span class="badge warn">この受信方式では使えない動作</span>' : ""}</div><div class="desc">${esc(ruleDesc(r))}</div></div>
      <div class="ops"><button class="small" data-o="up" ${i ? "" : "disabled"} title="上へ">▲</button><button class="small" data-o="down" ${i < RULES.length - 1 ? "" : "disabled"} title="下へ">▼</button>
      <button class="small" data-o="edit">変更</button><button class="small danger" data-o="del">削除</button></div>`;
    d.querySelector("[data-o=edit]").onclick = () => ruleEditor(r);
    d.querySelector("[data-o=del]").onclick = async () => {
      if (!confirm(`ルール「${r.name}」を削除しますか?`)) return;
      try { RULES = (await api("/api/rules/delete", { id: r.id })).rules; toast("削除しました"); paneRules(); } catch (e) { toast(e.message, true); }
    };
    const move = async (dir) => {
      const ids = RULES.map((x) => x.id); const j = i + dir;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      try { RULES = (await api("/api/rules/order", { ids })).rules; paneRules(); } catch (e) { toast(e.message, true); }
    };
    d.querySelector("[data-o=up]").onclick = () => move(-1);
    d.querySelector("[data-o=down]").onclick = () => move(1);
    list.appendChild(d);
  });
  $("#add").onclick = () => ruleEditor({ name: "", enabled: true, match: "all", conds: [{ field: "subject", op: "contains", value: "" }], action: proto() === "imap" ? "junk" : "delete" });
}

function ruleEditor(rule) {
  let dlg = $("#ruledlg");
  if (!dlg) { dlg = document.createElement("dialog"); dlg.id = "ruledlg"; document.body.appendChild(dlg); }
  const conds = JSON.parse(JSON.stringify(rule.conds || []));
  dlg.innerHTML = `
    <h2>${rule.id ? "ルールを変更" : "ルールを追加"}</h2>
    <label>ルールの名前(自分で分かる名前)</label><input type="text" id="rn" value="${esc(rule.name)}" placeholder="例:当選メールを迷惑メールフォルダへ">
    <label class="switch"><input type="checkbox" id="ren" ${rule.enabled !== false ? "checked" : ""}>このルールを使う</label>
    <h3>条件</h3>
    <div class="choice" style="grid-template-columns:1fr 1fr">
      <label><input type="radio" name="rm" value="all" ${rule.match !== "any" ? "checked" : ""}>すべての条件に当てはまる<small>(かつ)</small></label>
      <label><input type="radio" name="rm" value="any" ${rule.match === "any" ? "checked" : ""}>どれか 1 つに当てはまる<small>(または)</small></label>
    </div>
    <div id="conds"></div>
    <button class="small" id="addc" type="button">+ 条件を足す</button>
    <div class="tip" style="margin-top:12px">大文字・小文字は区別しません。「本文」は、メールの文章の最初の部分(約 2 万文字)を調べます。「迷惑メールの点数」は、点数による判定と組み合わせたいときに使います(例:点数 3 以上 かつ 差出人の名前に「銀行」を含む)。<br>
    <b>正規表現</b>は上級者向けです(例:<span class="mono">当選|おめでとう</span>)。</div>
    <h3>当てはまったときの動作</h3>
    <select id="ract">${actOptions(rule.action)}</select>
    <p class="muted" style="font-size:13px">「通す」を選ぶと、そのメールには何もせず、これより下のルールと迷惑メールの判定も使いません(大事な相手を守るときに使います)。</p>
    <div class="actions"><button class="primary" id="rsave">保存</button><button id="rcancel" type="button">やめる</button></div>`;
  const draw = () => {
    const box = $("#conds", dlg);
    box.innerHTML = "";
    conds.forEach((c, i) => {
      const numeric = ["score", "size_kb"].includes(c.field);
      const ops = numeric ? NUM_OPS : TEXT_OPS;
      if (!ops[c.op]) c.op = Object.keys(ops)[0];
      const row = document.createElement("div");
      row.className = "cond";
      row.innerHTML = `<select data-k="field">${Object.entries(FIELD_NAMES).map(([k, n]) => `<option value="${k}" ${k === c.field ? "selected" : ""}>${n}</option>`).join("")}</select>
        <select data-k="op">${Object.entries(ops).map(([k, n]) => `<option value="${k}" ${k === c.op ? "selected" : ""}>${n.replace(/^を|^と|^で|^に/, "")}</option>`).join("")}</select>
        <input type="${numeric ? "number" : "text"}" data-k="value" value="${esc(c.value)}" placeholder="${numeric ? "数字" : "例:example.com"}" ${numeric ? 'step="0.5"' : ""}>
        <button class="small danger" type="button" ${conds.length > 1 ? "" : "disabled"}>✕</button>`;
      row.querySelector("[data-k=field]").onchange = (e) => { c.field = e.target.value; draw(); };
      row.querySelector("[data-k=op]").onchange = (e) => (c.op = e.target.value);
      row.querySelector("[data-k=value]").oninput = (e) => (c.value = e.target.value);
      row.querySelector("button").onclick = () => { conds.splice(i, 1); draw(); };
      box.appendChild(row);
    });
  };
  draw();
  $("#addc", dlg).onclick = () => { if (conds.length < 10) { conds.push({ field: "subject", op: "contains", value: "" }); draw(); } };
  $("#rcancel", dlg).onclick = () => dlg.close();
  $("#rsave", dlg).onclick = async () => {
    const body = { id: rule.id, name: $("#rn", dlg).value, enabled: $("#ren", dlg).checked, match: $("input[name=rm]:checked", dlg).value, conds, action: $("#ract", dlg).value };
    try { RULES = (await api("/api/rules/save", { rule: body })).rules; dlg.close(); toast("ルールを保存しました"); paneRules(); } catch (e) { toast(e.message, true); }
  };
  dlg.showModal();
}

// ---- 許可・拒否リスト ----
function paneLists() {
  const p = ME.account.prefs;
  $("#pane").innerHTML = `
  <div class="card">
    <h2>許可リスト・拒否リスト</h2>
    <p class="lead">差出人で、必ず通す相手と必ず止める相手を決めます。1 行に 1 つずつ書きます。</p>
    <div class="tip"><b>書き方</b><ul>
      <li><span class="mono">taro@example.com</span> … そのアドレスだけ</li>
      <li><span class="mono">example.com</span>(または <span class="mono">@example.com</span>)… そのドメインと、その下のドメイン(<span class="mono">mail.example.com</span> など)すべて</li>
      <li><span class="mono">#</span> で始まる行はメモとして無視します</li></ul>
      「差出人」は、メールの From に書かれたアドレスです。迷惑メールは From を偽ることがあるので、拒否リストより「迷惑メールの判定」や「ルール」のほうが効くこともあります。</div>
    <div class="row">
      <div><label>許可リスト(必ず通す。迷惑メールの判定もしない)</label><textarea id="al" placeholder="例:&#10;family@example.com&#10;my-company.co.jp">${esc((p.allow_list || []).join("\n"))}</textarea></div>
      <div><label>拒否リスト(必ず止める)</label><textarea id="bl" placeholder="例:&#10;spam-sender.example&#10;ad@example.net">${esc((p.block_list || []).join("\n"))}</textarea></div>
    </div>
    <label>拒否リストに当たったときの動作</label>
    <select id="bact">${actOptions(p.block_action, { exclude: ["allow"] })}</select>
    <div class="actions"><button class="primary" id="save">保存</button></div>
    <p class="muted" style="font-size:13px">履歴の画面から、差出人をワンタッチでリストに入れることもできます。</p>
  </div>`;
  $("#save").onclick = async () => {
    if (await savePrefs({ allow_list: $("#al").value, block_list: $("#bl").value, block_action: $("#bact").value })) paneLists();
  };
}

// ---- 履歴 ----
async function paneHistory() {
  const pop = proto() === "pop";
  $("#pane").innerHTML = `
  <div class="card">
    <h2>履歴</h2>
    <p class="lead">見回りで調べたメールと、行った動作です(新しい順。古いものから自動で消えます)。メールの本文は保存していません。</p>
    <div class="tip"><b>ボタンの意味</b><ul>
      <li><b>迷惑メールではない</b>:学習させて、次から迷惑メールと判定しにくくします。${pop ? "POP では、サーバーに残っているメールだけ学習できます(削除したものは戻せません)。" : "あわせて、行った動作を元に戻します(受信箱へ戻す・印を外す・件名を戻す)。"}</li>
      <li><b>ふつうのメールとして学習</b>:何もしなかった(ふつうの)メールを、ふつうのメールとして学習させます。メールには何もしません。学習を判定に使うには、ふつうのメールも ${ME.account.learned.min} 通以上必要です。</li>
      <li><b>迷惑メールとして学習</b>:見逃した迷惑メールを学習させ、「迷惑メールの判定」で選んだ動作も行います。</li>
      <li><b>許可へ / 拒否へ</b>:差出人のアドレスを許可リスト・拒否リストに入れます。</li>
      <li><b>ドメインを許可へ / ドメインを拒否へ</b>:差出人のドメイン(@ より後ろ)を入れます。そのドメインと、その下のドメインから届くメールすべてが対象です。会社や取引先をまとめて通すときや、迷惑メール業者のドメインをまとめて止めるときに使います。gmail.com などの無料メールのドメインは、入れる前に確かめます。</li></ul>
      学習は、あなたのアカウント専用です(ほかの人の判定には影響しません)。何通か教えると効き始めます。</div>
    ${learnBox()}
    <label class="switch"><input type="checkbox" id="all" ${HIST_ALL ? "checked" : ""}>何もしなかったメールも表示する</label>
    <div id="hist"><p class="muted">読み込み中…</p></div>
  </div>`;
  $("#all").onchange = (e) => { HIST_ALL = e.target.checked; paneHistory(); };
  let r;
  try { r = await api("/api/history" + (HIST_ALL ? "?all=1" : "")); } catch (e) { $("#hist").innerHTML = `<p class="tip ng">${esc(e.message)}</p>`; return; }
  if (!r.items.length) { $("#hist").innerHTML = `<p class="muted">${HIST_ALL ? "まだ履歴はありません。" : "まだ動作したメールはありません。「何もしなかったメールも表示する」をオンにすると、調べたメールがすべて出ます。"}</p>`; return; }
  const kindBadge = (h) => h.kind === "acted" ? `<span class="badge ${h.ok ? "ng" : "warn"}">${esc(actLabel(h.action))}${h.ok ? "" : "(失敗)"}</span>`
    : h.kind === "allowed" ? '<span class="badge ok">通した</span>' : h.kind === "logged" ? '<span class="badge warn">記録だけ</span>'
    : h.kind === "restored" ? '<span class="badge ok">元に戻した</span>' : '<span class="badge">何もしない</span>';
  $("#hist").innerHTML = `<table class="hist"><tr><th style="width:90px">日時</th><th>差出人・件名</th><th style="width:70px">点数</th></tr>
  ${r.items.map((h) => {
    const gone = pop && h.deleted;
    const canNot = (h.kind === "acted" || h.kind === "logged") && !gone && h.learned !== "ham";
    const canHam = ["normal", "allowed", "restored"].includes(h.kind) && !gone && h.learned !== "ham";
    const canSpam = ["normal", "allowed", "logged", "restored"].includes(h.kind) && !gone && h.learned !== "spam";
    return `<tr data-id="${h.id}"><td>${fmtTime(h.ts)}</td>
    <td><div class="subj">${esc(h.subject || "(件名なし)")} ${kindBadge(h)}${h.learned ? ` <span class="badge">${h.learned === "spam" ? "迷惑メールとして学習済み" : "ふつうのメールとして学習済み"}</span>` : ""}</div>
      <div class="sub">${esc(h.from_name ? `${h.from_name} <${h.from}>` : h.from)}${h.reason ? ` ・ ${esc(h.reason)}` : ""}${h.partial ? " ・ 大きいメールのため先頭だけ調べました" : ""}</div>
      ${h.err ? `<div class="sub" style="color:var(--ng)">${esc(h.err)}</div>` : ""}
      ${aiLine(h.ai)}
      ${h.symbols && h.symbols.length ? `<details><summary style="font-size:12px">点数の内訳</summary><div class="sub">${h.symbols.map(([s, v]) => `${esc(SYM[s] || s)}(${v > 0 ? "+" : ""}${v})`).join("<br>")}</div></details>` : ""}
      <div class="btns">
        ${canNot ? '<button class="small" data-o="not_spam">迷惑メールではない</button>' : ""}
        ${canHam ? '<button class="small" data-o="not_spam">ふつうのメールとして学習</button>' : ""}
        ${canSpam ? '<button class="small" data-o="spam">迷惑メールとして学習</button>' : ""}
        ${h.from ? `<button class="small" data-l="allow">許可へ</button><button class="small" data-l="block">拒否へ</button>${h.from.includes("@") ? `<button class="small" data-l="allow" data-s="domain" title="${esc(h.from.split("@").pop())} のすべての差出人">ドメインを許可へ</button><button class="small" data-l="block" data-s="domain" title="${esc(h.from.split("@").pop())} のすべての差出人">ドメインを拒否へ</button>` : ""}` : ""}
      </div></td>
    <td>${h.score == null ? "—" : h.score}</td></tr>`;
  }).join("")}</table>`;
  $$("#hist tr[data-id]").forEach((tr) => {
    const id = +tr.dataset.id;
    $$("button[data-o]", tr).forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      try { const x = await api("/api/history/op", { id, op: b.dataset.o }); toast(x.message); ME = await api("/api/me"); RULES = ME.rules; paneHistory(); } catch (e) { toast(e.message, true); b.disabled = false; }
    }));
    $$("button[data-l]", tr).forEach((b) => (b.onclick = async () => {
      const dom = b.dataset.s === "domain", d = (b.closest("tr").querySelector(".sub").textContent.match(/@([^>\s]+)/) || [])[1] || "";
      if (dom && FREE_RE.test(d) && !confirm(`${d} は多くの人が使う無料メールのドメインです。${b.dataset.l === "allow" ? "許可" : "拒否"}リストに入れると、${d} から届くメールすべてが${b.dataset.l === "allow" ? "通る(迷惑メールも)" : "止まる(必要なメールも)"}ようになります。それでも入れますか?`)) return;
      try { const x = await api("/api/history/list", { id, list: b.dataset.l, scope: dom ? "domain" : "address" }); ME.account = x.account; toast(`「${x.value}」を${b.dataset.l === "allow" ? "許可" : "拒否"}リストに入れました${dom ? "(このドメインのすべての差出人)" : ""}`); } catch (e) { toast(e.message, true); }
    }));
  });
}

// ---- AI ----
let AI = null, AITIMER = 0;
function aiLine(v) {
  if (!v) return "";
  if (v.error) return `<div class="sub" style="color:var(--warn,#b77)">AI:${esc(v.error)}</div>`;
  if (v.skipped) return `<div class="sub">AI:${esc(v.skipped)}</div>`;
  return `<div class="sub">AI:<b>${v.verdict === "spam" ? "迷惑メール" : "ふつう"}</b>(自信 ${v.confidence}%)${v.reason ? ` ・ ${esc(v.reason)}` : ""}</div>`;
}
async function paneAI() {
  try { AI = await api("/api/ai"); } catch (e) { $("#pane").innerHTML = `<div class="card"><p class="tip ng">${esc(e.message)}</p></div>`; return; }
  const a = AI, p = a.prefs, imap = a.protocol === "imap";
  const anyAI = a.available.local || a.available.gemini || a.available.groq;
  const src = (k) => { const c = a.cloud[k]; return !c ? "" : c.source === "own" ? "(自分の API キー)" : c.source === "shared" ? "(共用の API キー)" : ""; };
  const opt = (k, desc) => {
    const ok = a.available[k];
    const why = a.cloud[k] && a.user_keys ? "(下で自分の API キーを入れると選べます)" : "(管理者が使えるようにしていません)";
    return `<label><input type="radio" name="aim" value="${k}" ${p.ai_mode === k ? "checked" : ""} ${ok ? "" : "disabled"}>${esc(a.names[k])}${ok ? src(k) : why}<small>${desc}</small></label>`;
  };
  const keyRow = (k) => {
    const c = a.cloud[k];
    return `<div class="tip"><b>${esc(c.name)}</b> ${c.own ? '<span class="badge ok">自分のキー:設定済み</span>' : c.shared ? '<span class="badge">共用のキーを使っています</span>' : '<span class="badge warn">キーがありません</span>'}
      <div class="row" style="margin-top:6px"><div><input type="password" id="ok_${k}" placeholder="${c.own ? "変えるときだけ入れる" : "自分の API キーを貼り付け"}" autocomplete="off"></div>
      <div class="actions" style="margin:0"><button data-ks="${k}">保存</button>${c.own || c.shared ? `<button data-kt="${k}">AI を確かめる</button>` : ""}${c.own ? `<button class="danger" data-kc="${k}">自分のキーを消す</button>` : ""}</div></div>
      <p class="muted" style="font-size:13px;margin:4px 0 0">キーの作り方:<a href="${esc(c.key_url)}" target="_blank" rel="noopener">${esc(c.key_url)}</a> を開いてログインし、API キーを作って貼り付けます(無料。支払い方法を登録すると無料枠ではなくなります)。自分のキーがあると、共用のキーより先に使います。キーは暗号化して保存し、管理者にも見えません。</p>
      <div id="kr_${k}"></div></div>`;
  };
  const tr = a.trial || {}, running = tr.state === "running";
  $("#pane").innerHTML = `
  <div class="card">
    <h2>AI で迷惑メールを見分ける ${a.active !== "off" ? '<span class="badge ok">使っています</span>' : '<span class="badge">使っていません</span>'}</h2>
    <p class="lead">点数の判定は日本語の文面を読めないため、銀行・通販・宅配などを名乗るフィッシングを見逃しがちです。AI に文面を読ませて、<b>迷惑メールなら ${p.ai_weight} 点を足し、ふつうのメールなら ${p.ai_ham_weight} 点を引きます</b>。最後の判断(許可リスト → 拒否リスト → ルール → 点数)は今までどおりです。</p>
    ${anyAI ? "" : `<div class="tip warn">このサーバーでは、まだ AI が使えるようになっていません。${a.user_keys ? "下の「自分の API キーを使う」で、自分の Gemini・Groq のキーを入れると使えます。" : "使いたいときは、管理者に頼んでください。"}</div>`}
    <div class="choice">
      ${opt("off", "今までどおり、点数だけで判定します。")}
      ${opt("local", `メールを見回っているサーバーの中で動く AI。メールを外に出しません。そのかわり 1 通に 20〜60 秒ほどかかり、1 回の見回りで AI に聞くのは ${imap ? 8 : 3} 通までです(残りは点数だけで判定)。${a.local.ready ? "" : a.available.local ? "<br><b>管理者がまだモデルを取得していません。</b>" : ""}`)}
      ${opt("gemini", "Google の AI。速くて賢いが、メールの中身が Google に送られます。")}
      ${opt("groq", "Groq の AI。速くて賢いが、メールの中身が Groq に送られます。")}
    </div>
    <div id="consent" class="hidden"></div>
    ${a.user_keys ? `<details ${!anyAI || a.cloud.gemini.own || a.cloud.groq.own ? "open" : ""}><summary style="font-size:14px">自分の API キーを使う(Gemini・Groq)</summary>
      <p class="muted" style="font-size:13px">共用のキーは家族みんなで無料枠を分け合います。自分のキーを入れると、自分の無料枠で使えます(回数の上限を気にせずに済みます)。</p>
      ${keyRow("gemini")}${keyRow("groq")}</details>` : ""}
    <details><summary style="font-size:13px">点数の足し引き</summary>
      <div class="row"><div><label>AI が「迷惑メール」と言ったときに足す点数</label><input type="number" step="0.5" id="aw" value="${p.ai_weight}"></div>
      <div><label>AI が「ふつう」と言ったときに引く点数</label><input type="number" step="0.5" id="ahw" value="${p.ai_ham_weight}"></div></div>
      <p class="muted" style="font-size:13px">AI の自信が ${a.weights.conf}% より低い答えは使いません。点数が ${a.weights.skip} 点以上のメール、許可・拒否リストに当たったメール、あなたが「ふつうのメール」と教えた差出人のメールは、AI に聞きません。</p></details>
    <div class="tip"><b>AI に渡すもの</b>:差出人・件名・送信元の確認の結果・本文の URL のドメイン・本文の先頭と、あなたが履歴で「迷惑メール」「ふつうのメール」と教えたメールの差出人と件名(数通。あなたの基準を AI に伝えるため)。AI の理由は履歴に出ます。AI も間違えるので、はじめは「迷惑メールの判定」の動作を「記録だけ」や「[spam] フラグ」にして様子を見るのがおすすめです。</div>
    <div class="actions"><button class="primary" id="aisave">保存</button></div>
  </div>
  <div class="card">
    <h2>試す(今の判定と AI を比べる)</h2>
    <p class="lead">最近のメールを${imap ? "受信箱と迷惑メールフォルダから" : "サーバーから"}読んで、<b>点数だけの判定</b>と<b>AI の判定</b>を並べます。メールには何もしません(移動・印・学習・履歴なし)。</p>
    <div class="row">
      <div><label>使う AI</label><select id="trm">${["local", "gemini", "groq"].filter((k) => a.available[k]).map((k) => `<option value="${k}" ${p.ai_mode === k ? "selected" : ""}>${esc(a.names[k])}</option>`).join("") || '<option value="">(使える AI がありません)</option>'}</select></div>
      <div><label>${imap ? "フォルダごとに読む通数" : "読む通数"}</label><select id="trn"><option>10</option><option>20</option><option>30</option></select></div>
    </div>
    <p class="muted" style="font-size:13px">巡回サーバーのローカル AI は 1 通 20〜60 秒かかります(10 通 ×2 フォルダで 10〜20 分)。クラウドの AI は、同意したサービスだけ試せます。</p>
    <div class="actions"><button id="trgo" ${running || !anyAI ? "disabled" : ""}>試す</button></div>
    <div id="trout">${trialHtml(tr)}</div>
  </div>
  <div class="card">
    <h2>毎日のメールの要約</h2>
    <p class="lead">${esc(a.summary_times.replace(/,/g, "・"))} に、前回からの<b>ふつうのメール</b>を AI がまとめます(迷惑メールとして処理したものは件数だけ)。この画面の下に出ます。</p>
    <label class="switch"><input type="checkbox" id="sum" ${p.summary ? "checked" : ""}>毎日の要約を作る(上で AI を選んでいるときだけ)</label>
    <label class="switch"><input type="checkbox" id="summ" ${p.summary_mail ? "checked" : ""} ${imap ? "" : "disabled"}>このアカウントの受信箱にも入れる(件名「${esc(a.forward.tag)} …」)${imap ? "" : '<span class="badge warn" style="margin-left:6px">IMAP 専用</span>'}</label>
    ${imap ? "" : '<p class="muted" style="font-size:13px;margin-top:0">POP は受け取るだけの方式なので、受信箱には入れられません。下の「ほかのアドレスへ送る」を使ってください。</p>'}
    <h3>要約のメールの差出人の名前と件名</h3>
    <div class="row"><div><label>差出人の名前(空にすると「${esc(a.forward.from_default)}」)</label><input type="text" id="sfrom" maxlength="60" value="${esc(a.forward.from_name)}"></div>
      <div><label>件名の頭(空にすると「${esc(a.forward.tag_default)}」)</label><input type="text" id="stag" maxlength="40" value="${esc(a.forward.tag)}"></div></div>
    <p class="muted" style="font-size:13px;margin-top:4px">件名は「${esc(a.forward.tag)} 12/29 18:00(新しいメール 5 通)」のようになります。Gmail などのフィルタで振り分けている場合は、件名の頭を変えたらフィルタの条件も変えてください。差出人のアドレスは、このアカウントのアドレスのままです。</p>
    <h3>ほかのアドレスへ送る(Gmail など)</h3>
    ${a.forward.on ? `<div class="tip"><b>送り先:${esc(a.forward.to)}</b> ✓ 確認済み<br>このアカウントの送信サーバー(${esc(a.forward.smtp.host)}:${a.forward.smtp.port})から、件名「${esc(a.forward.tag)} 日時(新しいメール N 通)」で送ります。Gmail ならフィルタでこの件名にラベルを付けられます。
        <div class="actions"><button id="fwstop" class="danger">送るのをやめる</button></div></div>`
    : `<p class="muted" style="font-size:13px">要約を、このアカウントの<b>送信サーバー(SMTP)</b>から、ほかのアドレスへ送ります。送り先を確かめるため、はじめにそのアドレスへ「確認の番号」を送ります。</p>
      <div class="row"><div><label>送り先のメールアドレス</label><input type="email" id="fwto" placeholder="example@gmail.com" value="${esc(a.forward.pending || "")}"></div></div>
      <div class="row"><div><label>送信サーバー(SMTP)</label><input type="text" id="fwhost" value="${esc(a.forward.smtp.host)}"></div>
        <div style="max-width:120px"><label>ポート</label><input type="number" id="fwport" value="${a.forward.smtp.port}"></div>
        <div style="max-width:200px"><label>暗号化</label><select id="fwsec">${[["ssl", "SSL/TLS(465 など)"], ["starttls", "STARTTLS(587 など)"], ["none", "なし"]].map(([k, n]) => `<option value="${k}" ${a.forward.smtp.security === k ? "selected" : ""}>${n}</option>`).join("")}</select></div></div>
      <details><summary style="font-size:13px">ユーザー名・パスワードが受信と違うとき</summary>
        <div class="row"><div><label>送信のユーザー名(空 = ${esc(a.forward.username)})</label><input type="text" id="fwuser" value="${esc(a.forward.smtp.username || "")}"></div>
        <div><label>送信のパスワード(空 = 受信と同じ)</label><input type="password" id="fwpw" autocomplete="new-password"></div></div></details>
      <p class="muted" style="font-size:13px">送信サーバーの名前とポートは、受信のサーバーから推測して入れています。メールソフトの「送信サーバー」の設定と同じものにしてください。</p>
      <div class="actions"><button id="fwsend">確認の番号を送る</button></div>
      <div id="fwcode" class="${a.forward.pending ? "" : "hidden"}"><label>届いた確認の番号(6 けた)</label><div class="row"><div style="max-width:200px"><input type="text" id="fwnum" inputmode="numeric" maxlength="6"></div><div><button class="primary" id="fwok">確かめる</button></div></div></div>`}
    <div class="actions"><button class="primary" id="sumsave">保存</button><button id="sumnow" ${a.active === "off" || a.summary_running ? "disabled" : ""}>${a.summary_running ? "要約を作っています…" : "今すぐ要約を作る"}</button></div>
    ${a.summaries.length ? a.summaries.map((x) => `<div class="tip ${x.error ? "ng" : ""}"><b>${fmtTime(x.ts)}</b>${x.error ? ` 作れませんでした:${esc(x.error)}` : ` ・ 新しいメール ${x.count} 通${x.acted ? `・迷惑メール ${x.acted} 通` : ""}${x.mailed ? " ・ 受信箱にも入れました" : ""}${x.mail_error ? ` ・ 受信箱に入れられませんでした(${esc(x.mail_error)})` : ""}${x.sent_to ? ` ・ ${esc(x.sent_to)} へ送りました` : ""}${x.send_error ? ` ・ 送れませんでした(${esc(x.send_error)})` : ""}
      <div style="white-space:pre-wrap;margin-top:6px">${esc(String(x.text || "").replace(/[ \t]*\n*[ \t]*(?=【(?:大事|お知らせ|広告))/g, "\n\n").replace(/^\n+/, "").replace(/\n{3,}/g, "\n\n"))}</div>`}</div>`).join("") : '<p class="muted">まだ要約はありません。</p>'}
    <p class="muted" style="font-size:13px">AI のまとめには間違いがあることがあります。大事なメールは元のメールで確かめてください。</p>
  </div>`;
  const showConsent = () => {
    const m = $("input[name=aim]:checked").value, c = a.cloud[m];
    const need = c && !(p.ai_consent && p.ai_consent_mode === m);
    $("#consent").classList.toggle("hidden", !need);
    if (need) $("#consent").innerHTML = `<div class="tip warn"><b>${esc(c.name)} にメールの中身を送ることへの同意</b><br>このサービスを選ぶと、見回りで調べるメール(許可リストなどで除いたもの)の差出人・件名・本文の先頭が、${esc(c.name)} のサーバーに送られます。${esc(c.privacy)}家族や仕事の相手からのメールも含まれます。
      <label class="switch" style="margin-top:8px"><input type="checkbox" id="agree">内容を読み、送ることに同意します(あとで「使わない」か「巡回サーバーのローカル AI」に変えると、同意を取り消せます)</label></div>`;
  };
  $$("input[name=aim]").forEach((r) => (r.onchange = showConsent));
  $$("[data-ks]").forEach((bt) => (bt.onclick = async () => {
    const k = bt.dataset.ks, v = $("#ok_" + k).value.trim();
    if (!v) return toast("API キーを貼り付けてください", true);
    try { await api("/api/ai/key", { name: k, key: v }); toast("自分のキーを保存しました"); paneAI(); } catch (e) { toast(e.message, true); }
  }));
  $$("[data-kc]").forEach((bt) => (bt.onclick = async () => {
    if (!confirm("自分の API キーを消しますか?(共用のキーがあれば、それを使います)")) return;
    try { await api("/api/ai/key", { name: bt.dataset.kc, clear: true }); toast("消しました"); paneAI(); } catch (e) { toast(e.message, true); }
  }));
  $$("[data-kt]").forEach((bt) => (bt.onclick = async () => {
    const k = bt.dataset.kt, out = $("#kr_" + k);
    out.innerHTML = '<p class="muted">確かめています…</p>';
    try {
      const r = await api("/api/ai/test", { mode: k }), v = r.result;
      out.innerHTML = `<div class="tip ${v.verdict === "spam" ? "" : "warn"}">${r.source === "own" ? "自分のキー" : "共用のキー"}で、見本のフィッシングメールを判定させました:<b>${v.verdict === "spam" ? "迷惑メール" : "ふつうのメール"}</b>(自信 ${v.confidence}%)・${esc(v.reason)} ・ ${v.sec} 秒</div>`;
    } catch (e) { out.innerHTML = `<div class="tip ng">${esc(e.message)}</div>`; }
  }));
  showConsent();
  $("#aisave").onclick = async () => {
    const m = $("input[name=aim]:checked").value, body = { ai_mode: m, ai_weight: +$("#aw").value, ai_ham_weight: +$("#ahw").value };
    if (a.cloud[m] && !(p.ai_consent && p.ai_consent_mode === m)) {
      if (!$("#agree") || !$("#agree").checked) return toast("クラウドの AI を使うには、同意のチェックを入れてください", true);
      body.consent = true;
    }
    try { await api("/api/ai/prefs", body); toast("保存しました"); paneAI(); } catch (e) { toast(e.message, true); }
  };
  $("#trgo").onclick = async () => {
    const m = $("#trm").value;
    if (!m) return;
    if (a.cloud[m] && !(p.ai_consent && p.ai_consent_mode === m)) return toast(`${a.cloud[m].name} を試すには、上で選んで同意し、保存してください`, true);
    try { await api("/api/ai/trial", { mode: m, n: +$("#trn").value }); toast("始めました"); paneAI(); } catch (e) { toast(e.message, true); }
  };
  $("#sumsave").onclick = async () => { try { await api("/api/ai/prefs", { summary: $("#sum").checked, summary_mail: $("#summ").checked, summary_from_name: $("#sfrom").value, summary_subject_tag: $("#stag").value }); toast("保存しました"); paneAI(); } catch (e) { toast(e.message, true); } };
  const fws = $("#fwsend");
  if (fws) fws.onclick = async () => {
    fws.disabled = true;
    try {
      await api("/api/ai/forward-start", { to: $("#fwto").value, smtp_password: $("#fwpw").value,
        smtp: { host: $("#fwhost").value, port: +$("#fwport").value, security: $("#fwsec").value, username: $("#fwuser").value } });
      toast("確認の番号を送りました。届いたメールの番号を入れてください");
      $("#fwcode").classList.remove("hidden");
    } catch (e) { toast(e.message, true); }
    fws.disabled = false;
  };
  const fok = $("#fwok");
  if (fok) fok.onclick = async () => { try { await api("/api/ai/forward-verify", { code: $("#fwnum").value }); toast("送り先を登録しました"); paneAI(); } catch (e) { toast(e.message, true); } };
  const fst = $("#fwstop");
  if (fst) fst.onclick = async () => { if (!confirm("要約をほかのアドレスへ送るのをやめますか?")) return; try { await api("/api/ai/forward-stop", {}); toast("やめました"); paneAI(); } catch (e) { toast(e.message, true); } };
  $("#sumnow").onclick = async (ev) => { ev.target.disabled = true; try { await api("/api/ai/summary-now", {}); toast("要約を作り始めました(ローカル AI のときは数分かかります)"); paneAI(); } catch (e) { toast(e.message, true); } };
  if (running || a.summary_running) AITIMER = setTimeout(() => TAB === "ai" && paneAI(), 4000);
}
function trialHtml(t) {
  if (!t || t.state === "none") return "";
  if (t.state === "failed") return `<div class="tip ng">試せませんでした:${esc(t.error)}</div>`;
  const items = t.items || [], th = t.threshold;
  const head = t.state === "running" ? `<div class="tip warn"><b>${esc(t.phase || "試しています")}</b> ${t.total ? `${t.done} / ${t.total} 通` : ""}(${esc(AI ? AI.names[t.mode] : t.mode)})</div>` : "";
  if (!items.length) return head;
  const folders = [...new Set(items.map((i) => i.folder))];
  const cnt = (f, k) => items.filter((i) => i.folder === f && (k === "ai" ? i.ai && i.ai.verdict === "spam" && i.ai.confidence >= 60 : i[k])).length;
  const sum = folders.map((f) => `<tr><td><b>${esc(f)}</b>(${items.filter((i) => i.folder === f).length} 通)</td><td>${cnt(f, "spam_score")}</td><td>${cnt(f, "ai")}</td><td>${cnt(f, "spam_total")}</td></tr>`).join("");
  const ver = (b) => b ? '<span class="badge ng">迷惑</span>' : '<span class="badge">ふつう</span>';
  return `${head}<h3>結果${t.state === "done" ? `(${fmtTime(t.finished)}・${esc(AI ? AI.names[t.mode] : t.mode)})` : ""}</h3>
    <table><tr><th>フォルダ</th><th>点数だけで迷惑</th><th>AI が迷惑</th><th>あわせて迷惑</th></tr>${sum}</table>
    <p class="muted" style="font-size:13px">迷惑メールフォルダのメールは、あなたが迷惑メールとして分けたもの(見逃したくないもの)です。受信箱で「迷惑」になったものは、本当に迷惑メールか、ふつうのメールの巻き込みかを下の一覧で確かめてください。「あわせて」は、点数に AI の分を足したもので、しきい値は ${th ?? "—"} 点です。</p>
    <table class="hist"><tr><th>差出人・件名</th><th style="width:80px">点数だけ</th><th style="width:80px">AI</th><th style="width:80px">あわせて</th></tr>
    ${items.map((i) => `<tr><td><div class="subj">${esc(i.subject || "(件名なし)")}</div><div class="sub">${esc(i.folder)} ・ ${esc(i.from_name ? `${i.from_name} <${i.from}>` : i.from)}</div>${aiLine(i.ai)}${i.err ? `<div class="sub">${esc(i.err)}</div>` : ""}</td>
      <td>${i.score == null ? "—" : `${ver(i.spam_score)}<div class="sub">${i.score} 点</div>`}</td>
      <td>${i.ai && i.ai.verdict ? `${ver(i.ai.verdict === "spam" && i.ai.confidence >= 60)}<div class="sub">${i.ai.sec} 秒</div>` : "—"}</td>
      <td>${i.total == null ? "—" : `${ver(i.spam_total)}<div class="sub">${i.total} 点</div>`}</td></tr>`).join("")}</table>`;
}

// ---- アカウント設定 ----
function paneAccount() {
  const a = ME.account, p = a.prefs, pop = a.protocol === "pop";
  const ivs = [1, 2, 3, 5, 10, 15, 30, 60].filter((v) => v >= a.min_interval);
  $("#pane").innerHTML = `
  <div class="card">
    <h2>見回りの設定</h2>
    <label>見回りの間隔</label>
    <select id="iv" style="max-width:240px">${ivs.map((v) => `<option value="${v}" ${v === a.interval_min ? "selected" : ""}>${v} 分おき</option>`).join("")}</select>
    <p class="muted" style="font-size:13px">短いほど早く片付きますが、メールサーバーへのログインが増えます。${pop ? "POP では、メールソフトの自動受信の間隔より短くしてください。" : ""}</p>
    <label class="switch"><input type="checkbox" id="ln" ${p.log_normal ? "checked" : ""}>何もしなかったメールも履歴に残す(「迷惑メールとして学習」に使えます)</label>
    <div class="${pop ? "imaponly" : ""}">
      <h3>フォルダ <span class="lockmsg">IMAP 専用</span></h3>
      <div class="row">
        <div><label>迷惑メールフォルダ</label><select id="jf"><option value="">自動で探す(無ければ作る)</option>${p.junk_folder ? `<option value="${esc(p.junk_folder)}" selected>${esc(p.junk_folder)}</option>` : ""}</select></div>
        <div><label>ゴミ箱</label><select id="tf"><option value="">自動で探す(無ければ作る)</option>${p.trash_folder ? `<option value="${esc(p.trash_folder)}" selected>${esc(p.trash_folder)}</option>` : ""}</select></div>
      </div>
      <div class="actions"><button class="small" id="lf" type="button" ${pop ? "disabled" : ""}>サーバーのフォルダを読み込む</button></div>
      <label class="switch"><input type="checkbox" id="lj" ${p.learn_junk ? "checked" : ""} ${pop ? "disabled" : ""}>自分で迷惑メールフォルダに入れたメールを学習する</label>
      <p class="muted" style="font-size:13px;margin-top:0">メールソフトで迷惑メールを迷惑メールフォルダへ移すと、見回りのときに学習します(見回りが自分で移したメールは学習しません)。はじめてオンにしたときは、フォルダの最近の 50 通を学習します。</p>
    </div>
    <div class="actions"><button class="primary" id="save">保存</button></div>
  </div>
  <div class="card">
    <h2>メールサーバー・パスワード</h2>
    <p class="lead">受信方式:<b>${a.protocol.toUpperCase()}</b>(変えるときは、下の「登録を削除」をしてから登録し直します)${a.provider === "gmail" ? "・Gmail" : ""}</p>
    <div class="row">
      <div><label>受信サーバー</label><input type="text" id="host" value="${esc(a.host)}"></div>
      <div class="narrow"><label>ポート</label><input type="number" id="port" value="${a.port}"></div>
      <div><label>暗号化</label><select id="sec"><option value="ssl" ${a.security === "ssl" ? "selected" : ""}>SSL/TLS</option><option value="starttls" ${a.security === "starttls" ? "selected" : ""}>STARTTLS</option><option value="none" ${a.security === "none" ? "selected" : ""} ${INFO.allow_plain ? "" : "disabled"}>暗号化なし</option></select></div>
    </div>
    <label>ログイン名</label><input type="text" id="uname" value="${esc(a.username)}">
    <label>新しいパスワード(変えるときだけ。空なら今のまま)</label><input type="password" id="npw" autocomplete="new-password">
    <label class="switch"><input type="checkbox" id="vc" ${a.verify_cert ? "checked" : ""}>サーバーの証明書を確認する</label>
    <div class="actions"><button id="srv">接続を確かめて保存</button></div>
    <p class="muted" style="font-size:13px">メールのパスワードを変えたときは、ここで新しいパスワードを保存するか、ログアウトして新しいパスワードでログインし直してください。</p>
  </div>
  <div class="card">
    <h2>登録を削除</h2>
    <p class="lead">このサーバーから、あなたのアカウント・ルール・履歴・保存したパスワードをすべて消します。メールサーバー上のメールは消えません(学習した内容は、判定エンジンの中に残ります)。</p>
    <label>確認のため、メールアドレスを入れてください</label><input type="text" id="delc" placeholder="${esc(a.email)}">
    <div class="actions"><button class="danger" id="del">登録を削除する</button></div>
  </div>`;
  $("#save").onclick = () => savePrefs({ interval_min: +$("#iv").value, log_normal: $("#ln").checked, junk_folder: $("#jf").value, trash_folder: $("#tf").value, learn_junk: $("#lj").checked });
  $("#lf").onclick = async () => {
    $("#lf").disabled = true; $("#lf").textContent = "読み込み中…";
    try {
      const f = await api("/api/folders");
      const opts = (cur) => `<option value="">自動で探す(無ければ作る)</option>` + f.folders.map((x) => `<option value="${esc(x.raw)}" ${x.raw === cur ? "selected" : ""}>${esc(x.name)}${x.special === "junk" ? "(迷惑メール用)" : x.special === "trash" ? "(ゴミ箱用)" : ""}</option>`).join("");
      $("#jf").innerHTML = opts(p.junk_folder); $("#tf").innerHTML = opts(p.trash_folder);
      toast(`フォルダを ${f.folders.length} 個読み込みました`);
    } catch (e) { toast(e.message, true); }
    finally { $("#lf").disabled = false; $("#lf").textContent = "サーバーのフォルダを読み込む"; }
  };
  $("#srv").onclick = async () => {
    $("#srv").disabled = true;
    try {
      const r = await api("/api/server", { host: $("#host").value.trim(), port: +$("#port").value, security: $("#sec").value, username: $("#uname").value.trim(), password: $("#npw").value, verify_cert: $("#vc").checked });
      ME.account = r.account; toast("つながりました。保存しました"); paneAccount();
    } catch (e) { toast(e.message, true); $("#srv").disabled = false; }
  };
  $("#del").onclick = async () => {
    if (!confirm("本当に削除しますか?元に戻せません。")) return;
    try { await api("/api/delete-account", { confirm: $("#delc").value }); toast("削除しました"); setTimeout(() => location.reload(), 800); } catch (e) { toast(e.message, true); }
  };
}

boot();
