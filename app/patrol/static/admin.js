// Patrol Frost Server — 管理者画面。Copyright (c) compact
"use strict";
let ST = null, OV = null, ATAB = "overview";

async function boot() {
  $("#logo").innerHTML = LOGO + `<div>Patrol Frost<small>管理者画面</small></div>`;
  try { ST = await api("/api/admin/state"); } catch (e) { $("#app").innerHTML = `<div class="card"><p class="tip ng">${esc(e.message)}</p></div>`; return; }
  footer(ST.version);
  $("#logout").onclick = async () => { await api("/api/admin/logout", {}); location.reload(); };
  if (!ST.has_password) return setupView();
  if (!ST.logged_in) return loginView();
  await load();
}

function setupView() {
  $("#app").innerHTML = `<div class="card">
    <h2>管理パスワードを決めます</h2>
    <p class="lead">はじめて管理者画面を開きました。管理者画面では、このサーバー全体の設定(個人用画面を使えるようにするか、登録できるメールアドレスのドメインなど)と、登録されているアカウントの一覧を扱います。</p>
    <div class="tip">管理者からも、<b>利用者のメールの中身・履歴・ルール・パスワードは見えません</b>。見えるのは、メールアドレス・受信方式・見回りの状況(エラーなど)だけです。</div>
    <label>管理パスワード(8 文字以上)</label><input type="password" id="p1" autocomplete="new-password">
    <label>もう一度</label><input type="password" id="p2" autocomplete="new-password">
    <div class="actions"><button class="primary" id="go">決める</button></div></div>`;
  $("#go").onclick = async () => {
    if ($("#p1").value !== $("#p2").value) return toast("2 つのパスワードが違います", true);
    try { await api("/api/admin/setup", { password: $("#p1").value }); location.reload(); } catch (e) { toast(e.message, true); }
  };
}

function loginView() {
  $("#app").innerHTML = `<div class="card">
    <h2>管理者ログイン</h2>
    <p class="lead">${ST.env_locked ? "管理パスワードは、組み込み先(Multi Frost Server など)で決めたものです。" : "はじめに決めた管理パスワードを入れてください。"}</p>
    <label>管理パスワード</label><input type="password" id="pw" autocomplete="current-password">
    <div class="actions"><button class="primary" id="go">ログイン</button></div>
    <p class="muted" style="font-size:13px">メールの見回りを設定したい利用者の方は、右上の「個人用画面へ」から入ってください。</p></div>`;
  const go = async () => { try { await api("/api/admin/login", { password: $("#pw").value }); location.reload(); } catch (e) { toast(e.message, true); } };
  $("#go").onclick = go;
  $("#pw").onkeydown = (ev) => { if (ev.key === "Enter") go(); };
}

async function load() {
  try { OV = await api("/api/admin/overview"); } catch (e) { if (e.status === 401) return loginView(); return toast(e.message, true); }
  $("#logout").classList.remove("hidden");
  render();
}

const ATABS = [["overview", "状況"], ["users", "登録アカウント"], ["settings", "設定"], ["ai", "AI"], ["update", "更新"], ["about", "このソフトについて"]];
let UPTIMER = 0;
function render() {
  $("#app").innerHTML = `<div class="tabs">${ATABS.map(([k, n]) => `<button data-t="${k}" class="${ATAB === k ? "on" : ""}">${n}</button>`).join("")}</div><div id="pane"></div>`;
  $$(".tabs button").forEach((b) => (b.onclick = () => { ATAB = b.dataset.t; render(); }));
  clearTimeout(UPTIMER);
  ({ overview, users, settings, ai: aiPane, update, about })[ATAB]();
}

function overview() {
  const f = OV.filter, accs = OV.accounts;
  const err = accs.filter((a) => a.paused || a.last_error).length;
  $("#pane").innerHTML = `<div class="card">
    <h2>状況</h2>
    <div class="stats">
      <div class="stat"><span>判定エンジン(rspamd)</span><b>${f.ok ? '<span style="color:var(--ok)">動作中</span>' : '<span style="color:var(--ng)">止まっています</span>'}</b>${f.ok ? `<span>版 ${esc(f.version)}</span>` : ""}</div>
      <div class="stat"><span>動作モード</span><b>${OV.profile === "lite" ? "メモリ節約" : "標準"}</b><span>${esc(OV.arch)}${OV.mem ? ` ・ 上限 ${esc(OV.mem.replace("/", " / "))}` : ""}</span></div>
      <div class="stat"><span>登録アカウント</span><b>${accs.length}</b></div>
      <div class="stat"><span>エラー・停止中</span><b>${err}</b></div>
      <div class="stat"><span>判定した通数(起動してから)</span><b>${f.ok ? f.scanned.toLocaleString() : "—"}</b></div>
      <div class="stat"><span>学習した通数(起動してから)</span><b>${f.ok ? f.learned.toLocaleString() : "—"}</b></div>
    </div>
    ${OV.newer ? `<div class="tip"><b>新しい版(${esc(OV.latest)})があります。</b>${OV.updater ? "「更新」タブから更新できます。" : ""}</div>` : ""}
    ${f.ok ? "" : `<div class="tip ng">判定エンジンに問い合わせできません(${esc(f.error || "")})。filter コンテナが起動中か確かめてください。起動直後は 1 分ほどかかります。止まっているあいだも見回りは続き、許可・拒否リストと、点数を使わないルールだけが働きます。</div>`}
    ${OV.profile === "lite" ? `<div class="tip warn"><b>メモリ節約モードで動いています</b>(32bit の OS か、メモリが 1.5GB 未満の機種のため、導入時に自動で選びました)。判定エンジンが使えるメモリが少ないので、登録アカウントは 10 個くらいまで、見回りの間隔は 3 分以上を目安にしてください(「設定」の「見回りの間隔の下限」で決められます)。32bit の OS(armhf)では、迷惑メールの判定が 64bit より遅くなります。</div>` : ""}
    <div class="actions"><button id="rl">表示を更新</button>${f.ok ? '<button id="dnsbl">ブラックリストの問い合わせを確かめる</button>' : ""}</div>
    <div id="dnsblres"></div>
  </div>
  <div class="card">
    <h2>このサーバーのしくみ</h2>
    <p class="lead">利用者が個人用画面(このサーバーの <span class="mono">/</span>)で、自分のメールアドレスとパスワードを登録します。サーバーはそのメールボックスに IMAP または POP でログインして、新しく届いたメールを見回り、利用者が決めたルールと迷惑メールの判定に従って、印を付ける・移す・削除するなどを行います。</p>
    <div class="tip"><b>外への公開について</b>:個人用画面は、メールのパスワードを受け取る画面です。インターネットに公開するときは、必ず https(Cloudflare Tunnel など)を通してください。家の中や VPN だけで使うなら、公開は要りません。</div>
    <div class="tip"><b>使うポート</b>:画面の <span class="mono">8585</span> 番(TCP)だけです。判定エンジンの部品(rspamd・DNS・学習データ)は Docker の内部だけで動き、Pi のポートは使いません(Pi-hole の 53 番などとはぶつかりません)。</div>
  </div>`;
  $("#rl").onclick = load;
  const d = $("#dnsbl");
  if (d) d.onclick = async () => {
    $("#dnsblres").innerHTML = '<p class="muted">確かめています…</p>';
    try { const r = await api("/api/admin/dnsbl-test", {}); $("#dnsblres").innerHTML = `<div class="tip ${r.state === "ok" ? "" : "warn"}">${esc(r.message)}${r.symbols.length ? `<div class="sub">${esc(r.symbols.join(", "))}</div>` : ""}</div>`; }
    catch (e) { $("#dnsblres").innerHTML = `<div class="tip ng">${esc(e.message)}</div>`; }
  };
}

function users() {
  const accs = OV.accounts;
  $("#pane").innerHTML = `<div class="card">
    <h2>登録アカウント</h2>
    <p class="lead">見えるのは見回りの状況だけです。メールの中身・履歴・ルールの中身・パスワードは見えません。</p>
    ${accs.length ? `<table><tr><th>メールアドレス</th><th>方式</th><th>状況</th><th>操作</th></tr>
    ${accs.map((a) => `<tr data-id="${a.id}"><td><b>${esc(a.email)}</b><div class="sub">${esc(a.host)} ・ ${a.interval_min} 分おき ・ ルール ${a.rules} 個 ・ 登録 ${fmtTime(a.created)}</div></td>
      <td>${a.protocol.toUpperCase()}${a.provider === "gmail" ? "<div class=sub>Gmail</div>" : ""}</td>
      <td>${!a.enabled ? '<span class="badge warn">オフ</span>' : a.paused ? '<span class="badge ng">停止(ログイン失敗)</span>' : a.last_error ? '<span class="badge warn">エラー</span>' : '<span class="badge ok">正常</span>'}
        <div class="sub">前回 ${ago(a.last_check)} ・ 調べた ${a.stat_checked} 通 ・ 動作 ${a.stat_acted} 通</div>
        ${a.last_error ? `<div class="sub" style="color:var(--ng)">${esc(a.last_error)}</div>` : ""}</td>
      <td><div class="btns" style="display:flex;gap:4px;flex-wrap:wrap">${a.enabled && !a.paused ? '<button class="small" data-o="stop">止める</button>' : '<button class="small" data-o="start">再開</button>'}<button class="small danger" data-o="delete">削除</button></div></td></tr>`).join("")}</table>`
    : '<p class="muted">まだ登録はありません。利用者が個人用画面から登録すると、ここに出ます。</p>'}
    <div class="tip">「再開」は、ログインの失敗で止まったアカウントも動かし直しますが、パスワードが変わっている場合はまた止まります。その場合は、利用者本人に個人用画面へ新しいパスワードでログインし直してもらってください。「削除」は、そのアカウントの設定・履歴・保存したパスワードを消します(メールサーバー上のメールは消えません)。</div>
  </div>`;
  $$("tr[data-id] button").forEach((b) => (b.onclick = async () => {
    const id = +b.closest("tr").dataset.id, op = b.dataset.o;
    if (op === "delete" && !confirm("このアカウントの登録を削除しますか?元に戻せません。")) return;
    try { await api("/api/admin/account", { id, op }); toast("変更しました"); await load(); ATAB = "users"; render(); } catch (e) { toast(e.message, true); }
  }));
}

function settings() {
  const s = OV.settings;
  $("#pane").innerHTML = `<div class="card">
    <h2>設定</h2>
    <label class="switch"><input type="checkbox" id="up" ${s.user_page ? "checked" : ""}>個人用画面を使えるようにする</label>
    <p class="muted" style="font-size:13px;margin-top:0">オフにすると、新しい登録も設定の変更もできなくなります(登録済みのアカウントの見回りは続きます)。</p>
    <label>登録できるメールアドレスのドメイン(1 行に 1 つ。空なら制限なし)</label>
    <textarea id="dom" style="min-height:90px" placeholder="例:&#10;my-company.co.jp&#10;example.com">${esc(s.allowed_domains)}</textarea>
    <p class="muted" style="font-size:13px;margin-top:4px">会社のサーバーとして使うときなどに、会社のドメインだけに絞れます。その下のドメイン(<span class="mono">sub.example.com</span> など)も含みます。登録済みのアカウントには影響しません。</p>
    <div class="row">
      <div><label>登録できるアカウントの上限(0 = 制限なし)</label><input type="number" id="mx" value="${s.max_accounts}" min="0"></div>
      <div><label>見回りの間隔の下限(分)</label><input type="number" id="mi" value="${s.min_interval}" min="1" max="60"></div>
      <div><label>アカウントごとに残す履歴(件)</label><input type="number" id="hm" value="${s.history_max}" min="50" max="5000"></div>
    </div>
    <p class="muted" style="font-size:13px">アカウントが多いときは、間隔の下限を上げるとサーバーの負担が減ります(Raspberry Pi 5 なら、1 分おきで数十アカウントが目安です)。</p>
    <label class="switch"><input type="checkbox" id="ap" ${s.allow_plain ? "checked" : ""}>暗号化なしのメールサーバー接続を許す</label>
    <p class="muted" style="font-size:13px;margin-top:0">オフにすると、SSL/TLS か STARTTLS のサーバーだけ登録できます(パスワードが暗号化されずに流れるのを防ぎます)。</p>
    <div class="actions"><button class="primary" id="save">保存</button></div>
  </div>
  <div class="card">
    <h2>管理パスワードの変更</h2>
    ${ST.env_locked ? '<p class="lead">管理パスワードは組み込み先(Multi Frost Server など)の設定で決まっているため、ここでは変えられません。</p>'
    : `<div class="row"><div><label>今のパスワード</label><input type="password" id="op"></div><div><label>新しいパスワード(8 文字以上)</label><input type="password" id="np"></div></div>
      <div class="actions"><button id="chg">変更</button></div>`}
  </div>`;
  $("#save").onclick = async () => {
    try {
      const r = await api("/api/admin/settings", { user_page: $("#up").checked, allowed_domains: $("#dom").value, max_accounts: +$("#mx").value, min_interval: +$("#mi").value, history_max: +$("#hm").value, allow_plain: $("#ap").checked });
      OV.settings = r.settings; toast("保存しました"); settings();
    } catch (e) { toast(e.message, true); }
  };
  const c = $("#chg");
  if (c) c.onclick = async () => { try { await api("/api/admin/password", { old: $("#op").value, new: $("#np").value }); toast("変更しました"); $("#op").value = $("#np").value = ""; } catch (e) { toast(e.message, true); } };
}

// ---- 更新 ----
const vnum = (v) => (String(v).replace(/^v/, "").split(".").map((x) => parseInt(x, 10) || 0)).reduce((a, n) => a * 1000 + n, 0);
const UPST = { idle: "", requested: "受け付けました。まもなく始まります…", running: "更新しています…", done: "更新しました", failed: "更新に失敗しました" };
async function update(force = false) {
  let u;
  try { u = await api("/api/admin/update" + (force ? "?force=1" : "")); }
  catch (e) {
    if (e.status === 401) { toast("起動し直したため、もう一度ログインしてください"); setTimeout(() => location.reload(), 1500); return; }
    // 更新中はコンテナが起動し直すため、しばらく画面が答えない
    $("#pane").innerHTML = `<div class="card"><h2>更新</h2><div class="tip warn"><b>起動し直しています…</b>更新の途中で画面がいったん止まります。数分で戻るので、このままお待ちください(自動で確かめ直します)。</div></div>`;
    UPTIMER = setTimeout(() => ATAB === "update" && update(), 5000);
    return;
  }
  const st = u.status || { state: "idle" }, busy = st.state === "running" || st.state === "requested";
  const cmd = "curl -fsSL https://raw.githubusercontent.com/compact-git/patrol-frost-server/main/install.sh | sudo bash";
  $("#pane").innerHTML = `<div class="card">
    <h2>更新</h2>
    <div class="stats">
      <div class="stat"><span>今の版</span><b>v${esc(u.current)}</b></div>
      <div class="stat"><span>公開されている最新の版</span><b>${u.latest ? esc(u.latest) : "—"}</b>${u.newer ? '<span style="color:var(--ok)">新しい版があります</span>' : u.latest ? (vnum(u.latest) < vnum("v" + u.current) ? "<span>今の版のほうが新しい(この版のタグはまだ公開されていません)</span>" : "<span>最新です</span>") : ""}</div>
    </div>
    ${u.latest_error ? `<div class="tip warn">${esc(u.latest_error)}</div>` : ""}
    ${!u.enabled ? `<div class="tip">このサーバーでは、管理者画面からの更新は使えません。
      <ul><li><b>Multi Frost Server に組み込んでいる場合</b>:Multi Frost Server の画面から、まとめて更新してください。</li>
      <li><b>単体で入れている場合</b>:Pi で次のコマンドを 1 回実行してください。更新係が入り、次からはこの画面で更新できるようになります。<div class="mono" style="margin-top:6px;word-break:break-all">${esc(cmd)}</div></li></ul></div>`
    : `${st.state && st.state !== "idle" ? `<div class="tip ${st.state === "failed" ? "ng" : st.state === "done" ? "" : "warn"}"><b>${UPST[st.state] || esc(st.state)}</b>${st.to ? `(v${esc(st.from || "?")} → ${esc(st.to)})` : ""}${st.message && st.state === "failed" ? `:${esc(st.message)}` : ""}${st.finished ? `<span class="muted"> ・ ${fmtTime(st.finished)}</span>` : ""}</div>` : ""}
      <div class="actions">
        <button class="primary" id="upgo" ${busy || !u.newer ? "disabled" : ""}>${u.newer ? `${esc(u.latest)} に更新する` : "最新の版です"}</button>
        <button id="upchk" ${busy ? "disabled" : ""}>最新の版を確かめる</button>
      </div>
      ${u.mode === "multi" ? `<div class="tip"><b>更新のしくみ</b>:この Patrol Frost Server は Multi Frost Server に組み込まれています。ボタンを押すと、Multi Frost Server が GitHub の公式リポジトリから新しい版を取ってきて、Multi の設定のまま入れ替えて起動し直します(ボタンを押さなくても、Multi が 6 時間ごとに確かめて自動で更新します)。` : `<div class="tip"><b>更新のしくみ</b>:ボタンを押すと、Pi の中の「更新係」が GitHub の公式リポジトリから新しい版を取ってきて、入れ替えて起動し直します。`}
      <ul><li>更新中の数分間は、この画面と見回りが止まります。終わると自動で戻ります(見回りは止まっていたあいだに届いたメールから続けます)。</li>
      <li>アカウント・ルール・履歴・学習データと、設定はそのまま残ります。</li>
      <li>失敗したときは、下の「記録」に理由が出ます。</li></ul></div>`}
    ${u.log ? `<details ${st.state === "failed" || busy ? "open" : ""}><summary>前回の更新の記録</summary><pre class="mono" style="white-space:pre-wrap;max-height:320px;overflow:auto;background:var(--inbg);padding:10px;border-radius:10px">${esc(u.log)}</pre></details>` : ""}
    ${u.history.length ? `<h3>これまでの更新</h3><table><tr><th>日時</th><th>版</th><th>結果</th></tr>${u.history.map((h) => `<tr><td>${fmtTime(h.finished || h.started)}</td><td>v${esc(h.from || "?")} → ${esc(h.to || "?")}</td><td>${h.state === "done" ? '<span class="badge ok">成功</span>' : '<span class="badge ng">失敗</span>'} <span class="sub">${esc(h.message || "")}</span></td></tr>`).join("")}</table>` : ""}
  </div>`;
  const go = $("#upgo");
  if (go) go.onclick = async () => {
    if (!confirm(`${u.latest} に更新します。数分間、この画面と見回りが止まります。よろしいですか?`)) return;
    try { await api("/api/admin/update", { tag: u.latest }); toast("更新を受け付けました"); update(); } catch (e) { toast(e.message, true); }
  };
  const chk = $("#upchk");
  if (chk) chk.onclick = () => update(true);
  if (busy) UPTIMER = setTimeout(() => ATAB === "update" && update(), 4000);
}

// ---- AI ----
let AIX = null;
const mb = (n) => (n / 1024 / 1024 / 1024).toFixed(1) + "GB";
async function aiPane() {
  try { AIX = await api("/api/admin/ai"); } catch (e) { $("#pane").innerHTML = `<div class="card"><p class="tip ng">${esc(e.message)}</p></div>`; return; }
  const a = AIX, L = a.local, pl = L.pull || {};
  const memGB = L.mem_mb ? (L.mem_mb / 1024).toFixed(1) : "?";
  const install = a.hint === "multi"
    ? `<div class="tip warn"><b>ローカル AI はまだ入っていません。</b>Multi Frost Server の管理画面の「迷惑メール監視」カードの設定で、<b>「Pi の上の AI」</b>を「使う」にしてください(AI の部品を入れて、この画面に戻ると使えます)。</div>`
    : OV.updater ? `<div class="tip warn"><b>ローカル AI はまだ入っていません。</b>下のボタンで、この Pi に入れられます(数分かかります。そのあいだ見回りと画面が止まります)。<div class="actions"><button id="aiinst" class="primary">ローカル AI を入れる</button></div></div>`
    : `<div class="tip warn"><b>ローカル AI はまだ入っていません。</b>この Pi で次のコマンドを 1 回実行すると入ります。<div class="mono" style="margin-top:6px;word-break:break-all">curl -fsSL https://raw.githubusercontent.com/compact-git/patrol-frost-server/main/install.sh | sudo bash -s -- --ai</div></div>`;
  const modelRows = Object.entries(a.models).map(([k, m]) => {
    const have = L.models.includes(k), short = L.mem_mb && L.mem_mb < m.min_mb;
    return `<label><input type="radio" name="lm" value="${k}" ${a.ai_local_model === k ? "checked" : ""}>${esc(m.label)} <span class="sub">${esc(m.size)}${have ? " ・ 取得済み" : ""}${short ? " ・ この Pi にはメモリが足りません" : ""}</span><small>${esc(m.note)}</small></label>`;
  }).join("");
  const cloud = (k) => {
    const c = a.cloud[k], on = a["ai_" + k], has = a["has_" + k + "_key"];
    return `<div class="card"><h2>${esc(c.name)}(クラウド・無料枠)</h2>
      <label class="switch"><input type="checkbox" id="${k}on" ${on ? "checked" : ""}>この共用のキーを、利用者が使えるようにする</label>
      <p class="muted" style="font-size:13px;margin-top:0">共用のキーは、家族みんなで無料枠を分け合います。自分のキーを入れた人は、そちらを使います(今 ${a.own_keys[k]} 人)。</p>
      <div class="tip warn"><b>プライバシー</b>:利用者が選ぶと、その人のメールの中身(差出人・件名・本文の先頭)が ${esc(c.name)} に送られます。${esc(c.privacy)}利用者は、画面で同意してから使います。</div>
      <label>API キー ${has ? '<span class="badge ok">設定済み</span>' : '<span class="badge warn">未設定</span>'}</label>
      <input type="password" id="${k}key" placeholder="${has ? "変えるときだけ入れる" : "API キーを貼り付け"}" autocomplete="off">
      <p class="muted" style="font-size:13px;margin-top:4px">キーの作り方:<a href="${esc(c.key_url)}" target="_blank" rel="noopener">${esc(c.key_url)}</a> を開き、ログインして「API キーを作成」を押し、出てきた文字列をここに貼り付けます(無料。支払いの登録はしないでください。登録すると無料枠ではなくなります)。キーは暗号化して保存し、画面には出しません。</p>
      <details><summary style="font-size:13px">くわしい設定</summary><label>モデル</label><input type="text" id="${k}model" value="${esc(a["ai_" + k + "_model"])}"><p class="muted" style="font-size:13px">ふつうは変えません(既定 ${esc(c.model)})。</p></details>
      <div class="actions"><button id="${k}save" class="primary">保存</button>${has ? `<button id="${k}test">AI を確かめる</button><button id="${k}clr" class="danger">キーを消す</button>` : ""}</div>
      <div id="${k}res"></div></div>`;
  };
  $("#pane").innerHTML = `<div class="card">
    <h2>AI で迷惑メールを見分ける</h2>
    <p class="lead">今の判定(点数)は、日本語の文面を読めないため、銀行や通販を名乗るフィッシングを見逃しがちです。AI(言語モデル)に文面を読ませて、<b>迷惑メールなら点数を足し、ふつうのメールなら点数を引きます</b>。許可リスト → 拒否リスト → ルール → 点数、の流れはそのままです。</p>
    <div class="tip"><b>選べる AI</b>(利用者が自分の画面で選びます。ここでは、どれを選べるようにするかを決めます)
      <ul><li><b>ローカル AI</b>(この Pi の上で動く AI。利用者の画面では「${esc(a.local_user_name)}」と表示されます):無料で、メールを外に出しません。そのかわり遅く(Pi 5 で 1 通 20〜60 秒)、使っているあいだメモリを 2〜4GB 使います。</li>
      <li><b>クラウドの AI(Gemini・Groq の無料枠)</b>:速くて賢いが、メールの中身が外の会社に送られます。利用者ごとの同意が要ります。</li></ul>
      今使っている人:ローカル AI ${a.users.local} 人・Gemini ${a.users.gemini} 人・Groq ${a.users.groq} 人 ・ 要約 ${a.summary_users} 人</div>
  </div>
  <div class="card">
    <h2>ローカル AI(この Pi の上で動く AI) ${L.running ? '<span class="badge ok">動作中</span>' : '<span class="badge warn">入っていません</span>'}</h2>
    <p class="muted" style="font-size:13px;margin-top:0">利用者の画面では「${esc(a.local_user_name)}」と表示されます(利用者には Pi のことがわからなくても選べるように)。どちらも、この Pi の上で動く同じ AI です。</p>
    ${L.running ? `<p class="lead">Ollama ${esc(L.version)} ・ この Pi のメモリ ${memGB}GB</p>
      <label class="switch"><input type="checkbox" id="lon" ${a.ai_local ? "checked" : ""}>利用者が選べるようにする</label>
      <h3>モデル</h3><div class="choice">${modelRows}</div>
      ${pl.state === "running" ? `<div class="tip warn"><b>${esc(pl.model)} を取得しています</b> ${pl.total ? `${mb(pl.done)} / ${mb(pl.total)}(${Math.floor(pl.done / pl.total * 100)}%)` : ""}</div>`
        : pl.state === "failed" ? `<div class="tip ng">取得に失敗しました:${esc(pl.error)}</div>` : ""}
      ${L.ready ? '<div class="tip">選んだモデルは取得済みです。</div>' : '<div class="tip warn">選んだモデルがまだありません。「モデルを取得」を押してください(インターネットから数 GB を取ります)。</div>'}
      <div class="actions"><button class="primary" id="lsave">保存</button><button id="lpull" ${pl.state === "running" ? "disabled" : ""}>モデルを取得</button>${L.ready ? '<button id="ltest">AI を確かめる</button>' : ""}</div>
      <div id="localres"></div>
      <p class="muted" style="font-size:13px">モデルはどれも Apache-2.0 ライセンスです(Qwen3.5、Alibaba Cloud)。使っていないときはメモリから外れます(最後に使ってから 10 分)。</p>`
    : install}
  </div>
  ${cloud("gemini")}${cloud("groq")}
  <div class="card"><h2>共通の設定</h2>
    <label class="switch"><input type="checkbox" id="ukeys" ${a.ai_user_keys ? "checked" : ""}>利用者が、自分の API キー(Gemini・Groq)を使えるようにする</label>
    <p class="muted" style="font-size:13px;margin-top:0">ON にすると、利用者が個人用画面の「AI」で自分のキーを入れられます(共用のキーが無くても使えます)。キーは暗号化して保存し、管理者にも見えません。メールの中身を送ることへの同意は、どちらのキーでも本人がします。</p>
    <div class="row"><div><label>クラウドに送る通数の上限(1 人 1 日)</label><input type="number" id="daily" value="${a.ai_cloud_daily}" min="10" max="5000"></div>
    <div><label>要約を作る時刻(カンマで区切る)</label><input type="text" id="stimes" value="${esc(a.ai_summary_times)}" placeholder="7:00,18:00"></div></div>
    <p class="muted" style="font-size:13px">無料枠は 1 日あたりの回数に上限があります。上限を超えた分は、AI を使わずに点数だけで判定します。</p>
    <div class="actions"><button class="primary" id="csave">保存</button></div></div>`;
  const save = async (body, msg = "保存しました") => { try { AIX = await api("/api/admin/ai", body); toast(msg); aiPane(); } catch (e) { toast(e.message, true); } };
  const test = async (mode, out) => {
    $(out).innerHTML = '<p class="muted">確かめています…(ローカル AI は 1 分ほどかかることがあります)</p>';
    try {
      const r = (await api("/api/admin/ai/test", { mode })).result;
      $(out).innerHTML = `<div class="tip ${r.verdict === "spam" ? "" : "warn"}"><b>見本のフィッシングメールを判定させました</b>:${r.verdict === "spam" ? "迷惑メール" : "ふつうのメール"}(自信 ${r.confidence}%)・${esc(r.reason)} ・ ${r.sec} 秒${r.verdict === "spam" ? "" : "<br>見本を見抜けませんでした。モデルを大きくするか、ほかの AI も試してください。"}</div>`;
    } catch (e) { $(out).innerHTML = `<div class="tip ng">${esc(e.message)}</div>`; }
  };
  const ins = $("#aiinst");
  if (ins) ins.onclick = async () => {
    if (!confirm("この Pi にローカル AI(Ollama)を入れます。数分間、見回りと画面が止まります。よろしいですか?")) return;
    try { await api("/api/admin/update", { tag: "v" + OV.version, ai: true }); toast("受け付けました。「更新」タブで進み具合が見られます"); ATAB = "update"; render(); } catch (e) { toast(e.message, true); }
  };
  if (L.running) {
    $("#lsave").onclick = () => save({ ai_local: $("#lon").checked, ai_local_model: $("input[name=lm]:checked").value });
    $("#lpull").onclick = async () => {
      const m = $("input[name=lm]:checked").value;
      try { await api("/api/admin/ai", { ai_local_model: m }); await api("/api/admin/ai/pull", { model: m }); toast("取得を始めました"); aiPane(); } catch (e) { toast(e.message, true); }
    };
    const lt = $("#ltest"); if (lt) lt.onclick = () => test("local", "#localres");
    if (pl.state === "running") UPTIMER = setTimeout(() => ATAB === "ai" && aiPane(), 3000);
  }
  for (const k of ["gemini", "groq"]) {
    $(`#${k}save`).onclick = () => save({ ["ai_" + k]: $(`#${k}on`).checked, ["ai_" + k + "_key"]: $(`#${k}key`).value, ["ai_" + k + "_model"]: $(`#${k}model`).value });
    const t = $(`#${k}test`); if (t) t.onclick = () => test(k, `#${k}res`);
    const c = $(`#${k}clr`); if (c) c.onclick = () => confirm("API キーを消しますか?このサービスを選んでいる利用者は、AI を使わない判定に戻ります。") && save({ ["ai_" + k + "_key_clear"]: true, ["ai_" + k]: false }, "キーを消しました");
  }
  $("#csave").onclick = () => save({ ai_cloud_daily: +$("#daily").value, ai_summary_times: $("#stimes").value, ai_user_keys: $("#ukeys").checked });
}

function about() {
  $("#pane").innerHTML = `<div class="card">
    <h2>Patrol Frost Server について</h2>
    <p class="lead">版 ${esc(OV.version)}。メールボックスを見回って迷惑メールを片付ける、常設サーバー向けの部品です。単体でも、Multi Frost Server に組み込んでも使えます。</p>
    <div class="tip"><b>対応しているメール</b>:IMAP または POP でログインできるメール(レンタルサーバー・プロバイダー・会社のメールなど)と、Gmail(アプリパスワード)。Microsoft のアカウント(Outlook.com・Hotmail・Live・Microsoft 365)には対応していません。</div>
    <div class="tip"><b>保存しているもの</b>:メールアドレス、メールサーバーの情報、パスワード(見回り用に暗号化したものと、本人確認用のハッシュ)、ルールと許可・拒否リスト、履歴(差出人・件名・点数・動作。本文は保存しません)、学習データ(判定エンジンの中)。暗号化の鍵はサーバーのデータフォルダの <span class="mono">secret.key</span> です。バックアップするときは、データフォルダごと保存してください。</div>
    <div class="actions"><button id="lic">ライセンスを見る</button></div>
  </div>`;
  $("#lic").onclick = showLicenses;
}

boot();
