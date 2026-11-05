"use strict";
/* RIPB Hub front end. Plain JS, no build step. Each page is a function that returns HTML and wires itself up. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const fmtD = iso => { if (!iso) return "—"; const [y, m, d] = iso.slice(0, 10).split("-"); return `${+d} ${MON[+m - 1]} ${y}`; };
const today = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const who = s => s ? `<span class="who">${esc(s.name)} <span class="reg">(${esc(s.reg)})</span> ${esc(s.class)}</span>` : "—";
const LV = ["Nil", "First warning", "Final warning", "Book"];
const lvl = n => `<span class="st l${n}">${LV[n]}</span>`;
const STATUSES = ["Awaiting slip", "Submitted", "Under review", "Processed", "Rejected"];
const STATUS_INFO = {
  "Awaiting slip": "Made by a 3rd VWTS warning. The prefect still has to attach the signed slip.",
  Submitted: "Sent to the teachers. No one has opened it yet.",
  "Under review": "A teacher is looking at it.",
  Processed: "Done. The teacher has dealt with it.",
  Rejected: "Not accepted. The teacher's note says why.",
};
const bst = s => `<span class="st ${({ "Awaiting slip": "warn", Submitted: "", "Under review": "warn", Processed: "ok", Rejected: "bad" })[s] ?? ""}" title="${esc(STATUS_INFO[s] || "")}">${esc(s)}</span>`;
const SLIP_TYPES = ["Attire", "Hair", "Electronics Usage", "Others"];
// Pre-select a suggested student only when one clearly fits better than the rest.
const clearTop = c => !!c?.length && c[0].score >= 0.7 && (c.length === 1 || c[0].score - c[1].score >= 0.05);
const ICON = {
  book: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h4"/>',
  warn: '<path d="M12 3 2.5 20h19z"/><path d="M12 10v4M12 17h.01"/>',
  duty: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>',
};
const icon = k => `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[k]}</svg>`;

function toast(msg, kind = "") {
  const t = $("#toast"); t.textContent = msg; t.className = kind; t.hidden = false; clearTimeout(t._h);
  void t.offsetWidth; t.classList.add("in");   // replay the entrance when a second toast lands on the first
  t._h = setTimeout(() => { t.classList.remove("in"); t._h = setTimeout(() => (t.hidden = true), 180); }, kind === "bad" ? 5000 : 3000);
}
// A two-step button (delete, remove): the first press arms it, and it relaxes on its own if left alone.
function armed(btn, armedText, act) {
  btn.onclick = () => {
    if (btn.dataset.armed === "1") { clearTimeout(btn._a); return act(); }
    const was = btn.textContent; btn.dataset.armed = "1"; btn.textContent = armedText;
    btn._a = setTimeout(() => { btn.dataset.armed = ""; btn.textContent = was; }, 3500);
  };
}
/* Dialogs leave the way they came in. On a phone the sheet can also be pulled down by its handle or title:
   it follows the finger 1:1, and on release the speed decides, not just the distance (a flick closes it). */
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
function sheetClose(dlg, from = 0) {
  if (!dlg.open || dlg._leaving) return;
  dlg._leaving = true;
  const phone = matchMedia("(max-width: 560px)").matches, ms = calm() ? 1 : 220, opt = { duration: ms, easing: "cubic-bezier(.4, 0, 1, 1)", fill: "forwards" };
  try { dlg.animate([{ opacity: 1 }, { opacity: 0 }], { ...opt, pseudoElement: "::backdrop" }); } catch (e) { /* older Safari: the scrim just goes with the sheet */ }
  const a = dlg.animate(phone ? [{ transform: `translateY(${from}px)` }, { transform: `translateY(${dlg.offsetHeight + 24}px)` }] : [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(8px) scale(.98)" }], opt);
  a.onfinish = () => { dlg._leaving = false; dlg.style.transform = ""; dlg.close(); a.cancel(); };
}
function wireSheet(dlg) {
  dlg.addEventListener("cancel", e => { e.preventDefault(); sheetClose(dlg); });   // Escape takes the same exit
  let g = null;
  dlg.addEventListener("pointerdown", e => {
    if (!matchMedia("(max-width: 560px)").matches || !e.target.closest(".grip, .row.between:first-child") || e.target.closest("button, a, input, select, textarea")) return;
    g = { id: e.pointerId, y0: e.clientY, dy: 0, pts: [[e.timeStamp, e.clientY]] };
    dlg.setPointerCapture(e.pointerId);
  });
  dlg.addEventListener("pointermove", e => {
    if (!g || e.pointerId !== g.id) return;
    const d = e.clientY - g.y0;
    g.dy = d > 0 ? d : d * 0.2;                      // pulling up meets resistance; pulling down is 1:1
    dlg.style.transform = `translateY(${g.dy}px)`;
    g.pts.push([e.timeStamp, e.clientY]); if (g.pts.length > 5) g.pts.shift();
  });
  const release = e => {
    if (!g || e.pointerId !== g.id) return;
    const [t0, y0] = g.pts[0], [t1, y1] = g.pts.at(-1), v = t1 > t0 ? (y1 - y0) / (t1 - t0) * 1000 : 0;   // px per second
    const rest = g.dy + (v / 1000) * 0.998 / (1 - 0.998), from = g.dy;                                   // where a flick would come to rest
    g = null;
    if (rest > dlg.offsetHeight * 0.4) { dlg.style.transform = ""; sheetClose(dlg, from); }
    else { dlg.style.transform = ""; if (!calm()) dlg.animate([{ transform: `translateY(${from}px)` }, { transform: "none" }], { duration: 380, easing: "cubic-bezier(.2, .9, .3, 1)" }); }
  };
  dlg.addEventListener("pointerup", release); dlg.addEventListener("pointercancel", release);
}
// Hold a submit button while its request is in flight, so a double tap can't send twice.
async function working(btn, fn) {
  if (btn) { btn.disabled = true; btn.setAttribute("aria-busy", "true"); }
  try { return await fn(); } finally { if (btn) { btn.disabled = false; btn.removeAttribute("aria-busy"); } }
}

let RID = 0;   // counts page loads; a page that was slow to load is dropped if the prefect has already moved on
// Pages revisited within a minute show instantly from here and refresh quietly behind the scenes; any write clears it.
let CVER = 0; const CACHE = new Map(), CACHE_MS = 60000, NOCACHE = /^\/api\/(me|health|lines|warnings\/preview)|\.csv|\/photo\//;
async function api(path, opts = {}) {
  const get = !opts.method || opts.method === "GET";
  if (get && !NOCACHE.test(path)) {
    const hit = CACHE.get(path);
    if (hit && Date.now() - hit.t < CACHE_MS) {
      if (Date.now() - hit.t > 3000 && !hit.busy) { hit.busy = true; const v = CVER; fetchApi(path, opts).then(d => { if (v === CVER) CACHE.set(path, { t: Date.now(), d }); }, () => CACHE.delete(path)); }
      return structuredClone(hit.d);
    }
    const d = await fetchApi(path, opts);
    CACHE.set(path, { t: Date.now(), d });
    return structuredClone(d);
  }
  if (!get) { CACHE.clear(); CVER++; }
  return fetchApi(path, opts);
}
async function fetchApi(path, opts = {}) {
  const mine = RID;
  const o = { credentials: "same-origin", headers: {}, ...opts };
  if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers["Content-Type"] = "application/json"; delete o.json; }
  const r = await fetch(path, o);
  let data = {};
  try { data = await r.json(); } catch (e) { /* non-JSON */ }
  if (r.status === 401 && ME) { ME = null; CACHE.clear(); CVER++; location.hash = "login"; }
  if (mine !== RID && (!o.method || o.method === "GET")) throw Object.assign(new Error("stale page"), { stale: true });
  if (!r.ok) throw new Error(data.error || `Something went wrong (${r.status}).`);
  return data;
}

let ME = null;
const isTeacher = () => ME?.role === "teacher";
const isStandards = () => ME?.role === "standards";
const hasPower = () => ME && (ME.role === "teacher" || ME.admin);     // an admin has a teacher's powers on top of their own role
const isManager = () => ME && (ME.role === "teacher" || ME.role === "exco" || ME.admin);
const isPrefect = () => ME && ["prefect", "standards", "exco"].includes(ME.role);
const seesAllWarnings = () => ME && (["standards", "exco", "teacher"].includes(ME.role) || ME.admin);   // the full VWTS list
const ROLE_INFO = [
  ["exco", "Exco", "Everything a prefect can do, plus the full VWTS list, Admin, and calendar events for the whole board."],
  ["standards", "Standards", "Everything a prefect can do, plus the full VWTS list, and the VWTS rule, phrases and name list in Admin."],
  ["prefect", "Prefect", "Book students, log warnings, and see their own records and duties."],
  ["teacher", "Teacher", "Processes bookings (only teachers can), plus everything exco can do."],
];
const roleName = r => (ROLE_INFO.find(x => x[0] === r) || [r, r])[1];
const DAYN = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const isoOf = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const dateOf = iso => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (iso, n) => { const d = dateOf(iso); d.setDate(d.getDate() + n); return isoOf(d); };
const dayLabel = iso => { const t = today(); if (iso === t) return "Today"; if (iso === addDays(t, 1)) return "Tomorrow"; const d = dateOf(iso); return `${DAYN[d.getDay()]} ${d.getDate()} ${MON[d.getMonth()]}`; };
const shortDay = iso => { const d = dateOf(iso); return `${DAYN[d.getDay()].slice(0, 3)} ${d.getDate()} ${MON[d.getMonth()]}`; };

/* ---------------- routing ---------------- */
const PAGES = {
  calendar: { t: "Calendar", f: pageCalendar },
  login: { t: "Sign in", f: pageLogin },
  password: { t: "Password", f: pagePassword, auth: true },
  dash: { t: "Dashboard", f: pageDash, auth: true },
  book: { t: "Book", f: pageBook, auth: true, can: isPrefect },
  vwts: { t: "VWTS", f: pageVwts, auth: true, can: isPrefect },
  records: { t: "Records", f: pageRecords, auth: true },
  booking: { t: "Booking", f: pageBooking, auth: true },
  student: { t: "Student", f: pageStudent, auth: true },
  meetings: { t: "Meetings", f: pageMeetings, auth: true },
  meeting: { t: "Meeting", f: pageMeeting, auth: true },
  rosters: { t: "Rosters", f: pageRosters, auth: true },
  admin: { t: "Admin", f: pageAdmin, auth: true, can: () => isManager() || isStandards() },
  slips: { t: "Slips", f: pageSlips, auth: true, can: hasPower },
};
function parseHash() { const [p, ...rest] = location.hash.replace(/^#/, "").split("/"); return { page: p || (ME ? "dash" : "login"), arg: rest.join("/") }; }
/* Navigation: grouped in a sidebar on a laptop, a tab bar with a "More" sheet on a phone. */
const NAV_ICON = {
  dash: '<path d="M4 11.5 12 5l8 6.5V20H4z"/><path d="M10 20v-5h4v5"/>',
  calendar: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>',
  meetings: '<circle cx="9" cy="9" r="3"/><path d="M3.5 19c.6-3 2.7-4.5 5.5-4.5s4.9 1.5 5.5 4.5"/><circle cx="17" cy="10" r="2.3"/><path d="M16.5 14.6c2.3.1 3.7 1.4 4.2 4"/>',
  rosters: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4v2h6V4M9 11h6M9 15h4"/>',
  book: '<path d="M12 5v14M5 12h14"/>',
  vwts: '<path d="M12 3 2.5 20h19z"/><path d="M12 10v4M12 17h.01"/>',
  slips: '<path d="M4 13l2.5-7h11L20 13v6H4z"/><path d="M4 13h5l1 2h4l1-2h5"/>',
  records: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h6M10 17h4"/>',
  admin: '<path d="M5 7h14M5 12h14M5 17h14"/><circle cx="9" cy="7" r="2" fill="var(--paper)"/><circle cx="15" cy="12" r="2" fill="var(--paper)"/><circle cx="8" cy="17" r="2" fill="var(--paper)"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  more: '<circle cx="6" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18" cy="12" r="1.2"/>',
};
const navIcon = k => `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${NAV_ICON[k] || ""}</svg>`;
const navGroups = () => [
  ["Board", ["dash", "calendar", "meetings", "rosters"]],
  ["Discipline", [...(isPrefect() ? ["book", "vwts"] : []), ...(hasPower() ? ["slips"] : []), "records"]],
  ["Manage", isManager() || isStandards() ? ["admin"] : []],
].filter(g => g[1].length);
function nav(cur) {
  document.body.classList.toggle("side", !!ME);
  const here = { booking: hasPower() ? "slips" : "records", student: "records", meeting: "meetings" }[cur] || cur;   // a booking or student belongs to the list it was opened from
  const link = k => `<a href="#${k}" title="${PAGES[k].t}"${k === here ? ` class="on" aria-current="page"` : ""}>${navIcon(k)}<span>${PAGES[k].t}</span></a>`;
  const nm = ME ? esc((ME.name || ME.email || "").split(" ").slice(0, 2).join(" ")) : "";
  if (!ME) {
    $("#hnav").innerHTML = `<a href="#calendar"${here === "calendar" ? ` class="on"` : ""}>Calendar</a><a href="#login"${here === "login" ? ` class="on"` : ""}>Sign in</a>`;
    $("#nav").innerHTML = ""; $("#menu-btn").hidden = true; nav.sig = ""; return;
  }
  $("#hnav").innerHTML = "";
  const sig = JSON.stringify([ME.id, ME.role, ME.admin, nm, navGroups()]);
  if (nav.sig === sig && $("#nav .ngroup")) {     // same menu as before: move the highlight, leave the rest alone (keeps scroll, focus and hover)
    $$("#nav .ngroup a").forEach(a => { const on = a.getAttribute("href") === "#" + here; a.classList.toggle("on", on); if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    if (nav.cur !== here) { document.body.classList.remove("menu-open"); $("#menu-btn").setAttribute("aria-expanded", "false"); }
    nav.cur = here; $("#menu-btn").hidden = false; return;
  }
  nav.sig = sig; nav.cur = here;
  let col = false; try { col = localStorage.getItem("nav-collapsed") === "1"; } catch (e) {}
  if (!nav.init) { nav.init = true; document.body.classList.toggle("collapsed", col); }
  const chev = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="3"/><path d="M9.5 4.5v15"/></svg>`;
  $("#nav").innerHTML = `<div class="nbrand"><a href="#dash" class="brand" title="Dashboard"><img class="mark" src="/static/logo.png" alt="" width="28" height="28"><span>RIPB Hub</span></a><button type="button" id="nav-toggle" aria-label="Collapse or expand the menu" title="Collapse or expand the menu">${chev}</button></div>` + navGroups().map(([g, ks]) => `<div class="ngroup"><div class="nlabel">${g}</div>${ks.map(link).join("")}</div>`).join("")
    + `<div class="nuser"><span class="small muted">${nm}</span><a href="#password" class="small">Password</a><a href="#" class="small out signout">Sign out</a></div>`;
  $("#nav-toggle").onclick = () => { const c = document.body.classList.toggle("collapsed"); try { localStorage.setItem("nav-collapsed", c ? "1" : "0"); } catch (e) {} };
  // phone: the same panel slides in from the left behind a hamburger button
  document.body.classList.remove("menu-open"); $("#menu-btn").hidden = false; $("#menu-btn").setAttribute("aria-expanded", "false");
  if (!nav.menu) {
    nav.menu = true;
    const scrim = document.createElement("div"); scrim.id = "scrim"; document.body.append(scrim);
    const set = on => {
      document.body.classList.toggle("menu-open", on); $("#menu-btn").setAttribute("aria-expanded", String(on));
      if (on) $("#nav a.on, #nav a")?.focus({ preventScroll: true });
      else if ($("#nav").contains(document.activeElement)) $("#menu-btn").focus({ preventScroll: true });   // focus never stays in a hidden panel
    };
    // The open panel follows a leftward swipe 1:1; on release its speed decides, using the same projection as the sheets.
    const dr = $("#nav"); let g = null;
    dr.addEventListener("pointerdown", e => { if (e.pointerType === "mouse" || !document.body.classList.contains("menu-open")) return; g = { id: e.pointerId, x0: e.clientX, y0: e.clientY, dx: 0, live: false, pts: [[e.timeStamp, e.clientX]] }; });
    dr.addEventListener("pointermove", e => {
      if (!g || e.pointerId !== g.id) return;
      const dx = e.clientX - g.x0, dy = e.clientY - g.y0;
      if (!g.live) {
        if (Math.abs(dx) < 10 && Math.abs(dy) < 10) return;
        if (dx < 0 && Math.abs(dx) > Math.abs(dy) * 1.5) { g.live = true; dr.setPointerCapture(e.pointerId); dr.style.transition = "none"; scrim.style.transition = "none"; } else { g = null; return; }
      }
      g.dx = Math.min(0, dx); dr.style.transform = `translateX(${g.dx}px)`; scrim.style.opacity = String(Math.max(0, 1 + g.dx / dr.offsetWidth));
      g.pts.push([e.timeStamp, e.clientX]); if (g.pts.length > 5) g.pts.shift();
    });
    const let_go = e => {
      if (!g || e.pointerId !== g.id) return;
      const w = g.live, dx = g.dx, [t0, x0] = g.pts[0], [t1, x1] = g.pts.at(-1), v = t1 > t0 ? (x1 - x0) / (t1 - t0) * 1000 : 0;
      g = null; if (!w) return;
      dr.style.transition = ""; dr.style.transform = ""; scrim.style.transition = ""; scrim.style.opacity = "";   // the CSS transition carries on from where the finger left it
      set(dx + (v / 1000) * 0.998 / (1 - 0.998) > -dr.offsetWidth * 0.4);
    };
    dr.addEventListener("pointerup", let_go); dr.addEventListener("pointercancel", let_go);
    $("#menu-btn").onclick = () => set(!document.body.classList.contains("menu-open"));
    scrim.onclick = () => set(false);
    $("#nav").addEventListener("click", e => { if (e.target.closest("a")) set(false); });
    document.addEventListener("keydown", e => { if (e.key === "Escape") set(false); });
  }
  $$(".signout").forEach(x => x.addEventListener("click", signOut));
}
async function signOut(e) { e.preventDefault(); await api("/api/logout", { method: "POST" }); ME = null; location.hash = "login"; }
async function render() {
  const my = ++RID;
  const { page, arg } = parseHash();
  const P = PAGES[page] || (ME ? PAGES.dash : PAGES.login);   // an old #home link lands on the dashboard (or the sign-in page)
  if (P.auth && !ME) { location.hash = "login"; return; }
  if (ME?.must_change_password && page !== "password") { location.hash = "password"; return; }
  const app = $("#app"), key = page + "/" + arg, moved = key !== LAST;   // tabs, month arrows and filters redraw the same page: no entrance, no jump to the top
  app.toggleAttribute("data-same", !moved);
  if (P.can && !P.can()) { LAST = key; app.innerHTML = `<section class="narrow"><h1>Not available</h1><p class="muted">Your account can't open this page.</p><div><a class="btn" href="#dash">Back to the dashboard</a></div></section>`; nav(page); return; }
  nav(page);
  document.title = `${P.t} · RIPB Hub`;
  app.classList.add("busy"); $("#progress").classList.add("on");
  try { await P.f(app, arg); }
  catch (e) {
    if (e.stale || my !== RID) return;
    app.innerHTML = `<section class="narrow"><div class="note bad">${esc(e.message)}</div><div><button id="retry">Try again</button></div></section>`;
    $("#retry").onclick = () => render();
  }
  if (my === RID) {
    app.classList.remove("busy"); $("#progress").classList.remove("on"); LAST = key;
    if (moved) { window.scrollTo(0, 0); app.focus({ preventScroll: true }); }   // keyboard and screen-reader users start at the top of the new page
  }
}
let LAST = "";
window.addEventListener("hashchange", render);
// Once the first page is up, quietly fetch the other pages' data so moving around is instant.
function prefetch() {
  if (!ME) return;
  const m = CAL_MONTH || today().slice(0, 8) + "01", { gridStart, gridEnd } = calRange(m);
  const urls = ["/api/dashboard", `/api/calendar?from=${gridStart}&to=${gridEnd}`, `/api/rosters?date=${localDay()}`, "/api/news",
    ...(isPrefect() || hasPower() ? ["/api/warnings", "/api/bookings"] : []), ...(isManager() ? ["/api/admin/users", "/api/admin/settings"] : [])];
  let i = 0;
  const next = () => { if (i < urls.length) api(urls[i++]).catch(() => {}).finally(() => setTimeout(next, 250)); };
  (window.requestIdleCallback || (f => setTimeout(f, 800)))(next);
}
(async () => { try { ME = (await api("/api/me")).user; } catch (e) { ME = null; } await render(); prefetch(); })();

// Who a post (event or announcement) can go to: set by the server from the person's role, department and position.
const targets = () => ME?.post_targets || { board: false, depts: [], wcs: [] };
const canPost = () => targets().board || targets().depts.length > 0 || (targets().wcs || []).length > 0;
function audienceOptions(withMe) {
  const t = targets(), opt = (v, l) => `<option value="${esc(v)}">${esc(l)}</option>`;
  // one flat list: nobody, the board, each standing comm (EXCO isn't one), then each working comm
  return (withMe ? opt("me", "Just me") : "") + (t.board ? opt("board", "The whole board") : "")
    + t.depts.filter(d => d !== "EXCO").map(d => opt("dept:" + d, d)).join("")
    + (t.wcs || []).map(w => opt("wc:" + w, w + " (working comm)")).join("");
}
const audience = v => v.startsWith("dept:") ? { scope: "dept", dept: v.slice(5) } : v.startsWith("wc:") ? { scope: "wc", dept: v.slice(3) } : { scope: v, dept: "" };
const newsTag = n => n.scope === "dept" || n.scope === "wc" ? ` <span class="small muted">· ${esc(n.dept)}</span>` : "";
// The announcement form, used on the dashboard and in Admin. `done` runs after a post.
function newsForm(done) {
  return `<form class="form stack news-f"><label>Title<input class="n-t" required maxlength="200"></label><label>Text<textarea class="n-b" maxlength="3000"></textarea></label>
    <label>Who sees it<select class="n-a">${audienceOptions(false)}</select></label><div class="n-err"></div><div><button class="primary">Post</button></div></form>`;
}
function wireNewsForm(root, done) {
  const f = $(".news-f", root); if (!f) return;
  f.onsubmit = async e => { e.preventDefault();
    try { await api("/api/news", { method: "POST", json: { title: $(".n-t", f).value, body: $(".n-b", f).value, ...audience($(".n-a", f).value) } }); toast("Posted"); done(); }
    catch (err) { $(".n-err", f).innerHTML = `<div class="note bad">${esc(err.message)}</div>`; } };
}

let CAL_MONTH = null;   // "YYYY-MM-01" of the month on screen
let CAL_DUTIES = (() => { try { return localStorage.getItem("cal-duties") !== "0"; } catch (e) { return true; } })();
function calRange(month) {
  const first = dateOf(month);
  const gridStart = addDays(month, -((first.getDay() + 6) % 7));            // weeks start on Monday
  const last = new Date(first.getFullYear(), first.getMonth() + 1, 0);
  const weeks = Math.ceil((((first.getDay() + 6) % 7) + last.getDate()) / 7);
  return { first, gridStart, weeks, gridEnd: addDays(gridStart, weeks * 7 - 1) };
}
async function pageCalendar(el) {
  if (!CAL_MONTH) CAL_MONTH = today().slice(0, 8) + "01";
  const { first, gridStart, gridEnd, weeks } = calRange(CAL_MONTH);
  const d = await api(`/api/calendar?from=${gridStart}&to=${gridEnd}`);
  const can = !!ME, signed = !!ME && !isTeacher();      // everyone signed in can add events (for themselves, their department, or the board if exco)
  const mine = e => e.owner_id === ME.id || isManager();
  const who = e => e.scope === "me" ? "just you" : (e.scope === "dept" || e.scope === "wc") ? e.dept : (e.public ? "" : "prefects only");
  const items = {};   // date -> [{kind, ...}]
  d.events.forEach(e => { for (let k = e.date; k <= (e.end_date || e.date) && k <= gridEnd; k = addDays(k, 1)) if (k >= gridStart) (items[k] ||= []).push({ kind: "ev", ...e }); });
  if (CAL_DUTIES) d.duties.forEach(x => (items[x.date] ||= []).push({ kind: "duty", ...x }));
  const start = tm => (/^\s*(\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?)/i.exec(tm || "") || [])[1] || "";   // "2:00–4:00 pm" -> "2:00"
  const label = e => { const tm = start(e.time); return `${tm ? `<span class="tm">${esc(tm)}</span> ` : ""}${esc(e.kind === "ev" ? e.title : e.duty)}`; };
  let cells = "";
  for (let i = 0; i < weeks * 7; i++) {
    const k = addDays(gridStart, i), its = items[k] || [], dd = dateOf(k);
    const other = k.slice(0, 7) !== CAL_MONTH.slice(0, 7);
    cells += `<div class="cd${other ? " other" : ""}${k === today() ? " now" : ""}${dd.getDay() % 6 === 0 ? " wkend" : ""}" data-day="${k}" role="button" tabindex="0" aria-label="${dayLabel(k)}${its.length ? `, ${its.length} item${its.length > 1 ? "s" : ""}` : ""}">
      <span class="n">${dd.getDate()}</span>${its.slice(0, 3).map(e => `<span class="ci ${e.kind}${e.kind === "ev" && (e.scope !== "board" || !e.public) ? " priv" : ""}">${label(e)}</span>`).join("")}${its.length > 3 ? `<span class="more">${its.length - 3} more</span>` : ""}</div>`;
  }
  el.innerHTML = `<section class="cal-wrap">
    <div class="cal-head"><h1>${["January","February","March","April","May","June","July","August","September","October","November","December"][first.getMonth()]} ${first.getFullYear()}</h1>
      <div class="row"><button id="c-today">Today</button><span class="seg"><button id="c-prev" aria-label="Previous month">‹</button><button id="c-next" aria-label="Next month">›</button></span>
      ${can ? `<button class="primary" id="c-add">Add event</button>` : ""}</div></div>
    ${signed ? `<div class="row small cal-key"><span class="key ev">Board events</span><span class="key priv">${ME.dept ? esc(ME.dept) + " &amp; yours" : "Yours"}</span><label class="check"><input type="checkbox" id="c-duty" ${CAL_DUTIES ? "checked" : ""}> <span class="key duty">My duties</span></label>${d.term_start ? "" : `<span class="muted">· morning duties appear once the term start is set</span>`}</div>` : ""}
    <div class="cal" style="--weeks:${weeks}">${["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map(w => `<div class="wd">${w}</div>`).join("")}${cells}</div>
  </section>
  <dialog id="c-dlg"></dialog>`;
  const move = n => { const f = dateOf(CAL_MONTH); f.setMonth(f.getMonth() + n); CAL_MONTH = isoOf(f); render(); };
  $("#c-prev").onclick = () => move(-1); $("#c-next").onclick = () => move(1);
  let sw = null; const cal = $(".cal");          // swipe sideways across the month to turn the page
  cal.addEventListener("touchstart", e => { sw = [e.touches[0].clientX, e.touches[0].clientY]; }, { passive: true });
  cal.addEventListener("touchend", e => { if (!sw) return; const t = e.changedTouches[0], dx = t.clientX - sw[0], dy = t.clientY - sw[1]; sw = null; if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 2) move(dx < 0 ? 1 : -1); }, { passive: true });
  $("#c-today").onclick = () => { CAL_MONTH = today().slice(0, 8) + "01"; render(); };
  $("#c-duty") && ($("#c-duty").onchange = e => { CAL_DUTIES = e.target.checked; try { localStorage.setItem("cal-duties", CAL_DUTIES ? "1" : "0"); } catch (err) {} render(); });
  const dlg = $("#c-dlg");
  const close = () => sheetClose(dlg);
  wireSheet(dlg);
  dlg.onclick = e => { if (e.target === dlg) close(); };   // tap outside to close
  const openAdd = day => {
    dlg.innerHTML = `<div class="grip" aria-hidden="true"></div><form id="c-f" class="form stack"><div class="row between"><h2>New event</h2><button type="button" class="link" id="c-x">Cancel</button></div>
      <label>Title<input id="e-t" required maxlength="200"></label>
      ${targets().board ? `<label class="check sub" id="e-mw"><input type="checkbox" id="e-m"><span class="chk2"><b>Board meeting</b><span class="small muted">Named for the month and sent to the whole board</span></span></label>` : ""}
      <div class="row2"><label>Date<input id="e-d" type="date" value="${day}" required></label><label>Last day (optional)<input id="e-e" type="date"></label></div>
      <label>Time (optional)<input id="e-tm" placeholder="e.g. 2:30–4:00 pm" maxlength="20"></label>
      <label>Note (optional)<input id="e-n" maxlength="500" placeholder="Where, what to bring…"></label>
      <label id="e-sw">Who can see it<select id="e-s">${audienceOptions(true)}</select></label>
      ${targets().board ? `<label class="check sub" id="e-pw" hidden><input type="checkbox" id="e-p" checked> Show to people who aren't signed in</label>` : ""}
      ${!canPost() ? `<p class="small muted">Ask an exco member to put you in a standing comm to share events with it.</p>` : ""}
      <div id="e-err"></div><div><button class="primary">Add event</button></div></form>`;
    dlg.showModal(); $("#e-t").focus();
    $("#c-x").onclick = close;
    let auto = "";                                                   // the title we filled in, so we only replace our own
    $("#e-s").onchange = () => { const w = $("#e-pw"); if (w) w.hidden = $("#e-s").value !== "board" || !!$("#e-m")?.checked; };
    $("#e-m") && ($("#e-m").onchange = () => {   // a meeting is boardwide, isn't listed publicly, and is named for the month it's made in
      const on = $("#e-m").checked, t = $("#e-t");
      if (on) { $("#e-s").value = "board"; if (!t.value.trim() || t.value === auto) { auto = `${MON[new Date().getMonth()]} Board Meeting`; t.value = auto; } }
      else if (t.value === auto) { t.value = ""; auto = ""; }
      $("#e-sw").hidden = on; $("#e-s").onchange(); });
    $("#e-s").onchange();
    $("#c-f").onsubmit = async e => { e.preventDefault();
      try { await api("/api/events", { method: "POST", json: { title: $("#e-t").value, date: $("#e-d").value, end_date: $("#e-e").value, time: $("#e-tm").value, note: $("#e-n").value, ...audience($("#e-s").value), public: !!$("#e-p")?.checked && !$("#e-m")?.checked, meeting: !!$("#e-m")?.checked } });
        close(); toast("Event added"); render(); }
      catch (err) { $("#e-err").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; } };
  };
  const openDay = day => {
    const its = items[day] || [];
    if (!its.length && can) return openAdd(day);
    dlg.innerHTML = `<div class="grip" aria-hidden="true"></div><div class="stack"><div class="row between"><h2>${dayLabel(day)}${["Today", "Tomorrow"].includes(dayLabel(day)) ? ` <span class="muted">· ${shortDay(day)}</span>` : ""}</h2><button type="button" class="link" id="c-x">Close</button></div>
      ${its.length ? `<div class="list">${its.map(e => e.kind === "ev" ? `<div><span><b>${esc(e.title)}</b>${who(e) ? ` <span class="small muted">· ${esc(who(e))}</span>` : ""}<br><a class="small" href="#meeting/${e.id}">Open page</a><br><span class="small muted">${e.end_date ? `${shortDay(e.date)} – ${shortDay(e.end_date)}` : ""}${e.end_date && e.time ? " · " : ""}${esc(e.time || "")}${(e.end_date || e.time) && e.note ? " · " : ""}${esc(e.note || "")}</span></span>${mine(e) ? `<button class="link danger" data-del="${e.id}">Delete</button>` : ""}</div>`
        : `<div><span><span class="key duty">${esc(e.duty)}</span><br><span class="small muted">${esc(e.time)}${e.where ? " · " + esc(e.where) : ""}</span></span></div>`).join("")}</div>` : `<p class="muted">Nothing on this day.</p>`}
      ${can ? `<div><button id="c-add2">Add event on this day</button></div>` : ""}</div>`;
    dlg.showModal();
    $("#c-x").onclick = close;
    $("#c-add2") && ($("#c-add2").onclick = () => openAdd(day));
    $$("[data-del]", dlg).forEach(b => b.onclick = async () => {
      armed(b, "Tap again to delete", async () => { try { await api("/api/events/" + b.dataset.del, { method: "DELETE" }); close(); toast("Event deleted"); render(); } catch (err) { toast(err.message, "bad"); } });
      b.click();
    });
  };
  $$("[data-day]").forEach(c => { c.onclick = () => openDay(c.dataset.day); c.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDay(c.dataset.day); } }; });
  $("#c-add") && ($("#c-add").onclick = () => openAdd(today().slice(0, 7) === CAL_MONTH.slice(0, 7) ? today() : CAL_MONTH));
}
async function pageLogin(el) {
  el.innerHTML = `<section class="narrow"><h1>Sign in</h1><p class="muted">Use the account the board gave you.</p>
    <form id="lf" class="form stack"><label>Email<input id="em" type="email" autocomplete="username" required></label>
    <label>Password<input id="pw" type="password" autocomplete="current-password" required></label>
    <div id="lerr" aria-live="polite"></div><div><button class="primary">Sign in</button></div></form></section>`;
  $("#em").focus({ preventScroll: true });
  $("#lf").onsubmit = async e => {
    e.preventDefault(); $("#lerr").innerHTML = "";
    await working($("#lf button"), async () => {
      try { await api("/api/login", { method: "POST", json: { email: $("#em").value, password: $("#pw").value } }); ME = (await api("/api/me")).user; location.hash = ME.must_change_password ? "password" : "dash"; }
      catch (err) { $("#lerr").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; $("#pw").select(); }
    });
  };
}
async function pagePassword(el) {
  el.innerHTML = `<section class="narrow"><h1>Set your password</h1>${ME.must_change_password ? `<p class="muted">You're using a temporary password. Choose your own to continue.</p>` : ""}
    <form id="pf" class="form stack"><label>Current password<input id="cur" type="password" autocomplete="current-password" required></label>
    <label>New password<input id="new" type="password" autocomplete="new-password" minlength="10" required><span class="hint">At least 10 characters.</span></label>
    <div id="perr" aria-live="polite"></div><div><button class="primary">Save password</button></div></form></section>`;
  $("#cur").focus({ preventScroll: true });
  $("#pf").onsubmit = async e => {
    e.preventDefault(); $("#perr").innerHTML = "";
    await working($("#pf button"), async () => {
      try { await api("/api/password", { method: "POST", json: { current: $("#cur").value, new: $("#new").value } }); ME.must_change_password = 0; toast("Password saved"); location.hash = "dash"; }
      catch (err) { $("#perr").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; }
    });
  };
}

/* ---------------- dashboard ---------------- */
// Has this duty already finished today? Times look like "9:00–9:20"; morning duty is over by 8:00.
function dutyOver(d) {
  if (d.date !== today()) return d.date < today();
  const now = new Date(), mins = now.getHours() * 60 + now.getMinutes();
  if (d.time === "Morning") return mins >= 8 * 60;
  const m = /(\d{1,2}):(\d{2})\s*$/.exec(d.time || "");
  return m ? mins >= +m[1] * 60 + +m[2] : false;
}
const evWhen = e => `${e.end_date ? `${shortDay(e.date)} – ${shortDay(e.end_date)}` : dayLabel(e.date)}${e.time ? " · " + esc(e.time) : ""}`;

async function pageDash(el) {
  const d = await api("/api/dashboard");
  d.today ||= today(); d.events ||= []; d.news ||= []; d.to_process ||= [];   // an older server sends less; show what there is
  const first = isTeacher() ? ME.name : ME.name.split(" ")[0];
  const t = dateOf(d.today);
  const dateLine = `${DAYN[t.getDay()]} ${t.getDate()} ${MON[t.getMonth()]}${d.week ? ` · Week ${d.week}` : ""}`;

  let dutyHTML = "";
  if (!isTeacher()) {
    const upcoming = (d.duties || []).filter(x => !dutyOver(x));
    const next = upcoming[0];
    const byDay = {};
    upcoming.forEach(x => (byDay[x.date] ||= []).push(x));
    const days = Object.keys(byDay).filter(k => k <= addDays(d.today, 6));
    const nextHTML = next ? `<div class="next">
        <span class="when">${dayLabel(next.date)} · ${esc(next.time)}</span>
        <span class="what">${esc(next.duty)}</span>
        <span class="where">${esc(next.where)}</span></div>`
      : `<div class="next empty"><span class="what">No duties in the next two weeks</span>${
          !d.on_roster ? `<span class="where">You're not on the roster, or your name is spelt differently there than on your account (${esc(ME.name)}).</span>` : ""}</div>`;
    dutyHTML = `<section class="dash-duty"><div class="row between"><h2>Next duty</h2><a href="#rosters" class="small">Full roster</a></div>${nextHTML}
      ${days.length > (next ? 1 : 0) || (days.length && byDay[days[0]].length > 1) ? `<h3 class="sub">Next 7 days</h3><div class="days">${days.map(k => `<div class="day"><span class="dn">${shortDay(k)}</span><span class="dd">${byDay[k].map(x => `<span><b>${esc(x.time)}</b> ${esc(x.duty)}${x.where ? ` <span class="muted">· ${esc(x.where)}</span>` : ""}</span>`).join("")}</span></div>`).join("")}</div>` : ""}
      ${d.needs_term_start ? `<p class="small muted">Morning duties show here once ${isManager() ? `the term start is set in <a href="#admin">Admin → Settings</a>` : "exco sets the term start"}.</p>` : ""}</section>`;
  }
  const slips = (d.my_awaiting_slip || []);
  const mySlips = isPrefect() ? `<section><div class="row between"><h2>My slips</h2><a href="#records" class="small">All my bookings</a></div>${
    (d.my_slips || []).length ? `<div class="list">${d.my_slips.map(b => `<a class="item" href="#booking/${b.id}"><span>${who(b)}<br><span class="small muted">${esc(b.offence || b.type)}${b.status === "Rejected" && b.notes ? ` · <span class="danger">${esc(b.notes)}</span>` : ""}</span></span>${bst(b.status)}</a>`).join("")}</div>`
    : `<p class="muted">No slips in the last three weeks.</p>`}</section>` : "";
  el.innerHTML = `
  <section class="dash-head"><h1>Hi, ${esc(first)}</h1><p class="muted">${dateLine}</p>${ME.dept || ME.wc ? `<p class="small muted">${[ME.dept, ME.wc ? `${ME.wc}` : ""].filter(Boolean).map(esc).join(" · ")}</p>` : ""}</section>
  ${isPrefect() ? `<div class="actions">
    <a class="action" href="#book">${icon("book")}<span class="t"><b>Submit a booking</b></span></a>
    <a class="action warn" href="#vwts">${icon("warn")}<span class="t"><b>Log a warning</b></span></a>
  </div>` : ""}
  ${slips.length ? `<div class="note warn">${slips.length === 1 ? "A booking from your 3rd warning needs its signed slip" : `${slips.length} bookings from 3rd warnings need their signed slips`}: ${slips.map(b => `<a href="#book/${b.id}">${esc(b.name)}</a>`).join(", ")}.</div>` : ""}
  <div class="dash">
    ${isTeacher() ? `<section><div class="row between"><h2>Slips to review</h2><a href="#slips" class="small">All slips</a></div>${
      d.to_process.length ? `<div class="list">${d.to_process.map(b => `<a class="item" href="#booking/${b.id}"><span>${who(b)}<br><span class="small muted">${esc(b.offence || b.type)} · ${fmtD(b.date)}</span></span>${bst(b.status)}</a>`).join("")}</div>` : `<p class="muted">Nothing waiting.</p>`}</section>` : dutyHTML + mySlips}
    <section><div class="row between"><h2>Coming up</h2><a href="#calendar" class="small">Calendar</a></div>${
      d.events.length ? `<div class="list">${d.events.map(e => `<div class="evrow"><span><b>${esc(e.title)}</b>${e.note ? `<br><span class="small muted">${esc(e.note)}</span>` : ""}</span><span class="small muted">${evWhen(e)}</span></div>`).join("")}</div>` : `<p class="muted">Nothing on the calendar for the next three weeks.</p>`}
      ${d.news.length ? `<h3 class="sub">Announcements</h3><div class="list block">${d.news.map(n => `<div><span><b>${esc(n.title)}</b>${newsTag(n)} <span class="small muted">${fmtD(n.date)}</span>${n.body ? `<br><span class="small">${esc(n.body)}</span>` : ""}</span></div>`).join("")}</div>` : ""}
      ${canPost() ? `<details id="d-post" class="post"><summary class="small">Post an announcement</summary>${newsForm()}</details>` : ""}</section>
    ${d.final_warnings ? `<section><div class="row between"><h2>On a final warning</h2><a href="#records" class="small" id="allw">Full VWTS list</a></div>${d.final_warnings.length ? `<div class="list">${d.final_warnings.map(s => `<a class="item" href="#student/${encodeURIComponent(s.id)}"><span>${who(s)}<br><span class="small muted">${esc(s.offence)}</span></span>${lvl(s.level)}</a>`).join("")}</div>` : `<p class="muted">No one.</p>`}</section>` : ""}
  </div>`;
  $("#allw") && ($("#allw").onclick = () => { REC_TAB = "warnings"; });
  wireNewsForm($("#d-post") || document.createElement("div"), () => render());
}

/* ---------------- student picker (shared) ---------------- */
function studentPicker(root, onPick, placeholder = "Name, or class and reg no. e.g. 2C 4") {
  root.innerHTML = `<label>Student<input class="sq" placeholder="${placeholder}" autocomplete="off"></label><div class="res"></div>`;
  const q = $(".sq", root), res = $(".res", root);
  let t;
  q.addEventListener("input", () => {
    clearTimeout(t);
    t = setTimeout(async () => {
      if (q.value.trim().length < 2) { res.innerHTML = ""; return; }
      const d = await api("/api/students?q=" + encodeURIComponent(q.value.trim()));
      res.innerHTML = d.students.length ? `<div class="results">${d.students.map((s, i) => `<button type="button" data-i="${i}"><span>${who(s)}</span>${lvl(s.level)}</button>`).join("")}</div>` : `<p class="small muted">No match in the name list.</p>`;
      $$("button", res).forEach(b => b.onclick = () => { const s = d.students[+b.dataset.i]; q.value = s.name; res.innerHTML = ""; onPick(s); });
    }, 200);
  });
  return q;
}

/* ---------------- VWTS ---------------- */
async function pageVwts(el) {
  const st = { student: null, offence: "" };
  const offences = ["Attire", "Hair", "Device Misuse", "Eating/Drinking", "Facility Misuse"];
  el.innerHTML = `
  <section><h1>Log a warning</h1><p class="muted">Verbal Warning Tracking System. The 3rd warning turns into a booking automatically.</p></section>
  <div class="cols">
    <form id="vf" class="form stack">
      <div id="vpick"></div><div id="vsel"></div>
      <div><span class="small muted">Offence</span><div class="chips">${offences.map(o => `<label><input type="radio" name="off" value="${esc(o)}">${esc(o)}</label>`).join("")}</div></div>
      <div class="form"><label>Date<input type="date" id="vd" value="${today()}"></label><label>Location (optional)<input id="vl"></label></div>
      <label>Note (optional)<input id="vn"></label>
      <div id="vprev"></div>
      <div class="row"><button class="primary" id="vsub" disabled>Log warning</button><span class="small muted" id="vhint" aria-live="polite">Pick a student and an offence.</span></div>
    </form>
    <section id="vhist"><h2>History</h2><p class="muted">Pick a student to see their warnings.</p></section>
  </div>`;
  const update = async () => {
    $("#vsub").disabled = !(st.student && st.offence);
    $("#vhint").textContent = !st.student ? (st.offence ? "Pick a student." : "Pick a student and an offence.") : !st.offence ? "Pick an offence." : "";
    if (!st.student || !st.offence) { $("#vprev").innerHTML = ""; return; }
    const p = await api(`/api/warnings/preview?student_id=${encodeURIComponent(st.student.id)}&offence=${encodeURIComponent(st.offence)}`);
    const n = p.after.level, f = p.rule === "same" ? ` for ${esc(st.offence)}` : "";
    $("#vprev").innerHTML = `<div class="note ${n === 3 ? "bad" : n === 2 ? "warn" : ""}">${n === 1 ? `This will be their first warning${f}.` : n === 2 ? `This will be their final warning${f}. Tell them the next one is a booking.` : `This is their 3rd warning${f}. Logging it creates a booking and emails the Teacher IC. You'll then give them a slip to sign.`}</div>`;
  };
  const showHist = async () => {
    const d = await api("/api/students/" + encodeURIComponent(st.student.id));
    $("#vsel").innerHTML = `<p>${who(d.student)} · ${lvl(d.student.level)}</p>`;
    $("#vhist").innerHTML = `<h2>History</h2>${d.warnings.length ? `<div class="list">${d.warnings.map(w => `<div><span>${esc(w.offence)}<br><span class="small muted">${fmtD(w.date)} · ${esc(w.prefect_name)}</span></span><span class="small muted">${w.booking_id ? "counted in a booking" : ""}</span></div>`).join("")}</div>` : `<p class="muted">No warnings.</p>`}`;
  };
  studentPicker($("#vpick"), s => { st.student = s; showHist(); update(); });
  $$("input[name=off]").forEach(r => r.onchange = () => { st.offence = r.value; update(); });
  $("#vf").onsubmit = async e => {
    e.preventDefault();
    $("#vsub").disabled = true;
    try {
      const r = await api("/api/warnings", { method: "POST", json: { student_id: st.student.id, offence: st.offence, date: $("#vd").value, location: $("#vl").value, note: $("#vn").value } });
      if (r.booking) {
        el.innerHTML = `<section><h1>Booking created</h1><div class="note bad">That was ${esc(st.student.name)}'s 3rd warning. The Teacher IC has been emailed.</div>
          <p>Next: give them a booking slip to sign, then photograph it.</p><div class="row"><a class="btn primary" href="#book/${r.booking.id}">Attach signed slip</a><a class="btn" href="#vwts" onclick="setTimeout(render)">Log another warning</a></div></section>`;
      } else { toast(`${r.level.label} logged for ${st.student.name}`); render(); }
    } catch (err) { toast(err.message, "bad"); $("#vsub").disabled = false; }
  };
}

/* ---------------- booking ---------------- */
async function pageBook(el, attachTo) {
  let attach = null;
  if (attachTo) attach = (await api("/api/bookings/" + attachTo)).booking;
  const st = { front: null, back: null, reading: null, student: attach ? { id: attach.student_id, name: attach.name, class: attach.class, reg: attach.reg } : null };
  el.innerHTML = `
  <section><h1>${attach ? "Attach signed slip" : "Submit a booking"}</h1>
    <p class="muted">${attach ? `For ${who(attach)}, booked through VWTS.` : "Photograph both sides of the signed slip. Lay it flat with the whole slip in the photo."}</p></section>
  <section class="photo-in">
    ${["front", "back"].map(k => `<div><span class="small muted">${k === "front" ? "Front" : "Back"}</span><div class="drop" id="d-${k}"><span>Tap to add photo</span><input type="file" accept="image/jpeg,image/png,image/*" id="f-${k}"></div></div>`).join("")}
  </section>
  <div class="row"><button class="primary" id="read" disabled>Read slip</button><span class="small muted" id="rhint">Add the front photo first.</span><button class="link" id="manual">Type it in without photos</button></div>
  <div id="readout"></div>
  <form id="bf" hidden></form>`;
  ["front", "back"].forEach(k => pageBookRebind(k, st));
  $("#read").onclick = async () => {
    $("#read").disabled = true; $("#readout").innerHTML = `<p class="muted">Reading the slip…</p>`;
    const fd = new FormData(); fd.append("front", await shrink(st.front)); if (st.back) fd.append("back", await shrink(st.back));
    try { st.reading = await api("/api/slips/read", { method: "POST", body: fd }); showReading(st); showForm(st, attach); }
    catch (err) { $("#readout").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; }
    $("#read").disabled = false;
  };
  $("#manual").onclick = () => { st.reading = null; $("#readout").innerHTML = ""; showForm(st, attach); };
}
// Phone photos can be 5-10 MB; hosts cap a request at about 4.5 MB. Shrink to what the reader uses (2400 px, ~1 MB): faster to upload too.
async function shrink(f, max = 2400) {
  try {
    if (f.size < 1.5e6 && f.type === "image/jpeg") return f;
    const bm = await createImageBitmap(f, { imageOrientation: "from-image" });
    const k = Math.min(1, max / Math.max(bm.width, bm.height));
    const c = document.createElement("canvas"); c.width = Math.round(bm.width * k); c.height = Math.round(bm.height * k);
    c.getContext("2d").drawImage(bm, 0, 0, c.width, c.height);
    let b = null;
    for (const q of [0.9, 0.8, 0.7, 0.6]) { b = await new Promise(r => c.toBlob(r, "image/jpeg", q)); if (b && b.size < 2e6) break; }
    return b ? new File([b], "slip.jpg", { type: "image/jpeg" }) : f;
  } catch (e) { return f; }
}
function pageBookRebind(k, st) {
  $("#f-" + k).onchange = e => {
    const f = e.target.files[0]; if (!f) return; st[k] = f;
    $("#d-" + k).innerHTML = `<img src="${URL.createObjectURL(f)}" alt="${k} of slip"><input type="file" accept="image/jpeg,image/png,image/*" id="f-${k}">`;
    pageBookRebind(k, st); $("#read").disabled = !st.front; $("#rhint").hidden = !!st.front;
  };
}
function showReading(st) {
  const r = st.reading, sig = r.signature || {}, ty = r.type || {};
  $("#readout").innerHTML = `
  <section>
    ${r.warnings.map(w => `<div class="note warn">${esc(w)}</div>`).join("")}
    <div class="note ${sig.present ? "ok" : "bad"}">${sig.present ? "Signature found in the signing space." : "The signing space looks empty. The offender has to sign the slip."}</div>
    ${r.back_quality ? `<div class="note ${ty.type ? "ok" : "warn"}">${ty.type ? `Circled type: ${esc(ty.type)}.` : "Couldn't tell which type is circled. Pick it below."}</div>` : ""}
    <details><summary class="small">How the slip was read</summary><div class="photos">${r.previews.front ? `<img src="${r.previews.front}" alt="Front, straightened">` : ""}${r.previews.back ? `<img src="${r.previews.back}" alt="Back, straightened">` : ""}</div>
      <p class="small muted">Alignment: front ${Math.round(r.front_quality * 100)}%${r.back_quality ? `, back ${Math.round(r.back_quality * 100)}%` : ""} · engine: ${esc(r.engine)}</p></details>
  </section>`;
}
function showForm(st, attach) {
  if (!$("#bf")) return;   // the prefect left this page while the slip was still being read: nothing to fill in
  const f = st.reading?.fields || {};
  const v = k => esc(f[k]?.text || "");
  const wm = st.reading?.matches?.witness, pm = st.reading?.matches?.prefect;
  const cands = st.reading?.candidates || [];
  const wcands = st.reading?.witness_candidates || [];
  // Fill text the reader is sure of; flag the rest so the prefect checks it.
  const val = k => f[k]?.prefill ? `value="${v(k)}"` : (f[k]?.text ? `placeholder="Read as: ${v(k)}"` : "");
  const flag = k => {
    if (f[k]?.matched) return `<span class="hint">Matched to a known offence. Read as: ${esc(f[k].read_as)}</span>`;
    const fx = f[k]?.fixed ? ` ${f[k].fixed} misread word${f[k].fixed > 1 ? "s" : ""} corrected.` : "";
    return f[k]?.unsure ? `<span class="hint warn-text">Unsure.${fx} Check against the slip.</span>`
      : fx ? `<span class="hint">${fx.trim()} Check against the slip.</span>` : "";
  };
  const sugg = f.offence?.suggestions || [];
  const offOpts = st.reading?.offence_options || [];
  const t = st.reading?.type?.type || attach?.type || "";
  // Offender: the best match from the name list, unless this is a VWTS booking.
  const top = attach ? { id: attach.student_id, name: attach.name, class: attach.class, reg: attach.reg } : cands[0];
  if (top) st.student = top;
  const person = (p, s, editable = true) => `
    <label class="span2">Name<input id="${p}-name" value="${esc(s?.name || "")}" autocomplete="off" ${editable ? "" : "disabled"}></label>
    <label>Reg no.<input id="${p}-reg" value="${esc(s?.reg ?? "")}" inputmode="numeric" ${editable ? "" : "disabled"}></label>
    <label>Class<input id="${p}-cls" value="${esc(s?.class || "")}" autocomplete="off" ${editable ? "" : "disabled"}></label>`;
  const form = $("#bf");
  form.hidden = false;
  form.className = "form";
  form.innerHTML = `
    <div class="full"><h2>Offender</h2>${f.offender_name?.text ? `<p class="small muted">Read from the slip: ${v("offender_name") || "?"} (${v("offender_reg") || "?"}) ${v("offender_class") || "?"}</p>` : ""}</div>
    <div class="full form person">${person("o", top, !attach)}</div>
    <div class="full" id="o-status"></div>
    ${!attach && cands.length > 1 ? `<div class="full"><span class="small muted">Other possible matches</span><div class="chips" id="o-alts">${cands.slice(1, 5).map((c, i) => `<button type="button" class="chip" data-i="${i + 1}">${esc(c.name)} (${c.reg}) ${esc(c.class)}</button>`).join("")}</div></div>` : ""}
    <div class="full"><h2>Witness <span class="small muted">(if any)</span></h2></div>
    <div class="full form person">${person("w", wm || (f.witness_name?.text ? { name: f.witness_name.text, reg: f.witness_reg?.text, class: f.witness_class?.text } : null))}</div>
    <div class="full" id="w-status"></div>
    ${wcands.length > 1 ? `<div class="full"><span class="small muted">Other possible matches</span><div class="chips" id="w-alts">${wcands.slice(1, 5).map((c, i) => `<button type="button" class="chip" data-i="${i + 1}">${esc(c.name)} (${c.reg}) ${esc(c.class)}</button>`).join("")}</div></div>` : ""}
    ${pm && pm.name.toLowerCase() !== ME.name.toLowerCase() ? `<div class="full note warn">The prefect on the slip looks like ${who(pm)}, not you. Only submit slips you issued.</div>` : ""}
    <div class="full"><h2>Booking</h2></div>
    <label>Location<input id="b-location" ${val("location")}>${flag("location")}</label>
    <label>Date<input type="date" id="b-date" value="${esc(f.date?.parsed || attach?.date || today())}"></label>
    <label>Time<input type="time" id="b-time" value="${esc(f.time?.parsed || "")}"></label>
    <label class="full">Offence<input id="b-offence" list="offence-list" autocomplete="off" ${attach && !f.offence?.prefill ? `value="${esc(attach.offence || "")}"` : val("offence")}>${flag("offence")}</label>
    <datalist id="offence-list">${offOpts.map(o => `<option value="${esc(o)}">`).join("")}</datalist>
    ${sugg.length ? `<div class="full"><span class="small muted">Did you mean</span><div class="chips" id="off-sugg">${sugg.map(x => `<button type="button" class="chip">${esc(x.text)}</button>`).join("")}</div></div>` : ""}
    <div class="full"><span class="small muted">Type</span><div class="chips">${SLIP_TYPES.map(x => `<label><input type="radio" name="btype" value="${x}" ${x === t ? "checked" : ""}>${x}</label>`).join("")}</div></div>
    <label class="full">Details<textarea id="b-details" ${f.details?.prefill ? "" : (f.details?.text ? `placeholder="Read as: ${v("details")}"` : "")}>${f.details?.prefill ? v("details") : ""}</textarea>${flag("details")}</label>
    ${st.reading && !st.reading.signature?.present ? `<label class="check full"><input type="checkbox" id="b-sigok"> I've checked the slip and it is signed</label>` : ""}
    ${!st.reading ? `<div class="full note warn">No photos. The Teacher IC will see this booking has no slip photo.</div>` : ""}
    <p class="full small muted">Check every field against the slip. Your corrections teach the reader to do better next time.</p>
    <div class="full" id="berr"></div>
    <div class="full"><button class="primary" id="bsub">${attach ? "Attach slip" : "Submit booking"}</button></div>`;

  // Keep the offender tied to a real student: whatever is typed is looked up in the name list.
  const status = (el, s, typed) => {
    el.innerHTML = s ? `<span class="hint ok-text">In the name list: ${who(s)}</span>`
      : typed ? `<span class="hint warn-text">Not found in the name list. Check the name, reg no. and class.</span>` : "";
  };
  const fill = (p, s) => { $(`#${p}-name`).value = s.name; $(`#${p}-reg`).value = s.reg; $(`#${p}-cls`).value = s.class; };
  async function resolve(p) {
    const name = $(`#${p}-name`).value.trim(), reg = $(`#${p}-reg`).value.trim(), cls = $(`#${p}-cls`).value.trim().toUpperCase();
    if (!name && !reg && !cls) return null;
    let hit = null;
    if (cls && reg) hit = (await api(`/api/students?q=${encodeURIComponent(cls + " " + reg)}`)).students[0] || null;
    if (!hit && name.length >= 2) {
      const res = (await api(`/api/students?q=${encodeURIComponent(name)}`)).students;
      hit = res.find(x => (!cls || x.class === cls) && (!reg || String(x.reg) === reg)) || (res.length === 1 && (!cls || res[0].class === cls) ? res[0] : null);
    }
    return hit;
  }
  if (!attach) {
    status($("#o-status"), top, true);
    let tmr;
    ["name", "reg", "cls"].forEach(k => $(`#o-${k}`).addEventListener("input", () => {
      clearTimeout(tmr);
      tmr = setTimeout(async () => { st.student = await resolve("o"); status($("#o-status"), st.student, true); }, 300);
    }));
    $$("#o-alts .chip").forEach(b => b.onclick = () => { const c = cands[+b.dataset.i]; st.student = c; fill("o", c); status($("#o-status"), c, true); });
  }
  $$("#off-sugg .chip").forEach(b => b.onclick = () => { $("#b-offence").value = b.textContent; $("#b-offence").focus(); });
  // Details grows to fit what was read, so no line is hidden below the fold of the box.
  const det = $("#b-details");
  const fit = () => { det.style.height = "auto"; det.style.height = det.scrollHeight + 2 + "px"; };
  det.addEventListener("input", fit); requestAnimationFrame(fit);
  let wt;
  // Witness: same check as the offender (name, reg no. and class against the name list). Optional, so never blocks submitting.
  const wstatus = s => status($("#w-status"), s, !!($("#w-name").value.trim() || $("#w-reg").value.trim() || $("#w-cls").value.trim()));
  wstatus(wm || null);
  $$("#w-alts .chip").forEach(b => b.onclick = () => { const c = wcands[+b.dataset.i]; fill("w", c); wstatus(c); });
  if (!wm && ($("#w-name").value.trim() || $("#w-reg").value.trim() || $("#w-cls").value.trim())) resolve("w").then(wstatus);
  ["name", "reg", "cls"].forEach(k => $(`#w-${k}`).addEventListener("input", () => {
    clearTimeout(wt);
    wt = setTimeout(async () => wstatus(await resolve("w")), 300);
  }));

  form.onsubmit = async e => {
    e.preventDefault();
    const type = $("input[name=btype]:checked")?.value;
    if (!attach) st.student = await resolve("o");
    if (!st.student) { $("#berr").innerHTML = `<div class="note bad">The offender must be in the name list. Check the name, reg no. and class, or pick one of the other matches.</div>`; return; }
    if (!type) { $("#berr").innerHTML = `<div class="note bad">Pick the offence type.</div>`; return; }
    const wn = $("#w-name").value.trim(), wr = $("#w-reg").value.trim(), wc = $("#w-cls").value.trim().toUpperCase();
    const d = $("#b-date").value;
    const payload = {
      student_id: st.student.id, type, read_id: st.reading?.read_id || "", attach_to: attach?.id || "",
      location: $("#b-location").value.trim(), date: d, time: $("#b-time").value,
      witness: wn ? `${wn}${wr ? ` (${wr})` : ""}${wc ? ` ${wc}` : ""}` : "",
      witness_name: wn, witness_reg: wr, witness_class: wc,
      offence: $("#b-offence").value.trim(), details: $("#b-details").value.trim(), signature_override: !!$("#b-sigok")?.checked,
      date_as_written: d ? `${+d.slice(8, 10)}/${+d.slice(5, 7)}/${d.slice(2, 4)}` : "",
      prefect_name: ME.name, prefect_reg: ME.reg || "", prefect_class: ME.class || "",
    };
    $("#bsub").disabled = true;
    try { const r = await api("/api/bookings", { method: "POST", json: payload }); toast("Booking submitted. Teacher IC emailed."); location.hash = "booking/" + r.id; }
    catch (err) { $("#berr").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; $("#bsub").disabled = false; }
  };
}

/* ---------------- records ---------------- */
/* ---------------- data grid (records as a sortable, filterable table) ----------------
   cols: { k, t, type: "text" | "enum" | "num" | "date", v: row => value (sort, filter, CSV), h: row => cell HTML }
   Click a heading to sort; the row under the headings filters each column; "Group by" folds rows into groups. */
const GRID = {};   // per-grid view state, kept while the site is open
const MONTHS_LONG = ["January","February","March","April","May","June","July","August","September","October","November","December"];
function dataGrid(root, { key, rows, cols, href, groups = [], sort, empty = "Nothing here.", file = "records" }) {
  const st = GRID[key] ||= { q: "", sort: sort || [cols[0].k, "desc"], f: {}, group: "", page: 0, open: {} };
  const col = k => cols.find(c => c.k === k);
  const val = (c, r) => { const v = c.v ? c.v(r) : r[c.k]; return v == null ? "" : v; };
  const cell = (c, r) => c.h ? c.h(r) : esc(val(c, r)) || `<span class="muted">—</span>`;
  const monthOf = v => v ? `${MONTHS_LONG[+String(v).slice(5, 7) - 1]} ${String(v).slice(0, 4)}` : "";
  const opts = {};
  cols.forEach(c => { if (c.type === "enum") opts[c.k] = [...new Set(rows.map(r => String(val(c, r))))].filter(Boolean).sort((x, y) => x.localeCompare(y, undefined, { numeric: true }));
    if (c.type === "date") opts[c.k] = [...new Set(rows.map(r => String(val(c, r)).slice(0, 7)))].filter(Boolean).sort().reverse(); });
  const pass = r => {
    if (st.q) { const q = st.q.toLowerCase(); if (!cols.some(c => String(val(c, r)).toLowerCase().includes(q))) return false; }
    for (const [k, f] of Object.entries(st.f)) {
      if (f === "" || f == null) continue;
      const c = col(k), v = val(c, r);
      if (c.type === "enum" && String(v) !== f) return false;
      if (c.type === "date" && String(v).slice(0, 7) !== f) return false;
      if (c.type === "num" && !(f === "0" ? +v === 0 : +v >= +f)) return false;
      if (c.type === "text" && !String(v).toLowerCase().includes(f.toLowerCase())) return false;
    }
    return true;
  };
  const sorted = list => {
    const [k, dir] = st.sort, c = col(k), m = dir === "asc" ? 1 : -1;
    return [...list].sort((x, y) => { const a = val(c, x), b = val(c, y);
      if (c.type === "num") return (a - b) * m;
      if (a === "" && b !== "") return 1; if (b === "" && a !== "") return -1;
      return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" }) * m; });
  };
  const PAGE = 200;
  root.innerHTML = `<div class="grid-bar">
      <input type="search" class="g-q" placeholder="Search every column" value="${esc(st.q)}" aria-label="Search">
      ${groups.length ? `<label class="g-inline">Group by<select class="g-group"><option value="">Nothing</option>${groups.map(k => `<option value="${k}" ${st.group === k ? "selected" : ""}>${esc(col(k).t)}</option>`).join("")}</select></label>` : ""}
      <span class="g-count small muted"></span>
      <button type="button" class="link g-clear" hidden>Clear filters</button>
      <button type="button" class="g-csv">Download CSV</button>
    </div>
    <div class="grid-scroll"><table class="grid"><thead><tr>${cols.map(c => `<th class="${c.type === "num" ? "num" : ""}" aria-sort="${st.sort[0] === c.k ? (st.sort[1] === "asc" ? "ascending" : "descending") : "none"}"><button type="button" data-sort="${c.k}">${esc(c.t)}<span class="arr" aria-hidden="true"></span></button></th>`).join("")}</tr>
      <tr class="filters">${cols.map(c => `<th>${
        c.type === "enum" ? `<select data-f="${c.k}" aria-label="Filter ${esc(c.t)}"><option value="">All</option>${opts[c.k].map(o => `<option ${st.f[c.k] === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`
        : c.type === "date" ? `<select data-f="${c.k}" aria-label="Filter ${esc(c.t)}"><option value="">All</option>${opts[c.k].map(o => `<option value="${o}" ${st.f[c.k] === o ? "selected" : ""}>${monthOf(o)}</option>`).join("")}</select>`
        : c.type === "num" ? `<select data-f="${c.k}" aria-label="Filter ${esc(c.t)}"><option value="">All</option>${[["0", "0"], ["1", "1 or more"], ["2", "2 or more"], ["3", "3 or more"], ["5", "5 or more"]].map(([v, t]) => `<option value="${v}" ${st.f[c.k] === v ? "selected" : ""}>${t}</option>`).join("")}</select>`
        : `<input data-f="${c.k}" value="${esc(st.f[c.k] || "")}" placeholder="Filter" aria-label="Filter ${esc(c.t)}">`}</th>`).join("")}</tr></thead>
      <tbody></tbody></table></div><div class="g-pager small"></div>`;
  const tbody = $("tbody", root);
  let view = [];
  const row = r => `<tr${href ? ` class="go" tabindex="0" data-h="${esc(href(r))}"` : ""}>${cols.map(c => `<td class="${c.type === "num" ? "num" : ""}">${cell(c, r)}</td>`).join("")}</tr>`;
  const draw = () => {
    view = sorted(rows.filter(pass));
    const filtered = st.q || Object.values(st.f).some(v => v);
    $(".g-count", root).textContent = filtered ? `${view.length} of ${rows.length}` : `${rows.length} ${rows.length === 1 ? "row" : "rows"}`;
    $(".g-clear", root).hidden = !filtered;
    let html = "", pager = "";
    if (!view.length) html = `<tr><td colspan="${cols.length}" class="muted g-empty">${rows.length ? "No rows match these filters." : empty}</td></tr>`;
    else if (st.group) {
      const c = col(st.group), by = new Map();
      view.forEach(r => { const g = c.type === "date" ? monthOf(val(c, r)) : String(val(c, r)) || "—"; if (!by.has(g)) by.set(g, []); by.get(g).push(r); });
      const keys = [...by.keys()];
      if (c.type !== "date" && c.type !== "num") keys.sort((x, y) => x.localeCompare(y, undefined, { numeric: true }));
      const openAll = keys.length <= 6;
      html = keys.map(g => { const open = st.open[st.group + "|" + g] ?? openAll; const list = by.get(g);
        return `<tr class="grp${open ? " open" : ""}" data-g="${esc(g)}"><td colspan="${cols.length}"><span class="chev" aria-hidden="true"></span><b>${esc(g)}</b> <span class="muted">${list.length}</span></td></tr>${open ? list.map(row).join("") : ""}`; }).join("");
    } else {
      const pages = Math.ceil(view.length / PAGE); st.page = Math.min(st.page, pages - 1);
      html = view.slice(st.page * PAGE, (st.page + 1) * PAGE).map(row).join("");
      if (pages > 1) pager = `<button type="button" data-pg="-1" ${st.page === 0 ? "disabled" : ""}>Previous</button><span class="muted">${st.page * PAGE + 1}–${Math.min(view.length, (st.page + 1) * PAGE)} of ${view.length}</span><button type="button" data-pg="1" ${st.page >= pages - 1 ? "disabled" : ""}>Next</button>`;
    }
    tbody.innerHTML = html;
    $(".g-pager", root).innerHTML = pager;
    $$("tr[data-h]", tbody).forEach(tr => { tr.onclick = e => { if (!e.target.closest("a, button")) location.hash = tr.dataset.h; };
      tr.onkeydown = e => { if (e.key === "Enter" && e.target === tr) location.hash = tr.dataset.h; }; });
    $$("tr.grp", tbody).forEach(tr => tr.onclick = () => { const k = st.group + "|" + tr.dataset.g; const was = tr.classList.contains("open"); st.open[k] = !was; draw(); });
    $$("[data-pg]", root).forEach(b => b.onclick = () => { st.page += +b.dataset.pg; draw(); $(".grid-scroll", root).scrollTop = 0; });
  };
  $(".g-q", root).oninput = e => { st.q = e.target.value.trim(); st.page = 0; draw(); };
  $$("[data-f]", root).forEach(f => f[f.tagName === "INPUT" ? "oninput" : "onchange"] = () => { st.f[f.dataset.f] = f.value; st.page = 0; draw(); });
  $(".g-group", root) && ($(".g-group", root).onchange = e => { st.group = e.target.value; draw(); });
  $(".g-clear", root).onclick = () => { st.q = ""; st.f = {}; st.page = 0; dataGrid(root, { key, rows, cols, href, groups, sort, empty, file }); };
  $$("[data-sort]", root).forEach(b => b.onclick = () => {
    const k = b.dataset.sort, c = col(k);
    st.sort = st.sort[0] === k ? [k, st.sort[1] === "asc" ? "desc" : "asc"] : [k, c.type === "num" || c.type === "date" ? "desc" : "asc"];
    $$("thead th[aria-sort]", root).forEach(th => th.setAttribute("aria-sort", "none"));
    b.parentElement.setAttribute("aria-sort", st.sort[1] === "asc" ? "ascending" : "descending");
    draw();
  });
  $(".g-csv", root).onclick = () => {
    const q = v => `"${String(v).replace(/"/g, '""')}"`;
    const csv = [cols.map(c => q(c.t)).join(","), ...view.map(r => cols.map(c => q(val(c, r))).join(","))].join("\r\n");
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv" })); a.download = `${file}-${today()}.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  draw();
}
const YEAR = r => r.class ? `Year ${r.class[0]}` : "";
const SIGNED = b => b.signature_present === 1 ? "Yes" : b.signature_present === 0 ? "No" : "";
const COLS = {
  date: { k: "date", t: "Date", type: "date", h: r => fmtD(r.date) },
  name: { k: "name", t: "Name", type: "text", h: r => `<b class="who">${esc(r.name)}</b>` },
  reg: { k: "reg", t: "Reg", type: "num", v: r => +r.reg || 0, h: r => `<span class="reg">${esc(r.reg)}</span>` },
  class: { k: "class", t: "Class", type: "enum" },
  year: { k: "year", t: "Year", type: "enum", v: YEAR },
  prefect: { k: "prefect_name", t: "Prefect", type: "enum" },
};
const bookingCols = () => [COLS.date, COLS.name, { ...COLS.reg, type: "text" }, COLS.class, COLS.year,
  { k: "offence", t: "Offence", type: "text" }, { k: "type", t: "Type", type: "enum" },
  { k: "source", t: "From", type: "enum", v: b => b.source === "vwts" ? "VWTS" : "Slip" }, COLS.prefect,
  { k: "signed", t: "Signed", type: "enum", v: SIGNED, h: b => b.signature_present === 0 ? `<span class="danger">No</span>` : esc(SIGNED(b)) || `<span class="muted">—</span>` },
  { k: "status", t: "Status", type: "enum", h: b => bst(b.status) }];

let REC_TAB = "bookings";
async function pageRecords(el) {
  const all = seesAllWarnings();
  const tabs = [["bookings", isTeacher() ? "Bookings" : "My bookings"], ["warnings", all ? "All warnings" : "My warnings"], ...(all ? [["students", "Students"]] : [])];
  if (!tabs.some(t => t[0] === REC_TAB)) REC_TAB = "bookings";
  el.innerHTML = `<section class="records"><h1>Records</h1>
    <div class="tabs">${tabs.map(([k, t]) => `<button data-t="${k}" class="${k === REC_TAB ? "on" : ""}">${t}</button>`).join("")}</div>
    <div id="rb"><div class="skel" aria-busy="true"><i></i><i></i><i></i></div></div></section>`;
  $$("[data-t]").forEach(b => b.onclick = () => { REC_TAB = b.dataset.t; render(); });
  const rb = $("#rb");
  if (REC_TAB === "bookings") {
    const rows = (await api("/api/bookings")).bookings;
    dataGrid(rb, { key: "rec-bookings", rows, file: "bookings", href: b => "booking/" + b.id, sort: ["date", "desc"], empty: "No bookings yet.",
      cols: bookingCols(), groups: ["status", "class", "year", "type", "prefect_name", "date"] });
  }
  if (REC_TAB === "warnings") {
    const rows = (await api("/api/warnings")).warnings;
    dataGrid(rb, { key: "rec-warnings", rows, file: "warnings", href: w => "student/" + encodeURIComponent(w.student_id), sort: ["date", "desc"], empty: "No warnings yet.",
      cols: [COLS.date, COLS.name, { ...COLS.reg, type: "text" }, COLS.class, COLS.year, { k: "offence", t: "Offence", type: "enum" }, COLS.prefect,
        { k: "location", t: "Location", type: "text" }, { k: "note", t: "Note", type: "text" },
        { k: "counted", t: "Counted", type: "enum", v: w => w.booking_id ? "In a booking" : "Active", h: w => w.booking_id ? `<span class="muted">In a booking</span>` : "Active" }],
      groups: ["name", "class", "year", "offence", "prefect_name", "date"] });
  }
  if (REC_TAB === "students") {
    const rows = (await api("/api/classes")).students;
    dataGrid(rb, { key: "rec-students", rows, file: "students", href: r => "student/" + encodeURIComponent(r.id), sort: ["class", "asc"], empty: "No students. Import the name list in Admin.",
      cols: [COLS.name, COLS.reg, COLS.class, COLS.year,
        { k: "level", t: "VWTS level", type: "enum", v: r => LV[r.level] || "Nil", h: r => r.level ? lvl(r.level) : `<span class="muted">Nil</span>` },
        { k: "level_offence", t: "For", type: "enum", h: r => r.level ? esc(r.level_offence) : "" },
        { k: "warnings", t: "Warnings", type: "num" }, { k: "bookings", t: "Bookings", type: "num" },
        { k: "last_date", t: "Last record", type: "date", h: r => r.last_date ? fmtD(r.last_date) : "" }],
      groups: ["class", "year", "level"] });
  }
}
// Where a slip is: Submitted → Under review → Processed (or Rejected)
function slipTrack(b) {
  if (b.status === "Awaiting slip") return `<div class="note warn">${STATUS_INFO["Awaiting slip"]}</div>`;
  const steps = ["Submitted", "Under review", b.status === "Rejected" ? "Rejected" : "Processed"];
  const at = steps.indexOf(b.status);
  return `<ol class="track">${steps.map((st, i) => `<li class="${i < at ? "done" : i === at ? `now ${b.status === "Rejected" ? "bad" : b.status === "Processed" ? "ok" : ""}` : ""}"><span>${st}</span>${
    i === 0 ? `<span class="small muted">${fmtD((b.created_at || "").slice(0, 10))}</span>` : i === at && b.reviewed_at ? `<span class="small muted">${fmtD(b.reviewed_at.slice(0, 10))}${b.reviewer ? " · " + esc(b.reviewer) : ""}</span>` : ""}</li>`).join("")}</ol>`;
}
async function pageBooking(el, id) {
  const { booking: b, can_process } = await api("/api/bookings/" + id);
  const back = hasPower() ? `<a href="#slips" class="back">Slips</a>` : `<a href="#records" class="back">Records</a>`;
  el.innerHTML = `
  <section>${back}<div class="row between"><h1>${who(b)}</h1>${bst(b.status)}</div><p class="muted">${b.source === "vwts" ? "Booking from VWTS" : "Booking slip"} · ${fmtD(b.date)}</p></section>
  ${slipTrack(b)}
  ${b.notes && !can_process ? `<div class="note ${b.status === "Rejected" ? "bad" : ""}"><b>Note from ${esc(b.reviewer || "the teacher")}:</b> ${esc(b.notes)}</div>` : ""}
  ${can_process ? `<section class="process"><h2>Decision</h2><form id="pf" class="form">
    <label class="full"><span>Note to the prefect <span class="hint">· they see this, and it's needed to reject</span></span><textarea id="p-notes" rows="2" placeholder="e.g. Signature missing, please rebook with a signed slip">${esc(b.notes || "")}</textarea></label>
    <label>Report to GO on (optional)<input type="date" id="p-go" value="${esc(b.go_date || "")}"></label>
    <div class="full row"><button type="button" class="primary" data-st="Processed">Mark processed</button><button type="button" class="danger-btn" data-st="Rejected">Reject</button>
      ${["Processed", "Rejected"].includes(b.status) ? `<button type="button" data-st="Under review">Reopen</button>` : ""}<button type="button" class="link" data-st="">Save note only</button></div>
    <div class="full" id="p-err"></div></form></section>` : ""}
  <div class="cols">
    <section><dl class="kv"><dt>Offence</dt><dd>${esc(b.offence || "—")}</dd><dt>Type</dt><dd>${esc(b.type)}</dd><dt>Details</dt><dd>${esc(b.details || "—")}</dd><dt>Location</dt><dd>${esc(b.location || "—")}</dd><dt>When</dt><dd>${fmtD(b.date)} ${esc(b.time || "")}</dd><dt>Prefect</dt><dd>${esc(b.prefect_name)}</dd><dt>Witness</dt><dd>${esc(b.witness || "—")}</dd><dt>Signed</dt><dd>${b.signature_present === 1 ? "Yes (found on slip)" : b.signature_present === 0 ? "Not detected; prefect confirmed it is signed" : "No slip photo"}</dd><dt>Student ID</dt><dd class="mono">${esc(b.student_no || "—")}</dd>${b.go_date ? `<dt>Report to GO</dt><dd>${fmtD(b.go_date)}</dd>` : ""}</dl>
      ${b.status === "Awaiting slip" && isPrefect() ? `<div><a class="btn primary" href="#book/${b.id}">Attach signed slip</a></div>` : ""}</section>
    <section>${b.has_front || b.has_back ? `<div class="photos">${b.has_front ? `<a href="/api/bookings/${b.id}/photo/front" target="_blank" rel="noopener"><img src="/api/bookings/${b.id}/photo/front" alt="Front of slip"></a>` : ""}${b.has_back ? `<a href="/api/bookings/${b.id}/photo/back" target="_blank" rel="noopener"><img src="/api/bookings/${b.id}/photo/back" alt="Back of slip"></a>` : ""}</div>` : `<p class="muted">No slip photo yet.</p>`}</section>
  </div>`;
  $$("#pf [data-st]").forEach(btn => btn.onclick = async () => {
    try { await api("/api/bookings/" + id, { method: "PATCH", json: { status: btn.dataset.st, go_date: $("#p-go").value, notes: $("#p-notes").value } });
      toast(btn.dataset.st ? `Marked ${btn.dataset.st.toLowerCase()}` : "Note saved");
      if (["Processed", "Rejected"].includes(btn.dataset.st)) location.hash = "slips"; else render(); }
    catch (err) { $("#p-err").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; if (btn.dataset.st === "Rejected") $("#p-notes").focus(); }
  });
}

/* ---------------- slips (teachers) ---------------- */
let SL_TAB = "open";
async function pageSlips(el) {
  const all = (await api("/api/bookings?all=1")).bookings;
  const tabs = [["open", "To review", r => ["Submitted", "Under review"].includes(r.status)], ["Awaiting slip", "Awaiting slip"], ["Processed", "Processed"], ["Rejected", "Rejected"], ["all", "All", () => true]]
    .map(([k, t, f]) => [k, t, f || (r => r.status === k)]);
  const [, , filt] = tabs.find(t => t[0] === SL_TAB) || tabs[0];
  const rows = all.filter(filt);   // "To review" is sorted oldest first: first in, first out
  el.innerHTML = `<section class="slips"><div class="row between"><h1>Slips</h1><a class="btn" href="/api/bookings.csv" title="Every booking with every field, including details and notes">Export everything</a></div>
    <div class="tabs">${tabs.map(([k, t, f]) => `<button data-t="${k}" class="${k === SL_TAB ? "on" : ""}">${t} <span class="muted">${all.filter(f).length}</span></button>`).join("")}</div>
    <div id="sg"></div>
    <p class="small muted">Opening a submitted slip marks it Under review, so the prefect knows a teacher has it.</p></section>`;
  $$("[data-t]").forEach(b => b.onclick = () => { SL_TAB = b.dataset.t; render(); });
  dataGrid($("#sg"), { key: "slips-" + SL_TAB, rows, file: "slips", href: b => "booking/" + b.id, sort: SL_TAB === "open" ? ["sent", "asc"] : ["sent", "desc"],
    empty: SL_TAB === "open" ? "Nothing to review. New slips show up here as prefects submit them." : "None.",
    cols: [{ k: "sent", t: "Sent", type: "date", v: b => (b.created_at || b.date || "").slice(0, 10), h: b => fmtD((b.created_at || b.date || "").slice(0, 10)) }, ...bookingCols().filter(c => c.k !== "date")],
    groups: ["status", "class", "year", "type", "prefect_name"] });
}
async function pageStudent(el, id) {
  const d = await api("/api/students/" + id);
  const s = d.student;
  el.innerHTML = `<section><a href="#records" class="back">Records</a><div class="row between"><h1>${who(s)}</h1>${lvl(s.level)}</div><p class="mono muted">${esc(s.student_no || "")}</p></section>
  <div class="cols"><section><h2>Warnings</h2>${d.warnings.length ? `<div class="list">${d.warnings.map(w => `<div><span>${esc(w.offence)}<br><span class="small muted">${fmtD(w.date)} · ${esc(w.prefect_name)}${w.note ? " · " + esc(w.note) : ""}</span></span><span class="row small">${w.booking_id ? `<span class="muted">counted in a booking</span>` : isManager() ? `<button class="link danger" data-void="${w.id}">Remove</button>` : ""}</span></div>`).join("")}</div>` : `<p class="muted">None.</p>`}</section>
  <section><h2>${isTeacher() ? "Bookings" : "Your bookings"}</h2>${d.bookings.length ? `<div class="list">${d.bookings.map(b => `<a class="item" href="#booking/${b.id}"><span>${esc(b.offence || b.type)}<br><span class="small muted">${fmtD(b.date)} · ${esc(b.prefect_name)}</span></span>${bst(b.status)}</a>`).join("")}</div>` : `<p class="muted">None.</p>`}</section></div>`;
  $$("[data-void]").forEach(btn => btn.onclick = async () => {
    armed(btn, "Tap again to remove", async () => { try { await api(`/api/warnings/${btn.dataset.void}/void`, { method: "POST" }); toast("Warning removed"); render(); } catch (err) { toast(err.message, "bad"); } });
    btn.click();
  });
}

/* ---------------- rosters ---------------- */
let RO_TAB = "mine", RO_WEEK = 1, RO_DATE = "", RO_SYNC = true, RO_FROM = "", RO_TO = "";
const localDay = () => { const t = new Date(); return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`; };
const ATT_LABEL = { present: "Present", late: "Late", late_valid: "Late, valid reason", absent: "Absent, no valid reason", absent_valid: "Absent, valid reason" };
const attBase = on => (on || "").replace("_valid", "");
// P / L / A beside a name. Absent (and late, where lateReason is set) shows a dropdown for a valid or invalid reason.
function attCtl(duty, name, on, label, lateReason) {
  const base = attBase(on), valid = (on || "").endsWith("_valid"), why = base === "absent" || (lateReason && base === "late");
  const b = (k, t, title) => `<button type="button" class="${k}${base === k ? " on" : ""}" data-st="${k}" title="${title}" aria-label="${title}" aria-pressed="${base === k}">${t}</button>`;
  return `<span class="attctl" data-duty="${esc(duty)}" data-name="${esc(name)}" data-on="${on || ""}" data-late="${lateReason ? 1 : 0}">${label ? `<span class="attlbl">${esc(label)}</span>` : ""}<span class="att">${b("present", "P", "Present")}${b("late", "L", "Late")}${b("absent", "A", "Absent")}</span>
    ${why ? `<select class="attwhy" aria-label="Reason"><option value="">No valid reason</option><option value="valid" ${valid ? "selected" : ""}>Valid reason</option></select>` : ""}</span>`;
}
// One handler for a whole page: the controls are redrawn in place, and save(duty, name, status) stores it (it throws if the server says no).
function attBind(root, save, after) {
  const apply = async (box, st) => {
    const duty = box.dataset.duty, name = box.dataset.name, label = box.querySelector(".attlbl")?.textContent || "";
    box.outerHTML = attCtl(duty, name, st, label, box.dataset.late === "1");          // answer at once; undo if the server says no
    after && after(duty, name, st);
    try { await save(duty, name, st); } catch (err) { toast(err.message || "Couldn't save that", "bad"); render(); }
  };
  root.onclick = e => {
    const btn = e.target.closest(".attctl .att button"); if (!btn) return;
    const box = btn.closest(".attctl"), was = box.dataset.on, pick = btn.dataset.st;
    apply(box, attBase(was) === pick ? "" : pick);                                       // tap the lit one again to clear
  };
  root.onchange = e => {
    const sel = e.target.closest(".attctl select.attwhy"); if (!sel) return;
    const box = sel.closest(".attctl");
    apply(box, attBase(box.dataset.on) + (sel.value === "valid" ? "_valid" : ""));
  };
}
async function pageRosters(el) {
  if (!RO_DATE) RO_DATE = localDay();
  const d = await api(`/api/rosters?date=${RO_DATE}`);
  if (d.week && RO_SYNC) { RO_WEEK = d.week; }
  RO_SYNC = false;
  const mark = !!d.can_mark && !["mine", "att"].includes(RO_TAB), att = d.attendance || {}, weekend = d.weekday === "Saturday" || d.weekday === "Sunday";
  const wrongWeek = mark && ["rs", "pit"].includes(RO_TAB) && d.week && d.week !== RO_WEEK;      // the week on screen isn't the week of the chosen date
  const markOn = mark && !weekend && !wrongWeek;
  const ctl = (duty, name, label) => attCtl(duty, name, att[`${duty}|${name}`], label);
  const who = (duty, name) => markOn ? `<span class="dwho"><span>${esc(name)}</span>${ctl(duty, name, "")}</span>` : esc(name);
  const isFlag = p => /flag/i.test(p.location);          // the "Flagraisers" post of the morning duty roster
  const dateBar = mark && RO_TAB !== "mine" ? `<div class="attbar"><label>Attendance for<input type="date" id="ro-d" value="${esc(RO_DATE)}"></label><span class="small muted">${weekend ? "No duty on weekends." : `${esc(d.weekday)}${d.holiday ? ", school holiday: no duty." : (d.term ? `, ${esc(d.term)}${d.week ? ` week ${d.week}` : " (not the term this roster is for)"}.` : ".")} Tap P, L or A beside a name; for A, choose with or without a valid reason. Tap again to clear.`}</span></div>` : "";
  const tabs = [["mine", "My duties"], ["rs", "Morning duty"], ["pit", "PIT morning duty"], ["break", "Break duty"], ...(isManager() ? [["att", "Attendance"]] : [])];
  const weeks = [...new Set(d.posts.map(p => p.week))].sort((a, b) => a - b);
  if (weeks.length && !weeks.includes(RO_WEEK)) RO_WEEK = weeks[0];
  const tbl = (head, rows) => rows.length ? `<div class="tablewrap"><table><thead><tr>${head.map(h => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : `<p class="muted">Nothing here yet. A manager can import the roster spreadsheet in Admin.</p>`;
  let html = "";
  if (RO_TAB === "mine") html = d.mine.length ? tbl(["When", "Duty", "Where"], d.mine.map(m => [esc(m.when), esc(m.duty), esc(m.where)])) : (d.posts.length || d.break.length || d.ic.length ? `<p class="muted">You're not on this roster, or your name is spelt differently there than on your account (${esc(ME.name)}).</p>` : `<p class="muted">No roster has been loaded yet.${isManager() ? ` Import it in <a href="#admin">Admin</a> → Name list & rosters.` : " Ask an exco member to import it."}</p>`);
  else if (RO_TAB === "rs" || RO_TAB === "pit") {
    const byLoc = {}; d.posts.filter(p => p.kind === RO_TAB && p.week === RO_WEEK).forEach(p => (byLoc[p.location] ||= []).push(RO_TAB === "rs" && isFlag(p) ? (markOn ? `<span class="dwho"><span>${esc(p.prefect_name)}</span></span>` : esc(p.prefect_name)) : who(RO_TAB, p.prefect_name)));
    html = dateBar + `<label id="wk-field">Week<select id="wk">${weeks.map(w => `<option ${w === RO_WEEK ? "selected" : ""}>${w}</option>`).join("")}</select></label>` + tbl(["Post", "Prefects"], Object.entries(byLoc).map(([l, n]) => [esc(l), n.join(mark && !weekend ? "" : ", ")]));
    if (RO_TAB === "pit") {                                  // the flag raisers do it during PIT, so their attendance is taken here, not for everyone on PIT duty
      const fr = d.posts.filter(p => p.kind === "rs" && isFlag(p) && p.week === RO_WEEK);
      if (fr.length) html += `<h3>Flag raising</h3>` + tbl(["Post", "Prefects"], [[esc(fr[0].location), fr.map(p => who("flag", p.prefect_name)).join(markOn ? "" : ", ")]]);
    }
    if (RO_TAB === "rs" && markOn && d.posts.some(p => p.kind === "rs" && isFlag(p) && p.week === RO_WEEK)) html += `<p class="small muted">Flag raisers' attendance is taken on the PIT morning duty tab, since they do it during PIT.</p>`;
    if (wrongWeek) html += `<p class="small muted">Showing week ${RO_WEEK}; ${esc(RO_DATE)} is in week ${d.week}, so attendance is hidden here.</p>`;
  } else if (RO_TAB === "break") {
    const days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"];
    html = days.map(day => { const rows = d.break.filter(x => x.day === day); if (!rows.length) return ""; const slots = {}; rows.forEach(x => (slots[x.slot] ||= []).push(day === d.weekday && markOn ? `<span class="dwho"><span>${esc(x.prefect_name)} <span class="small muted">${esc(x.location)}</span></span>${markOn ? ctl("break:" + x.slot, x.prefect_name, "") : ""}</span>` : `${esc(x.prefect_name)} <span class="small muted">${esc(x.location)}</span>`));
      return `<h3>${day}</h3>` + tbl(["Time", "Prefects"], Object.entries(slots).sort().map(([s, n]) => [esc(s), n.join("<br>")])); }).join("") || tbl([], []);
    html = dateBar + html;
  } else if (RO_TAB === "att") {
    if (!RO_TO) { RO_TO = localDay(); const f = new Date(); f.setDate(f.getDate() - 30); RO_FROM = `${f.getFullYear()}-${String(f.getMonth() + 1).padStart(2, "0")}-${String(f.getDate()).padStart(2, "0")}`; }
    const a = await api(`/api/attendance?from=${RO_FROM}&to=${RO_TO}`);
    const st = ATT_LABEL;
    html = `<div class="attbar"><label>From<input type="date" id="at-f" value="${esc(RO_FROM)}"></label><label>To<input type="date" id="at-t" value="${esc(RO_TO)}"></label>
      <a class="btn" href="/api/attendance.csv?from=${RO_FROM}&to=${RO_TO}">Download CSV</a></div>`
      + (a.log.length ? `<h3>By prefect</h3>` + tbl(["Prefect", "Present", "Late", "Absent, no valid reason", "Absent, valid reason"], a.people.map(p => [esc(p.prefect_name), p.present, p.late, p.absent, p.valid]))
        + `<h3>Every mark</h3>` + tbl(["Date", "Duty", "Prefect", "Status", "Marked by"], a.log.map(r => [esc(r.date), esc(r.duty_label), esc(r.prefect_name), `<span class="stat ${esc(r.status.split("_")[0])}">${st[r.status] || ""}</span>`, esc(r.marked_by || "")]))
        : `<p class="muted">No attendance marked between these dates. Mark it on the Morning duty and Break duty tabs.</p>`);
  }
  el.innerHTML = `<section class="rosters"><h1>Duty rosters</h1><div class="tabs">${tabs.map(([k, t]) => `<button data-t="${k}" class="${k === RO_TAB ? "on" : ""}">${t}</button>`).join("")}</div>${html}</section>`;
  $$("[data-t]").forEach(b => b.onclick = () => { RO_TAB = b.dataset.t; render(); });
  $("#wk") && ($("#wk").onchange = e => { RO_WEEK = +e.target.value; render(); });
  const rng = () => { if ($("#at-f").value && $("#at-t").value) { RO_FROM = $("#at-f").value; RO_TO = $("#at-t").value; render(); } };
  $("#at-f") && ($("#at-f").onchange = rng); $("#at-t") && ($("#at-t").onchange = rng);
  $("#ro-d") && ($("#ro-d").onchange = e => { if (e.target.value) { RO_DATE = e.target.value; RO_SYNC = true; render(); } });
  attBind(el, (duty, name, st) => api("/api/attendance", { method: "POST", json: { date: RO_DATE, duty, prefect_name: name, status: st } }));
}

/* ---------------- board meetings ---------------- */
let MT_TAB = "agenda";
async function pageMeetings(el) {
  const d = await api("/api/meetings"), up = d.meetings.filter(m => (m.end_date || m.date) >= d.today), past = d.meetings.filter(m => (m.end_date || m.date) < d.today).reverse();
  const row = (m, i) => `<a class="mt-row${i === 0 && up.includes(m) ? " soon" : ""}" href="#meeting/${m.id}"><span class="mt-date"><b>${dateOf(m.date).getDate()}</b>${MON[dateOf(m.date).getMonth()]}</span>
    <span class="mt-main"><b>${esc(m.title)}</b><span class="small muted">${DAYN[dateOf(m.date).getDay()]}${m.time ? " · " + esc(m.time) : ""}${m.note ? " · " + esc(m.note) : ""}</span></span><span class="mt-go" aria-hidden="true"></span></a>`;
  el.innerHTML = `<div class="mt-wrap"><h1>Meetings</h1>
    ${up.length ? `<h2>Upcoming</h2><div class="mt-list">${up.map(row).join("")}</div>` : `<p class="muted">Nothing coming up. Add an event on the Calendar and it gets a page here.</p>`}
    ${past.length ? `<h2>Past</h2><div class="mt-list">${past.map(row).join("")}</div>` : ""}</div>`;
}
async function pageMeeting(el, id) {
  const d = await api("/api/meetings/" + id), ev = d.event, has = d.groups.length > 0;
  if (!has && MT_TAB === "att") MT_TAB = "agenda";
  const state = {}; d.groups.forEach(g => g.members.forEach(m => state[m.id] = m.status));
  const count = g => { const c = { present: 0, late: 0, absent: 0, none: 0 }; g.members.forEach(m => { c[attBase(state[m.id]) || "none"]++; }); return c; };
  const tally = g => { const c = count(g); return `<span class="pill ok">${c.present} present</span><span class="pill">${c.late} late</span><span class="pill bad">${c.absent} absent</span>${c.none ? `<span class="pill dim">${c.none} to mark</span>` : ""}`; };
  const aud = { board: "Whole board", me: "Just you", dept: d.audience, wc: `${d.audience} (working comm)` }[d.scope] || "";
  const when = [`${DAYN[dateOf(ev.date).getDay()]} ${fmtD(ev.date)}${ev.end_date ? " – " + fmtD(ev.end_date) : ""}`, ev.time && esc(ev.time), ev.note && esc(ev.note)].filter(Boolean).join(" · ");
  const agenda = d.can_edit
    ? `<textarea id="m-ag" rows="12" maxlength="6000" placeholder="1. Opening and attendance&#10;2. Matters arising&#10;3. …">${esc(d.agenda)}</textarea><div class="row"><button class="primary" id="m-save">Save agenda</button></div>`
    : (d.agenda ? `<p class="agenda">${esc(d.agenda)}</p>` : `<p class="muted">No agenda has been added yet.</p>`);
  const mat = () => `${d.items.length ? `<div class="mt-items">${d.items.map(it => `<div class="mt-item"><div class="mt-ic" aria-hidden="true">${navIcon(it.file_name ? "records" : it.url ? "link" : "rosters")}</div>
      <div class="mt-it"><b>${it.file_name ? `<a href="/api/meetings/${ev.id}/items/${it.id}/file">${esc(it.title)}</a>` : it.url ? `<a href="${esc(it.url)}" target="_blank" rel="noopener noreferrer">${esc(it.title)}</a>` : esc(it.title)}</b>
        ${it.file_name && it.file_name !== it.title ? `<span class="small muted">${esc(it.file_name)}</span>` : ""}${it.url && !it.file_name ? `<span class="small muted">${esc(it.url.replace(/^https?:\/\//, "").slice(0, 60))}</span>` : ""}
        ${it.note ? `<span class="agenda small">${esc(it.note)}</span>` : ""}</div>${d.can_edit ? `<button class="link danger" data-di="${it.id}">Remove</button>` : ""}</div>`).join("")}</div>` : `<p class="muted">${d.can_edit ? "Nothing here yet. Add the files, links and directions people need on the day." : "Nothing has been added yet."}</p>`}
    ${d.can_edit ? `<form id="m-add" class="mt-add"><h3>Add something</h3>
      <label>Title<input id="mi-t" maxlength="200" placeholder="e.g. Term 4 budget"></label>
      <label>Link (optional)<input id="mi-u" inputmode="url" maxlength="500" placeholder="https://drive.google.com/…"></label>
      <label>Note or directions (optional)<textarea id="mi-n" rows="3" maxlength="2000" placeholder="e.g. Folder is under Shared drive > Board > 2026"></textarea></label>
      <label>File (optional, up to 15 MB)<input id="mi-f" type="file"></label>
      <div id="mi-err"></div><div><button class="primary">Add</button></div></form>` : ""}`;
  const att = () => `<p class="small muted">${d.can_edit ? "Each standing comm's chair or sec takes their own comm's attendance; you can take any." : "You take attendance for your own standing comm."} For late or absent, pick whether the reason is valid.</p>
    ${d.groups.map((g, i) => `<div class="mgroup" data-g="${i}"><div class="mghead"><h3>${esc(g.dept)}</h3><span class="mtally">${tally(g)}</span><button class="link" data-all="${i}">Mark all present</button></div>
      ${g.members.map(m => `<div class="mrow"><span class="mname">${esc(m.name)}${m.position ? `<span class="small muted"> ${esc(m.position)}</span>` : ""}</span>${attCtl("m", m.id, m.status, "", true)}</div>`).join("")}</div>`).join("")}`;
  el.innerHTML = `<div class="meeting"><a href="#meetings" class="back">Meetings</a>
    <div class="mt-head"><div><h1>${esc(ev.title)}</h1><p class="muted">${when}</p>${aud ? `<p class="small muted">For: ${esc(aud)}</p>` : ""}</div>${d.can_edit && has ? `<a class="btn" href="/api/meetings/${ev.id}/attendance.csv">Download CSV</a>` : ""}</div>
    <div class="tabs"><button data-mt="agenda" class="${MT_TAB === "agenda" ? "on" : ""}">Agenda</button><button data-mt="mat" class="${MT_TAB === "mat" ? "on" : ""}">Materials${d.items.length ? ` <span class="small muted">${d.items.length}</span>` : ""}</button>${has ? `<button data-mt="att" class="${MT_TAB === "att" ? "on" : ""}">Attendance</button>` : ""}</div>
    <div class="mt-body">${MT_TAB === "att" && has ? att() : MT_TAB === "mat" ? mat() : agenda}</div></div>`;
  $$("[data-mt]").forEach(b => b.onclick = () => { MT_TAB = b.dataset.mt; pageMeeting(el, id); });
  $("#m-save") && ($("#m-save").onclick = async () => { try { await api(`/api/meetings/${ev.id}/agenda`, { method: "PUT", json: { agenda: $("#m-ag").value } }); toast("Agenda saved"); } catch (err) { toast(err.message, "bad"); } });
  $("#m-add") && ($("#m-add").onsubmit = async e => { e.preventDefault();
    const fd = new FormData(); fd.append("title", $("#mi-t").value); fd.append("url", $("#mi-u").value); fd.append("note", $("#mi-n").value); const f = $("#mi-f").files[0]; if (f) fd.append("file", f);
    await working($("#m-add .primary"), async () => { try { await api(`/api/meetings/${ev.id}/items`, { method: "POST", body: fd }); toast("Added"); pageMeeting(el, id); } catch (err) { $("#mi-err").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; } }); });
  $$("[data-di]").forEach(b => b.onclick = async () => { if (!confirm("Remove this from the meeting?")) return; try { await api(`/api/meetings/${ev.id}/items/${b.dataset.di}`, { method: "DELETE" }); pageMeeting(el, id); } catch (err) { toast(err.message, "bad"); } });
  if (MT_TAB !== "att" || !has) return;
  const refresh = () => $$(".mgroup").forEach(box => { box.querySelector(".mtally").innerHTML = tally(d.groups[+box.dataset.g]); });
  attBind(el, (_, uid, st) => api(`/api/meetings/${ev.id}/attendance`, { method: "POST", json: { user_id: uid, status: st } }), (_, uid, st) => { state[uid] = st; refresh(); });
  $$("[data-all]").forEach(b => b.onclick = async () => {
    const g = d.groups[+b.dataset.all], todo = g.members.filter(m => attBase(state[m.id]) !== "present");
    try { await Promise.all(todo.map(m => api(`/api/meetings/${ev.id}/attendance`, { method: "POST", json: { user_id: m.id, status: "present" } }))); todo.forEach(m => { m.status = "present"; }); pageMeeting(el, id); }
    catch (err) { toast(err.message, "bad"); }
  });
}

/* ---------------- admin ---------------- */
let AD_TAB = "settings";
let UQ = { q: "", role: "", dept: "", wc: "", st: "active", sort: "name", dir: 1, page: 0, open: null, adding: false };   // the logins table: filters, sort, page
async function pageAdmin(el) {
  const std = !isManager();      // standards: the VWTS side of Admin only
  const tabs = std ? [["settings", "VWTS settings"], ["data", "Name list"]]
    : [["settings", "Settings"], ["data", "Name list & rosters"], ["users", "Roles & logins"], ["content", "Announcements"], ["emails", "Emails"]];
  if (!tabs.some(([k]) => k === AD_TAB)) AD_TAB = "settings";
  el.innerHTML = `<section><h1>Admin</h1><div class="tabs">${tabs.map(([k, t]) => `<button data-t="${k}" class="${k === AD_TAB ? "on" : ""}">${t}</button>`).join("")}</div><div id="ab"></div></section>`;
  $$("[data-t]").forEach(b => b.onclick = () => { AD_TAB = b.dataset.t; render(); });
  const ab = $("#ab");
  if (AD_TAB === "settings") {
    const d = await api("/api/admin/settings"), s = d.settings, o = d.ocr || {};
    ab.innerHTML = `<div class="cols"><form id="sf" class="form stack">
      <h2>VWTS rule</h2>
      <label class="check"><input type="radio" name="rule" value="same" ${s.vwts_rule === "same" ? "checked" : ""}> 3 warnings for the same offence lead to a booking</label>
      <label class="check"><input type="radio" name="rule" value="any" ${s.vwts_rule === "any" ? "checked" : ""}> 3 warnings for any offences lead to a booking</label>
      ${std ? "" : `<h2>Duty roster</h2><fieldset class="rterms"><legend>The loaded roster is used for</legend>${(d.terms || []).map(t => `<label class="check"><input type="checkbox" class="s-rt" value="${esc(t)}" ${(s.roster_term || "").split(",").includes(t) ? "checked" : ""}> ${esc(t)}</label>`).join("")}<span class="hint">Tick every term this roster covers (a roster is often reused). Weeks restart each term and holidays have no week, using the Raffles Institution calendar. Importing a roster ticks the current term. None ticked = any term.</span></fieldset>
      <h2>Teacher IC</h2><label>Name<input id="s-n" value="${esc(s.teacher_ic_name)}"></label><label>Email (bookings and tallies go here)<input id="s-e" type="email" value="${esc(s.teacher_ic_email)}"></label>`}
      <h2>Common phrases</h2><label>One per line<textarea id="s-p" rows="8">${esc(s.phrases || "")}</textarea>
        <span class="hint">Offences and phrases prefects often write. They're suggested in the Offence box, and the slip reader prefers their words when it's unsure.</span></label>
      <div><button class="primary">Save</button></div></form>
      ${std ? `<section><h2>Totals</h2><p class="small">${d.counts.students} students · ${d.counts.warnings} warnings</p></section></div>` : `<section><h2>Slip reader</h2><dl class="kv"><dt>Text engine</dt><dd>${esc(o.engine)}</dd><dt>Character model</dt><dd>${o.char_model ? "trained" : "not trained"}${o.char_report?.accuracy_your_slips != null ? ` · ${Math.round(o.char_report.accuracy_your_slips * 100)}% on your slips` : ""}${o.char_report?.accuracy_emnist_test != null ? ` · ${Math.round(o.char_report.accuracy_emnist_test * 100)}% on EMNIST test` : ""}</dd>
      <dt>Cloud reader</dt><dd>${esc(o.cloud?.label || "off")}</dd><dt>Training data</dt><dd>${o.dataset.fields} fields, ${o.dataset.chars} characters from confirmed slips</dd><dt>Email sending</dt><dd>${o.smtp ? "SMTP on" : "off (emails are only listed here)"}</dd></dl>
      <p class="small muted">Retrain after more slips come in: <span class="mono">python -m backend.ocr.train</span></p>
      <h2>Totals</h2><p class="small">${d.counts.students} students · ${d.counts.warnings} warnings · ${d.counts.bookings} bookings · ${d.counts.users} accounts</p></section></div>`}`;
    $("#sf").onsubmit = async e => { e.preventDefault();
      await working($("#sf .primary"), async () => {
        try { await api("/api/admin/settings", { method: "PUT", json: { vwts_rule: $("input[name=rule]:checked").value, phrases: $("#s-p").value, ...(std ? {} : { teacher_ic_name: $("#s-n").value, teacher_ic_email: $("#s-e").value, roster_term: $$(".s-rt:checked").map(x => x.value).join(",") }) } }); toast("Settings saved"); }
        catch (err) { toast(err.message, "bad"); }
      }); };
  }
  if (AD_TAB === "data") {
    ab.innerHTML = `<div class="cols"><section><h2>Name list</h2><p class="small muted">The VWTS spreadsheet with "Year1 Namelist" to "Year4 Namelist" tabs.</p>
      <input type="file" id="nl" accept=".xlsx"><label class="check"><input type="checkbox" id="nl-w"> Also import the warnings already in the sheet</label><label class="check"><input type="checkbox" id="nl-r"> Hide students who aren't in this file (new year)</label><div id="nlr"></div></section>
      ${std ? "" : `<section><h2>Duty roster</h2><p class="small muted">The term roster spreadsheet. Replaces the current roster.</p><input type="file" id="rr" accept=".xlsx"><div id="rrr"></div></section>`}</div>`;
    const send = async (url, file, extra) => { const fd = new FormData(); fd.append("file", file); Object.entries(extra || {}).forEach(([k, v]) => fd.append(k, v)); return api(url, { method: "POST", body: fd }); };
    $("#nl").onchange = async e => {
      const f = e.target.files[0]; if (!f) return;
      try { const p = (await send("/api/admin/namelist", f)).preview;
        $("#nlr").innerHTML = `<div class="note">Found ${p.students} students and ${p.warnings} warnings in ${esc(p.sheets.join(", "))}.</div><div><button class="primary" id="nlgo">Import</button></div>`;
        $("#nlgo").onclick = async () => { const r = (await send("/api/admin/namelist", f, { confirm: "1", warnings: $("#nl-w").checked ? "1" : "0", replace: $("#nl-r").checked ? "1" : "0" })).imported; $("#nlr").innerHTML = `<div class="note ok">Imported ${r.students} students and ${r.warnings} warnings.</div>`; };
      } catch (err) { $("#nlr").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; }
    };
    $("#rr") && ($("#rr").onchange = async e => {
      const f = e.target.files[0]; if (!f) return;
      try { const r = (await send("/api/admin/roster", f)).imported; $("#rrr").innerHTML = `<div class="note ok">Imported ${r.posts} morning-duty posts, ${r.break} break-duty slots and ${r.ic} weekly ICs.</div>`; }
      catch (err) { $("#rrr").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; }
    });
  }
  if (AD_TAB === "users") {
    const d = await api("/api/admin/users");
    const roles = ROLE_INFO.filter(([r]) => r !== "teacher" || hasPower() || d.users.some(u => u.role === "teacher"));
    const dopts = u => `<option value="">No standing comm</option>` + d.depts.map(x => `<option ${x === u.dept ? "selected" : ""}>${esc(x)}</option>`).join("");
    ab.innerHTML = `<div class="ulayout"><div class="umain"><div class="ubar"><input id="uq" type="search" placeholder="Search name, email or class" aria-label="Search logins" value="${esc(UQ.q)}">
        <select id="ud" aria-label="Standing comm"><option value="">All standing comms</option><option value="-">No standing comm</option>${d.depts.map(x => `<option ${x === UQ.dept ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>
        ${d.wcs.length ? `<select id="uw" aria-label="Working comm"><option value="">All working comms</option><option value="-" ${UQ.wc === "-" ? "selected" : ""}>No working comm</option>${d.wcs.map(x => `<option value="${esc(x.name)}" ${x.name === UQ.wc ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>` : ""}
        <select id="us" aria-label="Status"><option value="active" ${UQ.st === "active" ? "selected" : ""}>Active</option><option value="off" ${UQ.st === "off" ? "selected" : ""}>Deactivated</option><option value="" ${UQ.st === "" ? "selected" : ""}>Everyone</option></select></div>
      <div class="chips" id="uc"></div><div id="ut"></div></div>
      <aside class="uside"><form id="uf" class="form"><div class="full"><h2>Add a login</h2></div><label class="full">Email<input id="u-e" type="email" required></label><label class="full">Full name (as on the roster)<input id="u-n" required></label>
      <label>Role<select id="u-r">${roles.filter(([r]) => hasPower() || r !== "teacher").map(([r, n]) => `<option value="${r}" ${r === "prefect" ? "selected" : ""}>${n}</option>`).join("")}</select></label><label class="u-cr">Class<input id="u-c"></label><label class="u-cr">Reg no.<input id="u-g" inputmode="numeric"></label>
      <label>Standing comm<select id="u-d">${dopts({})}</select></label><label>Position<input id="u-p" placeholder="SC Chair, WC Sec…"></label>
      <div class="full" id="ures"></div><div class="full"><button class="primary">Add login</button></div>
            <div class="full"><h2>Add many at once</h2><p class="small muted">A CSV with the columns <span class="mono">email,name,role</span> and, if you like, <span class="mono">class,reg,dept,position</span>. People who already have a login are skipped.</p><input type="file" id="ui" accept=".csv"><div id="uir"></div></div></form></aside></div>`;
    const showPw = (where, pw) => { where.innerHTML = `<div class="note ok">Temporary password: <b class="mono">${esc(pw)}</b><br><span class="small">Shown only once. Hand it over privately; they must change it at first sign-in.</span></div>`; };
    const fits = u => (!UQ.role || u.role === UQ.role) && (!UQ.dept || (UQ.dept === "-" ? !u.dept : u.dept === UQ.dept)) && (!UQ.wc || (UQ.wc === "-" ? !u.wc : u.wc === UQ.wc)) && (UQ.st === "" || (UQ.st === "active") === !!u.active)
      && (!UQ.q || [u.name, u.email, u.class, u.position].some(x => (x || "").toLowerCase().includes(UQ.q.toLowerCase())));
    const patchUser = async (id, json, say) => { await api("/api/admin/users/" + id, { method: "PATCH", json }); if (say) toast(say); if (id === ME.id) ME = (await api("/api/me")).user; };
    const SORTS = { name: u => u.name, cls: u => (u.class || "~") + String(u.reg || 0).padStart(3, "0"), role: u => u.role, dept: u => u.dept || "~", wc: u => u.wc || "~", pos: u => u.position || "~", st: u => (u.active ? 0 : 1) };
    const drawTable = () => {
      const base = d.users.filter(u => (UQ.st === "" || (UQ.st === "active") === !!u.active) && (!UQ.wc || (UQ.wc === "-" ? !u.wc : u.wc === UQ.wc)) && (!UQ.dept || (UQ.dept === "-" ? !u.dept : u.dept === UQ.dept)) && (!UQ.q || [u.name, u.email, u.class, u.position].some(x => (x || "").toLowerCase().includes(UQ.q.toLowerCase()))));
      $("#uc").innerHTML = [["", "All", base.length], ...ROLE_INFO.filter(([r]) => r !== "teacher" || base.some(u => u.role === "teacher")).map(([r, n]) => [r, n, base.filter(u => u.role === r).length])]
        .map(([r, n, c]) => `<button type="button" class="chip ${UQ.role === r ? "on" : ""}" data-r="${r}">${esc(n)} <span class="muted">${c}</span></button>`).join("");
      const rows = d.users.filter(fits).sort((a, b) => { const x = SORTS[UQ.sort](a), y = SORTS[UQ.sort](b); return (x < y ? -1 : x > y ? 1 : a.name.localeCompare(b.name)) * UQ.dir; });
      const PER = 25, pages = Math.max(1, Math.ceil(rows.length / PER)); UQ.page = Math.min(UQ.page, pages - 1);
      const th = (k, t) => `<th><button type="button" class="sort ${UQ.sort === k ? "on" : ""}" data-sort="${k}">${t}${UQ.sort === k ? (UQ.dir > 0 ? " ▲" : " ▼") : ""}</button></th>`;
      const roleOpts = u => ROLE_INFO.filter(([r]) => hasPower() || r !== "teacher" || u.role === "teacher").map(([r, n]) => `<option value="${r}" ${r === u.role ? "selected" : ""}>${n}</option>`).join("");
      const deptOpts = u => `<option value="">No standing comm</option>` + d.depts.map(x => `<option ${x === u.dept ? "selected" : ""}>${esc(x)}</option>`).join("");
      const line = u => `<tr class="urow ${UQ.open === u.id ? "open" : ""} ${u.active ? "" : "off"}" data-u="${u.id}" tabindex="0"><td><b>${esc(u.name)}</b>${u.admin ? ` <span class="tag">admin</span>` : ""}<br><span class="small muted">${esc(u.email)}</span></td><td>${esc(u.class || "")}${u.reg ? ` <span class="small muted">${u.reg}</span>` : ""}</td><td>${esc(roleName(u.role))}</td><td>${esc(u.dept || "")}</td><td>${esc(u.wc || "")}</td><td>${esc(u.position || "")}</td><td>${u.active ? "" : `<span class="small muted">Deactivated</span>`}</td></tr>`
        + (UQ.open === u.id ? `<tr class="uedit"><td colspan="7"><div class="row wrap"><label>Role<select data-f="role">${roleOpts(u)}</select></label><label>Standing comm<select data-f="dept">${deptOpts(u)}</select></label><label>Working comm<select data-f="wc"><option value="">None</option>${d.wcs.map(x => `<option value="${esc(x.name)}" ${x.name === u.wc ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label><label>Position<input data-f="position" value="${esc(u.position || "")}" maxlength="60"></label></div>
          <div class="row wrap small">${hasPower() && u.role !== "teacher" ? `<button type="button" class="link" data-adm="${u.admin ? 0 : 1}">${u.admin ? "Remove admin" : "Make admin"}</button>` : ""}<button type="button" class="link" data-reset="1">Reset password</button>${u.id !== ME.id ? `<button type="button" class="link ${u.active ? "danger" : ""}" data-act="${u.active ? 0 : 1}">${u.active ? "Deactivate" : "Reactivate"}</button>` : ""}<span id="upw"></span></div></td></tr>` : "");
      $("#ut").innerHTML = `<div class="small muted ucount">${rows.length} of ${d.users.length} logins</div><div class="tablewrap"><table class="utable"><thead><tr>${th("name", "Name")}${th("cls", "Class")}${th("role", "Role")}${th("dept", "Standing comm")}${th("wc", "Working comm")}${th("pos", "Position")}${th("st", "Status")}</tr></thead><tbody>${rows.slice(UQ.page * PER, UQ.page * PER + PER).map(line).join("") || `<tr><td colspan="7" class="muted">Nobody matches.</td></tr>`}</tbody></table></div>
        ${pages > 1 ? `<div class="row between upager"><button type="button" data-pg="-1" ${UQ.page ? "" : "disabled"}>← Previous</button><span class="small muted">Page ${UQ.page + 1} of ${pages}</span><button type="button" data-pg="1" ${UQ.page < pages - 1 ? "" : "disabled"}>Next →</button></div>` : ""}`;
      $$("#uc [data-r]").forEach(b => b.onclick = () => { UQ.role = b.dataset.r; UQ.page = 0; drawTable(); });
      $$("#ut [data-sort]").forEach(b => b.onclick = () => { UQ.dir = UQ.sort === b.dataset.sort ? -UQ.dir : 1; UQ.sort = b.dataset.sort; drawTable(); });
      $$("#ut [data-pg]").forEach(b => b.onclick = () => { UQ.page += +b.dataset.pg; drawTable(); });
      const toggle = tr => { UQ.open = UQ.open === tr.dataset.u ? null : tr.dataset.u; drawTable(); };
      $$("#ut .urow").forEach(tr => { tr.onclick = () => toggle(tr); tr.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(tr); } }; });
      const u = d.users.find(x => x.id === UQ.open); if (!u) return;
      const row = $("#ut .uedit");
      $$("[data-f]", row).forEach(el => el.onchange = async () => {
        const f = el.dataset.f, v = el.value;
        try { await patchUser(u.id, { [f]: v }, f === "role" ? "Role changed" : f === "dept" ? "Standing comm changed" : "Saved"); u[f] = v || null; drawTable(); }
        catch (err) { toast(err.message, "bad"); drawTable(); }
      });
      $("[data-adm]", row) && ($("[data-adm]", row).onclick = async e => { try { const on = e.target.dataset.adm === "1"; await patchUser(u.id, { admin: on }, on ? "Now an admin" : "Admin removed"); u.admin = on; drawTable(); } catch (err) { toast(err.message, "bad"); } });
      $("[data-act]", row) && ($("[data-act]", row).onclick = async e => { try { const on = e.target.dataset.act === "1"; await patchUser(u.id, { active: on }); u.active = on ? 1 : 0; drawTable(); } catch (err) { toast(err.message, "bad"); } });
      $("[data-reset]", row).onclick = async () => { try { const r = await api("/api/admin/users/" + u.id, { method: "PATCH", json: { reset_password: true } }); showPw($("#upw"), r.temporary_password); } catch (err) { toast(err.message, "bad"); } };
    };
    $("#uq").oninput = e => { UQ.q = e.target.value; UQ.page = 0; drawTable(); };
    $("#ud").onchange = e => { UQ.dept = e.target.value; UQ.page = 0; drawTable(); };
    $("#uw") && ($("#uw").onchange = e => { UQ.wc = e.target.value; UQ.page = 0; drawTable(); });
    $("#us").onchange = e => { UQ.st = e.target.value; UQ.page = 0; drawTable(); };
    drawTable();
    const crToggle = () => $$(".u-cr", ab).forEach(l => { l.hidden = $("#u-r").value === "teacher"; });
    $("#u-r").onchange = crToggle; crToggle();
    $("#uf").onsubmit = async e => { e.preventDefault(); try { const r = await api("/api/admin/users", { method: "POST", json: { email: $("#u-e").value, name: $("#u-n").value, role: $("#u-r").value, class: $("#u-c").value, reg: $("#u-g").value, dept: $("#u-d").value, position: $("#u-p").value } }); showPw($("#ures"), r.temporary_password); $("#uf").reset(); } catch (err) { $("#ures").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; } };
    $("#ui").onchange = async e => {
      const f = e.target.files[0]; if (!f) return;
      const fd = new FormData(); fd.append("file", f);
      try { const r = await api("/api/admin/users/import", { method: "POST", body: fd });
        const csvText = "email,name,temporary_password\n" + r.created.map(c => [c.email, `"${c.name.replace(/"/g, '""')}"`, c.temporary_password].join(",")).join("\n");
        $("#uir").innerHTML = `<div class="note ok">Created ${r.created.length} login${r.created.length === 1 ? "" : "s"}${r.skipped.length ? `, skipped ${r.skipped.length}` : ""}.<br><span class="small">Temporary passwords are shown only now. Download them and hand them out privately.</span></div>
          ${r.created.length ? `<div><button type="button" class="primary" id="uidl">Download passwords (CSV)</button></div>` : ""}
          ${r.skipped.length ? `<details><summary class="small">Skipped</summary><div class="small">${r.skipped.map(x => `${esc(x.email || "(no email)")}: ${esc(x.why)}`).join("<br>")}</div></details>` : ""}`;
        $("#uidl") && ($("#uidl").onclick = () => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csvText], { type: "text/csv" })); a.download = "new-passwords.csv"; a.click(); });
      } catch (err) { $("#uir").innerHTML = `<div class="note bad">${esc(err.message)}</div>`; }
      e.target.value = "";
    };
  }
  if (AD_TAB === "content") {
    const d = await api("/api/news");
    ab.innerHTML = `<div class="cols"><div class="stack"><h2>New announcement</h2>${newsForm()}
      <div class="list">${d.news.map(n => `<div><span>${esc(n.title)}${newsTag(n)} <span class="small muted">${fmtD(n.date)}</span></span>${n.can_delete ? `<button type="button" class="link danger" data-del="news/${n.id}">Delete</button>` : ""}</div>`).join("")}</div></div>
      <section><h2>Events</h2><p class="muted">Board events are added and removed on the <a href="#calendar">Calendar</a>: tap a day, or use Add event.</p></section></div>`;
    wireNewsForm(ab, () => render());
    $$("[data-del]").forEach(b => b.onclick = async () => { await api("/api/admin/" + b.dataset.del, { method: "DELETE" }); render(); });
  }
  if (AD_TAB === "emails") {
    const d = await api("/api/admin/outbox");
    ab.innerHTML = `<div class="row between"><p class="muted">Every email the site sends. Without SMTP set up, they are only listed here.</p><button id="tally">Send weekly tally now</button></div>
      ${d.emails.length ? `<div class="list block">${d.emails.map(m => `<details><summary><b>${esc(m.subject)}</b> <span class="small muted">to ${esc(m.to_addr)} · ${esc(m.created_at.replace("T", " ").slice(0, 16))} · ${m.sent ? "sent" : m.error ? "failed" : "not sent"}</span></summary><pre class="small pre-wrap">${esc(m.body)}</pre>${m.error ? `<p class="small danger">${esc(m.error)}</p>` : ""}</details>`).join("")}</div>` : `<p class="muted">No emails yet.</p>`}`;
    $("#tally").onclick = async () => { await api("/api/admin/tally", { method: "POST" }); toast("Tally created"); render(); };
  }
}
