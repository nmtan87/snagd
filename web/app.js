/* Snagd — installable web app. No framework: hash routes, fetch, a few templates. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SITES = { ebay: "eBay", vinted: "Vinted", depop: "Depop" };
const SIZES = ["XS", "S", "M", "L", "XL", "XXL"];
const CUR = { GBP: "£", USD: "$", EUR: "€", DKK: "kr ", SEK: "kr " };
const COUNTRY_NAMES = { GB: "United Kingdom", US: "United States", IE: "Ireland", FR: "France", DE: "Germany",
  NL: "Netherlands", BE: "Belgium", IT: "Italy", ES: "Spain", AT: "Austria", DK: "Denmark", SE: "Sweden" };
const sym = () => (me && me.symbol) || "£";
function guessCountry() {
  const tz = (Intl.DateTimeFormat().resolvedOptions().timeZone || "");
  const byTz = { "Europe/London": "GB", "Europe/Dublin": "IE", "Europe/Paris": "FR", "Europe/Berlin": "DE",
    "Europe/Amsterdam": "NL", "Europe/Brussels": "BE", "Europe/Rome": "IT", "Europe/Madrid": "ES",
    "Europe/Vienna": "AT", "Europe/Copenhagen": "DK", "Europe/Stockholm": "SE" };
  if (byTz[tz]) return byTz[tz];
  if (tz.startsWith("America/")) return "US";
  const region = ((navigator.language || "").split("-")[1] || "").toUpperCase();
  return COUNTRY_NAMES[region] ? region : "GB";
}
const countryOptions = sel => Object.entries(COUNTRY_NAMES)
  .map(([k, v]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${v}</option>`).join("");
let me = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    credentials: "same-origin",
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !opts.allow401) { me = null; go("#/welcome"); throw new Error(data.error || "Log in first."); }
  if (!res.ok) throw Object.assign(new Error(data.error || `Something went wrong (code ${res.status}).`), { status: res.status });
  return data;
}

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 2800);
}
const go = h => (location.hash === h ? route() : (location.hash = h));
const ago = ts => {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now"; if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`; return `${Math.floor(s / 86400)}d ago`;
};
const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent);
const standalone = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone;

/* ---------------- welcome / auth ---------------- */

function renderWelcome(mode = "signup") {
  $("#tabs").hidden = true; $("#top-right").textContent = "";
  view.innerHTML = `
    <section class="hero">
      <h1>Your grail lists. You know first.</h1>
      <p class="lede">Snagd watches Vinted, eBay and Depop for the exact piece you're hunting, by brand, size and price, and pings your phone the moment it goes live.</p>
    </section>
    <ul class="points">
      <li><b>01</b><span>Tell it the piece: Retro-X, size M, under 90.</span></li>
      <li><b>02</b><span>It checks all three sites around the clock.</span></li>
      <li><b>03</b><span>New match → a push to your phone, before it's gone.</span></li>
    </ul>
    <div class="seg" role="tablist">
      <button data-m="signup" class="${mode === "signup" ? "on" : ""}">Create account</button>
      <button data-m="login" class="${mode === "login" ? "on" : ""}">Log in</button>
    </div>
    <form id="auth" novalidate>
      <label class="f" for="em">Email</label>
      <input class="input" id="em" type="email" autocomplete="email" inputmode="email" required>
      <label class="f" for="pw">Password <small>${mode === "signup" ? "· 8+ characters" : ""}</small></label>
      <input class="input" id="pw" type="password" autocomplete="${mode === "signup" ? "new-password" : "current-password"}" minlength="8" required>
      ${mode === "signup" ? `<label class="f" for="ct">Country <small>· Snagd searches your local Vinted, eBay and Depop</small></label>
      <select class="input" id="ct">${countryOptions(guessCountry())}</select>` : ""}
      <div class="err" id="err"></div>
      <button class="btn primary block" type="submit">${mode === "signup" ? "Start hunting, it's free" : "Log in"}</button>
      ${mode === "login" ? `<p class="small" style="text-align:center"><a href="#/forgot">Forgot your password?</a></p>` : ""}
      ${mode === "signup" ? `<p class="small muted" style="text-align:center">Free to start. No card needed. <a href="/privacy.html">How we use your data</a></p>` : ""}
    </form>`;
  view.querySelectorAll(".seg button").forEach(b => (b.onclick = () => renderWelcome(b.dataset.m)));
  $("#auth").onsubmit = async e => {
    e.preventDefault();
    const btn = e.submitter; btn.disabled = true; $("#err").textContent = "";
    try {
      await api(`/api/${mode}`, { method: "POST", body: { email: $("#em").value, password: $("#pw").value, country: $("#ct") ? $("#ct").value : undefined } });
      me = await api("/api/me");
      go(mode === "signup" ? "#/hunt/new" : "#/hunts");
    } catch (err) { $("#err").textContent = err.message; btn.disabled = false; }
  };
}

function renderForgot() {
  $("#tabs").hidden = true;
  view.innerHTML = `
    <a href="#/welcome" class="small" style="text-decoration:none">← Log in</a>
    <h1>Reset your password</h1>
    <p class="lede">Enter your email and we'll send you a link.</p>
    <form id="fg" novalidate>
      <label class="f" for="fem">Email</label>
      <input class="input" id="fem" type="email" autocomplete="email" inputmode="email">
      <div class="err" id="err"></div>
      <button class="btn primary block" type="submit">Send reset link</button>
    </form>`;
  $("#fg").onsubmit = async e => {
    e.preventDefault();
    try {
      await api("/api/password/forgot", { method: "POST", body: { email: $("#fem").value }, allow401: true });
      view.innerHTML = `<h1>Check your email</h1><p class="lede">If that address has a Snagd account, a reset link is on its way. It works for an hour.</p><a class="btn ghost block" href="#/welcome">Back to log in</a>`;
    } catch (err) { $("#err").textContent = err.message; }
  };
}

function renderReset(token) {
  $("#tabs").hidden = true;
  view.innerHTML = `
    <h1>Choose a new password</h1>
    <form id="rs" novalidate>
      <label class="f" for="npw">New password <small>· 8+ characters</small></label>
      <input class="input" id="npw" type="password" autocomplete="new-password" minlength="8">
      <div class="err" id="err"></div>
      <button class="btn primary block" type="submit">Save and log in</button>
    </form>`;
  $("#rs").onsubmit = async e => {
    e.preventDefault();
    try {
      await api("/api/password/reset", { method: "POST", body: { token, password: $("#npw").value }, allow401: true });
      me = await api("/api/me"); toast("Password changed"); go("#/hunts");
    } catch (err) { $("#err").innerHTML = esc(err.message) + ' <a href="#/forgot">Send a new link</a>'; }
  };
}

/* ---------------- hunts ---------------- */

function huntMeta(h) {
  const bits = [`<span class="tag">${h.min_price ? `${sym()}${Math.round(h.min_price)}–` : "≤ "}${sym()}${Math.round(h.max_price)}</span>`];
  if (h.sizes.length) bits.push(`<span class="tag">${esc(h.sizes.join(" · "))}</span>`);
  h.sites.forEach(s => bits.push(`<span class="tag site">${SITES[s] || esc(s)}</span>`));
  if (h.alerts) bits.push(`<span class="tag">${h.alerts} found</span>`);
  if (h.state === "found") bits.push(`<span class="tag" style="background:#e5f2ea;color:#2f6b4f">Snagged ✓</span>`);
  else if (h.state === "expired") bits.push(`<span class="tag" style="background:#f6e7e3;color:#a23b2a">Ended</span>`);
  else if (h.active && h.expires_at) {
    const d = Math.max(0, Math.ceil((h.expires_at - Date.now() / 1000) / 86400));
    bits.push(`<span class="tag">${d <= 2 ? "⏳ " : ""}${d} day${d === 1 ? "" : "s"} left</span>`);
  }
  return bits.join("");
}

function planBanner() {
  if (!me || me.plan === "founding" || me.active_hunts < me.hunt_limit - 1) return "";
  return `<div class="card tint banner" style="margin-top:14px">
    <div><b>Free plan · ${me.active_hunts} of ${me.hunt_limit} hunts</b><span class="small muted">Founding members run up to 10.</span></div>
    <a class="btn primary" href="#/settings">Upgrade</a></div>`;
}

async function renderHunts() {
  const hunts = await api("/api/hunts");
  me = await api("/api/me");
  const pushOff = !me.devices;
  view.innerHTML = `
    <h1>Your hunts</h1>
    <p class="lede">${hunts.length ? `Snagd checks these every few minutes. Each hunt runs for ${me.hunt_days || 14} days; extend it any time.` : "Nothing on the list yet."}</p>
    ${pushOff && hunts.length ? `<a class="card tint banner" href="#/settings" style="text-decoration:none;color:inherit;margin-bottom:12px">
       <div><b>Turn on alerts</b><span class="small muted">You won't hear about matches until you do.</span></div><span>→</span></a>` : ""}
    <div class="stack">${hunts.map(h => `
      <div class="card hunt ${h.active ? "" : "off"}">
        <a class="body" href="#/hunt/${h.id}" style="text-decoration:none;color:inherit">
          <div class="name">${esc(h.name)}</div>
          <div class="small muted">“${esc(h.query)}”</div>
          <div class="meta">${huntMeta(h)}</div>
        </a>
        ${h.state === "expired" || h.state === "found" || (h.active && h.expires_at && h.expires_at - Date.now() / 1000 < 3 * 86400)
          ? `<button class="btn ghost" data-extend="${h.id}" style="min-height:38px;padding:8px 12px;font-size:14px">${h.state === "on" ? `+${me.hunt_days || 14} days` : "Restart"}</button>`
          : `<label class="switch" aria-label="Hunt on/off"><input type="checkbox" data-id="${h.id}" ${h.active ? "checked" : ""}><i></i></label>`}
      </div>`).join("")}
    </div>
    ${hunts.length ? planBanner() : `<div class="empty"><div class="big">🎯</div>What's the one you can't find?</div>`}
    <a class="btn primary fab" href="#/hunt/new">＋ New hunt</a>`;
  view.querySelectorAll("[data-extend]").forEach(b => (b.onclick = async () => {
    try { await api(`/api/hunts/${b.dataset.extend}/extend`, { method: "POST" }); toast(`Hunting for another ${me.hunt_days || 14} days 🎯`); renderHunts(); }
    catch (e) { toast(e.message); }
  }));
  view.querySelectorAll(".switch input").forEach(cb => (cb.onchange = async () => {
    const h = hunts.find(x => x.id == cb.dataset.id);
    try { await api(`/api/hunts/${h.id}`, { method: "PUT", body: { ...h, active: cb.checked } }); renderHunts(); }
    catch (e) { cb.checked = !cb.checked; toast(e.message); }
  }));
}

const splitWords = v => v.split(",").map(s => s.trim()).filter(Boolean);

async function renderHuntForm(id) {
  let h = { name: "", query: "", must: [], exclude: [], sizes: [], max_price: "", sites: ["ebay", "vinted", "depop"], colors: [], active: true };
  if (id) h = (await api("/api/hunts")).find(x => x.id == id) || h;
  const custom = h.sizes.filter(s => !SIZES.includes(s.toUpperCase()));
  view.innerHTML = `
    <a href="#/hunts" class="small" style="text-decoration:none">← Hunts</a>
    <h1>${id ? "Edit hunt" : "New hunt"}</h1>
    <p class="lede">Be specific. The tighter the hunt, the fewer false alarms.</p>
    <form id="hf" novalidate>
      <label class="f" for="q">What are you hunting? <small>· brand + item, nothing else</small></label>
      <input class="input" id="q" placeholder="patagonia gilet" value="${esc(h.query)}" required autocapitalize="none">
      <div class="small muted" style="margin-top:6px">Size and colour go below. Snagd also searches the other words sellers use (gilet → vest, bodywarmer).</div>
      <div style="display:flex;gap:10px">
        <div style="flex:1"><label class="f" for="mn">Min price <small>· optional</small></label>
          <div class="price"><span>${sym()}</span><input class="input" id="mn" type="number" inputmode="decimal" min="0" placeholder="0" value="${esc(h.min_price ?? "")}"></div></div>
        <div style="flex:1"><label class="f" for="mp">Max price</label>
          <div class="price"><span>${sym()}</span><input class="input" id="mp" type="number" inputmode="decimal" min="1" placeholder="90" value="${esc(h.max_price)}"></div></div>
      </div>
      <div class="small muted" style="margin-top:6px">A minimum filters out most fakes. Set it a little under the usual secondhand price.</div>
      <label class="f">Size <small>· leave blank for any</small></label>
      <div class="chips" id="sz">${SIZES.map(s => `<button type="button" class="chip ${h.sizes.map(x => x.toUpperCase()).includes(s) ? "on" : ""}" data-s="${s}">${s}</button>`).join("")}</div>
      <input class="input" id="szx" style="margin-top:8px" placeholder="Other sizes, e.g. 38, 40, W32" value="${esc(custom.join(", "))}">
      <label class="f" for="co">Colour <small>· optional, flagged in the alert, never filtered out</small></label>
      <input class="input" id="co" placeholder="navy" value="${esc((h.colors || []).join(", "))}">
      <label class="f">Where</label>
      <div class="chips" id="st">${Object.entries(SITES).filter(([k]) => !me.country_sites || me.country_sites.includes(k)).map(([k, v]) => `<button type="button" class="chip ${h.sites.includes(k) ? "on" : ""}" data-s="${k}">${v}</button>`).join("")}</div>
      <details ${h.must.length || h.exclude.length || id ? "open" : ""} style="margin-top:18px">
        <summary class="small" style="font-weight:600;cursor:pointer">Fine-tune matching</summary>
        <label class="f" for="mu">Title must include <small>· comma separated</small></label>
        <input class="input" id="mu" placeholder="patagonia, retro" value="${esc(h.must.join(", "))}">
        <label class="f" for="ex">Ignore listings with <small>· comma separated</small></label>
        <input class="input" id="ex" placeholder="kids, womens, damaged" value="${esc(h.exclude.join(", "))}">
        <label class="f" for="nm">Name <small>· what alerts call it</small></label>
        <input class="input" id="nm" placeholder="Retro-X fleece" value="${esc(h.name)}">
      </details>
      <div class="err" id="err"></div>
      <button class="btn primary block" type="submit">${id ? "Save" : "Start the hunt"}</button>
      ${id ? `<button class="btn danger block" type="button" id="del" style="margin-top:10px">Delete hunt</button>` : ""}
    </form>`;
  view.querySelectorAll(".chip").forEach(c => (c.onclick = () => c.classList.toggle("on")));
  if (id) $("#del").onclick = async () => {
    if (!confirm("Delete this hunt?")) return;
    await api(`/api/hunts/${id}`, { method: "DELETE" }); toast("Hunt deleted"); go("#/hunts");
  };
  $("#hf").onsubmit = async e => {
    e.preventDefault();
    const query = $("#q").value.trim();
    const sizes = [...view.querySelectorAll("#sz .chip.on")].map(c => c.dataset.s).concat(splitWords($("#szx").value));
    const must = splitWords($("#mu").value);
    const body = {
      query, name: $("#nm").value.trim() || query.replace(/\b\w/g, c => c.toUpperCase()),
      max_price: parseFloat($("#mp").value),
      min_price: $("#mn").value ? parseFloat($("#mn").value) : null,
      sizes, must: must.length ? must : query.split(/\s+/).filter(w => w.length > 1).slice(0, 1),
      exclude: splitWords($("#ex").value),
      colors: splitWords($("#co").value),
      sites: [...view.querySelectorAll("#st .chip.on")].map(c => c.dataset.s),
      active: h.active,
    };
    if (!query) return ($("#err").textContent = "Tell Snagd what you're hunting.");
    if (!(body.max_price > 0)) return ($("#err").textContent = "Set a max price.");
    if (body.min_price != null && body.min_price >= body.max_price) return ($("#err").textContent = "Min price must be below max price.");
    if (!body.sites.length) return ($("#err").textContent = "Pick at least one site.");
    try {
      await api(id ? `/api/hunts/${id}` : "/api/hunts", { method: id ? "PUT" : "POST", body });
      toast(id ? "Saved" : "On the hunt 🎯");
      me = await api("/api/me");
      go(!id && !me.devices ? "#/settings" : "#/hunts");
    } catch (err) {
      $("#err").innerHTML = esc(err.message) + (err.status === 402 ? ` <a href="#/settings">Upgrade →</a>` : "");
    }
  };
}

/* ---------------- alerts ---------------- */

async function renderAlerts() {
  const alerts = await api("/api/alerts");
  setTimeout(() => view.querySelectorAll("[data-got]").forEach(b => (b.onclick = async e => {
    e.preventDefault(); e.stopPropagation();
    try { await api(`/api/hunts/${b.dataset.got}/found`, { method: "POST" }); toast("Nice snag 🎯 Hunt stopped."); renderAlerts(); }
    catch (err) { toast(err.message); }
  })), 0);
  localStorageSafe("seen", alerts[0]?.ts || 0); updateBadge(0);
  view.innerHTML = `
    <h1>Alerts</h1>
    <p class="lede">Everything Snagd has found for you, newest first.</p>
    <div class="stack">${alerts.map(a => `
      <a class="card alert" href="${esc(a.url)}" target="_blank" rel="noopener">
        ${a.image ? `<img src="${esc(a.image)}" alt="" loading="lazy">` : `<div class="ph"></div>`}
        <div style="min-width:0;flex:1">
          <div class="t">${esc(a.title)}</div>
          <div style="display:flex;gap:8px;align-items:center;margin-top:4px">
            <span class="p">${CUR[a.currency] || sym()}${Math.round(a.price)}</span>
            <span class="tag site">${SITES[a.site] || esc(a.site)}</span>${a.size ? `<span class="tag">${esc(a.size)}</span>` : ""}${a.initial ? `<span class="tag">Already live</span>` : ""}
          </div>
          ${a.comp ? `<div class="h">${esc(a.comp)}</div>` : ""}
          <div class="h">${esc(a.hunt_name)} · ${ago(a.ts)}</div>
          ${a.hunt_id ? `<button class="linkbtn small" data-got="${a.hunt_id}" style="padding:6px 0 0">Got it? Stop this hunt</button>` : ""}
        </div>
      </a>`).join("")}
    </div>
    ${alerts.length ? "" : `<div class="empty"><div class="big">🔔</div>No matches yet. Anything already listed shows up here first; after that, Snagd pings your phone the moment a new one lists.</div>`}`;
}

function localStorageSafe(k, v) {
  try { if (v === undefined) return localStorage.getItem("snagd." + k); localStorage.setItem("snagd." + k, v); } catch { return null; }
}
function updateBadge(n) { const b = $("#badge"); b.hidden = !n; b.textContent = n > 9 ? "9+" : n; }
async function refreshBadge() {
  try {
    const a = await api("/api/alerts?limit=20", { allow401: true });
    const seen = parseFloat(localStorageSafe("seen") || 0);
    updateBadge(a.filter(x => x.ts > seen).length);
  } catch {}
}

/* ---------------- settings / push / billing ---------------- */

function b64ToU8(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map(c => c.charCodeAt(0)));
}

async function enablePush() {
  if (!me.vapid_public_key) throw new Error("Push isn't configured on the server yet.");
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) throw new Error("This browser can't do push alerts.");
  const perm = await Notification.requestPermission();
  if (perm !== "granted") throw new Error("Notifications are blocked. Allow them in your phone's settings for Snagd.");
  const reg = await navigator.serviceWorker.ready;
  const sub = (await reg.pushManager.getSubscription()) ||
    (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToU8(me.vapid_public_key) }));
  await api("/api/push/subscribe", { method: "POST", body: sub.toJSON() });
}

async function renderSettings() {
  me = await api("/api/me");
  const needsHomeScreen = isIOS() && !standalone();
  const founding = me.plan === "founding";
  view.innerHTML = `
    <h1>Account</h1>
    <p class="lede">${esc(me.email)}</p>

    <h2>Alerts on this phone</h2>
    <div class="card">
      ${needsHomeScreen ? `
        <b>One step first on iPhone</b>
        <p class="small muted" style="margin:6px 0 0">Apple only allows alerts from apps on your home screen:</p>
        <ol class="steps small"><li>Tap the <b>Share</b> button in Safari</li><li>Choose <b>Add to Home Screen</b></li><li>Open Snagd from your home screen and come back here</li></ol>`
      : `
        <div class="banner"><div><b>${me.devices ? "Alerts are on" : "Alerts are off"}</b>
          <span class="small muted">${me.devices ? `${me.devices} device${me.devices > 1 ? "s" : ""} will get pinged.` : "Turn on to get pinged the moment a match lists."}</span></div></div>
        <div style="display:flex;gap:10px;margin-top:12px">
          <button class="btn primary" id="pushon" style="flex:1">${me.devices ? "Add this device" : "Turn on alerts"}</button>
          ${me.devices ? `<button class="btn ghost" id="pushtest">Test</button>` : ""}
        </div>`}
    </div>

    <h2>Country</h2>
    <div class="card">
      <select class="input" id="ctry">${countryOptions(me.country)}</select>
      <p class="small muted" style="margin:8px 0 0">Hunts search ${esc(me.country_name)}'s ${me.country_sites.map(x => SITES[x]).join(", ")}, in ${esc(me.currency)}.</p>
    </div>

    <h2>Plan</h2>
    <div class="card">
      ${founding ? `<b>Founding member</b><p class="small muted" style="margin:4px 0 0">Up to ${me.hunt_limit} hunts at once. Thanks for backing Snagd early.</p>`
      : `<b>Free · ${me.hunt_limit} hunts</b>
        <p class="small muted" style="margin:4px 0 12px">Founding members run up to 10 hunts, locked in at the founding price for life. Cancel any time.</p>
        ${me.checkout_url ? `<a class="btn primary block" href="${esc(me.checkout_url)}">Become a founding member</a>`
          : `<button class="btn primary block" disabled>Founding membership opens soon</button>`}`}
    </div>

    <h2>&nbsp;</h2>
    <button class="btn ghost block" id="out">Log out</button>
    <p class="small" style="text-align:center;margin-top:18px"><a href="/privacy.html">Privacy</a> · <button class="linkbtn small" id="delopen" style="color:var(--bad)">Delete account</button></p>
    <div class="card" id="delbox" hidden style="margin-top:8px;border-color:#ead2cd">
      <b>Delete your account?</b>
      <p class="small muted" style="margin:4px 0 10px">This removes your email, hunts, alerts and devices for good.${me.plan === "founding" ? " Cancel your subscription in the Stripe receipt email too." : ""}</p>
      <input class="input" id="delpw" type="password" placeholder="Your password to confirm" autocomplete="current-password">
      <div class="err" id="delerr"></div>
      <button class="btn danger block" id="delgo">Delete everything</button>
    </div>`;
  const on = $("#pushon");
  if (on) on.onclick = async () => {
    on.disabled = true;
    try { await enablePush(); toast("Alerts on 🎯"); renderSettings(); }
    catch (e) { toast(e.message); on.disabled = false; }
  };
  const t = $("#pushtest");
  if (t) t.onclick = async () => { const r = await api("/api/push/test", { method: "POST" }); toast(r.sent ? "Test sent, check your phone" : "Nothing sent: turn alerts on again"); };
  $("#delopen").onclick = () => { $("#delbox").hidden = false; $("#delpw").focus(); };
  $("#delgo").onclick = async () => {
    $("#delerr").textContent = "";
    try {
      await api("/api/account/delete", { method: "POST", body: { password: $("#delpw").value } });
      me = null; toast("Account deleted"); go("#/welcome");
    } catch (e) { $("#delerr").textContent = e.message; }
  };
  $("#ctry").onchange = async e => {
    try {
      await api("/api/account", { method: "PUT", body: { country: e.target.value } });
      toast(`Now hunting in ${COUNTRY_NAMES[e.target.value]}`); renderSettings();
    } catch (err) { toast(err.message); }
  };
  $("#out").onclick = async () => { await api("/api/logout", { method: "POST" }); me = null; go("#/welcome"); };
}

/* ---------------- router ---------------- */

async function route() {
  const h = location.hash || "#/hunts";
  if (h === "#/forgot") return renderForgot();
  if (h.startsWith("#/reset/")) return renderReset(h.slice(8));
  if (!me && h !== "#/welcome") {
    try { me = await api("/api/me", { allow401: true }); } catch { return renderWelcome(); }
  }
  if (h === "#/welcome") return me ? go("#/hunts") : renderWelcome();
  $("#tabs").hidden = false;
  const tab = h.startsWith("#/alerts") ? "alerts" : h.startsWith("#/settings") ? "settings" : "hunts";
  document.querySelectorAll(".tabs a").forEach(a => a.classList.toggle("on", a.dataset.tab === tab));
  $("#top-right").textContent = me?.plan === "founding" ? "Founding member" : "";
  scrollTo(0, 0);
  try {
    if (h === "#/hunt/new") await renderHuntForm(null);
    else if (h.startsWith("#/hunt/")) await renderHuntForm(h.split("/")[2]);
    else if (tab === "alerts") await renderAlerts();
    else if (tab === "settings") await renderSettings();
    else await renderHunts();
  } catch (e) { if (me) view.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  if (tab !== "alerts") refreshBadge();
}

addEventListener("hashchange", route);
addEventListener("visibilitychange", () => document.visibilityState === "visible" && me && refreshBadge());
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js", { updateViaCache: "none" }).then(r => r.update()).catch(() => {});
  // when a new version takes over, reload once so the screen matches the server
  let reloaded = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => { if (!reloaded) { reloaded = true; location.reload(); } });
}
if (new URLSearchParams(location.search).get("paid")) toast("Welcome, founding member 🎯");
route();
