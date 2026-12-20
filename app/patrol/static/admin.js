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

const ATABS = [["overview", "状況"], ["users", "登録アカウント"], ["settings", "設定"], ["update", "更新"], ["about", "このソフトについて"]];
let UPTIMER = 0;
function render() {
  $("#app").innerHTML = `<div class="tabs">${ATABS.map(([k, n]) => `<button data-t="${k}" class="${ATAB === k ? "on" : ""}">${n}</button>`).join("")}</div><div id="pane"></div>`;
  $$(".tabs button").forEach((b) => (b.onclick = () => { ATAB = b.dataset.t; render(); }));
  clearTimeout(UPTIMER);
  ({ overview, users, settings, update, about })[ATAB]();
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
    <div class="actions"><button id="rl">表示を更新</button></div>
  </div>
  <div class="card">
    <h2>このサーバーのしくみ</h2>
    <p class="lead">利用者が個人用画面(このサーバーの <span class="mono">/</span>)で、自分のメールアドレスとパスワードを登録します。サーバーはそのメールボックスに IMAP または POP でログインして、新しく届いたメールを見回り、利用者が決めたルールと迷惑メールの判定に従って、印を付ける・移す・削除するなどを行います。</p>
    <div class="tip"><b>外への公開について</b>:個人用画面は、メールのパスワードを受け取る画面です。インターネットに公開するときは、必ず https(Cloudflare Tunnel など)を通してください。家の中や VPN だけで使うなら、公開は要りません。</div>
    <div class="tip"><b>使うポート</b>:画面の <span class="mono">8585</span> 番(TCP)だけです。判定エンジンの部品(rspamd・DNS・学習データ)は Docker の内部だけで動き、Pi のポートは使いません(Pi-hole の 53 番などとはぶつかりません)。</div>
  </div>`;
  $("#rl").onclick = load;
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
      <div class="tip"><b>更新のしくみ</b>:ボタンを押すと、Pi の中の「更新係」が GitHub の公式リポジトリから新しい版を取ってきて、入れ替えて起動し直します。
      <ul><li>更新中の数分間は、この画面と見回りが止まります。終わると自動で戻ります(見回りは止まっていたあいだに届いたメールから続けます)。</li>
      <li>アカウント・ルール・履歴・学習データと、設定(.env)はそのまま残ります。</li>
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
