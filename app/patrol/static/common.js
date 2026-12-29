// Patrol Frost Server — 共通(API・表示の小物・ライセンス)。Copyright (c) compact
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-PFS": "1" }, body: JSON.stringify(body) };
  let r;
  try { r = await fetch(path, opt); } catch (e) { throw Object.assign(new Error("サーバーにつながりません。しばらく待ってから開き直してください(続くときは管理者に知らせてください)。"), { status: 0 }); }
  let j = {};
  try { j = await r.json(); } catch (e) { /* 空 */ }
  if (!r.ok) throw Object.assign(new Error(j.error || `エラー(${r.status})`), { status: r.status, data: j });
  return j;
}

let toastTimer = 0;
function toast(msg, ng = false) {
  let t = $("#toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; document.body.appendChild(t); }
  t.className = "toast" + (ng ? " ng" : "");
  t.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.remove(), ng ? 7000 : 3500);
}

function fmtTime(ts) {
  if (!ts) return "まだ";
  const d = new Date(ts * 1000), now = new Date();
  const p = (n) => String(n).padStart(2, "0");
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return `今日 ${hm}`;
  return `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}
function ago(ts) {
  if (!ts) return "まだ";
  const s = Math.round(Date.now() / 1000 - ts);
  if (s < 0) return `あと ${Math.ceil(-s / 60)} 分`;
  if (s < 60) return "さっき";
  if (s < 3600) return `${Math.floor(s / 60)} 分前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 時間前`;
  return fmtTime(ts);
}

const LOGO = `<svg viewBox="0 0 64 64" aria-hidden="true"><defs><linearGradient id="lg" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="#b6e8ff"/><stop offset="1" stop-color="#3fa9e0"/></linearGradient></defs>
<path d="M32 4 54 12v18c0 15-9.5 25.5-22 30C19.5 55.5 10 45 10 30V12z" fill="url(#lg)" opacity=".95"/>
<g stroke="#04131d" stroke-width="3" stroke-linecap="round" fill="none"><path d="M32 17v28M20 24l24 14M44 24 20 38"/>
<path d="M28 18l4 4 4-4M28 44l4-4 4 4"/></g></svg>`;

async function showLicenses() {
  let d = $("#licdlg");
  if (!d) {
    d = document.createElement("dialog");
    d.id = "licdlg";
    document.body.appendChild(d);
  }
  let data;
  try { data = await (await fetch("/static/licenses.json")).json(); } catch (e) { data = { items: [] }; }
  d.innerHTML = `<h2>ライセンス</h2>
  <p class="lead">${esc(data.intro || "")}</p>
  <table class="lic"><tr><th>ソフトウェア・サービス</th><th>使いみち</th><th>ライセンス</th></tr>
  ${data.items.map((i) => `<tr><td><b>${esc(i.name)}</b><div class="sub">${esc(i.copyright || "")}</div></td><td>${esc(i.use)}</td><td>${esc(i.license)}${i.url ? `<div class="sub">${esc(i.url)}</div>` : ""}</td></tr>`).join("")}
  </table>
  ${(data.notes || []).map((n) => `<p class="tip">${esc(n)}</p>`).join("")}
  <details><summary>Patrol Frost Server のライセンス全文(MIT)</summary><pre class="mono" style="white-space:pre-wrap">${esc(data.mit || "")}</pre></details>
  <div class="actions"><button class="primary" id="licclose">閉じる</button></div>`;
  $("#licclose", d).onclick = () => d.close();
  d.showModal();
}

function footer(version) {
  const f = document.createElement("footer");
  f.innerHTML = `<span>Patrol Frost Server v${esc(version)}</span><span>Copyright (c) compact</span><button type="button" id="licbtn">ライセンス</button>`;
  document.body.appendChild(f);
  $("#licbtn").onclick = showLicenses;
}
