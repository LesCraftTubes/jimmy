/* Jimmy — logique de l'interface web. Parle à Python par QWebChannel (objet « bridge »). Aucune dépendance externe. */
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
let bridge = null;
const S = { state: "loading", sessions: [], current: "", filter: "", level: 0, lastLevel: 0, prefs: {}, listening: false, muted: false,
            attached: [], psy: 0, stepsBox: null, stepsCount: 0, live: null, liveQueue: [], stick: true, talkText: "Parler" };

const STATE_NAMES = { error: "Problème", loading: "Démarrage", wake: "En veille", idle: "Prêt", listening: "J'écoute", thinking: "Je travaille", speaking: "Je réponds", muted: "Micro coupé", sent: "Envoyé" };

/* ------------------------------------------------------------------ pont Python */
function call(name, ...args) { if (bridge && bridge[name]) { try { bridge[name](...args); } catch (e) { console.error(name, e); } } }
function connect() {
  if (typeof QWebChannel === "undefined" || !window.qt) { toast("Liaison avec Jimmy indisponible.", true); return; }
  new QWebChannel(qt.webChannelTransport, ch => {
    bridge = ch.objects.bridge;
    bridge.event.connect(raw => { try { onEvent(JSON.parse(raw)); } catch (e) { console.error(e, raw); } });
    bridge.ready();
  });
}

/* ------------------------------------------------------------------ markdown (petit, sûr) */
function esc(s) { return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
function inline(t) {
  t = esc(t);
  t = t.replace(/`([^`\n]+)`/g, (_, c) => "<code>" + c + "</code>");
  t = t.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>").replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<i>$2</i>");
  t = t.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2">$1</a>');
  t = t.replace(/(^|[\s(>])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2">$2</a>');
  return t;
}
function markdown(src) {
  const blocks = []; src = src.replace(/\r\n/g, "\n");
  src = src.replace(/```([\w+#.\-]*)[^\n]*\n([\s\S]*?)```/g, (_, lang, code) => { blocks.push({ lang, code: code.replace(/\n$/, "") }); return "\n\u0000" + (blocks.length - 1) + "\u0000\n"; });
  const out = []; let list = null, para = [];
  const flushP = () => { if (para.length) { out.push("<p>" + para.map(inline).join("<br>") + "</p>"); para = []; } };
  const flushL = () => { if (list) { out.push(`<${list.t}>` + list.items.map(i => "<li>" + inline(i) + "</li>").join("") + `</${list.t}>`); list = null; } };
  for (const line of src.split("\n")) {
    let m;
    if ((m = line.match(/^\u0000(\d+)\u0000$/))) { flushP(); flushL(); out.push(codeHtml(blocks[+m[1]])); continue; }
    if (/^\s*$/.test(line)) { flushP(); flushL(); continue; }
    if ((m = line.match(/^(#{1,3})\s+(.*)$/))) { flushP(); flushL(); out.push(`<h${m[1].length}>` + inline(m[2]) + `</h${m[1].length}>`); continue; }
    if (/^\s*([-*_])\1{2,}\s*$/.test(line)) { flushP(); flushL(); out.push("<hr>"); continue; }
    if ((m = line.match(/^\s*>\s?(.*)$/))) { flushP(); flushL(); out.push("<blockquote>" + inline(m[1]) + "</blockquote>"); continue; }
    if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { flushP(); if (!list || list.t !== "ul") { flushL(); list = { t: "ul", items: [] }; } list.items.push(m[1]); continue; }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { flushP(); if (!list || list.t !== "ol") { flushL(); list = { t: "ol", items: [] }; } list.items.push(m[1]); continue; }
    flushL(); para.push(line);
  }
  flushP(); flushL();
  return out.join("");
}
function codeHtml(b) {
  return `<div class="codeblock"><div class="ch"><span>${esc(b.lang || "code")}</span><button data-copy>` +
    `<svg viewBox="0 0 24 24"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>Copier</button></div>` +
    `<pre><code>${esc(b.code)}</code></pre></div>`;
}

/* ------------------------------------------------------------------ discussion */
const chat = $("#chat"), empty = $("#empty");
function refreshEmpty() { empty.classList.toggle("hidden", chat.querySelector(":scope > :not(#older)") !== null); }
function scrollDown(force) { if (S.into) return; if (force || S.stick) chat.scrollTop = chat.scrollHeight; }
/* lot d'anciens messages en cours de chargement : tout est rangé dans un conteneur, puis posé AU-DESSUS de ce qui est affiché */
function put(d) { (S.into || chat).appendChild(d); }
let lastTop = 0;
chat.addEventListener("wheel", e => { if (e.deltaY < 0 && chat.scrollTop <= 0 && H.n > 0 && !H.loading) loadOlder(); }, { passive: true });
chat.addEventListener("scroll", () => {
  S.stick = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 80;
  $("#toBottom").hidden = S.stick;
  const up = chat.scrollTop < lastTop; lastTop = chat.scrollTop;        /* seulement quand TU remontes (pas pendant le défilement vers le bas à l'ouverture) */
  if (up && chat.scrollTop < 220 && H.n > 0 && !H.loading) loadOlder();
});
$("#toBottom").onclick = () => { S.stick = true; chat.scrollTop = chat.scrollHeight; };
chat.addEventListener("click", e => {
  const b = e.target.closest("[data-copy]");
  if (b) {
    const code = b.closest(".codeblock").querySelector("code").innerText;
    (navigator.clipboard ? navigator.clipboard.writeText(code) : Promise.reject()).catch(() => call("copyText", code));
    const old = b.lastChild.textContent; b.lastChild.textContent = "Copié"; setTimeout(() => b.lastChild.textContent = old, 1400);
    return;
  }
  const a = e.target.closest("a[href]");
  if (a) { e.preventDefault(); call("openUrl", a.getAttribute("href")); }
});
function closeSteps() { if (S.stepsBox && !S.into) { S.stepsBox.classList.add("done"); const s = $("summary span.lbl", S.stepsBox); s.textContent = `Étapes (${S.stepsCount})`; S.stepsBox = null; S.stepsCount = 0; } }
const LIMIT_RE = /(hit your|reached your|usage limit|limit reached|limit will reset|limite.*atteinte|atteint.*limite)/i;
function isLimit(t) { return t.length < 400 && LIMIT_RE.test(t); }
function addMsg(role, text, label, color) {
  closeSteps();
  const d = document.createElement("div");
  if (role !== "user" && isLimit(text)) {            /* « limite atteinte » : une vraie carte, qui reste à sa place dans la discussion */
    d.className = "limitcard";
    d.innerHTML = '<svg viewBox="0 0 24 24"><path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18h.01"/></svg><div><b>Limite atteinte</b><span></span><small>Jimmy reprendra là où il s\u2019est arrêté quand la limite sera levée.</small></div>';
    $("span", d).textContent = text; put(d); refreshEmpty(); scrollDown(true); return;
  }
  if (role === "user") {
    d.className = "msg user"; d.innerHTML = `<div class="body"></div>`; $(".body", d).textContent = text;
  } else {
    d.className = "msg assistant"; d.style.setProperty("--c", color || "");
    d.innerHTML = `<div class="who"><i></i><b>${esc(label || "JIMMY")}</b></div><div class="body">${markdown(text)}</div>`;
  }
  put(d); refreshEmpty(); scrollDown(role === "user");
}
function addDialog(e) {
  closeSteps();
  const d = document.createElement("div"); d.className = "msg assistant dialog " + (e.from === "local" ? "from-local" : "from-jimmy");
  d.style.setProperty("--c", e.from === "local" ? "var(--local)" : (e.color || ""));
  d.innerHTML = '<div class="who"><i></i><b></b><em></em></div><div class="body"></div>';
  $("b", d).textContent = e.who.toUpperCase(); $("em", d).textContent = "\u2192 " + e.whom;
  $(".body", d).innerHTML = markdown(e.text);
  put(d); refreshEmpty(); scrollDown(true);
}
function addSystem(text) { closeSteps(); const d = document.createElement("div"); d.className = "sys" + (text.startsWith("\u21aa") ? " handoff" : ""); d.innerHTML = "<span></span>"; $("span", d).textContent = text; put(d); refreshEmpty(); scrollDown(); }
function addStep(text, first) {
  if (!S.stepsBox || first) {
    closeSteps();
    const d = document.createElement("details"); d.className = "steps"; d.open = true;
    d.innerHTML = `<summary><i class="spin"></i><span class="lbl">Étapes</span></summary><div class="lines"></div>`;
    put(d); S.stepsBox = d; S.stepsCount = 0;
  }
  const [kind, ...rest] = text.split(" · "); const line = document.createElement("div");
  line.innerHTML = `<b></b><span></span>`; if (rest.length) { $("b", line).textContent = kind; $("span", line).textContent = rest.join(" · "); } else { $("b", line).remove(); $("span", line).textContent = kind; line.className = "say"; }
  const lines = $(".lines", S.stepsBox); lines.appendChild(line); lines.scrollTop = lines.scrollHeight; S.stepsCount++;
  $("summary span.lbl", S.stepsBox).textContent = `Étapes (${S.stepsCount})`;
  refreshEmpty(); scrollDown();
}
/* écriture en direct synchronisée avec la voix */
function liveBegin() {
  closeSteps();
  const d = document.createElement("div"); d.className = "msg assistant live"; d.style.setProperty("--c", "");
  d.innerHTML = `<div class="who"><i></i><b>JIMMY</b></div><div class="body"></div>`;
  put(d); S.live = { el: $(".body", d), root: d, shown: "" }; S.liveQueue = []; refreshEmpty(); scrollDown(true);
}
function liveChunk(text, duration) { if (!S.live) return; S.liveQueue.push({ text: text + " ", t0: performance.now(), dur: Math.max(300, duration * 1000), done: 0 }); requestAnimationFrame(livePump); }
function livePump() {
  if (!S.live) return; let more = false;
  while (S.liveQueue.length) {
    const c = S.liveQueue[0], upto = Math.min(c.text.length, Math.ceil(c.text.length * (performance.now() - c.t0) / c.dur));
    if (upto > c.done) { S.live.shown += c.text.slice(c.done, upto); c.done = upto; S.live.el.textContent = S.live.shown; scrollDown(); }
    if (c.done >= c.text.length) S.liveQueue.shift(); else { more = true; break; }
  }
  if (more) requestAnimationFrame(livePump);
}
function liveEnd(text, label, color) {
  if (S.live) { S.live.root.remove(); S.live = null; S.liveQueue = []; }
  addMsg("assistant", text, label, color);
}
function clearChat() { S.live = null; S.stepsBox = null; S.into = null; H.n = 0; H.loading = false; H.seen = false; chat.innerHTML = ""; refreshEmpty(); S.stick = true; }

/* ------------------------------------------------------------------ historique à la demande (comme sur Discord) */
const H = { n: 0, loading: false, seen: false, mark: null, timer: 0 };
function olderBar() {
  let b = $("#older");
  if (!b) {
    b = document.createElement("div"); b.id = "older"; b.className = "older";
    b.innerHTML = '<button type="button"><svg viewBox="0 0 24 24"><path d="M12 19V5M5 12l7-7 7 7"/></svg><span></span></button>';
    $("button", b).onclick = () => loadOlder();
    chat.insertBefore(b, chat.firstChild);
  }
  return b;
}
function loadOlder() {
  if (H.loading || H.n <= 0) return;
  H.loading = true; const b = olderBar(); b.classList.add("busy"); $("span", b).textContent = "Chargement…";
  clearTimeout(H.timer); H.timer = setTimeout(() => { H.loading = false; histMore(H.n); }, 8000);
  call("loadOlder");
}
function histMore(n) {
  H.n = n; H.loading = false; clearTimeout(H.timer);
  const b = $("#older");
  if (n > 0) {
    H.seen = true; const bar = olderBar(); bar.classList.remove("busy"); $("span", bar).textContent = "Charger les messages plus anciens";
    if (chat.scrollHeight <= chat.clientHeight + 60) setTimeout(loadOlder, 30);       /* la discussion ne remplit pas l'écran : on remonte tout seul */
  } else if (b) {
    b.className = "older end"; b.innerHTML = "<span>Début de la discussion</span>";
    if (!H.seen) b.remove();
  }
}
function histBegin() { H.mark = { h: chat.scrollHeight, top: chat.scrollTop }; S.into = document.createDocumentFragment(); }
function histEnd() {
  const frag = S.into; S.into = null;
  if (!frag) return;
  const bar = $("#older"), m = H.mark || { h: chat.scrollHeight, top: chat.scrollTop };
  chat.insertBefore(frag, bar ? bar.nextSibling : chat.firstChild);
  chat.style.scrollBehavior = "auto";
  chat.scrollTop = m.top + (chat.scrollHeight - m.h);                                 /* tu restes exactement où tu lisais */
  requestAnimationFrame(() => { chat.style.scrollBehavior = ""; });
  refreshEmpty();
}


/* ------------------------------------------------------------------ orbe d'état (canvas) */
const orb = $("#orb"), octxReal = orb.getContext("2d"), orbBuf = document.createElement("canvas");
orbBuf.width = orb.width; orbBuf.height = orb.height;
const octxBuf = orbBuf.getContext("2d"); let octx = octxReal;
function mixRed(hex, k) {
  const m = /^#?([0-9a-f]{6})/i.exec(hex); if (!m) return hex;
  const n = parseInt(m[1], 16), c = [(n >> 16) & 255, (n >> 8) & 255, n & 255], r = [255, 30, 70];
  return "#" + c.map((v, i) => Math.round(v * (1 - k) + r[i] * k).toString(16).padStart(2, "0")).join("");
}
function rnd(seed) { let s = seed >>> 0; return () => (s = (s * 1664525 + 1013904223) >>> 0) / 4294967296; }
function glitchOrb(t, psy) {
  const w = orb.width, h = orb.height, R = rnd(Math.floor(t * 14)), sc = w / 150, g = octxReal;
  const flicker = R() > 0.08 * psy ? 1 : 0.55, off = (3 + 7 * psy * (0.5 + 0.5 * Math.sin(t * 17))) * sc;
  g.clearRect(0, 0, w, h);
  g.globalAlpha = 0.38 * flicker; g.globalCompositeOperation = "lighter"; g.drawImage(orbBuf, -off, 0); g.drawImage(orbBuf, off, 0);
  g.globalCompositeOperation = "source-over"; g.globalAlpha = flicker;
  const burst = (Math.sin(t * 2.7) + Math.sin(t * 5.3 + 1.3)) > 1.45 - 0.9 * psy;
  if (burst) {
    for (let y = 0; y < h;) { const bh = Math.max(2, Math.round((6 + R() * 20) * sc)), dx = R() < 0.55 ? (R() * 2 - 1) * (30 * psy + 4) * sc : 0; g.drawImage(orbBuf, 0, y, w, bh, dx, y, w, bh); y += bh; }
  } else g.drawImage(orbBuf, 0, 0);
  g.globalAlpha = 1; g.fillStyle = "rgba(0,0,0," + (0.22 * psy) + ")";
  for (let y = 0; y < h; y += 3) g.fillRect(0, y, w, 1);
  const n = Math.floor(30 * psy) + (burst ? 60 : 0);
  for (let i = 0; i < n; i++) { g.fillStyle = R() < 0.6 ? "rgba(255,30,70," + (0.25 + R() * 0.6) + ")" : "rgba(34,211,238," + (0.15 + R() * 0.5) + ")"; g.fillRect(R() * w, R() * h, (2 + R() * 16) * sc, R() < 0.5 ? 1 : 2); }
}
let orbT = 0;
function cssv(n) { return getComputedStyle(document.documentElement).getPropertyValue(n).trim() || "#22d3ee"; }
function drawOrb(ts) {
  const w = orb.width, h = orb.height, cx = w / 2, cy = h / 2, st = S.state, t = ts / 1000, psy = S.psy || 0;
  octx = psy > 0.02 ? octxBuf : octxReal;
  octx.clearRect(0, 0, w, h);
  const lvl = Math.min(1, S.level * 14); S.level *= 0.88;
  const who = S.actor === "local" ? cssv("--local") : cssv("--accent");
  let base = { loading: "#6b7490", wake: cssv("--accent"), idle: cssv("--accent"), listening: cssv("--ok"), thinking: who, speaking: S.actor === "local" ? who : cssv("--accent2"), muted: cssv("--bad"), sent: who }[st] || cssv("--accent");
  if (psy > 0.02) base = mixRed(base, Math.min(0.9, psy * (0.45 + 0.2 * Math.sin(t * 9) * Math.sin(t * 3.1))));
  let r = w * 0.2, pulse = 0;
  if (st === "listening") pulse = lvl * 0.22; else if (st === "speaking") pulse = (0.08 + 0.07 * Math.sin(t * 9)) ; else if (st === "wake" || st === "idle") pulse = 0.03 * Math.sin(t * 1.6); else if (st === "thinking") pulse = 0.04 * Math.sin(t * 5);
  const g = octx.createRadialGradient(cx, cy, 2, cx, cy, w * 0.48);
  g.addColorStop(0, base + "ff"); g.addColorStop(0.45, base + "55"); g.addColorStop(1, base + "00");
  octx.fillStyle = g; octx.beginPath(); octx.arc(cx, cy, w * (0.36 + pulse), 0, 7); octx.fill();
  octx.fillStyle = base; octx.beginPath(); octx.arc(cx, cy, r * (1 + pulse * 1.6), 0, 7); octx.fill();
  if (document.documentElement.dataset.look === "cyber") {            /* anneau hexagonal néon, comme l'ancien Jimmy */
    octx.strokeStyle = base; octx.lineWidth = 2; octx.globalAlpha = 0.6; octx.beginPath();
    for (let k = 0; k <= 6; k++) { const a = t * 0.35 + k * Math.PI / 3, x = cx + Math.cos(a) * w * 0.45, y = cy + Math.sin(a) * w * 0.45; k ? octx.lineTo(x, y) : octx.moveTo(x, y); }
    octx.stroke(); octx.globalAlpha = 1;
  }
  octx.strokeStyle = base; octx.lineWidth = 3; octx.lineCap = "round";
  if (st === "thinking" || st === "loading") {
    for (let i = 0; i < 3; i++) { const a = t * (st === "loading" ? 1.2 : 3.2) + i * 2.09; octx.globalAlpha = 0.9 - i * 0.25; octx.beginPath(); octx.arc(cx, cy, w * 0.36, a, a + 1.1); octx.stroke(); }
    octx.globalAlpha = 1;
  } else if (st === "speaking") {
    for (let i = 0; i < 5; i++) { const hh = (0.12 + 0.34 * Math.abs(Math.sin(t * 6 + i * 1.3))) * h * 0.5, x = cx + (i - 2) * 9; octx.beginPath(); octx.moveTo(x, cy - hh * 0.5); octx.lineTo(x, cy + hh * 0.5); octx.stroke(); }
  } else if (st === "listening") {
    octx.globalAlpha = 0.5; octx.beginPath(); octx.arc(cx, cy, w * (0.38 + lvl * 0.1), 0, 7); octx.stroke(); octx.globalAlpha = 1;
  }
  if (psy > 0.02) glitchOrb(t, psy);
  requestAnimationFrame(drawOrb);
}
requestAnimationFrame(drawOrb);

/* ------------------------------------------------------------------ état, micro, statut */
function setState(st) {
  S.state = st; const pill = $("#statusPill"); pill.dataset.state = st; pill.classList.remove("warn");
  $("#stateName").textContent = STATE_NAMES[st] || st;
  updateTalk(); refreshDuo();
}
/* ------------------------------------------------------------------ qui travaille : Jimmy et l'IA locale, côte à côte */
S.actor = "idle"; S.localName = "Aurélie";
function agentText(who) {
  const on = S.actor === who, st = S.state;
  if (S.actor === "idle") return st === "listening" ? (who === "jimmy" ? "j'écoute" : "en veille") : "en veille";
  if (!on) return "attend";
  return st === "speaking" ? "parle…" : "travaille…";
}
function refreshDuo() {
  const duo = $("#duo"); if (!duo) return;
  for (const who of ["jimmy", "local"]) {
    const el = $(who === "jimmy" ? "#agJimmy" : "#agLocal"), on = S.actor === who;
    el.classList.toggle("on", on); el.classList.toggle("speaking", on && S.state === "speaking");
    $("span", el).textContent = agentText(who);
  }
  $("#agLocalName").textContent = S.localName;
  const nm = $("#stateName");
  nm.textContent = S.actor === "local" && S.state === "thinking" ? S.localName + " travaille"
    : S.actor === "local" && S.state === "speaking" ? S.localName + " répond" : (STATE_NAMES[S.state] || S.state);
  document.documentElement.dataset.actor = S.actor; $("#statusPill").dataset.actor = S.actor;
  try { refreshLive(); } catch (e) {}
}
let linkTimer = 0;
function showHandoff(e) {
  const to = e.to, from = e.from, link = $("#duoLink");
  S.actor = to; refreshDuo();
  link.classList.remove("go-ltr", "go-rtl"); void link.offsetWidth;
  link.classList.add(from === "jimmy" ? "go-ltr" : "go-rtl");
  clearTimeout(linkTimer); linkTimer = setTimeout(() => link.classList.remove("go-ltr", "go-rtl"), 2400);
  const nm = w => w === "jimmy" ? "Jimmy" : S.localName, col = w => w === "jimmy" ? "var(--accent)" : "var(--local)";
  addXfer(from, to, e.why);
}
function updateTalk() {
  const b = $("#btnTalk"), listening = S.listening || S.state === "listening";
  const flowing = performance.now() - S.lastLevel < 2500;
  b.classList.toggle("active", listening && flowing); b.classList.toggle("warn", listening && !flowing); b.classList.toggle("muted", S.muted);
  $("#talkText").textContent = listening ? (flowing ? "J'écoute…" : "Micro silencieux…") : "Parler";
  if (listening && !flowing) $("#statusPill").classList.add("warn");
  $("#btnMute").setAttribute("aria-pressed", S.muted ? "true" : "false");
}
setInterval(updateTalk, 700);   /* le bouton ne ment jamais : « J'écoute » seulement si du son arrive vraiment */

/* ------------------------------------------------------------------ discussions (barre latérale) */
let tipTimer = 0;
function showTip(el, text) {
  clearTimeout(tipTimer);
  tipTimer = setTimeout(() => {
    const t = $("#sessTip"), r = el.getBoundingClientRect(); t.textContent = text; t.hidden = false;
    t.style.left = (r.right + 10) + "px"; t.style.top = Math.max(8, Math.min(r.top, innerHeight - t.offsetHeight - 8)) + "px";
  }, 300);
}
function hideTip() { clearTimeout(tipTimer); $("#sessTip").hidden = true; }
function renderSessions() {
  const box = $("#sessions"); box.innerHTML = ""; const f = S.filter.toLowerCase();
  for (const s of S.sessions) {
    if (f && !s.title.toLowerCase().includes(f)) continue;
    const d = document.createElement("div"); d.className = "session" + (s.id === S.current ? " active" : "") + (s.full ? " full" : ""); d.onmouseenter = () => showTip(d, s.tip || s.title); d.onmouseleave = hideTip;
    d.innerHTML = `<div class="t"></div><div class="w"></div><div class="acts"><button data-a="ren" title="Renommer"><svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg></button><button data-a="del" title="Supprimer"><svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg></button></div>`;
    $(".t", d).textContent = s.title; $(".w", d).textContent = s.when + (s.full ? "  ·  pleine" : "");
    d.onclick = e => { const a = e.target.closest("[data-a]"); if (a) { e.stopPropagation(); call(a.dataset.a === "ren" ? "renameSession" : "deleteSession", s.id); } else call("openSession", s.id); };
    box.appendChild(d);
  }
}
$("#searchSessions").oninput = e => { S.filter = e.target.value; renderSessions(); };

/* ------------------------------------------------------------------ envoi */
const input = $("#input");
function fit() { input.style.height = "auto"; input.style.height = Math.min(220, input.scrollHeight) + "px"; }
input.addEventListener("input", fit);
function send() { const t = input.value.trim(); if (!t && !S.attached.length) return; input.value = ""; fit(); $("#preview").hidden = true; S.stick = true; call("send", t); }
input.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});
$("#btnSend").onclick = send;
$("#btnAttach").onclick = () => call("pickFiles");
/* Ctrl+V : une capture d'écran (ou un fichier copié) devient une pièce jointe ; le texte se colle normalement */
window.addEventListener("paste", e => {
  const cd = e.clipboardData; if (!cd) return;
  const hasFile = (cd.files && cd.files.length) || [...(cd.items || [])].some(i => i.kind === "file");
  if (hasFile && ![...(cd.types || [])].includes("text/plain")) { e.preventDefault(); call("pasteFiles"); }
}, true);
$("#btnAttachFolder").onclick = () => call("openAttachFolder");
function renderChips() {
  const box = $("#chips"); box.innerHTML = ""; box.hidden = !S.attached.length;
  for (const f of S.attached) {
    const c = document.createElement("div"); c.className = "chip"; c.title = f.path;
    c.innerHTML = "<b></b><span></span><button aria-label='Retirer'>\u00d7</button>";
    $("b", c).textContent = f.name; $("span", c).textContent = f.size;
    $("button", c).onclick = () => call("detach", f.path);
    box.appendChild(c);
  }
}
/* glisser-déposer : la page ne bloque rien, Jimmy récupère le vrai chemin du fichier ; repli par lecture directe si besoin */
let dragDepth = 0;
window.addEventListener("dragenter", e => { if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) { dragDepth++; $("#dropHint").hidden = false; } });
window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("#dropHint").hidden = true; });
window.addEventListener("drop", e => {
  dragDepth = 0; $("#dropHint").hidden = true;
  const files = e.dataTransfer ? [...e.dataTransfer.files] : []; if (!files.length) return;
  const before = S.attached.length;
  setTimeout(() => {
    if (S.attached.length > before) return;          /* Jimmy a déjà joint les fichiers (chemin réel) */
    for (const f of files) {
      if (f.size > 40 * 1024 * 1024) { toast(f.name + " est trop gros pour ce mode : utilise le bouton trombone.", true); continue; }
      const r = new FileReader();
      r.onload = () => call("dropData", f.name, String(r.result).split(",")[1] || "");
      r.readAsDataURL(f);
    }
  }, 900);
});
$("#btnTalk").onclick = () => call("talk");
$("#btnMute").onclick = () => { S.muted = !S.muted; updateTalk(); call("mute", S.muted); };
$("#btnStop").onclick = () => call("stop");
$("#btnNew").onclick = () => call("newChat");
$("#btnCC").onclick = () => call("openCC");
$("#btnMobile").onclick = () => call("openMobile");
$("#btnFolder").onclick = () => call("pickFolder");
$("#btnSettings").onclick = () => call("openSettings");
$("#btnRestart").onclick = () => call("restartApp");
$("#btnVoiceTest").onclick = () => call("voiceTest");
$("#selVoice").onchange = e => call("voicePreset", e.target.value);
$("#selModel").onchange = e => call("setCost", "model", e.target.value);
$("#selEffort").onchange = e => call("setCost", "effort", e.target.value);
$("#btnLocal").onclick = () => call("setLocal", true);
$("#swLocal").onchange = e => call("setLocal", e.target.checked);
$$("#routeSeg button").forEach(b => b.onclick = () => { setRoute(b.dataset.v); call("setRoute", b.dataset.v); });
function setRoute(v) { $$("#routeSeg button").forEach(b => b.classList.toggle("on", b.dataset.v === v)); }
$$("#voiceMenu input[data-k]").forEach(i => i.onchange = () => call("toggle", i.dataset.k, i.checked));
const vm = $("#voiceMenu");
$("#btnVoiceMenu").onclick = e => { e.stopPropagation(); vm.hidden = !vm.hidden; };
document.addEventListener("click", e => { if (!vm.hidden && !e.target.closest(".menu-wrap")) vm.hidden = true; });
$("#btnUpdate").onclick = () => call("checkUpdate");
function setLook(v, persist) { document.documentElement.dataset.look = v; try { localStorage.setItem("jimmy-look", v); } catch (e) {} if (persist) call("setUi", "look", v); }
try { setLook(localStorage.getItem("jimmy-look") || "cyber"); } catch (e) { setLook("cyber"); }
function setMode(m, persist) { document.documentElement.dataset.theme = m; try { localStorage.setItem("jimmy-theme", m); } catch (e) {} if (persist) call("setUi", "mode", m); renderThemeMenu(); }
const tm = $("#themeMenu");
$("#btnThemeMenu").onclick = e => { e.stopPropagation(); tm.hidden = !tm.hidden; vm.hidden = true; if (!tm.hidden) renderThemeMenu(); };
document.addEventListener("click", e => { if (!tm.hidden && !e.target.closest("#themeWrap")) tm.hidden = true; });
$$("#lookOpts button").forEach(b => b.onclick = () => { setLook(b.dataset.look, true); renderThemeMenu(); });
$$("#modeOpts button").forEach(b => b.onclick = () => setMode(b.dataset.mode, true));
const LOCAL_COLORS = ["#4ade80", "#00f0ff", "#ff4fd8", "#fbbf24", "#fb7185", "#a78bfa", "#38bdf8", "#f97316"];
const UI = { t: 40, amb: "none", round: "soft" };
try { UI.t = Number(localStorage.getItem("jimmy-tint") ?? 40); UI.amb = localStorage.getItem("jimmy-amb") || "none"; UI.round = localStorage.getItem("jimmy-round") || "soft"; } catch (e) {}
function applyUI() {
  const h = document.documentElement; h.style.setProperty("--t", UI.t); h.dataset.amb = UI.amb; h.dataset.round = UI.round;
  try { localStorage.setItem("jimmy-tint", UI.t); localStorage.setItem("jimmy-amb", UI.amb); localStorage.setItem("jimmy-round", UI.round); } catch (e) {}
}
applyUI();
$("#tint").oninput = e => { UI.t = Number(e.target.value); applyUI(); $("#tintVal").textContent = UI.t + " %"; };
$("#tint").onchange = e => call("setUi", "tint", String(Number(e.target.value)));           /* enregistré quand on lâche le curseur */
$$("#ambOpts button").forEach(b => b.onclick = () => { UI.amb = b.dataset.amb; applyUI(); call("setUi", "amb", UI.amb); renderThemeMenu(); });
$$("#roundOpts button").forEach(b => b.onclick = () => { UI.round = b.dataset.round; applyUI(); call("setUi", "round", UI.round); renderThemeMenu(); });
function applySavedUi(u) {
  if (!u) return;
  if (!u.saved) {                                   /* première fois : on range dans la configuration ce que la page avait gardé */
    const cur = { look: document.documentElement.dataset.look || "cyber", mode: document.documentElement.dataset.theme || "dark", tint: UI.t, amb: UI.amb, round: UI.round, live_w: L.w };
    for (const [k, v] of Object.entries(cur)) call("setUi", k, String(v));
    return;
  }
  setLook(u.look, false); document.documentElement.dataset.theme = u.mode; try { localStorage.setItem("jimmy-theme", u.mode); } catch (e) {}
  UI.t = Number(u.tint); UI.amb = u.amb; UI.round = u.round; applyUI();
  L.w = Math.max(320, Math.min(900, Number(u.live_w) || 440)); document.documentElement.style.setProperty("--live-w", L.w + "px");
  renderThemeMenu();
}
function renderLocalColors() {
  const box = $("#localColors"); box.innerHTML = ""; const cur = (S.prefs.local_color || "").toLowerCase();
  for (const c of LOCAL_COLORS) {
    const b = document.createElement("button"); b.className = "sw" + (c === cur ? " on" : ""); b.style.background = c; b.style.color = c; b.title = c;
    b.onclick = () => call("setLocalColor", c); box.appendChild(b);
  }
  const inp = document.createElement("input"); inp.type = "color"; inp.value = /^#[0-9a-f]{6}$/i.test(cur) ? cur : "#4ade80"; inp.title = "Autre couleur";
  inp.onchange = () => call("setLocalColor", inp.value); box.appendChild(inp);
}
function renderThemeMenu() {
  $("#tint").value = UI.t; $("#tintVal").textContent = UI.t + " %";
  $$("#ambOpts button").forEach(b => b.classList.toggle("on", b.dataset.amb === UI.amb));
  $$("#roundOpts button").forEach(b => b.classList.toggle("on", b.dataset.round === UI.round));
  $("#localColorTitle").textContent = "Couleur de " + S.localName; renderLocalColors();
  const look = document.documentElement.dataset.look, mode = document.documentElement.dataset.theme;
  $$("#lookOpts button").forEach(b => b.classList.toggle("on", b.dataset.look === look));
  $$("#modeOpts button").forEach(b => b.classList.toggle("on", b.dataset.mode === mode));
  $("#modeTitle").hidden = $("#modeOpts").hidden = look === "cyber";
  const box = $("#accentOpts"); box.innerHTML = "";
  for (const [name, a, b2] of (S.prefs.accents || [])) {
    const btn = document.createElement("button"); btn.className = "acc" + (name === S.prefs.accent_name ? " on" : "");
    btn.innerHTML = '<i></i><span></span>'; $("i", btn).style.background = "linear-gradient(135deg," + a + "," + b2 + ")";
    $("span", btn).textContent = name + (name === "Cyberpsychose" ? " (glitchs)" : "");
    btn.onclick = () => call("setAccent", name); box.appendChild(btn);
  }
}
$("#btnTheme").onclick = () => setMode(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true);
try { const t = localStorage.getItem("jimmy-theme"); if (t) document.documentElement.dataset.theme = t; } catch (e) {}

/* ------------------------------------------------------------------ panneau de droite : l'ACTIVITÉ EN DIRECT de Jimmy et d'Aurélie
   (une seule vue : ce qui se fait, en continu. Les captures ne sont que des rendus envoyés dans la conversation.) */
const L = { open: false, closedByUser: false, activityAt: 0, feedN: 0, w: 440, cur: null, workRows: {} };
try { L.w = Math.max(320, Math.min(900, Number(localStorage.getItem("jimmy-live-w") || 440))); localStorage.removeItem("jimmy-live"); } catch (e) {}
document.documentElement.style.setProperty("--live-w", L.w + "px");
function setLive(open, manual) {
  L.open = open; $("#live").hidden = !open; $("#app").classList.toggle("live-open", open); $("#btnLive").setAttribute("aria-pressed", open ? "true" : "false");
  if (manual) L.closedByUser = !open;          /* fermé à la main : il le reste jusqu'au prochain démarrage (puis il se rouvre tout seul dès qu'il y a de l'activité) */
}
$("#btnLive").onclick = () => setLive(!L.open, true);
$("#liveCloseBtn").onclick = () => setLive(false, true);
(() => {
  const h = $("#liveResize"); let sx = 0, sw = 0;
  h.addEventListener("pointerdown", e => { sx = e.clientX; sw = L.w; h.setPointerCapture(e.pointerId); h.classList.add("drag"); });
  h.addEventListener("pointermove", e => { if (!h.hasPointerCapture(e.pointerId)) return; L.w = Math.max(320, Math.min(900, sw + (sx - e.clientX))); document.documentElement.style.setProperty("--live-w", L.w + "px"); });
  h.addEventListener("pointerup", () => { h.classList.remove("drag"); try { localStorage.setItem("jimmy-live-w", L.w); } catch (e) {} call("setUi", "live_w", String(Math.round(L.w))); });
})();
const FEED_EMPTY = '<div class="feed-empty">Ici s\'écrit, en direct, tout ce que font Jimmy et Aurélie : fichiers lus et modifiés, commandes, pages ouvertes, vérifications. Les rendus (captures) arrivent dans la conversation.</div>';
$("#feed").innerHTML = FEED_EMPTY;
function touchActivity(replay) { if (!replay) { L.activityAt = performance.now(); refreshLive(); if (!L.open && !L.closedByUser) setLive(true, false); } }
function refreshLive() {
  const on = performance.now() - L.activityAt < 6000 || S.actor === "jimmy" || S.actor === "local";
  $("#live").classList.toggle("on", on); $("#btnLive").classList.toggle("active", on);
  const who = S.actor === "local" ? S.localName + " travaille" : S.actor === "jimmy" ? "Jimmy travaille" : S.actor === "user" ? "toi" : "";
  $("#liveWho").textContent = who || (L.feedN ? "au repos" : "en veille");
}
setInterval(refreshLive, 900);
function feedTime(ts) { return (ts ? new Date(ts * 1000) : new Date()).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit" }); }
function feedBox() { const box = $("#feed"), empty = $(".feed-empty", box); if (empty) empty.remove(); return box; }
/* Défilement du fil : on suit le bas SEULEMENT si on y est (à 40 px près). Si l'utilisateur est remonté, on ne le force plus à redescendre.
   Un observateur recolle au bas quand une ligne grandit après coup (résultat, détails), pour que le message entier reste visible. */
L.stick = true;
(() => {
  const box = $("#feed"); if (!box) return;
  const atBottom = () => box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.addEventListener("scroll", () => { if (!L.autoScrolling) L.stick = atBottom(); }, { passive: true });
  new MutationObserver(() => feedStick()).observe(box, { childList: true, subtree: true, characterData: true, attributes: true });
  new ResizeObserver(() => feedStick()).observe(box);
})();
function feedStick() {
  if (!L.stick) return;
  const box = $("#feed"), go = () => { L.autoScrolling = true; box.scrollTop = box.scrollHeight; requestAnimationFrame(() => { L.autoScrolling = false; }); };
  go(); requestAnimationFrame(go); setTimeout(go, 400);       /* 400 ms : la fin de l'animation d'apparition d'une ligne */
}
function feedTrim(box) {
  while (box.children.length > 240) { const f = box.firstChild; if (f.dataset && f.dataset.wid) delete L.workRows[f.dataset.wid]; f.remove(); }
  feedStick(); L.feedN = box.children.length; $("#feedCount").textContent = L.feedN || "";
}
function feedAdd(text, who, ts, replay) {
  if (!text) return;
  const box = feedBox(), w = who === "local" || who === "user" ? who : "jimmy", d = document.createElement("div"); d.className = "feed-row"; d.dataset.who = w;
  d.innerHTML = "<time></time><div><b></b><span></span></div>";
  $("time", d).textContent = feedTime(ts); $("b", d).textContent = w === "local" ? S.localName : w === "user" ? "Toi" : "Jimmy"; $("span", d).textContent = text;
  box.appendChild(d); feedTrim(box); touchActivity(replay);
}
/* ---- le travail de Jimmy en direct : fichiers lus et modifiés, commandes, commentaires */
const WORK_KIND = { Read: ["Lecture", "read"], Edit: ["Modification", "edit"], MultiEdit: ["Modification", "edit"], Write: ["Écriture", "write"], Bash: ["Commande", "cmd"], PowerShell: ["Commande", "cmd"],
  Grep: ["Recherche", "find"], Glob: ["Recherche", "find"], LS: ["Dossier", "find"], WebFetch: ["Web", "web"], WebSearch: ["Web", "web"], Task: ["Agent", "agent"], Agent: ["Agent", "agent"] };
function renderDiff(pre, text) {
  pre.innerHTML = "";
  for (const line of String(text).split("\n")) { const sp = document.createElement("span"); sp.textContent = line + "\n"; if (line.startsWith("+ ")) sp.className = "add"; else if (line.startsWith("- ")) sp.className = "del"; pre.appendChild(sp); }
}
function workEvent(e) {
  const box = feedBox();
  if (e.phase === "say") { feedAdd(e.text, "jimmy", e.ts, e.replay); return; }
  if (e.phase === "start") {
    const [kind, cls] = WORK_KIND[e.tool] || [e.tool || "Outil", "other"];
    const d = document.createElement("div"); d.className = "feed-row work"; d.dataset.who = "jimmy"; d.dataset.kind = cls; d.dataset.state = e.replay ? "done" : "run"; d.dataset.wid = e.id || "";
    d.innerHTML = '<time></time><div><b></b><span class="lbl"></span><code class="tgt"></code><details hidden><summary>Voir le détail</summary><pre></pre></details><em class="res"></em></div><i class="st"></i>';
    $("time", d).textContent = feedTime(e.ts); $("b", d).textContent = "Jimmy · " + kind; $(".lbl", d).textContent = (e.label || "").replace(/^[^·]*·\s*/, "");
    const tgt = e.target || ""; $(".tgt", d).textContent = tgt ? tgt.split(/[\\/]/).slice(-3).join("/") : ""; $(".tgt", d).hidden = !tgt; $(".tgt", d).title = tgt;
    if (e.detail) { $("details", d).hidden = false; renderDiff($("pre", d), e.detail); if (cls === "edit" && !e.replay) $("details", d).open = true; }
    box.appendChild(d); if (e.id) L.workRows[e.id] = d; feedTrim(box); touchActivity(e.replay);
  } else if (e.phase === "end") {
    const d = L.workRows[e.id]; if (!d) return;
    d.dataset.state = e.ok ? "ok" : "err"; const r = $(".res", d); r.textContent = e.ok ? "" : (e.out || "échec"); r.hidden = e.ok;
    if (e.out && e.ok && d.dataset.kind === "cmd") { r.textContent = e.out; r.hidden = false; }
    touchActivity(e.replay);
  }
}
function addXfer(from, to, why) {
  const nm = w => w === "jimmy" ? "Jimmy" : S.localName, col = w => w === "jimmy" ? "var(--accent)" : "var(--local)";
  closeSteps();
  const d = document.createElement("div"); d.className = "xfer"; d.style.setProperty("--from", col(from)); d.style.setProperty("--to", col(to));
  d.innerHTML = '<span class="mid"><b class="f"></b><span>→</span><b class="t"></b><em></em></span>';
  $("b.f", d).textContent = nm(from); $("b.t", d).textContent = nm(to); $("em", d).textContent = why ? "· " + why : "";
  put(d); refreshEmpty(); scrollDown(true);
}
/* ---- les rendus (captures) : de simples images dans la conversation, pendant ou à la fin du travail */
function openLightbox(it) { L.cur = it; $("#lbImg").src = it.src; $("#lbCap").textContent = it.caption || "Capture"; $("#lightbox").hidden = false; }
$("#lbClose").onclick = () => { $("#lightbox").hidden = true; };
$("#lightbox").onclick = e => { if (e.target.id === "lightbox") $("#lightbox").hidden = true; };
$("#lbAttach").onclick = () => { if (L.cur) call("liveAttach", L.cur.file); $("#lightbox").hidden = true; };
$("#lbCopy").onclick = () => { if (L.cur) call("liveCopy", L.cur.file); };
$("#lbSave").onclick = () => { if (L.cur) call("liveSave", L.cur.file, L.cur.caption || ""); };
function addImage(e) {
  closeSteps();
  const who = e.who || "local", d = document.createElement("div"); d.className = "msg image";
  d.style.setProperty("--c", who === "jimmy" ? "var(--accent)" : who === "user" ? "var(--muted)" : "var(--local)");
  d.innerHTML = '<div class="who"><i></i><b></b></div><figure><img alt=""><figcaption><span></span><span class="fbtns"><button type="button" class="cp">Copier</button><button type="button" class="sv">Enregistrer…</button><button type="button" class="ag">Agrandir</button></span></figcaption></figure>';
  $("b", d).textContent = who === "user" ? "CAPTURE · TOI" : who === "jimmy" ? "JIMMY · IMAGE" : (e.name || S.localName).toUpperCase() + " · RENDU";
  const img = $("img", d); $("figcaption span", d).textContent = e.caption || "Rendu";
  if (e.missing) { img.remove(); $(".fbtns", d).remove(); $("figcaption span", d).textContent = (e.caption || "Rendu") + " (image supprimée : les rendus sont gardés un nombre de jours limité)"; }
  else { img.onload = () => scrollDown(!e.replay); img.src = e.src; img.onclick = () => openLightbox(e); $(".ag", d).onclick = () => openLightbox(e); $(".cp", d).onclick = () => call("liveCopy", e.file); $(".sv", d).onclick = () => call("liveSave", e.file, e.caption || ""); }
  /* rendus de fin de tâche : placés AVANT la dernière réponse de Jimmy (le résumé reste en dernier) */
  const box = S.into || chat, last = e.before ? [...box.querySelectorAll(":scope > .msg.assistant:not(.dialog):not(.live)")].pop() : null;
  if (last) box.insertBefore(d, last); else put(d);
  refreshEmpty(); scrollDown(true);
  if (!e.replay && !e.missing) feedImage({ src: e.src, file: e.file, caption: "Envoyé dans la conversation : " + (e.caption || "image"), who });
}
/* vignette dans le fil d'activité (rendus, images envoyées, pages ouvertes) : un clic l'agrandit */
function feedImage(e) {
  if (!e.src) return;
  const box = feedBox(), w = e.who === "local" || e.who === "user" ? e.who : "jimmy", d = document.createElement("div");
  d.className = "feed-row img"; d.dataset.who = w;
  d.innerHTML = "<time></time><div><b></b><span></span><img alt=\"\" loading=\"lazy\"></div>";
  $("time", d).textContent = feedTime(e.ts); $("b", d).textContent = w === "local" ? S.localName : w === "user" ? "Toi" : "Jimmy";
  $("span", d).textContent = e.caption || "Image";
  const img = $("img", d); img.src = e.src; img.onclick = () => openLightbox({ src: e.src, file: e.file, caption: e.caption });
  img.onload = () => feedStick();
  box.appendChild(d); feedTrim(box); touchActivity(e.replay);
}

/* ------------------------------------------------------------------ préférences venues de Python */
function fillSelect(sel, items, current) { sel.innerHTML = ""; for (const [label, value] of items) { const o = document.createElement("option"); o.textContent = label; o.value = value; sel.appendChild(o); } sel.value = current; }
function applyPrefs(p) {
  S.prefs = p; const r = document.documentElement.style;
  r.setProperty("--accent", p.accent[0]); r.setProperty("--accent2", p.accent[1]);
  r.setProperty("--neon-a", p.accent[0]); r.setProperty("--neon-b", p.accent[0].toLowerCase() === "#22d3ee" ? "#ff2bd6" : p.accent[1]); r.setProperty("--chat-size", (p.chat_font || 15) + "px");
  $("#version").textContent = "version " + p.version;
  applySavedUi(p.ui);
  S.localName = p.local_name || "Aurélie";
  if (p.local_color) r.setProperty("--local", p.local_color);
  $("#duo").hidden = !p.local_enabled; refreshDuo();
  fillSelect($("#selModel"), p.models, p.model || ""); fillSelect($("#selEffort"), p.efforts, p.effort || "");
  fillSelect($("#selVoice"), p.voices.map(v => [v, v]), p.voice_preset);
  $$("#voiceMenu input[data-k]").forEach(i => i.checked = !!p.toggles[i.dataset.k]);
  $("#routeSeg").hidden = !p.local_enabled; $("#localStats").hidden = !p.local_enabled; $("#btnLocal").hidden = !!p.local_enabled; $("#swLocal").checked = !!p.local_enabled; setRoute(p.route);
  $("#wakeWord").textContent = p.wake_label;
  document.body.classList.toggle("psy", !!p.psy); S.psy = p.psy_level || (p.psy ? 1 : 0); renderThemeMenu();
}
function toast(text, err) { const t = document.createElement("div"); t.className = "toast" + (err ? " err" : ""); t.textContent = text; $("#toasts").appendChild(t); setTimeout(() => t.remove(), 7000); }

/* ------------------------------------------------------------------ événements Python -> page */
function onEvent(e) {
  switch (e.t) {
    case "prefs": applyPrefs(e.p); break;
    case "state": setState(e.state); break;
    case "actor": S.actor = e.who || "idle"; refreshDuo(); break;
    case "handoff": showHandoff(e); feedAdd((e.from === "jimmy" ? "Jimmy" : S.localName) + " passe la main à " + (e.to === "jimmy" ? "Jimmy" : S.localName) + (e.why ? " (" + e.why + ")" : ""), e.from); break;
    case "live_action": feedAdd(e.text, e.who); break;
    case "work": workEvent(e); break;
    case "feed_clear": $("#feed").innerHTML = FEED_EMPTY; L.workRows = {}; L.feedN = 0; $("#feedCount").textContent = ""; break;
    case "feed_item": feedAdd(e.text, e.who, e.ts, true); break;
    case "feed_image": feedImage(e); break;
    case "xfer": addXfer(e.from, e.to, e.why); break;
    case "image": addImage(e); break;
    case "status": $("#statusLbl").textContent = e.text; break;
    case "msg": e.role === "user" ? addMsg("user", e.text) : addMsg("assistant", e.text, e.label, e.color); break;
    case "system": addSystem(e.text); break;
    case "step": addStep(e.text, e.first); break;
    case "live_begin": liveBegin(); break;
    case "live_chunk": liveChunk(e.text, e.duration); break;
    case "live_end": liveEnd(e.text, e.label, e.color); break;
    case "clear": clearChat(); break;
    case "hist_more": histMore(e.n); break;
    case "hist_begin": histBegin(); break;
    case "hist_end": histEnd(); break;
    case "sessions": S.sessions = e.items; S.current = e.current; renderSessions(); break;
    case "usage": { const i = e.i, bar = $("#usageBar" + i); bar.style.width = e.pct + "%"; bar.style.background = e.color || ""; $("#usageText" + i).textContent = (e.text || "").replace(/^(Session|Semaine)\s*:\s*/, ""); break; }
    case "usage_title": $("#usageTitle").textContent = e.text; break;
    case "ctx": { $("#ctxLbl").textContent = e.label; const b = $("#ctxBar"); b.style.width = e.pct + "%"; b.style.background = e.color || ""; $(".ctx").title = e.tip || ""; break; }
    case "folder": $("#folderLbl").textContent = e.text; break;
    case "level": S.level = Math.max(S.level, e.rms); { const was = performance.now() - S.lastLevel < 2500; S.lastLevel = performance.now(); if (!was) updateTalk(); } $("#micLevel").style.width = Math.min(100, e.rms * 900) + "%"; break;
    case "preview": { const p = $("#preview"); p.textContent = e.text; p.hidden = !e.text; break; }
    case "append": input.value = (input.value ? input.value + " " : "") + e.text; fit(); input.focus(); break;
    case "placeholder": input.placeholder = e.text; break;
    case "talk": S.listening = !!e.active; updateTalk(); break;
    case "mute": S.muted = !!e.on; updateTalk(); break;
    case "restart_needed": $("#restartBanner").hidden = false; break;
    case "swap": chat.style.opacity = 0; requestAnimationFrame(() => { chat.style.transition = "opacity .45s"; chat.style.opacity = 1; setTimeout(() => chat.style.transition = "", 500); });
      setTimeout(() => { chat.style.opacity = ""; chat.style.transition = ""; }, 1200);     /* filet : la discussion ne reste JAMAIS invisible si l'animation est interrompue (fenêtre cachée, page rechargée) */
      break;
    case "focus": input.focus(); break;
    case "update": {
      const b = $("#btnUpdate"), busy = ["checking", "downloading", "installing"].includes(e.state);
      b.dataset.state = e.state; b.disabled = busy; $("#updText").textContent = e.text;
      if (!busy) { toast(e.text, e.state === "error"); setTimeout(() => { if (!b.disabled) { $("#updText").textContent = "Vérifier les mises à jour"; b.dataset.state = ""; } }, 7000); }
      break;
    }
    case "dragging": $("#dropHint").hidden = !e.on; break;
    case "dialog": addDialog(e); break;
    case "attached": S.attached = e.items || []; renderChips(); break;
    case "localstats": { const n = e.local + e.relay + e.direct + (e.delegated || 0) + (e.checks || 0); $("#localStatsText").textContent = n ? `${e.name || "IA locale"} : ${e.local} réponses seule \u00b7 ${e.relay} relais \u00b7 ${e.direct} direct à Claude \u00b7 ${e.delegated || 0} recherches pour Jimmy \u00b7 ${e.checks || 0} contrôles de rendu` : "aucune demande pour l'instant"; break; }
    case "toast": toast(e.text, e.err); break;
    case "psy": document.body.classList.toggle("psy", e.level > 0); S.psy = e.level || 0; break;
  }
}
window.addEventListener("load", () => { fit(); connect(); setTimeout(() => input.focus(), 300); });
