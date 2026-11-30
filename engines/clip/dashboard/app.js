// ClipEditor dashboard: talks to scripts/dashboard.py on localhost. Design: notes/dashboard-design.md
"use strict";

const PLATFORMS = ["tiktok", "instagram", "youtube"];
const SHORT = { tiktok: "TT", instagram: "IG", youtube: "YT", instagram_trial: "IG trial" };
const NAMES = { tiktok: "TikTok", instagram: "Instagram", youtube: "YouTube", twitch: "Twitch" };
const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();   // style.css :root
const SERIES = { tiktok: token("--accent"), instagram: token("--muted"), youtube: token("--text") };   // green = approved only
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : ""); // CSV / hand-typed links: never javascript: etc.
const fmt = (n) => (n == null ? "–" : new Intl.NumberFormat("en", { notation: n >= 10000 ? "compact" : "standard", maximumFractionDigits: 1 }).format(n));
const charts = {};
const state = { videos: [], allVideos: [], stats: { rows: [], links: {} }, settings: null, library: null, selected: null, csvRows: null };

// ---------------------------------------------------------------- API
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const data = res.headers.get("Content-Type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error(data?.error || `HTTP ${res.status}`);
  return data;
}
const post = (path, body = {}) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json", "X-ClipEditor": "1" }, body: JSON.stringify(body) });

function toast(msg, err = false) {
  const el = document.createElement("div");
  el.textContent = msg;
  if (err) el.className = "err";
  $("#toast").append(el);
  setTimeout(() => el.remove(), err ? 9000 : 4000);
}

function confirmDialog(html, okLabel = "OK", cancel = true) {
  const dlg = $("#dialog");
  $("#dialog-body").innerHTML = html;
  dlg.querySelector('button[value="cancel"]').classList.toggle("hidden", !cancel);
  $("#dialog-ok").textContent = okLabel;
  dlg.returnValue = "";   // else an Esc / backdrop close after an earlier OK keeps "ok" and would confirm this one
  dlg.showModal();
  return new Promise((resolve) => dlg.addEventListener("close", () => resolve(dlg.returnValue === "ok"), { once: true }));
}

// ---------------------------------------------------------------- stats helpers
function latestByPost() {
  const latest = new Map();
  for (const r of state.stats.rows) {
    const k = `${r.platform}:${r.post_id}`;
    if (!latest.has(k) || r.fetched_at >= latest.get(k).fetched_at) latest.set(k, r);
  }
  return latest;
}

function videoStats(name, latest = latestByPost()) {
  const links = state.stats.links[name] || {};
  const out = {};
  for (const p of PLATFORMS) if (links[p]) out[p] = latest.get(`${p}:${links[p].id}`) || { url: links[p].url };
  return out;
}

// a missing count is unknown, not 0: a sum of only unknowns shows "–"
const sumKnown = (rows, k) => (rows.some((r) => r[k] != null) ? rows.reduce((a, r) => a + (r[k] ?? 0), 0) : null);
const totalViews = (vs) => sumKnown(Object.values(vs), "views");

function videoStatus(v) {
  return Object.keys(state.stats.links[v.name] || {}).length && v.status === "approved" ? "posted" : v.status || "review";
}

// ---------------------------------------------------------------- screens (sidebar links)
const loaders = { review: pollSidebar, activity: loadStreams, videos: () => { renderVideos(); loadQueue(); }, stats: renderStats, library: loadLibrary, settings: renderSettings };
const OLD_SCREENS = { pipeline: "activity", streams: "activity" };   // bookmarks from before the sidebar
const currentTab = () => { const t = location.hash.slice(1).split("?")[0]; return loaders[t] ? t : "review"; };

function showTab() {
  const old = OLD_SCREENS[location.hash.slice(1).split("?")[0]];
  if (old) return location.replace(`#${old}`);   // fires hashchange -> showTab again
  const name = currentTab();
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${name}`));
  document.querySelectorAll("#nav a").forEach((a) => {
    a.classList.toggle("active", a.dataset.tab === name);
    if (a.dataset.tab === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  if (name !== "activity") stopStreamPoll();   // the stream list only polls while Activity is open
  loaders[name]();
}

// ---------------------------------------------------------------- sidebar: counters + Claude status
const sidebar = { review: [], activity: [], seq: 0, claude: undefined, reviewSig: null };
const CLAUDE_TEXT = { true: "Claude active", false: "Waiting for Claude (open a session)",
  null: "Claude status unknown (the dashboard server does not answer)" };

function setCount(screen, n, what) {
  $(`#count-${screen}`).textContent = n || "";
  const link = $(`#nav a[data-tab="${screen}"]`);
  const name = link.dataset.tab[0].toUpperCase() + link.dataset.tab.slice(1);
  link.setAttribute("aria-label", n ? `${name}, ${n} ${what}` : name);
}

async function pollSidebar() {   // every 10 s (with the heartbeat), when Review opens and when the window shows again
  if (document.hidden) return;   // nobody looks: skip the three requests (visibilitychange polls on return)
  const seq = ++sidebar.seq;
  const [review, activity, claude] = await Promise.all(["/api/review", "/api/activity", "/api/claude"].map((p) => api(p).catch(() => null)));
  if (seq !== sidebar.seq) return;   // a newer poll started meanwhile: its answer wins, an older one never overwrites it
  if (review) {
    sidebar.review = review;
    setCount("review", review.filter((i) => i.state === "preview").length, "to review");
  }
  if (activity) {
    sidebar.activity = activity;
    setCount("activity", activity.filter((r) => r.waiting_claude || r.error).length, "need attention");
  }
  const active = claude ? !!claude.active : null;   // null: no answer
  if (active !== sidebar.claude) {   // written only on a change: no repeated screen-reader announcements
    sidebar.claude = active;
    const box = $("#claude-status");
    box.className = `claude-status ${active === null ? "unknown" : active ? "on" : "off"}`;
    box.title = CLAUDE_TEXT[active];
    $(".label", box).textContent = CLAUDE_TEXT[active];
  }
  if (currentTab() === "review") renderReview();
  if (currentTab() === "activity") renderActivityList();   // the Claude line and new rows show without a stream poll
}

// ---------------------------------------------------------------- review: one card per preview waiting for me
// A card is rebuilt only when its own item changed, so a playing video and half-typed feedback survive the 10 s poll.
const review = { drafts: {}, open: new Set(), sigs: {}, why: {}, mode: {} };   // drafts: typed feedback per card; open: feedback box shown
// why: an A/B card's typed Why; mode: what its feedback box sends ("a" / "b": Pick + feedback, "both": Feedback on both)
const reviewKey = (i) => (i.kind === "stream" ? `stream/${i.vod}/${i.cid}` : `inbox/${i.name}`);
const reviewPath = (i, action) => (i.kind === "stream"
  ? `/api/streams/${encodeURIComponent(i.vod)}/clips/${encodeURIComponent(i.cid)}/${action}`
  : `/api/inbox-clips/${encodeURIComponent(i.name)}/${action}`);
const previewName = (file) => String(file || "").replace(/-v\d+\.mp4$/, "");
const failedText = (st) => `The preview failed: ${String(st).replace(/^preview failed:\s*/, "").replace(/\.\s*$/, "") || "unknown error"}.`;

function reviewCard(i) {
  if (i.pair) return pairCard(i);
  const key = reviewKey(i), st = String(i.state || ""), v = i.version;
  const failed = st.startsWith("preview failed");
  const open = review.open.has(key);
  const media = i.file ? `<div class="media"><video class="preview" controls preload="metadata" playsinline src="/previews/${encodeURIComponent(i.file)}"></video></div>`
    : v ? `<p class="muted small-text">This preview is on ${esc(i.pc || "another PC")}.</p>` : "";
  const status = st === "rendering" || st === "feedback" ? '<p class="making">Claude is making a new version.</p>'
    : failed ? `<p class="errors">${esc(failedText(st))}</p>` : "";
  const actions = st === "preview" ? `<div class="actions">
        ${i.file ? `<button class="primary" data-act="approve">Approve v${esc(v)}</button>` : ""}
        <button data-act="feedback-open" aria-expanded="${open}">Feedback</button>
        <button class="danger" data-act="reject">Reject</button></div>
      <div class="fb-form${open ? "" : " hidden"}"><textarea rows="3" aria-label="What should change in v${esc(v)}?" placeholder="What should change in v${esc(v)}?">${esc(review.drafts[key] || "")}</textarea>
        <button data-act="feedback">Send feedback on v${esc(v)}</button></div>`
    : failed ? '<div class="actions"><button class="primary" data-act="retry">Retry</button></div>' : "";
  return `<article class="review-card" data-key="${esc(key)}">${media}
    <div class="info"><h3>${esc(i.title)}</h3>
      <p class="muted small-text">${v ? `v${esc(v)}` : "first version"} · ${i.kind === "stream" ? "stream clip" : i.long ? "Long video" : "inbox"}${i.trial_result === "loser" ? ` · Trial Reel: ${i.trial_views != null ? esc(i.trial_views) : "?"} views (under ${esc(i.trial_bar ?? 500)})` : i.trial_views != null ? ` · did well as a Trial Reel: ${esc(i.trial_views)} views` : ""}</p>
      ${postCaption(i.cut_plan)}${status}${actions}
      <details class="cut-plan"><summary>Cut plan</summary><pre class="output">${esc(i.cut_plan || "No cut plan saved for this version.")}</pre></details>
    </div></article>`;
}

// An A/B pair (notes/ab-variants-design.md): the latest round's A and B side by side. Pick only while both exist and
// nothing renders or failed (Review Focus 2, 6); a failed side gets Retry, the other a plain Approve (Review Focus 1).
const FB_MODE = { a: ["Pick A and send feedback", "What should change in A?"], b: ["Pick B and send feedback", "What should change in B?"],
  both: ["Send feedback on both", "What should change in both?"] };
const fbMode = (key) => (FB_MODE[review.mode[key]] ? review.mode[key] : "both");

function pairState(i) {
  const p = i.pair, st = String(i.state || "");
  // failed comes from the state: after Retry the state is `feedback` / `rendering` while failed_variants still names
  // the variant until its new job ends, and then there is nothing to Approve or Retry yet
  return { p, st, failed: st.startsWith("preview failed"),
    canPick: st === "preview" && !!p.a && !!p.b && !p.pending.length && !p.failed.length };
}

function pairSide(side, ps) {
  const { p, canPick, failed } = ps, s = p[side], L = side.toUpperCase();
  const media = s && s.file ? `<div class="media"><video class="preview" controls preload="metadata" playsinline src="/previews/${encodeURIComponent(s.file)}"></video></div>`
    : s ? `<p class="muted small-text">v${esc(s.v)} is on ${esc(s.pc || "another PC")}.</p>` : "";
  const why = String((p.failed_why || {})[side] || "render failed").replace(/\.\s*$/, "");
  const status = p.pending.includes(side) ? `<p class="making">${L} is rendering.</p>`
    : failed && p.failed.includes(side) ? `<p class="errors">${L} failed: ${esc(why)}.</p>
      <div class="actions"><button class="primary" data-act="retry">Retry</button></div>`
    : p.failed.includes(side) ? `<p class="making">${L} is being made again.</p>`   // Retry pressed, not resubmitted yet
    : s ? "" : `<p class="muted small-text">No ${L} yet.</p>`;
  const lone = failed && !p.pending.length && s && s.file && !p.failed.includes(side);   // the working one of a failed pair
  const buttons = canPick && s.file ? `<div class="actions">
        <button class="primary" data-act="pick" data-side="${side}">Pick ${L}</button>
        <button data-act="pick-fb" data-side="${side}">Pick ${L} + feedback</button></div>`
    : lone ? `<div class="actions"><button class="primary" data-act="approve-side" data-side="${side}">Approve v${esc(s.v)}</button></div>` : "";
  return `<section class="pair-side" data-side="${side}">
      <p class="side-head"><b>${L}</b>${s ? ` · v${esc(s.v)}` : ""}${s && s.note ? ` · ${esc(s.note)}` : ""}</p>
      ${media}${status}${buttons}${s ? postCaption(s.cut_plan) : ""}
      ${s ? `<details class="cut-plan"><summary>Cut plan of ${L}</summary><pre class="output">${esc(s.cut_plan || "No cut plan saved for this version.")}</pre></details>` : ""}
    </section>`;
}

function pairCard(i) {
  const key = reviewKey(i), ps = pairState(i), { p, st, canPick } = ps;
  const open = review.open.has(key) && st === "preview", mode = canPick ? fbMode(key) : "both";
  const making = st === "feedback" || (st === "rendering" && !p.pending.length) ? '<p class="making">Claude is making a new version.</p>' : "";
  const why = canPick ? `<label class="form pick-why small-text">Why? (optional, saved with your pick)<input type="text" data-act="why" autocomplete="off" value="${esc(review.why[key] || "")}"></label>` : "";
  const shared = st === "preview" ? `<div class="actions">
        ${i.version ? `<button data-act="feedback-open" aria-expanded="${open && mode === "both"}">Feedback on both</button>` : ""}
        <button class="danger" data-act="reject">Reject</button></div>
      <div class="fb-form${open ? "" : " hidden"}"><textarea rows="3" aria-label="${esc(FB_MODE[mode][1])}" placeholder="${esc(FB_MODE[mode][1])}">${esc(review.drafts[key] || "")}</textarea>
        <button data-act="feedback">${esc(FB_MODE[mode][0])}</button></div>`
    : "";   // Reject only in `preview`, like the single card
  return `<article class="review-card pair" data-key="${esc(key)}">
    <div class="info"><h3>${esc(i.title)}</h3>
      <p class="muted small-text">A/B pair, round ${esc(p.round)} · ${i.kind === "stream" ? "stream clip" : "inbox"}</p>${making}</div>
    <div class="pair-sides">${pairSide("a", ps)}${pairSide("b", ps)}</div>
    ${why || shared ? `<div class="info">${why}${shared}</div>` : ""}</article>`;
}

// the caption the posting queue will use: the cut plan's POST lines (render.py --dry)
function postCaption(cutPlan) {
  const lines = String(cutPlan || "").split(/\r?\n/);
  const cap = lines.find((l) => l.startsWith("POST  caption: "));
  const own = lines.filter((l) => /^POST  (tiktok|youtube|instagram) caption: /.test(l)).map((l) => l.slice(6));
  const head = lines.find((l) => l.startsWith("POST  title: ") || l.startsWith("POST  game: "));
  const warn = lines.filter((l) => l.startsWith("WARNING: post:")).map((l) => l.replace("WARNING: post: ", ""));
  if (!cap && !head && !warn.length) return "";
  return `<div class="post-caption small-text">${cap ? `<div>${esc(cap.slice(15))}</div>` : ""}${own.map((o) => `<div class="muted">${esc(o)}</div>`).join("")}${head ? `<div class="muted">${esc(head.slice(6))}</div>` : ""}${warn.map((w) => `<div class="warn">${esc(w)}</div>`).join("")}</div>`;
}

function renderReview() {
  const items = sidebar.review;
  const sig = JSON.stringify(items);
  if (sig === sidebar.reviewSig) return;   // unchanged: leave the DOM alone
  sidebar.reviewSig = sig;
  const box = $("#review-items");
  if (!items.length) { box.innerHTML = '<p class="panel empty muted">Nothing to review.</p>'; review.sigs = {}; return; }
  box.querySelector(".empty")?.remove();
  const old = new Map([...box.querySelectorAll(".review-card")].map((c) => [c.dataset.key, c]));
  const sigs = {};
  let prev = null;
  for (const i of items) {
    const key = reviewKey(i), s = JSON.stringify(i);
    sigs[key] = s;
    let card = old.get(key);
    old.delete(key);
    if (!card || review.sigs[key] !== s) {   // new or changed: build this card only
      const t = document.createElement("template");
      t.innerHTML = reviewCard(i).trim();
      const fresh = t.content.firstElementChild;
      if (card) card.replaceWith(fresh);
      card = fresh;
      wireReviewCard(card, i);
    }
    if ((prev ? prev.nextElementSibling : box.firstElementChild) !== card) prev ? prev.after(card) : box.prepend(card);
    prev = card;
  }
  old.forEach((c) => c.remove());
  review.sigs = sigs;
}

// An open <video> keeps its file open, and the server cannot move it into output/ (approve answers 409): let go first.
async function releasePreviews(box) {
  const vids = box.querySelectorAll("video.preview");
  vids.forEach((v) => { v.pause(); v.removeAttribute("src"); v.load(); });
  if (vids.length) await new Promise((r) => setTimeout(r, 400));
}

async function reviewPost(card, btn, i, action, body, after) {
  btn.disabled = true;
  if (action === "approve" || action === "reject" || action === "pick") await releasePreviews(card);   // pick moves or deletes mp4s
  try { after(await post(reviewPath(i, action), body)); } catch (e) { toast(e.message, true); }   // 404/409: nothing changed
  sidebar.reviewSig = null;
  delete review.sigs[reviewKey(i)];   // rebuilt either way: puts the player back after a refusal
  await pollSidebar();
}

function approveText(i, v, file) {
  const name = previewName(file);
  return i.long
    ? `<p>Approve <b>v${esc(v)}</b> of ${esc(i.title)}?</p><p>The preview is moved as it is to <code>OneDrive\\ClipEditor Long\\${esc(name)}.mp4</code> (no second render, not in the posting queue) and its other versions are deleted. Its downloaded stream footage goes to the Recycle Bin.</p>`
    : `<p>Approve <b>v${esc(v)}</b> of ${esc(i.title)}?</p><p>The preview is moved as it is to <code>output/${esc(name)}.mp4</code> (no second render) and its other versions are deleted. ${
      i.kind === "stream" ? "Its inbox fragment goes" : "Its source files in inbox/ go"} to the Recycle Bin.</p>`;
}

const approvedToast = (file) => (r) => {
  const a = r.approve || {};
  if (a.error || r.message) toast(a.error || r.message, true);
  else toast(`Approved: output/${previewName(file)}.mp4${a.note ? ` (${a.note})` : ""}`);   // a.note: inbox files an open plan still uses
};

function wireReject(card, i, btn) {
  btn?.addEventListener("click", async () => {
    const asked = confirmDialog(`<p>Reject ${esc(i.title)}?</p><label class="form">Why? (optional)<input type="text" id="reject-reason" autocomplete="off"></label>
      <p class="muted small-text">Its previews are deleted. ${i.kind === "stream" ? "The inbox fragment goes to the Recycle Bin." : i.long ? "The downloaded stream footage stays." : "The files in inbox/ stay."}</p>`, "Reject");
    const input = $("#reject-reason");
    input.onkeydown = (k) => { if (k.key === "Enter") { k.preventDefault(); $("#dialog-ok").click(); } };   // Enter = Reject, not Cancel
    input.focus();
    const ok = await asked;
    if (!ok) return;
    await reviewPost(card, btn, i, "reject", { reason: input.value.trim() }, () => toast("Rejected"));
  });
}

function wireReviewCard(card, i) {
  if (i.pair) return wirePairCard(card, i);
  const key = reviewKey(i);
  const act = (a) => card.querySelector(`[data-act="${a}"]`);
  const form = card.querySelector(".fb-form");
  const area = form?.querySelector("textarea");
  area?.addEventListener("input", () => { review.drafts[key] = area.value; });
  act("feedback-open")?.addEventListener("click", (e) => {
    const open = !form.classList.toggle("hidden");
    if (open) review.open.add(key); else review.open.delete(key);
    e.currentTarget.setAttribute("aria-expanded", String(open));
    if (open) area.focus();
  });
  act("approve")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const ok = await confirmDialog(approveText(i, i.version, i.file), "Approve");
    if (!ok) return;
    await reviewPost(card, btn, i, "approve", { version: i.version }, approvedToast(i.file));
  });
  act("feedback")?.addEventListener("click", async (e) => {
    const text = (area.value || "").trim();
    if (!text) { area.focus(); return toast("Write what should change first", true); }
    await reviewPost(card, e.currentTarget, i, "feedback", { version: i.version, text }, () => {
      delete review.drafts[key];
      review.open.delete(key);
      toast("Feedback saved: Claude makes a new version");
    });
  });
  wireReject(card, i, act("reject"));
  act("retry")?.addEventListener("click", (e) => reviewPost(card, e.currentTarget, i, "retry", {}, () => toast("Sent back to Claude for a new version")));
}

// An A/B card: Pick / Pick + feedback per side, one Why for the card, Feedback on both, Reject; Approve vN and Retry
// when a variant failed. One feedback box for the card: review.mode says what it sends.
function wirePairCard(card, i) {
  const key = reviewKey(i), p = i.pair;
  const all = (a) => [...card.querySelectorAll(`[data-act="${a}"]`)];
  const form = card.querySelector(".fb-form");
  const area = form?.querySelector("textarea");
  const send = form?.querySelector('[data-act="feedback"]');
  const whyBox = card.querySelector('[data-act="why"]');
  const why = () => (whyBox ? whyBox.value.trim() : "");
  const done = () => { delete review.drafts[key]; delete review.why[key]; delete review.mode[key]; review.open.delete(key); };
  area?.addEventListener("input", () => { review.drafts[key] = area.value; });
  whyBox?.addEventListener("input", () => { review.why[key] = whyBox.value; });
  const openers = [...all("pick-fb"), ...all("feedback-open")];
  const modeOf = (b) => b.dataset.side || "both";
  const modeNow = () => (openers.some((b) => modeOf(b) === fbMode(key)) ? fbMode(key) : "both");   // a stale a / b: both
  const showBox = (open, mode) => {
    form.classList.toggle("hidden", !open);
    area.placeholder = FB_MODE[mode][1];
    area.setAttribute("aria-label", FB_MODE[mode][1]);
    send.textContent = FB_MODE[mode][0];
    openers.forEach((b) => b.setAttribute("aria-expanded", String(open && modeOf(b) === mode)));
  };
  if (form) showBox(review.open.has(key), modeNow());
  openers.forEach((b) => b.addEventListener("click", () => {   // the same button again closes; another switches what it sends
    const mode = modeOf(b), open = !(review.open.has(key) && modeNow() === mode);
    review.mode[key] = mode;
    if (open) review.open.add(key); else review.open.delete(key);
    showBox(open, mode);
    if (open) area.focus();
  }));
  all("pick").forEach((btn) => btn.addEventListener("click", async () => {
    const side = btn.dataset.side, s = p[side];
    const ok = await confirmDialog(`${approveText(i, s.v, s.file)}<p>Your pick is saved for the taste report.</p>`, `Pick ${side.toUpperCase()}`);
    if (!ok) return;
    const w = why();
    await reviewPost(card, btn, i, "pick", { version: s.v, ...(w ? { why: w } : {}) }, (r) => { done(); approvedToast(s.file)(r); });
  }));
  send?.addEventListener("click", async (e) => {
    const text = (area.value || "").trim();
    if (!text) { area.focus(); return toast("Write what should change first", true); }
    const mode = modeNow();
    if (mode === "both") {
      return reviewPost(card, e.currentTarget, i, "feedback", { version: i.version, text: `(on both) ${text}` }, () => {
        done();
        toast("Feedback saved: Claude makes a new pair");
      });
    }
    const w = why();
    await reviewPost(card, e.currentTarget, i, "pick", { version: p[mode].v, ...(w ? { why: w } : {}), feedback: text }, () => {
      done();
      toast(`Picked ${mode.toUpperCase()}: Claude makes a new version with your feedback`);
    });
  });
  all("approve-side").forEach((btn) => btn.addEventListener("click", async () => {
    const s = p[btn.dataset.side];
    const ok = await confirmDialog(approveText(i, s.v, s.file), "Approve");
    if (!ok) return;
    await reviewPost(card, btn, i, "approve", { version: s.v }, approvedToast(s.file));
  }));
  all("retry").forEach((btn) => btn.addEventListener("click", () => reviewPost(card, btn, i, "retry", {}, () => toast("Sent back to Claude for a new version"))));
  wireReject(card, i, card.querySelector('[data-act="reject"]'));
}

async function loadCore() {
  const [all, stats, settings] = await Promise.all([api("/api/videos?all=1"), api("/api/stats"), api("/api/settings")]);
  Object.assign(state, { allVideos: all, videos: all.filter((v) => !v.hidden), stats, settings });   // hidden: off the Videos list only
  renderBanner();
}

// ---------------------------------------------------------------- videos
function renderVideos() {
  const q = $("#video-filter").value.toLowerCase();
  const latest = latestByPost();
  const grid = $("#video-grid");
  const list = state.videos.filter((v) => !q || `${v.name} ${v.hook}`.toLowerCase().includes(q));
  grid.innerHTML = list.map((v) => {
    const vs = videoStats(v.name, latest);
    const badges = PLATFORMS.map((p) => vs[p] ? `<span class="chip">${SHORT[p]} ${fmt(vs[p].views)}</span>` : "").join("");
    const st = videoStatus(v);
    return `<div class="card ${state.selected === v.name ? "selected" : ""}" data-name="${esc(v.name)}" tabindex="0">
      <div class="thumb" style="background-image:url('/thumb/${encodeURIComponent(v.name).replace(/'/g, "%27")}.jpg')">
        ${v.duration ? `<span class="dur">${v.duration.toFixed(1)}s</span>` : ""}</div>
      <div class="body"><div class="title">${esc(v.name)}</div>
        <div class="muted">${esc(v.date)} · ${esc(v.type)}</div>
        <div class="chips"><span class="chip status-${esc(st)}">${esc(st)}</span>${badges || '<span class="chip off">not posted</span>'}</div>
        ${v.warning ? `<div class="errors small-text">${esc(v.warning)}</div>` : ""}</div></div>`;
  }).join("") || '<p class="muted">No videos yet: log notes appear here after the first render.</p>';
  grid.querySelectorAll(".card").forEach((c) => {
    c.onclick = () => openVideo(c.dataset.name);
    c.onkeydown = (e) => e.key === "Enter" && openVideo(c.dataset.name);
  });
  if (state.selected) openVideo(state.selected, false);
}

// ---------------------------------------------------------------- posting queue (Videos)
const POST_STATE = {
  youtube: { queued: "queued", uploading: "uploading", waiting_tap: "private: set it public", live: "live", failed: "failed",
    scheduled: "scheduled in Chrome", browser_due: "Chrome posts it at its slot" },
  tiktok: { queued: "queued", uploading: "uploading", waiting_tap: "draft in your TikTok inbox", live: "live", failed: "failed",
    scheduled: "scheduled in Chrome", browser_due: "Chrome posts it at its slot" },
  instagram: { queued: "queued", uploading: "uploading", live: "live", failed: "failed", skipped: "not posted" },
  instagram_trial: { queued: "queued", uploading: "uploading", live: "live", failed: "failed", skipped: "not posted" },
};
const postChip = (p, st, e = null, igHeld = false) => {
  const s = st?.state || "queued";
  const cls = s === "failed" ? "bad" : s === "live" ? "status-done" : s === "queued" || s === "skipped" ? "off" : "busy";
  const held = igHeld && p === "instagram" && s === "queued";   // only Instagram waits for the batch; YouTube/TikTok never do
  const label = `${SHORT[p] || p} ${held ? "waits for the Trial Reel batch" : POST_STATE[p][s] || s}`;
  const link = s === "live" && safeUrl(st.url) ? ` <a href="${esc(st.url)}" target="_blank" rel="noopener">open</a>` : "";
  let trial = "";
  if (p === "instagram" && st?.trial) {
    trial = st.trial_ok === false ? ' <span class="chip bad">normal Reel!</span>' : ' <span class="chip off">Trial Reel</span>';
  }
  const why = st?.error || st?.reason;   // a failure, or why Instagram was skipped (e.g. posted as a Trial Reel)
  return `<span class="chip ${cls}"${why ? ` title="${esc(why)}"` : ""}>${esc(label)}</span>${link}${trial}`;
};
const POST_PLATFORMS = ["youtube", "tiktok", "instagram"];
// postqueue._parts: the platforms, plus an announcement's Trial Reel (instagram_trial) when the entry has one
const postParts = (e) => POST_PLATFORMS.concat("instagram_trial" in e ? ["instagram_trial"] : []);
const allQueued = (e) => postParts(e).every((p) => ["queued", "skipped"].includes(e[p]?.state || "queued"));
const editable = (e) => allQueued(e) || (e.instagram?.state || "queued") === "queued";   // postqueue.edit's rule: Instagram (public) still waits

let batchSkipped = [];   // backlog videos the last "batch on" could not add (no caption in their note)
let batchNeedsCaption = [];   // backlog videos it added, held until their caption is fixed (Edit)
const COUNT_WORD = ["No", "One", "Two", "Three", "Four", "Five", "Six"];
function queueExplain(q) {   // how YouTube and TikTok go out, per posting mode (the Instagram rules follow it)
  const times = q.slots.map(esc).join(", ");
  if (q.browser_posting?.on)
    return `Every morning Claude lists today's clips in chat (enough a day to empty the queue before the next stream) and waits for your OK; then it schedules TikTok and YouTube in Chrome at today's times (${times}, Dutch time). A clip you leave out moves to the next day's list.`;
  return `${COUNT_WORD[q.slots.length] || q.slots.length} a day around ${times} (Dutch time, up to 20 minutes either way). YouTube uploads private; TikTok arrives as a draft in your inbox;`;
}
function batchPanel(tb = {}) {
  const rows = [];
  const slots = Array.isArray(tb.slots) && tb.slots.length ? tb.slots.map(esc).join(", ") : "-";
  if (tb.on) {
    rows.push(`<span class="small-text">Next slot: <b>${esc(tb.next || "-")}</b> · ${tb.left} left${tb.ends ? `, ends ${esc(tb.ends)}` : ""}</span>`);
    if (tb.paused) rows.push(`<span class="chip bad">${esc(tb.paused)}</span> <button class="primary" data-batch="resume">Resume</button>`);
  }
  if (batchSkipped.length) rows.push(`<span class="small-text muted">No caption in their note, not added: ${batchSkipped.map(esc).join(", ")}</span>`);
  if (batchNeedsCaption.length) rows.push(`<span class="small-text muted">Added, but held until you fix the caption (Edit): ${batchNeedsCaption.map(esc).join(", ")}</span>`);
  return `<div class="queue-batch"><label><input type="checkbox" id="batch-on"${tb.on ? " checked" : ""}> <b>Trial Reel batch</b></label>
    <span class="muted small-text">${tb.on ? `only Trial Reels go to Instagram, at ${slots} (Dutch time); other videos post YouTube and TikTok at their slot, their Instagram waits until the batch is off` : "off"}</span>
    ${rows.map((r) => `<div>${r}</div>`).join("")}</div>`;
}

async function batchAction(act) {
  try {
    const on = act !== "off";
    if (!on && !confirm("Switch the Trial Reel batch off? The videos left wait until you switch it on again.")) return loadQueue();
    const r = await post("/api/queue/trial-batch", { on });
    batchSkipped = on ? r.skipped || [] : [];
    batchNeedsCaption = on ? r.needs_caption || [] : [];
    if (on) toast(`Trial Reel batch on: ${(r.added || []).length} older video(s) added${batchNeedsCaption.length ? `, ${batchNeedsCaption.length} held (check caption)` : ""}${batchSkipped.length ? `, ${batchSkipped.length} skipped (no caption)` : ""}`);
  } catch (err) { toast(err.message, true); }
  loadQueue();
}

async function loadQueue() {
  const box = $("#queue");
  let q;
  try { q = await api("/api/queue"); } catch (e) { box.innerHTML = `<p class="errors">Posting queue: ${esc(e.message)}</p>`; return; }
  const tb = q.trial_batch || {};   // an older server sends no trial_batch
  const rows = q.entries.map((e) => {
    const errs = postParts(e).filter((p) => e[p]?.state === "failed");
    const edit = (editable(e) ? '<button data-act="edit">Edit</button>' : "") + (allQueued(e) ? '<button class="danger" data-act="remove">Remove</button>' : "");
    return `<li data-name="${esc(e.name)}"><div class="name"><b>${esc(e.when || (e.batch ? "Trial Reel batch" : "-"))}</b> · ${esc(e.name)}
        <div class="queue-caption small-text">${esc(e.caption)}${e.check_caption ? ' <span class="chip bad">check caption</span>' : ""}</div>
        ${Object.entries(e.captions || {}).map(([p, c]) => `<div class="queue-caption small-text muted">${esc(SHORT[p] || p)}: ${esc(c)}</div>`).join("")}
        ${errs.map((p) => `<div class="errors small-text">${esc(SHORT[p] || p)}: ${esc(e[p].error)}</div>`).join("")}
        ${e.wait ? `<div class="muted small-text">${esc(e.wait)}</div>` : ""}</div>
      <div class="chips">${e.wait_text ? `<span class="chip ${e.wait_text.startsWith("failed") ? "bad" : "busy"}">${esc(e.wait_text)}</span> ` : ""}${postChip("youtube", e.youtube, e)}${postChip("tiktok", e.tiktok, e)}${postChip("instagram", e.instagram, e, tb.on && !e.batch)}${"instagram_trial" in e ? postChip("instagram_trial", e.instagram_trial, e) : ""}</div>
      <div class="actions"><button data-act="copy">Copy caption</button>${edit}
        ${errs.map((p) => `<button class="primary" data-act="retry" data-platform="${p}">Retry ${esc(SHORT[p] || p)}</button>`).join("")}</div></li>`;
  }).join("");
  const backlog = q.backlog.map((n) => `<li data-name="${esc(n)}"><span class="name">${esc(n)}</span>
      <span class="actions"><button data-act="add">Add to queue</button></span></li>`).join("");
  box.innerHTML = `<h3>Posting queue</h3>
    ${q.browser_posting?.on ? `<p class="small-text"><span class="chip busy">Claude posts in the browser</span> ${q.per_day ? `Today: <b>${q.per_day.n}</b> (${esc(q.per_day.why)})` : q.per_day_error ? `<span class="errors">${esc(q.per_day_error)}</span>` : ""}</p>` : ""}
    ${batchPanel(tb)}
    <p class="muted small-text">${queueExplain(q)} Instagram posts it as a Trial Reel (an announcement as a normal Reel), unless the Trial Reel batch is on (then it waits until the batch is off); a GTA 6 clip's Trial Reel already went out while it was in Review, so it gets TikTok and YouTube only; Instagram posts are at least 2 hours apart.</p>
    ${rows ? `<ul class="list queue-list">${rows}</ul>` : '<p class="muted">Nothing queued: approved videos join the queue by themselves.</p>'}
    ${backlog ? `<details class="queue-backlog"><summary>Older videos not posted yet (${q.backlog.length})</summary><ul class="list">${backlog}</ul></details>` : ""}`;
  box.querySelectorAll("li[data-name] button").forEach((b) => (b.onclick = () => queueAction(b, b.closest("li").dataset.name, q)));
  $("#batch-on").onchange = (ev) => batchAction(ev.target.checked ? "on" : "off");
  box.querySelectorAll("[data-batch]").forEach((b) => (b.onclick = () => batchAction("on")));
}

const CAPTION_PLATFORMS = ["tiktok", "youtube", "instagram"];   // a caption of their own (post.captions)

async function queueAction(btn, name, q) {
  const act = btn.dataset.act;
  const e = q.entries.find((x) => x.name === name);
  try {
    if (act === "copy") { await navigator.clipboard.writeText((e.captions || {}).tiktok || e.caption); return toast("TikTok caption copied"); }
    if (act === "add") { const r = await post("/api/queue/add", { name }); toast(`${name} queued for ${r.when}`); }
    if (act === "remove") {
      if (!(await confirmDialog(`<p>Take <b>${esc(name)}</b> out of the posting queue? The video stays in output/.</p>`, "Remove"))) return;
      await post("/api/queue/remove", { name });
    }
    if (act === "retry") await post("/api/queue/retry", { name, platform: btn.dataset.platform });
    if (act === "edit") {
      const ok = await confirmDialog(`<h3>Edit ${esc(name)}</h3>
        <label class="field">Caption<textarea id="qe-caption" rows="3">${esc(e.caption)}</textarea></label>
        ${CAPTION_PLATFORMS.map((p) => `<label class="field">${esc(SHORT[p] || p)} caption (empty = the caption above)<textarea id="qe-cap-${p}" rows="2">${esc((e.captions || {})[p] || "")}</textarea></label>`).join("")}
        <label class="field">YouTube title<input id="qe-title" type="text" value="${esc(e.title)}"></label>
        <label class="field">Game<input id="qe-game" type="text" value="${esc(e.game)}"></label>`, "Save");
      if (!ok) return;
      const captions = Object.fromEntries(CAPTION_PLATFORMS.map((p) => [p, $(`#qe-cap-${p}`).value.trim()]));
      await post("/api/queue/edit", { name, caption: $("#qe-caption").value.trim(), captions, title: $("#qe-title").value.trim(), game: $("#qe-game").value.trim() });
    }
  } catch (err) { return toast(err.message, true); }
  loadQueue();
}

function markdown(md) {
  const lines = esc(md).split("\n");
  const out = [];
  let inCode = false, inList = false, table = [];
  const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\[\[([^\]|]+)(\|([^\]]+))?\]\]/g, (_, a, __, b) => `<span class="muted">${b || a}</span>`);
  const flushTable = () => {
    if (!table.length) return;
    const rows = table.filter((r) => !/^\|[\s|:-]+\|$/.test(r));
    out.push("<table>" + rows.map((r, i) => "<tr>" + r.slice(1, -1).split("|").map((c) => (i ? `<td>${inline(c.trim())}</td>` : `<th>${inline(c.trim())}</th>`)).join("") + "</tr>").join("") + "</table>");
    table = [];
  };
  for (const line of lines) {
    if (line.startsWith("```")) { flushTable(); out.push(inCode ? "</pre>" : "<pre>"); inCode = !inCode; continue; }
    if (inCode) { out.push(line); continue; }
    if (line.startsWith("|")) { table.push(line.trim()); continue; }
    flushTable();
    const li = line.match(/^\s*[-*] (.*)/);
    if (li && !inList) { out.push("<ul>"); inList = true; }
    if (!li && inList) { out.push("</ul>"); inList = false; }
    const h = line.match(/^(#{1,4}) (.*)/);
    if (h) out.push(`<h${h[1].length + 1}>${inline(h[2])}</h${h[1].length + 1}>`);
    else if (li) out.push(`<li>${inline(li[1])}</li>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  flushTable();
  if (inList) out.push("</ul>");
  return out.join("\n");
}

async function openVideo(name, scroll = true) {
  state.selected = name;
  document.querySelectorAll(".card").forEach((c) => c.classList.toggle("selected", c.dataset.name === name));
  const box = $("#video-detail");
  let v;
  try { v = await api(`/api/videos/${encodeURIComponent(name)}`); } catch (e) { return toast(e.message, true); }
  const vs = videoStats(name);
  const rows = PLATFORMS.map((p) => {
    const r = vs[p];
    if (!r) return `<tr><td>${NAMES[p]}</td><td colspan="5" class="muted">not linked</td></tr>`;
    const auto = (state.stats.links[name] || {})[p]?.auto
      ? ` <span class="muted">linked automatically</span> <button data-unlink="${p}">Unlink</button>` : "";
    const link = (safeUrl(r.url) ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">open</a>` : "") + auto;
    return `<tr><td>${NAMES[p]} ${link}</td><td class="num">${fmt(r.views)}</td><td class="num">${fmt(r.likes)}</td>
      <td class="num">${fmt(r.comments)}</td><td class="num">${fmt(r.shares)}</td><td class="muted">${esc((r.fetched_at || "").slice(0, 16).replace("T", " "))}</td></tr>`;
  }).join("");
  const f = v.features || {};
  box.innerHTML = `<div class="toolbar"><h2>${esc(name)}</h2><span class="actions"><button id="detail-hide">Remove from list</button> <button id="detail-close">Close</button></span></div>
    <div class="detail">
      ${v.output_exists ? `<video controls preload="metadata" src="/media/output/${encodeURIComponent(v.output.replace(/^output\//, ""))}"></video>` : '<p class="muted">Output file not on this PC (anymore).</p>'}
      <div class="info">
        <p><b>Hook:</b> ${esc((v.hook || "–").replace(/\*/g, ""))} · <b>Length:</b> ${v.duration ? v.duration.toFixed(1) + " s" : "–"} · <b>Status:</b> ${esc(videoStatus(v))}</p>
        <p class="muted">${v.features ? `${f.segments} segments · ${f.sfx} SFX · ${f.zooms} zooms · tease ${f.tease ? "yes" : "no"} · flashback ${f.flashback ? "yes" : "no"}` : "No plan in this note."}</p>
        <table class="table"><tr><th>Platform</th><th class="num">Views</th><th class="num">Likes</th><th class="num">Comments</th><th class="num">Shares</th><th>Updated</th></tr>${rows}</table>
        <div class="chart" style="height:220px;margin-top:12px"><canvas id="detail-chart"></canvas></div>
        <details><summary>Log note</summary><div class="note">${markdown(v.note || "")}</div></details>
        <details><summary>Plan JSON</summary><pre class="output" style="height:auto;max-height:400px">${esc(JSON.stringify(v.plan, null, 2))}</pre></details>
      </div></div>`;
  box.classList.remove("hidden");
  $("#detail-close").onclick = () => { box.classList.add("hidden"); state.selected = null; renderVideos(); };
  $("#detail-hide").onclick = async () => {
    if (!(await confirmDialog(`<p>Remove <b>${esc(name)}</b> from this list? The video file and its stats stay.</p>`, "Remove"))) return;
    try { await post(`/api/videos/${encodeURIComponent(name)}/hide`); } catch (e) { return toast(e.message, true); }
    toast(`${name} is off the list`);
    box.classList.add("hidden");
    state.selected = null;
    try { await loadCore(); } catch (e) { toast(e.message, true); }
    renderVideos();
  };
  box.querySelectorAll("[data-unlink]").forEach((b) => (b.onclick = async () => {
    try { await post("/api/unlink", { video: name, platform: b.dataset.unlink }); } catch (e) { return toast(e.message, true); }
    toast("Unlinked: it is back under unlinked posts");
    try { await loadCore(); } catch (e) { return toast(e.message, true); }
    openVideo(name, false);
  }));
  growthChart("detail-chart", name);
  if (scroll) box.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---------------------------------------------------------------- charts
function chart(id, config) {
  charts[id]?.destroy();
  const el = document.getElementById(id);
  if (!el || !window.Chart) return;
  Chart.defaults.color = token("--muted");
  Chart.defaults.borderColor = token("--border");
  Chart.defaults.font.family = token("--font");
  charts[id] = new Chart(el, { ...config, options: { responsive: true, maintainAspectRatio: false, animation: false, ...config.options } });
}

function growthChart(canvasId, name, maxHours = 168) {
  const links = state.stats.links[name] || {};
  const datasets = [];
  for (const p of PLATFORMS) {
    if (!links[p]) continue;
    const rows = state.stats.rows.filter((r) => r.platform === p && r.post_id === links[p].id && r.views != null);
    if (!rows.length) continue;
    const start = Date.parse(rows[0].posted_at || rows[0].fetched_at);
    const pts = rows.map((r) => ({ x: (Date.parse(r.fetched_at) - start) / 3.6e6, y: r.views })).filter((pt) => pt.x <= maxHours);
    datasets.push({ label: NAMES[p], data: pts, borderColor: SERIES[p], backgroundColor: SERIES[p], pointRadius: 2, tension: 0.2 });
  }
  chart(canvasId, {
    type: "line", data: { datasets },
    options: { scales: { x: { type: "linear", min: 0, title: { display: true, text: "hours since posted" } }, y: { beginAtZero: true, title: { display: true, text: "views" } } },
      plugins: { legend: { display: datasets.length > 0 }, title: { display: !datasets.length, text: "No snapshots for this video yet" } } },
  });
}

// ---------------------------------------------------------------- stats tab
function renderStats() {
  const L = state.stats.learning || {};
  $("#learning-state").innerHTML = [["Daily learning", L.daily, L.daily_late], ["Playbook rewritten", L.week, L.week_late]]
    .map(([t, d, late]) => `<span class="chip${late ? " bad" : ""}">${t} ${d ? esc(d) : "never"}</span>`).join("");
  const latest = latestByPost();
  const linkedIds = new Set();
  for (const [name, posts] of Object.entries(state.stats.links)) if (name !== "_ignored" && name !== "_no_auto") for (const [p, l] of Object.entries(posts)) linkedIds.add(`${p}:${l.id}`);
  $("#stat-tiles").innerHTML = PLATFORMS.map((p) => {
    const rows = [...latest.values()].filter((r) => r.platform === p && linkedIds.has(`${p}:${r.post_id}`));
    const sum = (k) => sumKnown(rows, k);
    return `<div class="tile ${p}"><div class="label">${NAMES[p].toUpperCase()}</div><div class="value">${fmt(sum("views"))}</div>
      <div class="sub">views · ${fmt(sum("likes"))} likes · ${rows.length} posts</div></div>`;
  }).join("");

  const ranked = state.allVideos.map((v) => ({ v, vs: videoStats(v.name, latest) })).map((o) => ({ ...o, total: totalViews(o.vs) }))
    .filter((o) => Object.keys(o.vs).length).sort((a, b) => (b.total ?? -1) - (a.total ?? -1));
  $("#top-table").innerHTML = "<tr><th>Video</th>" + PLATFORMS.map((p) => `<th class="num">${SHORT[p]}</th>`).join("") + '<th class="num">Total</th></tr>' +
    (ranked.slice(0, 10).map((o) => `<tr><td><a href="#videos" data-open="${esc(o.v.name)}">${esc(o.v.name)}</a></td>` +
      PLATFORMS.map((p) => `<td class="num">${fmt(o.vs[p]?.views)}</td>`).join("") + `<td class="num"><b>${fmt(o.total)}</b></td></tr>`).join("") ||
      '<tr><td colspan="5" class="muted">No linked posts yet. Connect a platform in Settings, then link posts below.</td></tr>');
  $("#top-table").querySelectorAll("[data-open]").forEach((a) => (a.onclick = () => { state.selected = a.dataset.open; }));

  const sel = $("#growth-video");
  const keep = sel.value;
  sel.innerHTML = ranked.map((o) => `<option>${esc(o.v.name)}</option>`).join("") || "<option value=''>(no linked videos)</option>";
  if (keep && ranked.some((o) => o.v.name === keep)) sel.value = keep;
  sel.onchange = () => growthChart("growth-chart", sel.value, 48);
  growthChart("growth-chart", sel.value, 48);

  // edit choices vs. views
  const withPlan = ranked.filter((o) => o.v.features && o.total != null); // unknown views would pull averages to 0
  chart("scatter-chart", {
    type: "scatter",
    data: { datasets: [{ label: "videos", data: withPlan.map((o) => ({ x: o.v.duration, y: o.total, name: o.v.name })), backgroundColor: token("--accent"), pointRadius: 5 }] },
    options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${c.raw.name}: ${fmt(c.raw.y)} views, ${c.raw.x?.toFixed(1)} s` } } },
      scales: { x: { title: { display: true, text: "length (s)" } }, y: { beginAtZero: true, title: { display: true, text: "total views" } } } },
  });
  const groups = [
    ["tease", (f) => f.tease], ["no tease", (f) => !f.tease], ["flashback", (f) => f.flashback], ["no flashback", (f) => !f.flashback],
    ["0 SFX", (f) => f.sfx === 0], ["1-2 SFX", (f) => f.sfx >= 1 && f.sfx <= 2], ["3+ SFX", (f) => f.sfx >= 3],
    ["clip", (f) => f.type !== "announcement"], ["announcement", (f) => f.type === "announcement"],
  ];
  const colors = [...new Set(withPlan.map((o) => o.v.features.hook_color).filter(Boolean))];
  for (const c of colors) groups.push([`hook ${c}`, (f) => f.hook_color === c]);
  const avg = groups.map(([label, test]) => {
    const g = withPlan.filter((o) => test(o.v.features));
    return { label: `${label} (${g.length})`, value: g.length ? g.reduce((a, o) => a + o.total, 0) / g.length : 0 };
  });
  chart("choice-chart", {
    type: "bar", data: { labels: avg.map((a) => a.label), datasets: [{ data: avg.map((a) => a.value), backgroundColor: token("--accent") }] },
    options: { indexAxis: "y", plugins: { legend: { display: false } }, scales: { x: { beginAtZero: true, title: { display: true, text: "average views" } } } },
  });
  renderUnlinked();
}

async function renderUnlinked() {
  const table = $("#unlinked-table");
  let rows;
  try { rows = await api("/api/unlinked"); } catch (e) { return toast(e.message, true); }
  const options = state.allVideos.map((v) => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join("");
  table.innerHTML = "<tr><th>Post</th><th>Posted</th><th class='num'>Views</th><th>Video</th><th></th></tr>" + (rows.map((r, i) => `
    <tr><td>${SHORT[r.platform]} ${safeUrl(r.url) ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">` : "<span>"}${esc((r.caption || r.post_id).slice(0, 60))}${safeUrl(r.url) ? "</a>" : "</span>"}</td>
    <td>${esc((r.posted_at || "").slice(0, 10))}</td><td class="num">${fmt(r.views)}</td>
    <td><select data-i="${i}"><option value="">— pick —</option>${options}</select>${r.suggestion ? ` <span class="muted small-text">suggested (${Math.round(r.suggestion.score * 100)}%)</span>` : ""}</td>
    <td class="actions"><button class="small" data-link="${i}">Link</button> <button class="small" data-ignore="${i}">Not a clip</button></td></tr>`).join("") ||
    '<tr><td colspan="5" class="muted">Nothing to link.</td></tr>');
  rows.forEach((r, i) => { if (r.suggestion) table.querySelector(`select[data-i="${i}"]`).value = r.suggestion.video; });
  table.querySelectorAll("[data-link]").forEach((b) => (b.onclick = async () => {
    const r = rows[b.dataset.link];
    const video = table.querySelector(`select[data-i="${b.dataset.link}"]`).value;
    if (!video) return toast("Pick a video first", true);
    await post("/api/link", { video, platform: r.platform, post_id: r.post_id, url: r.url });
    toast(`Linked to ${video}`);
    await loadCore(); renderStats();
  }));
  table.querySelectorAll("[data-ignore]").forEach((b) => (b.onclick = async () => {
    const r = rows[b.dataset.ignore];
    await post("/api/ignore", { platform: r.platform, post_id: r.post_id });
    renderUnlinked();
  }));
}

// ---------------------------------------------------------------- stats refresh (its log stays in the job store, for Claude)
function runRefresh(after) {
  post("/api/refresh", {}).then((job) => {
    const es = new EventSource(`/api/jobs/${job.id}/stream`);
    es.addEventListener("end", async (e) => {
      es.close();
      if (JSON.parse(e.data).state !== "done") toast("Refreshing the stats failed", true);
      try { await loadCore(); } catch (err) { toast(err.message, true); }
      after();
    });
  }).catch((e) => { toast(e.message, true); after(); });   // e.g. re-enable the Refresh button
}

// ---------------------------------------------------------------- library
async function loadLibrary() {
  if (!state.library) state.library = await api("/api/library");
  const q = $("#lib-filter").value.toLowerCase();
  const items = state.library.filter((i) => !q || i.path.toLowerCase().includes(q));
  $("#lib-count").textContent = `${items.length} of ${state.library.length} files`;
  $("#lib-table").innerHTML = "<tr><th>Name</th><th>Folder</th><th class='num'>Size</th><th></th></tr>" + items.slice(0, 300).map((i, n) => `
    <tr><td>${esc(i.name)}<div class="muted small-text">${esc(i.path)}</div></td><td>${i.kind}</td><td class="num">${(i.size / 1024).toFixed(0)} KB</td>
    <td><button class="small" data-play="${n}">▶</button></td></tr>`).join("") + (items.length > 300 ? `<tr><td colspan="4" class="muted">Showing 300: search to narrow down.</td></tr>` : "");
  $("#lib-table").querySelectorAll("[data-play]").forEach((b) => (b.onclick = () => {
    const i = items[b.dataset.play];
    const src = `/media/${i.kind}/${i.path.split("/").map(encodeURIComponent).join("/")}`;
    const tag = [".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac", ".opus"].includes(i.ext) ? `<audio controls autoplay src="${src}"></audio>`
      : [".png", ".jpg", ".jpeg", ".webp", ".gif"].includes(i.ext) ? `<img src="${src}" style="max-width:100%">` : `<video controls autoplay src="${src}" style="max-width:100%"></video>`;
    confirmDialog(`<h2>${esc(i.name)}</h2>${tag}`, "Close", false);
  }));
}

// ---------------------------------------------------------------- settings
const SETUP = {
  tiktok: `<ol><li>TikTok developer app in <b>Sandbox</b>, platform Desktop</li><li>Login Kit redirect: <code>http://localhost:8765/tiktok/callback/</code></li>
    <li>Scopes <code>user.info.basic</code> + <code>video.list</code>, your account as target user</li><li>Paste the client key + secret, save, then Connect</li></ol>`,
  instagram: `<ol><li>Meta developer app with the Instagram product (development mode)</li><li>Add your professional account as Instagram tester and accept</li>
    <li>Generate a token in the app dashboard, step 2 (permissions incl. <code>instagram_manage_insights</code>)</li><li>Paste the app secret + token here</li>
    <li>Token starts with <code>EA</code> (Unified login)? Also paste the Instagram account ID shown next to your account in step 2</li></ol>`,
  youtube: `<ol><li>Google Cloud project → enable <b>YouTube Data API v3</b></li><li>Credentials → API key</li><li>Paste the key + your channel handle</li></ol>
    <p class="muted small-text">Retention (optional): enable <b>YouTube Analytics API</b> too; OAuth consent screen <b>External</b>, then <b>Publish app</b> (In production);
    Credentials → OAuth client ID, type <b>Desktop app</b>; paste its client ID + secret, save, then <b>Log in with Google</b> (click past "unverified app" once).</p>`,
  twitch: `<ol><li>Register an application at <b>dev.twitch.tv/console</b> (category: Application Integration; OAuth redirect <code>http://localhost</code>)</li><li>Copy the Client ID and create a Client secret</li><li>Paste both + your channel name (the part after twitch.tv/)</li></ol>`,
};
const FIELDS = {
  tiktok: [["client_key", "Client key"], ["client_secret", "Client secret"]],
  instagram: [["app_secret", "App secret"], ["token", "Access token (from the app dashboard)"], ["account_id", "Instagram account ID (for EA… tokens)"]],
  youtube: [["api_key", "API key"], ["handle", "Channel handle (@…)"], ["client_id", "OAuth client ID (retention)"], ["client_secret", "OAuth client secret (retention)"]],
  twitch: [["client_id", "Client ID"], ["client_secret", "Client secret"], ["login", "Channel name"]],
};

function renderSettings() {
  const s = state.settings || { platforms: {}, refresh: {} };
  $("#platform-cards").innerHTML = [...PLATFORMS, "twitch"].map((p) => {
    const st = s.platforms[p] || {};
    const r = s.refresh[p];
    const line = !st.connected ? '<span class="state bad">not connected</span>'
      : r && !r.ok ? `<span class="state bad">${esc(r.error)}</span>` : '<span class="state ok">connected</span>';
    const fields = FIELDS[p].map(([k, label]) => `<label>${label}<input name="${k}" type="${/secret|token|key/.test(k) && k !== "handle" ? "password" : "text"}" autocomplete="off"></label>`).join("");
    const analytics = p === "youtube" && st.analytics ? `<p>Retention: <span class="state ${st.analytics === "connected" ? "ok" : "bad"}">${st.analytics === "needs login" ? "log in again with Google" : esc(st.analytics)}</span>` +
      (st.upload ? ` · Uploads: <span class="state ${st.upload === "connected" ? "ok" : "bad"}">${st.upload === "needs login" ? "log in again with Google" : esc(st.upload)}</span>` : "") + `</p>` : "";
    return `<div class="panel platform-card"><h2>${NAMES[p]}</h2>
      <p>${line}${r?.ok ? ` · ${r.posts} posts · ${esc(r.at.slice(0, 16).replace("T", " "))} UTC` : ""}${r?.missing_views ? ` · <span class="state bad">${r.missing_views} without view counts</span>` : ""}</p>
      ${analytics}${SETUP[p]}<form class="form" data-platform="${p}">${fields}
      <div class="row"><button class="primary">Save</button>${p === "tiktok" ? `<a href="/tiktok/login"><button type="button" ${st.has_app ? "" : "disabled"}>Connect TikTok</button></a>` : ""}${p === "youtube" ? `<a href="/youtube/login"><button type="button" ${st.analytics && st.analytics !== "not set up" ? "" : "disabled"}>Log in with Google</button></a>` : ""}</div></form>
      <p class="muted small-text">Keys stay on this PC (%LOCALAPPDATA%\\ClipEditor) and are never shown again.</p></div>`;
  }).join("");
  loadBrowserPosting();
  loadDiscord();
  document.querySelectorAll("#platform-cards form").forEach((f) => (f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      state.settings.platforms = await post(`/api/settings/${f.dataset.platform}`, Object.fromEntries(new FormData(f)));
      toast(`${NAMES[f.dataset.platform]} saved`);
      renderSettings();
    } catch (err) { toast(err.message, true); }
  }));
}

// Settings -> Discord: the review bot (token, channel, your user id, On switch, test message, status line)
async function loadDiscord() {
  const cards = $("#platform-cards");
  let box = $("#discord-settings");
  if (!box) { box = document.createElement("div"); box.id = "discord-settings"; box.className = "panel platform-card"; cards.parentNode.insertBefore(box, cards); }
  let d;
  try { d = await api("/api/discord"); } catch (e) { box.innerHTML = `<h2>Discord</h2><p class="errors">${esc(e.message)}</p>`; return; }
  const good = d.status === "connected" || d.status === "connecting";
  box.innerHTML = `<h2>Discord</h2>
    <p><span class="state ${good ? "ok" : "bad"}">${esc(d.status)}</span></p>
    <ol><li>Create a bot at <b>discord.com/developers</b>, copy its token, and invite it to your server</li><li>Discord → Advanced → Developer Mode; right-click the review channel and your name → Copy ID</li><li>Paste the token, the channel ID and your user ID, Save, then switch it On (the bot runs on the processor PC and keeps the dashboard running in the background)</li></ol>
    <form class="form" id="discord-form">
      <label>Bot token${d.has_token ? " (saved)" : ""}<input name="token" type="password" autocomplete="off"></label>
      <label>Channel ID${d.channel ? " (saved)" : ""}<input name="channel_id" type="text" inputmode="numeric" autocomplete="off"></label>
      <label>Your user ID${d.user ? " (saved)" : ""}<input name="user_id" type="text" inputmode="numeric" autocomplete="off"></label>
      <div class="row"><button class="primary">Save</button>
        <label><input type="checkbox" id="discord-on"${d.on ? " checked" : ""}> <b>On</b></label>
        <button type="button" id="discord-test"${d.on ? "" : " disabled"}>Send test message</button></div></form>
    <p class="muted small-text">After changing the token, channel or user ID, switch Discord Off and On again.</p>
    <p class="muted small-text">The token stays on this PC (%LOCALAPPDATA%\\ClipEditor) and is never shown again.</p>`;
  $("#discord-form").onsubmit = async (e) => {
    e.preventDefault();
    try { await post("/api/settings/discord", Object.fromEntries(new FormData(e.target))); toast("Discord saved"); loadDiscord(); }
    catch (err) { toast(err.message, true); }
  };
  $("#discord-on").onchange = async (e) => {
    try { await post("/api/discord", { on: e.target.checked }); toast(`Discord ${e.target.checked ? "on" : "off"}`); }
    catch (err) { toast(err.message, true); }
    loadDiscord();
  };
  $("#discord-test").onclick = async () => {
    try { await post("/api/discord/test", {}); toast("Test message sent"); }
    catch (err) { toast(err.message, true); }
  };
}

// Settings -> Posting: browser posting (Claude schedules TikTok and YouTube in Chrome) with its two account names
async function loadBrowserPosting() {
  const cards = $("#platform-cards");
  let box = $("#browser-posting");
  if (!box) { box = document.createElement("div"); box.id = "browser-posting"; box.className = "panel"; cards.parentNode.insertBefore(box, cards); }
  let q;
  try { q = await api("/api/queue"); } catch (e) { box.innerHTML = `<h2>Posting</h2><p class="errors">${esc(e.message)}</p>`; return; }
  const bp = q.browser_posting || {};
  box.innerHTML = `<h2>Posting</h2>
    <form class="form" id="browser-form"><label><input type="checkbox" name="on"${bp.on ? " checked" : ""}> <b>Claude posts in the browser</b></label>
      <span class="muted small-text">TikTok and YouTube are scheduled by Claude in Chrome, after your OK for today; Instagram keeps its own times.</span>
      <label>TikTok handle<input name="tiktok" type="text" autocomplete="off" value="${esc(bp.tiktok || "")}"></label>
      <label>YouTube channel<input name="youtube" type="text" autocomplete="off" value="${esc(bp.youtube || "")}"></label>
      <div class="row"><button class="primary">Save</button></div></form>`;
  $("#browser-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const body = { on: f.get("on") === "on" };
    for (const k of ["tiktok", "youtube"]) if ((f.get(k) || "").trim()) body[k] = f.get(k).trim();
    try { await post("/api/queue/browser", body); toast(`Browser posting ${body.on ? "on" : "off"}`); loadBrowserPosting(); }
    catch (err) { toast(err.message, true); }
  };
}

$("#manual-form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await post("/api/manual", Object.fromEntries(new FormData(e.target)));
    toast("Numbers saved. Link the post to its video under Stats → Unlinked posts.");
    e.target.reset();
    await loadCore();
  } catch (err) { toast(err.message, true); }
};

const CSV_FIELDS = ["url", "post_id", "caption", "posted_at", "views", "likes", "comments", "shares", "saves"];
$("#csv-form [name=file]").onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const text = await file.text();
  const first = text.split(/\r?\n/)[0];
  const sep = [";", "\t", ","].find((d) => first.includes(d)) || ",";
  const headers = first.split(sep).map((h) => h.replace(/^"|"$/g, "").trim());
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("csv-mapping") || "{}"); } catch { /* private window */ }
  state.csvRows = text;
  $("#csv-mapping").innerHTML = CSV_FIELDS.map((f) => `<label>${f}<select name="map-${f}"><option value="">(none)</option>${headers.map((h) => `<option ${saved[f] === h ? "selected" : ""}>${esc(h)}</option>`).join("")}</select></label>`).join("");
  $("#csv-form button").disabled = false;
};
$("#csv-form").onsubmit = async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const mapping = {};
  for (const f of CSV_FIELDS) if (fd.get(`map-${f}`)) mapping[f] = fd.get(`map-${f}`);
  try { localStorage.setItem("csv-mapping", JSON.stringify(mapping)); } catch { /* not important */ }
  try {
    const r = await post("/api/csv", { platform: fd.get("platform"), mapping, text: state.csvRows });
    toast(`${r.rows} rows imported`);
    await loadCore();
  } catch (err) { toast(err.message, true); }
};

// ---------------------------------------------------------------- streams
const STREAM_BUSY = ["new", "downloading", "transcribing", "signals", "fetching"];   // a run is (or should be) going: poll these
const SIGNAL_NAMES = { clips: "viewer clips", audio: "audio", words: "words" };
const STREAM_POLL_MS = 10000;
const STREAM_KICK_MS = 120000;   // after a start, keep polling this long while the status has not changed yet
const streamUi = { list: [], sel: null, cand: null, listSig: "", detailSig: "", audio: {}, timer: null, kick: null,
  rendering: false };   // rendering: the open stream has a clip being rendered (keep polling its detail)

const hms = (t) => {
  t = Math.max(0, Math.floor(Number(t) || 0));
  return `${Math.floor(t / 3600)}:${String(Math.floor((t % 3600) / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
};
const spanText = (sec) => { const s = Math.max(0, Math.round(sec)); return s >= 60 ? `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s` : `${s}s`; };
const twitchAt = (vod, t) => { t = Math.max(0, Math.floor(t)); return `https://www.twitch.tv/videos/${encodeURIComponent(vod)}?t=${Math.floor(t / 3600)}h${Math.floor((t % 3600) / 60)}m${t % 60}s`; };
const onActivityTab = () => currentTab() === "activity";
const streamBusy = (s) => STREAM_BUSY.includes(s.status) || (s.status === "picked" && s.running === true);   // picked + live run: the fetch is starting
// The fetch, like the intake, runs on the PC that processed the stream (or any PC when none is recorded).
const fetchHere = (s) => !(s.processor || "").trim() || (s.processor || "").trim().toUpperCase() === (s.this_pc || "").toUpperCase();
const strongest = (sig) => {
  const top = Object.entries(sig || {}).filter(([, z]) => Number.isFinite(z)).sort((a, b) => b[1] - a[1])[0];
  return top ? `${SIGNAL_NAMES[top[0]] || top[0]} ${top[1].toFixed(1)}` : "–";
};

function streamChip(status) {
  const st = status || "?";
  const cls = ["candidates", "moments", "picked", "fetching", "editing", "previews", "done"].includes(st) ? `status-${st}` : st.startsWith("failed") ? "bad" : st.startsWith("skipped") ? "off" : "busy";
  return `<span class="chip clip ${cls}" title="${esc(st)}">${esc(streamBusy({ status: st }) ? st + "…" : st)}</span>`;
}

function stopStreamPoll() { clearTimeout(streamUi.timer); streamUi.timer = null; }

// The detached process needs a moment before it writes its first status, so right after a start the stream still
// shows its old status (e.g. "failed: ..."): keep polling while it is unchanged (max STREAM_KICK_MS).
function kickActive() {
  const k = streamUi.kick;
  if (!k) return false;
  const cur = streamUi.list.find((s) => s.vod === k.vod);
  if (!cur || cur.status !== k.status || Date.now() > k.until) { streamUi.kick = null; return false; }
  return true;
}

function scheduleStreamPoll() {
  stopStreamPoll();
  if (onActivityTab() && (streamUi.list.some(streamBusy) || kickActive() || streamUi.rendering)) streamUi.timer = setTimeout(refreshStreams, STREAM_POLL_MS);
}

function renderStreamControls() {
  const s = state.settings || {};
  const me = (s.this_pc || "").toUpperCase();
  const proc = (s.streams?.processor || "").trim().toUpperCase();
  const on = !!proc && proc === me;
  $("#stream-proc").checked = on;
  $("#stream-proc").disabled = !me;
  $("#stream-proc-note").textContent = !me ? "This PC has no name, so it cannot be the processor."
    : on ? `${me} (this PC) is the processor: it looks for new streams every hour and processes them. Streams from before you switched this on are left alone.`
    : proc ? `${proc} is the processor, not this PC. Switching this on makes ${me} the processor instead.`
    : `No PC processes streams automatically yet. Switch this on to make ${me} (this PC) the processor.`;
  const twitchOk = !!s.platforms?.twitch?.connected;
  $("#stream-latest").disabled = !twitchOk;
  $("#stream-latest").title = twitchOk ? "" : "Connect Twitch in Settings first";
}

function showStreamMsg(text) { $("#stream-msg").textContent = text || ""; }

async function loadStreams() {
  showStreamMsg("");
  try { Object.assign(state.settings ||= {}, await api("/api/settings")); } catch (e) { showStreamMsg(`Could not load the settings: ${e.message}`); }
  renderStreamControls();
  streamUi.listSig = streamUi.detailSig = "";
  await refreshStreams();
}

async function refreshStreams() {
  stopStreamPoll();
  let list, rows;
  try { [list, rows] = await Promise.all([api("/api/streams"), api("/api/activity")]); } catch (e) {
    if (!onActivityTab()) return;
    $("#activity-list").innerHTML = `<p class="errors">Could not load the activity: ${esc(e.message)}</p>`;
    streamUi.listSig = "";
    return scheduleStreamPoll();
  }
  if (!onActivityTab()) return;   // left the tab while the request was running
  streamUi.list = list;
  sidebar.activity = rows;
  setCount("activity", rows.filter((r) => r.waiting_claude || r.error).length, "need attention");
  if (!list.some((s) => s.vod === streamUi.sel)) { streamUi.sel = list[0]?.vod ?? null; streamUi.detailSig = ""; }
  renderActivityList();
  await loadStreamDetail();
  scheduleStreamPoll();
}

// ---- the Activity list: one row per stream or inbox batch (/api/activity), its five steps and what it waits on
const STEPS = [["intake", "Intake"], ["moments", "Moments"], ["fetch", "Fetch"], ["edit", "Edit"], ["preview", "Preview"]];

function activitySteps(step) {
  const at = step === "done" ? STEPS.length : STEPS.findIndex(([id]) => id === step);
  return `<ol class="steps">${STEPS.map(([, label], n) => n < at ? `<li class="past">✓ ${label}</li>`
    : n === at ? `<li class="now" aria-current="step">${label}</li>` : `<li>${label}</li>`).join("")}</ol>`;
}

function renderActivityList() {
  const box = $("#activity-list");
  const rows = sidebar.activity || [];
  const info = Object.fromEntries(streamUi.list.map((s) => [s.vod, s]));
  const sig = JSON.stringify([rows, streamUi.sel, sidebar.claude, streamUi.list.map((s) => [s.vod, s.date, s.duration])]);
  if (sig === streamUi.listSig) return;
  streamUi.listSig = sig;
  if (!rows.length) {
    const twitchOk = !!state.settings?.platforms?.twitch?.connected;
    box.innerHTML = `<p class="empty">${twitchOk
      ? "Nothing yet. A stream shows up here by itself after it has ended (when processing is switched on above), or press <b>Process latest stream</b>."
      : 'Nothing yet, and Twitch is not connected. <a href="#settings">Connect Twitch in Settings</a>, or paste a VOD link above.'}</p>`;
    return;
  }
  const had = document.activeElement?.closest?.("#activity-list li[data-row]");   // the poll rebuilds the list: keep the keyboard focus
  const focusAt = had ? [had.dataset.row, document.activeElement.matches("[data-retry]") ? "[data-retry]" : ".row-open"] : null;
  box.innerHTML = `<ul class="activity">${rows.map((r, n) => {
    const s = r.kind === "stream" ? info[r.id] : null, sel = r.kind === "stream" && r.id === streamUi.sel;
    const wait = !r.waiting_claude ? "" : sidebar.claude === true ? '<span class="claude-on">Claude is on it</span>'
      : '<span class="claude-wait">Waiting for Claude (open a session)</span>';
    return `<li data-row="${n}" class="${r.kind === "stream" ? "pick" : ""}${sel ? " sel" : ""}">
      <div class="row-head">${r.kind === "stream" ? `<button class="row-open" aria-expanded="${sel}">${esc(r.title)}</button>` : `<span class="row-title">${esc(r.title)}</span>`}
        ${s ? `<span class="muted small-text">${esc(s.date)}${s.duration ? ` · ${hms(s.duration)}` : ""}</span>` : ""}</div>
      ${activitySteps(r.step)}
      <div class="row-state">${wait}${r.error ? `<span class="errors">${esc(r.error)}</span>` : ""}${r.error && r.retry ? '<button class="small primary" data-retry>Retry</button>' : ""}</div></li>`;
  }).join("")}</ul>`;
  box.querySelectorAll("li[data-row]").forEach((li) => {
    const r = rows[li.dataset.row];
    if (r.kind === "stream") li.onclick = (e) => { if (!e.target.closest("[data-retry]")) selectStream(r.id); };
    li.querySelector("[data-retry]")?.addEventListener("click", (e) => retryRow(r, e.currentTarget));
  });
  if (focusAt) box.querySelector(`li[data-row="${focusAt[0]}"] ${focusAt[1]}`)?.focus();
}

async function retryRow(r, btn) {
  if (r.retry === "fetch") return fetchStream(streamUi.list.find((s) => s.vod === r.id) || { vod: r.id }, btn);
  if (r.retry === "intake") return processStream({ vod: r.id }, btn);
  btn.disabled = true;   // preview: the Retry route once per failed clip / inbox entry
  let sent = 0;
  for (const id of r.failed || []) {
    const path = r.kind === "stream" ? `/api/streams/${encodeURIComponent(r.id)}/clips/${encodeURIComponent(id)}/retry`
      : `/api/inbox-clips/${encodeURIComponent(id)}/retry`;
    try { await post(path); sent++; } catch (e) { toast(e.message, true); }
  }
  if (sent) toast(`${sent} preview${sent === 1 ? "" : "s"} sent back to Claude`);
  streamUi.listSig = streamUi.detailSig = "";
  sidebar.reviewSig = null;
  await refreshStreams();
}

function selectStream(vod) {
  if (vod === streamUi.sel) return;
  streamUi.sel = vod;
  streamUi.cand = null;
  streamUi.detailSig = "";
  renderActivityList();
  loadStreamDetail();
}

async function probeAudio(vod) {   // 404 = the audio is on the PC that processed the stream
  if (streamUi.audio[vod]) return true;
  try {
    const res = await fetch(`/streams/${encodeURIComponent(vod)}/audio`, { headers: { Range: "bytes=0-0" } });
    res.body?.cancel();
    streamUi.audio[vod] = res.ok;
  } catch { streamUi.audio[vod] = false; }
  return streamUi.audio[vod];
}

async function loadStreamDetail() {
  const box = $("#stream-detail");
  const vod = streamUi.sel;
  if (!vod) { streamUi.rendering = false; charts["stream-chart"]?.destroy(); delete charts["stream-chart"]; box.classList.add("hidden"); return; }
  let s;
  try { s = await api(`/api/streams/${encodeURIComponent(vod)}`); } catch (e) {
    if (vod !== streamUi.sel || !onActivityTab()) return;
    box.classList.remove("hidden");
    box.innerHTML = `<p class="errors">Could not load this stream: ${esc(e.message)}</p>`;
    streamUi.detailSig = "";
    return;
  }
  // a stream stays at editing/previews while one of its clips renders: the list's status cannot say, the clips can
  streamUi.rendering = Object.values(s.clips || {}).some((c) => c?.state === "rendering" || c?.state === "feedback");   // feedback: Claude is about to render the next version
  const sig = JSON.stringify(s);
  if (sig === streamUi.detailSig) return;   // nothing new: keep the chart and any playing audio or video
  const listen = ["candidates", "moments", "picked"].includes(s.status) && (s.candidates || []).length ? await probeAudio(vod) : false;
  if (vod !== streamUi.sel || !onActivityTab()) return;   // selection or tab changed meanwhile
  streamUi.detailSig = sig;
  renderStreamDetail(s, listen);
}

function renderStreamDetail(s, listen) {
  const box = $("#stream-detail");
  const cands = [...(s.candidates || [])].sort((a, b) => a.start - b.start);
  const status = s.status || "";
  const warnings = (s.warnings || []).map((w) => `<div class="warn small-text">${esc(w)}</div>`).join("");
  let body, wired = [];
  if (status === "candidates") {
    wired = cands;
    body = !cands.length ? '<p class="empty">This stream was processed, but no moments stood out. Nothing to pick from.</p>' : `
      ${(s.curve || []).length ? '<div class="chart"><canvas id="stream-chart"></canvas></div><p class="muted small-text">Activity during the stream; the shaded parts are candidate moments. Click one to jump to it in the table.</p>'
        : '<p class="muted">No activity curve was saved for this stream.</p>'}
      ${listen ? "" : '<p class="muted small-text">The audio of this stream is on another PC, so Listen is not available here. Watch on Twitch works everywhere.</p>'}
      <div class="scroll"><table class="table" id="stream-cands"><tr><th>Time</th><th>Length</th><th class="num">Score</th><th>Strongest signal</th><th>First words</th><th></th></tr>${
        cands.map((k) => `<tr class="pick" data-cand="${esc(k.id)}">
          <td class="nowrap"><b>${hms(k.start)}</b></td><td class="nowrap">${spanText(k.end - k.start)}</td><td class="num">${Number(k.score).toFixed(2)}</td>
          <td class="nowrap">${esc(strongest(k.signals))}</td><td class="words small-text" title="${esc(k.text || "")}">${esc((k.text || "").slice(0, 110)) || "–"}${(k.text || "").length > 110 ? "…" : ""}</td>
          <td class="actions nowrap">${listen ? `<button class="small" data-listen="${esc(k.id)}">▶ Listen</button> ` : ""}<a href="${twitchAt(s.vod, k.start)}" target="_blank" rel="noopener"><button class="small" type="button">Watch on Twitch</button></a></td></tr>`).join("")}</table></div>`;
  } else if ((status === "moments" || status === "picked") && (s.moments || []).length) {
    ({ body, wired } = momentsBody(s, status, listen));
  } else if (["fetching", "editing", "previews", "done"].includes(status) && (s.moments || []).length) {
    body = fetchBody(s);
  } else if (status.startsWith("failed: fetch")) {
    body = `<p class="errors">Fetching failed: ${esc(status.replace(/^failed:\s*fetch:\s*/, "") || "unknown error")}</p>
      ${fetchHere(s) ? '<p><button data-fetch class="primary">Try again</button> <span class="muted small-text">Downloads the moments that are still missing.</span></p>'
        : `<p class="muted">Fetch runs on <b>${esc(s.processor)}</b>, where this stream was processed. Try again there.</p>`}`;
  } else if (status.startsWith("failed")) {
    body = `<p class="errors">Processing failed: ${esc(status.replace(/^failed:\s*/, "") || "unknown error")}</p>
      <p><button id="stream-retry" class="primary">Try again</button> <span class="muted small-text">Picks up where it stopped.</span></p>`;
  } else if (status.startsWith("skipped")) {
    body = `<p class="empty">This stream was skipped: ${esc(status.replace(/^skipped:\s*/, ""))}. Nothing to show.</p>`;
  } else if (streamBusy(s) && s.running === false) {   // busy status, but no live run on this PC
    // The run lock is per PC. Resume only when nobody else can be running it: the stream's processor is this PC
    // (or unknown). Two runs on one OneDrive-synced state would trample each other.
    const proc = (s.processor || "").trim();
    body = !proc || proc.toUpperCase() === (s.this_pc || "").toUpperCase()
      ? `<p class="empty">Stopped (PC off or crashed?) — Resume continues where it stopped. Status: <b>${esc(status)}</b>.</p>
      <p><button id="stream-retry" class="primary">Resume</button></p>`
      : `<p class="empty">Being processed on <b>${esc(proc)}</b>, or stopped there. Status: <b>${esc(status)}</b>. Resume it on that PC.</p>`;
  } else if (streamBusy(s)) {
    body = `<p class="empty">${status === "transcribing" ? "Still transcribing this stream, which can take a while for a long one."
      : status === "signals" ? "Still working out the exciting moments."
      : status === "downloading" ? "Still downloading the audio and viewer clips." : "Waiting to start."} Status: <b>${esc(status)}</b>. This page updates by itself.</p>`;
  } else {
    body = `<p class="empty">Status: <b>${esc(status)}</b>. This tab only shows the intake steps.</p>`;
  }
  box.classList.remove("hidden");
  box.innerHTML = `<div class="toolbar"><h2>${esc(s.title || s.vod)}</h2>${streamChip(status)}</div>
    <p class="muted">${esc(s.date)} · ${s.duration ? hms(s.duration) : "length unknown"} · ${cands.length} candidate${cands.length === 1 ? "" : "s"}${s.processor ? ` · processed on ${esc(s.processor)}` : ""}
      · <a href="${safeUrl(s.url) || twitchAt(s.vod, 0).replace(/\?.*$/, "")}" target="_blank" rel="noopener">open the VOD</a></p>
    ${warnings}${body}`;

  charts["stream-chart"]?.destroy();
  delete charts["stream-chart"];
  if (wired.length) {
    if ($("#stream-chart")) streamChart(s, wired);
    wireCandidates(s, wired);
  }
  $("#stream-retry")?.addEventListener("click", () => processStream({ vod: s.vod }, $("#stream-retry")));
  box.querySelectorAll("button[data-fetch]").forEach((b) => (b.onclick = () => fetchStream(s, b)));
  box.querySelectorAll("button[data-drop]").forEach((b) => (b.onclick = async () => {   // a download that keeps failing
    if (!(await confirmDialog("<p>Drop this moment? Its download failed, so it is not made into a video.</p>", "Drop"))) return;
    b.disabled = true;
    try { await post(`/api/streams/${encodeURIComponent(s.vod)}/clips/${encodeURIComponent(b.dataset.drop)}/reject`, { reason: "" }); toast("Dropped"); }
    catch (e) { toast(e.message, true); }
    streamUi.detailSig = streamUi.listSig = "";
    await refreshStreams();
  }));
}

// ---- fetch: the picked moments become video spans (fetching -> editing)
const CLIP_STATE = { fetched: "downloaded", retry: "failed, can retry", rendering: "rendering", preview: "preview ready", feedback: "feedback sent", done: "approved", rejected: "rejected", trial: "Trial Reel on Instagram", "trial ended": "trial ended" };
const clipLabel = (st) => CLIP_STATE[st] || (String(st).startsWith("preview failed") ? "preview failed" : null);
const clipChip = (st) => (st === "retry" || String(st).startsWith("preview failed") ? "bad" : st === "rejected" || st === "trial ended" ? "off" : st === "done" ? "status-done" : st === "fetched" ? "status-picked" : st === "preview" || st === "feedback" || st === "trial" ? "status-review" : "busy");

function fetchBody(s) {   // the picks are final from here on: a read-only list with each clip's state
  const byId = Object.fromEntries((s.candidates || []).map((c) => [c.id, c]));
  const verdict = Object.fromEntries((s.moments || []).map((m) => [m.id, m]));
  const ids = Object.entries(s.picks || {}).filter(([, v]) => v === "picked").map(([id]) => id).sort((a, b) => (byId[a]?.start ?? 0) - (byId[b]?.start ?? 0));
  const clips = s.clips || {};
  const retry = ids.some((id) => clips[id]?.state === "retry");
  const here = fetchHere(s);
  const status = s.status;
  const intro = status === "fetching"
    ? (s.running ? "Fetching the picked moments from Twitch. This page updates by itself."
      : here ? 'Stopped (PC off or crashed?) <span class="muted">Resume continues with the moments not downloaded yet.</span> <button data-fetch class="primary">Resume</button>'
      : `Being fetched on <b>${esc(s.processor)}</b>, or stopped there. Resume it on that PC.`)
    : status === "editing" ? "Fetched. Claude writes the edits next."
    : status === "previews" ? "Previews are ready." : "All done.";
  const inReview = ids.some((id) => ["rendering", "preview", "feedback"].includes(clips[id]?.state) || String(clips[id]?.state || "").startsWith("preview failed"));
  const rows = ids.map((id) => {
    const c = byId[id], clip = clips[id] || {};
    const label = clipLabel(clip.state) || (status === "fetching" ? "waiting" : "not fetched");
    return `<tr data-cand="${esc(id)}"><td class="nowrap"><b>${c ? hms(c.start) : "–"}</b></td>
      <td class="nowrap"><span class="chip clip ${clipChip(clip.state)}" title="${esc(clip.state || "")}">${esc(label)}${clip.state === "rendering" ? "…" : ""}</span></td>
      <td class="reason small-text">${esc(clip.reason || verdict[id]?.reason || "")}${
        clip.state === "done" && clip.output ? `<div class="muted">→ <code>${esc(clip.output)}</code></div>` : ""}${
        clip.sound_tip ? `<div class="sound-tip">Trending sound tip: ${esc(clip.sound_tip)} (text only: add it in the app)</div>` : ""}</td>
      <td class="actions nowrap">${clip.state === "retry" && here && status !== "fetching" ? `<button class="small danger" data-drop="${esc(id)}">Drop</button>` : ""}</td></tr>`;
  }).join("");
  return `<p class="empty">${intro}</p>
    <div class="scroll"><table class="table" id="stream-fetched"><tr><th>Time</th><th>State</th><th>Why</th><th></th></tr>${rows}</table></div>
    ${inReview ? '<p class="muted small-text">The previews wait in <a href="#review">Review</a>.</p>' : ""}
    ${retry && here && status !== "fetching" && status !== "done" ? '<p><button data-fetch class="primary">Retry</button> <span class="muted small-text">Downloads the moments that failed.</span></p>' : ""}`;
}

async function fetchStream(s, btn) {
  btn.disabled = true;
  try {
    const r = await post(`/api/streams/${encodeURIComponent(s.vod)}/fetch`, {});
    toast(r.fetch === "started" ? "Fetching started" : "A fetch of this stream is already running", r.fetch !== "started");
    streamUi.kick = { vod: s.vod, status: s.status, until: Date.now() + STREAM_KICK_MS };
    streamUi.detailSig = streamUi.listSig = "";
    await refreshStreams();
  } catch (e) {
    toast(e.message, true);
    btn.disabled = false;
  }
}

// ---- approval ①: Claude's verdicts (state.moments) as a list to tick
const compactK = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k` : String(Math.round(n)));
const bandText = (e) => {
  if (!Number.isFinite(e?.low) || !Number.isFinite(e?.high)) return "–";
  const lo = compactK(e.low), hi = compactK(e.high);
  return `${lo.endsWith("k") && hi.endsWith("k") ? lo.slice(0, -1) : lo}–${hi}`;
};
const tiktokMiddle = (m) => (Number.isFinite(m.estimate?.tiktok?.low) && Number.isFinite(m.estimate?.tiktok?.high) ? (m.estimate.tiktok.low + m.estimate.tiktok.high) / 2 : -1);
const estimateCell = (e) => !e ? '<td class="num">–</td>'
  : `<td class="nowrap" title="${esc(e.why || "")}"><b>${bandText(e)}</b> <span class="muted small-text">×${Number.isFinite(e.vs_median) ? Number(e.vs_median).toFixed(1) : "?"} · ${esc(e.confidence || "?")}</span></td>`;

function momentsBody(s, status, listen) {
  const byId = Object.fromEntries((s.candidates || []).map((c) => [c.id, c]));   // a verdict joins its candidate by id
  const kept = s.moments.filter((m) => m.keep).sort((a, b) => tiktokMiddle(b) - tiktokMiddle(a) || (a.rank || 0) - (b.rank || 0));
  const skipped = s.moments.filter((m) => !m.keep);
  const wired = kept.map((m) => byId[m.id]).filter(Boolean);
  const nPicked = Object.values(s.picks || {}).filter((v) => v === "picked").length;
  const rows = kept.map((m) => {
    const c = byId[m.id];
    const length = Number.isFinite(m.clip_length) ? `${Math.round(m.clip_length)}s` : "?";
    return `<tr class="pick" data-cand="${esc(m.id)}">
      <td class="nowrap"><b>${c ? hms(c.start) : "–"}</b></td><td class="nowrap">${c ? spanText(c.end - c.start) : "?"} → ${length}</td>
      <td class="nowrap">${esc(m.type || "")}</td>
      <td class="reason small-text">${esc(m.reason || "")}${m.hook ? `<div class="muted">“${esc(m.hook)}”</div>` : ""}</td>
      ${estimateCell(m.estimate?.tiktok)}${estimateCell(m.estimate?.youtube)}
      <td class="words small-text">${c?.text ? `<details><summary>transcript</summary>${esc(c.text)}</details>` : "–"}</td>
      <td class="actions nowrap">${c ? `${listen ? `<button class="small" data-listen="${esc(m.id)}">▶ Listen</button> ` : ""}<a href="${twitchAt(s.vod, c.start)}" target="_blank" rel="noopener"><button class="small" type="button">Watch on Twitch</button></a>` : ""}</td></tr>`;
  }).join("");
  const skipList = skipped.length ? `<details><summary>Claude skipped ${skipped.length} moment${skipped.length === 1 ? "" : "s"}</summary><ul class="list">${
    skipped.map((m) => `<li><span class="name small-text">${byId[m.id] ? `<a href="${twitchAt(s.vod, byId[m.id].start)}" target="_blank" rel="noopener">${hms(byId[m.id].start)}</a>` : esc(m.id)} · ${esc(m.type || "")}: ${esc(m.reason || "")}</span></li>`).join("")}</ul></details>` : "";
  const waiting = s.running ? "The fetch is starting." : fetchHere(s) ? "It starts by itself."
    : `Fetch runs on <b>${esc(s.processor)}</b>, where this stream was processed.`;
  const body = `${status === "picked" ? `<p class="empty"><b>Waiting for the fetch.</b> ${nPicked} moment${nPicked === 1 ? "" : "s"} picked. ${waiting}</p>`
      : kept.length ? '<p class="muted small-text">Claude\'s verdicts, best TikTok estimate first. Every kept moment is fetched by itself.</p>' : ""}
    ${!kept.length ? '<p class="empty">Claude kept nothing from this stream.</p>' : `
    ${(s.curve || []).length ? '<div class="chart"><canvas id="stream-chart"></canvas></div>' : ""}
    ${listen ? "" : '<p class="muted small-text">The audio of this stream is on another PC, so Listen is not available here. Watch on Twitch works everywhere.</p>'}
    <div class="scroll"><table class="table moments" id="stream-cands"><tr><th>Time</th><th>Span → clip</th><th>Type</th><th>Why</th><th>TikTok</th><th>YouTube</th><th>Transcript</th><th></th></tr>${rows}</table></div>`}
    ${skipList}`;
  return { body, wired };
}

function streamChart(s, cands) {
  const curve = s.curve || [];
  const end = Math.max(Number(s.duration) || 0, curve.length * 10, ...cands.map((k) => k.end));
  const step = [60, 300, 600, 900, 1800, 3600, 7200].find((n) => end / n <= 10) || 7200;
  const spans = {
    id: "spans",
    beforeDatasetsDraw(c) {
      const { ctx, chartArea: a, scales: { x } } = c;
      if (!a) return;
      ctx.save();
      for (const k of cands) {
        const l = Math.max(x.getPixelForValue(k.start), a.left), r = Math.min(x.getPixelForValue(k.end), a.right);
        ctx.fillStyle = k.id === streamUi.cand ? token("--accent-half") : token("--muted-soft");
        ctx.fillRect(l, a.top, Math.max(r - l, 2), a.bottom - a.top);
      }
      ctx.restore();
    },
  };
  chart("stream-chart", {
    type: "line",
    data: { datasets: [{ label: "activity", data: curve.map((y, i) => ({ x: i * 10, y })), borderColor: token("--accent"), backgroundColor: token("--accent"), borderWidth: 1.5, pointRadius: 0, tension: 0.1 }] },
    plugins: [spans],
    options: {
      scales: {
        x: { type: "linear", min: 0, max: end, ticks: { stepSize: step, callback: (v) => hms(v) }, title: { display: true, text: "time in the stream" } },
        y: { beginAtZero: true, title: { display: true, text: "activity" } },
      },
      plugins: { legend: { display: false }, tooltip: { callbacks: { title: (items) => hms(items[0].parsed.x), label: (c) => `activity ${Number(c.parsed.y).toFixed(1)}` } } },
      onClick: (evt, _, c) => {
        const t = c.scales.x.getValueForPixel(evt.x);
        const hit = cands.find((k) => t >= k.start && t <= k.end);
        if (hit) selectCandidate(hit.id, true);
      },
    },
  });
}

function selectCandidate(id, scroll = false) {
  streamUi.cand = id;
  const rows = document.querySelectorAll("#stream-cands tr[data-cand]");
  rows.forEach((r) => r.classList.toggle("sel", r.dataset.cand === id));
  charts["stream-chart"]?.update("none");
  if (scroll) [...rows].find((r) => r.dataset.cand === id)?.scrollIntoView({ behavior: "smooth", block: "center" });
}

function wireCandidates(s, cands) {
  const table = $("#stream-cands");
  table.querySelectorAll("tr[data-cand]").forEach((r) => {
    r.onclick = (e) => { if (!e.target.closest("button, a")) selectCandidate(r.dataset.cand); };
  });
  table.querySelectorAll("[data-listen]").forEach((b) => (b.onclick = () => {
    const row = b.closest("tr");
    const open = table.querySelector("tr.player-row");
    const same = open && open.previousElementSibling === row;
    open?.remove();
    selectCandidate(row.dataset.cand);
    if (same) return;
    const k = cands.find((c) => c.id === row.dataset.cand);
    const player = document.createElement("tr");
    player.className = "player-row";
    player.innerHTML = `<td colspan="${row.children.length}"><audio controls autoplay src="/streams/${encodeURIComponent(s.vod)}/audio#t=${Math.floor(k.start)},${Math.ceil(k.end)}"></audio>
      <span class="muted small-text">${hms(k.start)} to ${hms(k.end)}</span></td>`;
    row.after(player);
  }));
}

async function processStream(body, btn) {
  showStreamMsg("");
  if (btn) btn.disabled = true;
  const before = body.vod ? streamUi.list.find((s) => s.vod === body.vod)?.status : undefined;
  try {
    const r = await post("/api/streams/process", body);
    const old = r.vod === body.vod ? before : streamUi.list.find((s) => s.vod === r.vod)?.status;   // "latest": look the id up
    if (r.started) streamUi.kick = { vod: r.vod, status: old, until: Date.now() + STREAM_KICK_MS };
    toast(r.started ? `Started processing stream ${r.vod}` : `Stream ${r.vod} is already being processed`, !r.started);
    streamUi.sel = r.vod;
    streamUi.cand = null;
    streamUi.detailSig = streamUi.listSig = "";
    await refreshStreams();
  } catch (e) {
    showStreamMsg(e.message);
    toast(e.message, true);
  } finally {
    if (btn) btn.disabled = false;
    renderStreamControls();
  }
}

$("#stream-latest").onclick = (e) => processStream({ latest: true }, e.currentTarget);
$("#stream-form").onsubmit = async (e) => {
  e.preventDefault();
  const vod = $("#stream-link").value.trim();
  if (!vod) return toast("Paste a Twitch VOD link or number first", true);
  await processStream({ vod }, $("#stream-go"));
  if (!$("#stream-msg").textContent) $("#stream-link").value = "";
};
$("#stream-proc").onchange = async (e) => {
  showStreamMsg("");
  try {
    const { this_pc, ...streams } = await post("/api/streams/settings", { processor: e.target.checked });
    Object.assign(state.settings ||= {}, { streams, this_pc });
    toast(e.target.checked ? "This PC now processes new streams" : "Automatic processing is off");
  } catch (err) {
    showStreamMsg(err.message);
    toast(err.message, true);
  }
  renderStreamControls();
};

// ---------------------------------------------------------------- refresh + banner
function renderBanner() {
  const r = state.settings?.refresh || {};
  const bad = PLATFORMS.filter((p) => r[p]?.reconnect);
  $("#banner").innerHTML = bad.map((p) => `<div class="msg">${NAMES[p]}: ${esc(r[p].error)}. <a href="#settings">Reconnect ${NAMES[p]}</a></div>`).join("");
  const times = PLATFORMS.map((p) => r[p]?.ok && r[p].at).filter(Boolean).sort();
  $("#refresh-state").textContent = times.length ? `stats ${new Date(times.at(-1)).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}` : "no stats yet";
}

function refreshStats() {
  $("#refresh-btn").disabled = true;
  $("#refresh-state").textContent = "refreshing…";
  runRefresh(() => { $("#refresh-btn").disabled = false; renderBanner(); showTab(); });
}

// ---------------------------------------------------------------- start
$("#video-filter").oninput = renderVideos;
$("#lib-filter").oninput = () => loadLibrary();
$("#refresh-btn").onclick = refreshStats;
window.addEventListener("hashchange", showTab);
$("#skip-link").addEventListener("click", (e) => { e.preventDefault(); $("main").focus(); });   // href="#" + focus: a #main hash would be read as a screen
document.addEventListener("visibilitychange", () => { if (!document.hidden) pollSidebar(); });
setInterval(() => { fetch("/api/heartbeat").catch(() => {}); pollSidebar(); }, 10000);
fetch("/api/heartbeat").catch(() => {});

loadCore().then(() => {
  showTab();
  const anyConnected = PLATFORMS.some((p) => state.settings.platforms[p]?.connected);
  if (anyConnected) refreshStats();
}).catch((e) => {
  toast(`Could not reach the dashboard server: ${e.message}`, true);
  if (currentTab() === "review") showTab();   // Review needs none of the core data
}).finally(() => { if (currentTab() !== "review") pollSidebar(); });   // Review's loader polls it already
