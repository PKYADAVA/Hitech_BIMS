/* Ready Bird Lifting — the one-page transaction.
 *
 * Everything on the page is saved through the same API the phone uses
 * (/api/v1/broiler/lifting-challans/), so the rules for totals, stock, posting and reopening live
 * in one place on the server. This file only holds the working state and draws it.
 *
 * Weights are kept in grams (whole numbers) and printed back as kg with three decimals, so a long
 * list of weighments adds up exactly.
 */
(function () {
  "use strict";
  const CFG = window.RBL_CFG;
  const $ = (id) => document.getElementById(id);
  const STANDARD_ROWS = 60;
  const PAGE_SIZE = 10;
  const OTHER = "__other__";

  /* ------------------------------------------------------------------ helpers */
  const uuid = () => (crypto.randomUUID ? crypto.randomUUID()
    : "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
      const r = (Math.random() * 16) | 0; return (c === "x" ? r : (r & 3) | 8).toString(16); }));
  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => (v === "" || v == null ? 0 : Number(v) || 0);
  const fmtInt = (n) => Number(n || 0).toLocaleString("en-IN");

  /** "34.250" / "34,25" -> grams, or null when it is not a positive weight with at most 3 decimals. */
  function toGrams(text) {
    const t = String(text == null ? "" : text).trim().replace(",", ".");
    if (!/^\d+(\.\d{1,3})?$/.test(t)) return null;
    const [w, f = ""] = t.split(".");
    const g = Number(w) * 1000 + Number((f + "000").slice(0, 3));
    return g > 0 ? g : null;
  }
  const kg3 = (g) => { const s = String(Math.round(g)).padStart(4, "0"); return s.slice(0, -3) + "." + s.slice(-3); };
  const parseBirds = (v) => { const t = String(v == null ? "" : v).trim(); return /^\d+$/.test(t) && Number(t) > 0 ? Number(t) : null; };
  const validRow = (r) => parseBirds(r.birds) !== null && toGrams(r.weight) !== null;
  const nowIso = () => new Date().toISOString();
  const localInput = (iso) => {                      // ISO -> value for <input type=datetime-local>
    if (!iso) return "";
    const d = new Date(iso); if (isNaN(d)) return "";
    const p = (n) => String(n).padStart(2, "0");
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + "T" + p(d.getHours()) + ":" + p(d.getMinutes());
  };
  const fromLocalInput = (v) => (v ? new Date(v).toISOString() : null);
  const fmtTime = (iso) => { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? "" :
    d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" }); };

  function errText(j) {
    if (!j) return "Something went wrong.";
    const f = j.fields || (j.error && j.error.fields) || {};
    if (f.detail) return [].concat(f.detail).join(" ");
    const parts = [];
    Object.keys(f).forEach((k) => parts.push((k === "non_field_errors" ? "" : k.replace(/_/g, " ") + ": ") + [].concat(f[k]).join(" ")));
    if (parts.length) return parts.join(" · ");
    return j.message || (j.error && j.error.message) || j.detail || "Something went wrong.";
  }
  async function api(method, url, body, isForm) {
    const opt = { method, credentials: "same-origin", headers: { "X-CSRFToken": CFG.csrf, "Accept": "application/json" } };
    if (body !== undefined) {
      if (isForm) opt.body = body;
      else { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    }
    let res;
    try { res = await fetch(url, opt); }
    catch (e) { const err = new Error("No connection to the server. Your entries are kept on this computer."); err.offline = true; throw err; }
    let j = null;
    try { j = await res.json(); } catch (e) { /* no body */ }
    if (!res.ok) { const err = new Error(errText(j)); err.status = res.status; throw err; }
    return j && j.data !== undefined ? j.data : j;
  }

  /* -------------------------------------------------------------------- state */
  const S = {
    id: CFG.challanId, uuid: uuid(), status: "draft", challanNo: "",
    date: CFG.today, farm: "", batch: "", shed: "", customer: "",
    vehicle: "", driver: "", supervisor: "", supervisorOther: "",
    liftStart: "", liftEnd: "", vehicleOut: "", remarks: "",
    rows: [], synced: [], newBirds: "", stock: null,
    sig: { farmer: null, buyer: null, supervisor: null }, paper: [],
    checklist: {}, files: [], history: [], birdSale: null, birdsBefore: null, birdsAfter: null, prefill: null,
  };
  const M = CFG.masters;
  const farmOf = (id) => M.farms.find((f) => String(f.id) === String(id));
  const custOf = (id) => M.customers.find((c) => String(c.id) === String(id));
  let view = { paged: false, page: 1, find: "" };
  let dirtyHeader = false, saving = false, again = false, timer = null, offline = false;
  const isLocked = () => S.status === "posted" || S.status === "cancelled" || (!CFG.can.add && !CFG.can.edit);

  /* ----------------------------------------------------------- local safety copy */
  const KEY = () => "rbl:" + (S.id || "new");
  function stash() {
    try { localStorage.setItem(KEY(), JSON.stringify({ at: Date.now(), uuid: S.uuid,
      live: { birds: $("lv-birds") ? $("lv-birds").value : "", weight: $("lv-weight") ? $("lv-weight").value : "" }, S: {
      branch: S.branch, newBirds: S.newBirds,
      date: S.date, farm: S.farm, batch: S.batch, shed: S.shed, customer: S.customer, vehicle: S.vehicle, driver: S.driver,
      supervisor: S.supervisor, supervisorOther: S.supervisorOther, liftStart: S.liftStart, liftEnd: S.liftEnd,
      vehicleOut: S.vehicleOut, remarks: S.remarks, rows: S.rows, synced: S.synced, sig: S.sig, paper: S.paper } })); } catch (e) { /* full */ }
  }
  function unstash() {
    try { const j = JSON.parse(localStorage.getItem(KEY()) || "null"); return j; } catch (e) { return null; }
  }
  const unstashClear = () => { try { localStorage.removeItem(KEY()); } catch (e) { /* ignore */ } };
  const hasWork = () => !!(S.farm || S.customer || S.vehicle || S.driver || S.rows.length);
  const unsaved = () => dirtyHeader || saving || /Unsaved|Offline|to start saving/.test($("b-state").textContent);
  const STASH_MAX_AGE = 24 * 3600 * 1000;       // a safety copy older than a day is somebody else's abandoned page

  /* ---------------------------------------------------------------- status/alerts */
  const STATUS = { draft: "Draft", in_progress: "In Progress", pending_confirmation: "In Progress", posted: "Posted", cancelled: "Cancelled" };
  function alertBox(text) {
    const a = $("rbl-alert");
    if (!text) { a.style.display = "none"; a.textContent = ""; return; }
    a.textContent = text; a.style.display = "block"; a.scrollIntoView({ block: "nearest" });
  }
  function barState(text, tone) {
    const el = $("b-state"); el.textContent = text || "";
    el.style.color = tone === "bad" ? "#b91c1c" : tone === "ok" ? "#166534" : "#4b5563";
  }

  /* ------------------------------------------------------------------- header UI */
  function fillSelect(sel, items, placeholder, current) {
    sel.innerHTML = '<option value="">' + esc(placeholder) + "</option>" +
      items.map((i) => '<option value="' + esc(i.id) + '">' + esc(i.label) + "</option>").join("");
    sel.value = current == null ? "" : String(current);
    syncSelect2(sel);
  }
  function syncSelect2(sel) { if (window.jQuery) window.jQuery(sel).trigger("change.select2"); }
  function setVal(id, v) { const el = $(id); el.value = v == null ? "" : v; if (el.tagName === "SELECT") syncSelect2(el); }

  function renderMasters() {
    if (!S.branch && S.farm) { const f0 = farmOf(S.farm); if (f0) S.branch = String(f0.branch || ""); }
    if (!S.branch && (M.branches || []).length === 1) S.branch = String(M.branches[0].id);
    fillSelect($("f-branch"), (M.branches || []).map((b) => ({ id: b.id, label: b.name })), "Select branch", S.branch);
    renderFarms();
    fillSelect($("f-customer"), M.customers.map((c) => ({ id: c.id, label: c.name + (c.code ? " (" + c.code + ")" : "") })), "Select buyer", S.customer);
    const sup = M.employees.map((e) => ({ id: e.id, label: e.name })).concat([{ id: OTHER, label: "Other — type a name" }]);
    fillSelect($("f-supervisor"), sup, "Select supervisor", S.supervisor);
  }
  /* Branch comes first: the farm list holds only the farms linked to the chosen branch. */
  function renderFarms() {
    const list = S.branch ? M.farms.filter((f) => String(f.branch) === String(S.branch)) : [];
    fillSelect($("f-farm"), list.map((f) => ({ id: f.id, label: f.name + (f.code ? " (" + f.code + ")" : "") })),
      S.branch ? "Select farm" : "Select branch first", S.farm);
  }
  function renderHeader() {
    $("f-date").value = S.date;
    $("h-no").textContent = S.challanNo || "Auto on first save";
    const st = $("h-status"); st.textContent = STATUS[S.status] || S.status; st.className = "rbl-badge " + S.status;
    $("crumb-leaf").textContent = S.challanNo ? S.challanNo : "New Lifting";
    const farm = farmOf(S.farm);
    if (farm && String(farm.branch || "") !== String(S.branch || "")) S.branch = String(farm.branch || "");
    $("f-farmer").value = farm ? farm.farmer_name : "";
    $("f-farmer-code").value = farm ? farm.farmer_code : "";
    const cust = custOf(S.customer); $("f-customer-code").value = cust ? cust.code : "";
    setVal("f-branch", S.branch); renderFarms();
    setVal("f-farm", S.farm); setVal("f-customer", S.customer);
    setVal("f-vehicle", S.vehicle); setVal("f-driver", S.driver);
    setVal("f-supervisor", S.supervisor); setVal("f-supervisor-other", S.supervisorOther);
    $("f-supervisor-other-wrap").classList.toggle("d-none", S.supervisor !== OTHER);
    setVal("f-start", localInput(S.liftStart)); setVal("f-end", localInput(S.liftEnd)); setVal("f-out", localInput(S.vehicleOut));
    setVal("f-remarks", S.remarks);
    renderBatches();
  }
  let batchOptions = [];
  function renderBatches() {
    const items = batchOptions.map((b) => ({ id: b.id, label: b.name }));
    if (S.batch && !items.some((i) => String(i.id) === String(S.batch))) items.unshift({ id: S.batch, label: S.batchName || "Batch " + S.batch });
    fillSelect($("f-batch"), items, S.farm ? "Select batch" : "Select farm first", S.batch);
  }

  /* ------------------------------------------------------------------- the grid */
  const entryTotal = () => S.rows.filter(validRow).length;
  function totals() {
    let birds = 0, grams = 0, n = 0;
    S.rows.forEach((r) => { if (validRow(r)) { birds += parseBirds(r.birds); grams += toGrams(r.weight); n += 1; } });
    return { n, birds, grams, avg: birds ? grams / birds : 0 };
  }
  function visibleRange() {
    const total = Math.max(STANDARD_ROWS, S.rows.length + 1);
    if (!view.paged) return { from: 0, to: total, total };
    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    view.page = Math.min(Math.max(1, view.page), pages);
    return { from: (view.page - 1) * PAGE_SIZE, to: Math.min(total, view.page * PAGE_SIZE), total, pages };
  }
  function rowHtml(i) {
    const locked = isLocked();
    const r = S.rows[i];
    if (r) {
      const bad = !validRow(r) && (r.birds !== "" || r.weight !== "");
      return '<tr data-i="' + i + '" class="' + (String(i + 1) === view.find ? "hit" : "") + '">' +
        '<td class="sl">' + (i + 1) + "</td>" +
        '<td class="num"><input data-f="birds" inputmode="numeric" value="' + esc(r.birds) + '"' + (locked ? " disabled" : "") +
        (bad && parseBirds(r.birds) === null ? ' class="bad"' : "") + "></td>" +
        '<td class="num"><input data-f="weight" inputmode="decimal" value="' + esc(r.weight) + '"' + (locked ? " disabled" : "") +
        (bad && toGrams(r.weight) === null ? ' class="bad"' : "") + "></td>" +
        '<td><span class="src ' + (r.source === "scale" ? "scale" : "manual") + '">' + (r.source === "scale" ? "Bluetooth" : "Manual") + "</span></td>" +
        '<td class="text-muted">' + esc(fmtTime(r.at)) + "</td>" +
        '<td class="text-nowrap act">' + (locked ? "" :
          '<button type="button" class="btn btn-sm btn-link text-primary p-0 me-2" data-edit="' + i + '" title="Edit row"><i class="fas fa-pen"></i></button>' +
          '<button type="button" class="btn btn-sm btn-link text-danger p-0" data-del="' + i + '" title="Delete row"><i class="fas fa-trash"></i></button>') + "</td></tr>";
    }
    if (i === S.rows.length) {                       // the row being typed into
      return '<tr class="new" data-new="1"><td class="sl">' + (i + 1) + "</td>" +
        '<td class="num"><input data-n="birds" inputmode="numeric" placeholder="Birds" value="' + esc(S.newBirds) + '"' + (locked ? " disabled" : "") + "></td>" +
        '<td class="num"><input data-n="weight" inputmode="decimal" placeholder="0.000"' + (locked ? " disabled" : "") + "></td>" +
        '<td><span class="src manual">Manual</span></td><td class="text-muted">auto</td><td></td></tr>';
    }
    return '<tr class="ghost"><td class="sl">' + (i + 1) + '</td><td class="text-end">—</td><td class="text-end">—</td><td></td><td></td><td></td></tr>';
  }
  function renderGrid(keepFocus) {
    const { from, to, total, pages } = visibleRange();
    const active = document.activeElement;
    const focus = keepFocus && active && active.closest("#g-body") ? {
      i: active.closest("tr").dataset.i, n: active.closest("tr").dataset.new, f: active.dataset.f || active.dataset.n, pos: active.selectionStart } : null;
    let html = "";
    for (let i = from; i < to; i += 1) html += rowHtml(i);
    $("g-body").innerHTML = html;
    $("g-wrap").classList.toggle("paged", view.paged);
    $("g-count").textContent = "Entries " + entryTotal() + " / " + Math.max(STANDARD_ROWS, S.rows.length);
    $("g-mode-page").classList.toggle("active", view.paged); $("g-mode-all").classList.toggle("active", !view.paged);
    const pg = $("g-pager");
    if (view.paged) {
      let b = '<button class="btn btn-sm btn-outline-secondary" data-pg="prev">‹</button> ';
      const start = Math.max(1, view.page - 2), end = Math.min(pages, start + 4);
      for (let p = start; p <= end; p += 1) b += '<button class="btn btn-sm ' + (p === view.page ? "btn-rbl" : "btn-outline-secondary") + '" data-pg="' + p + '">' + p + "</button> ";
      b += '<button class="btn btn-sm btn-outline-secondary" data-pg="next">›</button> <span class="text-muted ms-2">of ' + pages + " pages</span>";
      pg.innerHTML = b;
    } else pg.innerHTML = '<span class="text-muted">' + total + " rows</span>";
    if (focus) {
      const sel = focus.n ? 'tr[data-new] input[data-n="' + focus.f + '"]' : 'tr[data-i="' + focus.i + '"] input[data-f="' + focus.f + '"]';
      const el = $("g-body").querySelector(sel);
      if (el) { el.focus(); try { el.setSelectionRange(focus.pos, focus.pos); } catch (e) { /* number-ish */ } }
    }
  }

  function renderSummary() {
    const t = totals();
    $("sm-n").textContent = t.n; $("sm-birds").textContent = fmtInt(t.birds);
    $("sm-weight").textContent = kg3(t.grams); $("sm-avg").textContent = t.birds ? kg3(t.avg) : "0.000";
    $("st-lift").textContent = fmtInt(t.birds);
    // The grid's own Total row covers every row, not just the page on show.
    $("gt-birds").textContent = fmtInt(t.birds); $("gt-weight").textContent = kg3(t.grams);
    $("gh-birds").textContent = fmtInt(t.birds); $("gh-weight").textContent = kg3(t.grams); $("gh-avg").textContent = t.birds ? kg3(t.avg) : "0.000";
    $("gt-note").textContent = t.n + (t.n === 1 ? " entry" : " entries") + " \u00b7 average " + (t.birds ? kg3(t.avg) : "0.000") + " Kg per bird";
    renderStock();
    $("g-count").textContent = "Entries " + t.n + " / " + Math.max(STANDARD_ROWS, S.rows.length);
  }
  function renderStock() {
    const t = totals();
    const posted = S.status === "posted";
    let avail = null, after = null;
    if (posted && S.birdsBefore != null) { avail = S.birdsBefore; after = S.birdsAfter; }
    else if (S.stock) { avail = S.stock.available_birds; after = avail - t.birds; }
    $("st-avail").textContent = avail == null ? "—" : fmtInt(avail);
    $("ss-avail").textContent = avail == null ? "—" : fmtInt(avail);
    $("st-close").textContent = after == null ? "—" : fmtInt(after);
    $("st-l1").textContent = posted ? "Birds in batch when posted" : "Available birds (before lifting)";
    $("st-close-row").classList.toggle("neg", after != null && after < 0);
    $("st-note").textContent = posted ? "Posted: these birds have left the batch."
      : (after != null && after < 0 ? "More birds than the batch holds — this cannot be posted." : "Nothing leaves the batch until the challan is posted.");
    const feed = S.stock && S.stock.feed ? S.stock.feed.reduce((a, f) => a + Number(f.balance || 0), 0) : null;
    const feedTxt = feed == null ? "—" : feed.toLocaleString("en-IN", { maximumFractionDigits: 2 }) + " Kg";
    $("st-feed").textContent = feedTxt; $("ss-feed").textContent = feedTxt;
    $("ss-age").textContent = S.stock && S.stock.age_days != null ? S.stock.age_days + (S.stock.age_days === 1 ? " day" : " days") : "—";
  }

  /* --------------------------------------------------------------- lock / buttons */
  function applyLock() {
    const locked = isLocked();
    document.querySelectorAll("#rbl [data-rbl], #f-date").forEach((el) => {
      el.disabled = locked;
      if (el.tagName === "SELECT") syncSelect2(el);
    });
    ["lv-birds", "lv-weight", "lv-accept", "lv-manual", "g-add", "lv-preset"].forEach((id) => { $(id).disabled = locked; });
    document.querySelectorAll(".sig-clear, .sig-paper").forEach((el) => { el.disabled = locked; });
    $("f-files").disabled = locked || !CFG.can.upload || !S.id;
    $("b-draft").disabled = locked;
    $("b-post").disabled = locked;
    $("b-post").classList.toggle("d-none", S.status === "posted" || S.status === "cancelled");
    $("b-draft").classList.toggle("d-none", S.status === "posted" || S.status === "cancelled");
    const posted = S.status === "posted";
    $("b-reopen").classList.toggle("d-none", !(posted && CFG.can.edit && !S.birdSale));
    $("b-cancel").classList.toggle("d-none", !(S.id && CFG.can.edit && S.status !== "posted" && S.status !== "cancelled"));
    const sale = $("b-sale");
    sale.disabled = !(posted && CFG.can.sale && !S.birdSale);
    sale.title = !posted ? "Post the challan first" : S.birdSale ? "Already invoiced" : !CFG.can.sale ? "You may not raise Bird Sales" : "";
    sale.innerHTML = S.birdSale ? '<i class="fas fa-file-invoice me-1"></i>Invoiced: ' + esc(S.birdSale) : '<i class="fas fa-file-invoice me-1"></i>Create Bird Sale';
    $("b-print").disabled = false;
  }
  function renderAll() { renderHeader(); renderGrid(); renderSummary(); renderSignatures(); renderFiles(); renderHistory(); applyLock(); }

  /* ---------------------------------------------------------------- persistence */
  function headerMissing() {
    if (!S.farm) return "Choose the farm";
    if (!S.customer) return "Choose the buyer";
    return "";
  }
  function headerBody() {
    return {
      date: S.date, farm: S.farm, batch: S.batch || null, shed: S.shed || null, sale_type: "customer", customer: S.customer || null,
      vehicle: S.vehicle.trim(), driver: S.driver.trim(),
      lifting_supervisor: S.supervisor && S.supervisor !== OTHER ? S.supervisor : null,
      lifting_supervisor_other: S.supervisor === OTHER ? S.supervisorOther.trim() : "",
      lift_start: S.liftStart || null, lift_end: S.liftEnd || null, vehicle_out: S.vehicleOut || null,
      remarks: S.remarks, paper_signatures: S.paper,
    };
  }
  function adopt(c) {
    S.id = c.id; S.challanNo = c.challan_no || ""; S.status = c.status; S.birdSale = c.bird_sale_no || (c.bird_sale ? "Bird Sale" : null);
    S.birdsBefore = c.birds_before; S.birdsAfter = c.birds_after;
    if (c.history) S.history = c.history;
    if (c.files) S.files = c.files;
  }

  async function persist() {
    if (isLocked()) return true;
    if (saving) { again = true; return false; }
    const missing = headerMissing();
    if (missing) { barState(missing + " to start saving. Your entries are kept on this computer.", "warn"); return false; }
    saving = true; barState("Saving…");
    try {
      if (!S.id) {
        const c = await api("POST", CFG.urls.api, Object.assign({ client_uuid: S.uuid }, headerBody()));
        const old = KEY(); adopt(c); try { localStorage.removeItem(old); } catch (e) { /* ignore */ }
        history.replaceState(null, "", CFG.urls.detail.replace(/0\/$/, S.id + "/"));
        dirtyHeader = false; renderHeader(); applyLock();
      } else if (dirtyHeader) {
        const c = await api("PATCH", CFG.urls.api + S.id + "/", headerBody());
        adopt(c); dirtyHeader = false; renderHeader(); applyLock();
      }
      await syncRows();
      await saveSignatures();
      offline = false; unstashClear(); $("rbl-restored").classList.add("d-none");
      barState("All changes saved " + new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }), "ok");
      alertBox("");
      return true;
    } catch (e) {
      if (e.offline) { offline = true; barState("Offline — your entries are kept on this computer and will save when the connection returns.", "bad"); }
      else { barState("Not saved", "bad"); alertBox(e.message); }
      return false;
    } finally {
      saving = false;
      if (again) { again = false; schedule(300); }
    }
  }
  async function syncRows() {
    if (!S.id) return;
    const rows = S.rows.filter(validRow);
    const payload = rows.map((r, i) => ({ client_uuid: r.uuid, serial: i + 1, birds: parseBirds(r.birds), weight: kg3(toGrams(r.weight)),
      source: r.source || "manual", device_id: r.device || "", captured_at: r.at || nowIso() }));
    const done = await api("POST", CFG.urls.api + S.id + "/sync-weighments/", { replace: true, known_uuids: S.synced, weighments: payload });
    const failed = new Set((done.conflicts || []).map((c) => c.client_uuid));
    S.synced = rows.map((r) => r.uuid).filter((u) => !failed.has(u));
    if (done.status) S.status = done.status;
    if ((done.conflicts || []).some((c) => c.errors === "Added from another device; kept.")) {
      alertBox("Rows were added to this challan from another device. They are kept — reload the page to see them.");
    } else if ((done.conflicts || []).length) {
      alertBox("Some rows could not be saved: " + done.conflicts.map((c) => "#" + c.serial + " " + (typeof c.errors === "string" ? c.errors : JSON.stringify(c.errors))).join("; "));
    }
    const h = $("h-status"); h.textContent = STATUS[S.status] || S.status; h.className = "rbl-badge " + S.status;
  }
  function schedule(ms) { clearTimeout(timer); timer = setTimeout(persist, ms == null ? 900 : ms); }
  function changed(headerToo) {
    if (headerToo) dirtyHeader = true;
    stash(); renderSummary(); barState("Unsaved changes…"); schedule();
  }

  /* ---------------------------------------------------------------- row actions */
  /* A preset number of birds per weighment (crate): every new row starts with it, and changing
     one row's count does not carry on to the next. Kept on this computer; blank means each new row
     keeps the birds of the row above. */
  const PRESET_KEY = "rbl:preset";
  function preset() { try { return localStorage.getItem(PRESET_KEY) || ""; } catch (e) { return ""; } }
  function applyPreset() {
    const p = preset();
    S.newBirds = p || (S.rows.length ? S.rows[S.rows.length - 1].birds : "");
    $("lv-birds").value = S.newBirds; renderGrid();
  }
  function commitNew(source, device) {
    const birds = parseBirds($("lv-birds").value || S.newBirds), g = toGrams($("lv-weight").value);
    return addEntry(birds, g, source, device);
  }
  function addEntry(birds, grams, source, device, fromGrid) {
    if (isLocked()) return false;
    if (birds === null) { alertBox("Enter the number of birds."); focusLive("lv-birds"); return false; }
    if (grams === null) { alertBox("Enter a weight above zero, with up to three decimals."); focusLive("lv-weight"); return false; }
    alertBox("");
    S.rows.push({ uuid: uuid(), birds: String(birds), weight: kg3(grams), source: source || "manual", device: device || "", at: nowIso() });
    if (!S.liftStart) { S.liftStart = nowIso(); setVal("f-start", localInput(S.liftStart)); dirtyHeader = true; }
    S.newBirds = preset() || String(birds);           // the preset, else keep the row above
    $("lv-birds").value = S.newBirds; $("lv-weight").value = "";
    if (view.paged) view.page = Math.ceil((S.rows.length + 1) / PAGE_SIZE);
    renderGrid(); changed(false);
    if (fromGrid) { const n = $("g-body").querySelector('tr.new input[data-n="weight"]'); if (n) n.focus(); } else focusLive("lv-weight");
    scrollToNew();
    return true;
  }
  function focusLive(id) { const el = $(id); if (el) { el.focus({ preventScroll: true }); if (el.select) el.select(); } }
  /* Bring the last filled row (and the empty one after it) into view inside the grid's own scroll box,
     without moving the rest of the page. */
  function scrollToNew() {
    if (view.paged) return;
    const wrap = $("g-wrap"), filled = $("g-body").querySelectorAll("tr[data-i]");
    const r = $("g-body").querySelector("tr.new") || filled[filled.length - 1];
    if (!r) return;
    const w = wrap.getBoundingClientRect(), b = r.getBoundingClientRect();
    const head = wrap.querySelector("thead") ? wrap.querySelector("thead").getBoundingClientRect().height : 0;
    const foot = wrap.querySelector("tfoot") ? wrap.querySelector("tfoot").getBoundingClientRect().height : 0;
    const below = b.bottom - (w.bottom - foot) + 6, above = (w.top + head) - b.top + 6;
    if (below > 0) wrap.scrollTop += below; else if (above > 0) wrap.scrollTop -= above;
  }

  function bindGrid() {
    const body = $("g-body");
    body.addEventListener("input", (e) => {
      const el = e.target; const tr = el.closest("tr");
      if (el.dataset.n) { if (el.dataset.n === "birds") { S.newBirds = el.value; $("lv-birds").value = el.value; } return; }
      const i = Number(tr.dataset.i), f = el.dataset.f;
      S.rows[i][f] = el.value;
      const ok = f === "birds" ? parseBirds(el.value) !== null : toGrams(el.value) !== null;
      el.classList.toggle("bad", !ok && el.value !== "");
      if (S.rows[i].source === "scale") S.rows[i].source = "manual";   // a hand-corrected figure is no longer the scale's
      changed(false);
    });
    body.addEventListener("keydown", (e) => {
      const el = e.target; if (el.tagName !== "INPUT") return;
      const tr = el.closest("tr"); const isNew = !!tr.dataset.new;
      const field = el.dataset.f || el.dataset.n;
      if (e.key === "Enter") {
        e.preventDefault();
        if (isNew) {
          if (field === "birds") { body.querySelector('tr.new input[data-n="weight"]').focus(); return; }
          const birds = parseBirds(S.newBirds), g = toGrams(el.value);
          addEntry(birds, g, "manual", "", true);
          return;
        }
        const next = tr.nextElementSibling;
        if (field === "birds") tr.querySelector('input[data-f="weight"]').focus();
        else if (next) { const n = next.querySelector(next.dataset.new ? 'input[data-n="birds"]' : 'input[data-f="birds"]'); if (n) n.focus(); }
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        const sib = e.key === "ArrowDown" ? tr.nextElementSibling : tr.previousElementSibling;
        if (sib) { const n = sib.querySelector("input"); if (n) { e.preventDefault(); const same = sib.querySelector('input[data-f="' + field + '"], input[data-n="' + field + '"]'); (same || n).focus(); } }
      }
    });
    body.addEventListener("click", (e) => {
      const d = e.target.closest("[data-del]"); if (!d) return;
      const i = Number(d.dataset.del);
      if (!window.confirm("Delete entry " + (i + 1) + "? The rows after it move up one.")) return;
      S.rows.splice(i, 1); renderGrid(); changed(false);
    });
    body.addEventListener("click", (e) => {           // the pen: go to that row and edit it
      const b = e.target.closest("[data-edit]"); if (!b) return;
      const inp = body.querySelector('tr[data-i="' + b.dataset.edit + '"] input[data-f="birds"]');
      if (inp) { inp.focus({ preventScroll: true }); inp.select(); }
    });
    $("g-pager").addEventListener("click", (e) => {
      const b = e.target.closest("[data-pg]"); if (!b) return;
      const v = b.dataset.pg; view.page = v === "prev" ? view.page - 1 : v === "next" ? view.page + 1 : Number(v); renderGrid();
    });
    $("g-add").addEventListener("click", () => { if (view.paged) { view.page = Math.ceil((S.rows.length + 1) / PAGE_SIZE); renderGrid(); } focusLive("lv-birds"); });
    $("g-last").addEventListener("click", () => {
      if (view.paged) { view.page = Math.ceil(Math.max(S.rows.length, 1) / PAGE_SIZE); renderGrid(); }
      const rows = $("g-body").querySelectorAll("tr[data-i]"); const last = rows[rows.length - 1];
      if (last) { scrollToNew(); const inp = last.querySelector("input"); if (inp) inp.focus({ preventScroll: true }); }
    });
    $("g-mode-page").addEventListener("click", () => { view.paged = true; view.page = Math.ceil(Math.max(1, S.rows.length) / PAGE_SIZE); renderGrid(); });
    $("g-mode-all").addEventListener("click", () => { view.paged = false; renderGrid(); scrollToNew(); });
    let findTimer = null;
    $("g-find").addEventListener("input", (e) => {
      clearTimeout(findTimer);
      findTimer = setTimeout(() => {
        const v = e.target.value.trim(); view.find = /^\d+$/.test(v) ? v : "";
        if (view.find) {
          const n = Number(view.find);
          if (view.paged) view.page = Math.ceil(n / PAGE_SIZE);
          renderGrid();
          const row = $("g-body").querySelector("tr.hit"); if (row) row.scrollIntoView({ block: "center" });
        } else renderGrid();
      }, 250);
    });
  }

  /* ------------------------------------------------------------- live weighing */
  const live = { port: null, reader: null, open: false, last: "", repeat: 0, grams: null, stable: false, name: "", lastRead: 0 };
  const cfgScale = () => ({
    baud: Number(localStorage.getItem("rbl:baud") || 9600), unit: localStorage.getItem("rbl:unit") || "kg",
    repeat: Number(localStorage.getItem("rbl:repeat") || 0) });
  function scaleUi(state, text, name) {
    $("sc-dot").className = "dot" + (state === "on" ? " on" : state === "err" ? " err" : "");
    $("sc-state").textContent = text; $("sc-name").textContent = name || "";
    $("sc-read").classList.toggle("off", state !== "on");
  }
  function showReading() {
    if (live.grams == null) { $("sc-big").innerHTML = '0.000 <small style="font-size:1rem">KG</small>'; $("sc-stable").innerHTML = "&nbsp;"; return; }
    $("sc-big").innerHTML = kg3(live.grams) + ' <small style="font-size:1rem">KG</small>';
    $("sc-stable").innerHTML = live.stable ? '<i class="fas fa-circle-check me-1"></i>Stable reading' : "Settling…";
    if (live.stable && document.activeElement !== $("lv-weight")) $("lv-weight").value = kg3(live.grams);
  }
  /** A scale line such as "ST,GS,  34.250kg", "+034.250 kg", "wn034.250kg" or just "34.25": the number and whether it is settled. */
  function parseScaleLine(line, unit) {
    const m = String(line).match(/([-+]?\d+(?:\.\d+)?)/); if (!m) return null;
    let v = Number(m[1]); if (!isFinite(v)) return null;
    const hasG = /\d\s*g\b/i.test(line) && !/kg/i.test(line);
    if (unit === "g" || hasG) v = v / 1000;
    const grams = Math.round(v * 1000); if (grams < 0) return null;
    const flag = /^\s*(ST|US)\b/i.exec(line);
    return { grams, flag: flag ? flag[1].toUpperCase() : "" };
  }
  function onScaleLine(line) {
    const c = cfgScale(); const p = parseScaleLine(line, c.unit); if (!p) return;
    live.lastRead = Date.now();
    if (p.grams === live.grams) live.repeat += 1; else { live.repeat = 1; live.grams = p.grams; }
    live.stable = c.repeat > 0 ? live.repeat >= c.repeat : (p.flag ? p.flag === "ST" : live.repeat >= 3);
    scaleUi("on", live.stable ? "Connected — stable" : "Connected", live.name);
    showReading();
  }
  async function scaleConnect(pick) {
    if (!("serial" in navigator)) {
      $("sc-note").textContent = "This browser cannot read a scale. Use Chrome or Edge, or enter weights by hand.";
      scaleUi("err", "Scale not supported here"); return;
    }
    try {
      const c = cfgScale();
      let port = pick ? null : live.port;
      if (!port) {
        const known = pick ? [] : await navigator.serial.getPorts();
        port = known[0] || await navigator.serial.requestPort();
      }
      if (live.open) await scaleDisconnect(true);
      await port.open({ baudRate: c.baud });
      live.port = port; live.open = true; live.name = portName(port);
      scaleUi("on", "Connected", live.name); $("sc-note").textContent = "";
      readLoop(port);
    } catch (e) {
      live.open = false;
      scaleUi("err", e && e.name === "NotFoundError" ? "No scale chosen" : "Could not open the scale");
      $("sc-note").textContent = "Enter weights by hand, or press Reconnect. " + (e && e.message ? e.message : "");
    }
  }
  const portName = (p) => { const i = p.getInfo ? p.getInfo() : {}; return i.usbVendorId ? "USB " + i.usbVendorId.toString(16) + ":" + (i.usbProductId || 0).toString(16) : "Serial port"; };
  async function readLoop(port) {
    const dec = new TextDecoder(); let buf = "";
    try {
      while (port.readable && live.open) {
        live.reader = port.readable.getReader();
        try {
          for (;;) {
            const { value, done } = await live.reader.read(); if (done) break;
            buf += dec.decode(value, { stream: true });
            let nl; while ((nl = buf.search(/[\r\n]/)) >= 0) { const line = buf.slice(0, nl); buf = buf.slice(nl + 1); if (line.trim()) onScaleLine(line); }
            if (buf.length > 200) buf = buf.slice(-60);   // a scale that sends no line ends: take what is there
            if (buf.trim() && /\d/.test(buf) && buf.length >= 12) { onScaleLine(buf); buf = ""; }
          }
        } finally { live.reader.releaseLock(); live.reader = null; }
      }
    } catch (e) {
      live.open = false; scaleUi("err", "Scale disconnected", live.name);
      $("sc-note").textContent = "The scale stopped sending. Enter the weight by hand, or press Reconnect.";
    }
  }
  async function scaleDisconnect(quiet) {
    live.open = false;
    try { if (live.reader) await live.reader.cancel(); } catch (e) { /* closing */ }
    try { if (live.port) await live.port.close(); } catch (e) { /* closing */ }
    live.grams = null; live.stable = false; showReading();
    if (!quiet) scaleUi("off", "Scale not connected");
  }
  function acceptLive() {
    if (isLocked()) return;
    const typed = $("lv-weight").value.trim();
    const fromScale = live.open && live.stable && live.grams != null && (typed === "" || toGrams(typed) === live.grams);
    const g = fromScale ? live.grams : toGrams(typed);
    commitNewWith(g, fromScale);
  }
  function commitNewWith(g, fromScale) {
    const birds = parseBirds($("lv-birds").value);
    addEntry(birds, g, fromScale ? "scale" : "manual", fromScale ? (live.name || "scale") : "");
  }

  /* --------------------------------------------------------------- signatures */
  function bindSignatures() {
    document.querySelectorAll(".sigcol").forEach((col) => {
      const party = col.dataset.party, cv = col.querySelector("canvas"), box = col.querySelector(".sigbox");
      const ctx = cv.getContext("2d"); let strokes = [], cur = null, drawing = false;
      const fit = () => { const r = cv.getBoundingClientRect(); cv.width = Math.max(10, r.width * 2); cv.height = Math.max(10, r.height * 2); redraw(); };
      const redraw = () => {
        ctx.clearRect(0, 0, cv.width, cv.height); ctx.lineWidth = 3; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#1e3a8a";
        strokes.forEach((s) => { ctx.beginPath(); s.forEach(([x, y], i) => { const px = x * cv.width, py = y * cv.height; i ? ctx.lineTo(px, py) : ctx.moveTo(px, py); }); ctx.stroke(); });
        box.classList.toggle("signed", strokes.length > 0);
      };
      const pos = (e) => { const r = cv.getBoundingClientRect(); return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))]; };
      cv.addEventListener("pointerdown", (e) => { if (isLocked()) return; drawing = true; cur = [pos(e)]; strokes.push(cur); cv.setPointerCapture(e.pointerId); redraw(); });
      cv.addEventListener("pointermove", (e) => { if (!drawing) return; cur.push(pos(e)); redraw(); });
      const end = () => { if (!drawing) return; drawing = false; S.sig[party] = strokes.map((s) => s.map((p) => [Number(p[0].toFixed(4)), Number(p[1].toFixed(4))])); sigChanged(); };
      cv.addEventListener("pointerup", end); cv.addEventListener("pointercancel", end);
      col.querySelector(".sig-clear").addEventListener("click", () => { strokes = []; S.sig[party] = null; redraw(); sigChanged(); });
      col.querySelector(".sig-paper").addEventListener("change", (e) => {
        S.paper = S.paper.filter((p) => p !== party); if (e.target.checked) S.paper.push(party); sigChanged(); });
      col._load = () => { strokes = (S.sig[party] || []).map((s) => s.slice()); redraw(); col.querySelector(".sig-paper").checked = S.paper.includes(party); };
      window.addEventListener("resize", fit); setTimeout(fit, 0); col._fit = fit;
    });
  }
  function sigChanged() { sigDirty = true; dirtyHeader = true; stash(); barState("Unsaved changes…"); schedule(1200); }
  let sigDirty = false;
  function renderSignatures() { document.querySelectorAll(".sigcol").forEach((c) => { if (c._load) c._load(); }); }
  async function saveSignatures() {
    if (!S.id || !sigDirty) return;
    await api("PATCH", CFG.urls.api + S.id + "/", { supervisor_signature: S.sig.supervisor, buyer_signature: S.sig.buyer, farmer_signature: S.sig.farmer, paper_signatures: S.paper });
    sigDirty = false;
  }

  /* ------------------------------------------------------------------- files */
  function renderFiles() {
    $("f-filelist").innerHTML = (S.files || []).map((f) =>
      '<span class="position-relative"><a href="' + esc(f.url) + '" target="_blank"><img src="' + esc(f.url) + '" style="height:46px;border-radius:4px;border:1px solid #d9dee7"></a>' +
      (isLocked() ? "" : '<button type="button" class="btn btn-sm btn-danger p-0 position-absolute top-0 end-0" style="width:16px;height:16px;line-height:1;font-size:.6rem" data-file="' + f.id + '">×</button>') + "</span>").join("");
  }
  function bindFiles() {
    $("f-files").addEventListener("change", async (e) => {
      if (!(await ensureSaved())) { e.target.value = ""; return; }
      for (const file of e.target.files) {
        const fd = new FormData(); fd.append("challan", S.id); fd.append("kind", "other"); fd.append("image", file);
        try { const p = await api("POST", CFG.urls.photos, fd, true); S.files.push({ id: p.id, kind: p.kind, url: p.image || p.url }); renderFiles(); }
        catch (err) { alertBox(err.message); }
      }
      e.target.value = "";
    });
    $("f-filelist").addEventListener("click", async (e) => {
      const b = e.target.closest("[data-file]"); if (!b) return;
      try { await api("DELETE", CFG.urls.photos + b.dataset.file + "/"); S.files = S.files.filter((f) => String(f.id) !== b.dataset.file); renderFiles(); }
      catch (err) { alertBox(err.message); }
    });
  }

  function renderHistory() {
    const h = S.history || [];
    $("f-history").innerHTML = h.length ? h.slice().reverse().map((l) =>
      "<div><strong>" + esc(l.action.replace(/_/g, " ")) + "</strong> · " + esc(l.user || "system") + " · " +
      esc(new Date(l.at).toLocaleString("en-GB")) + (l.detail ? "<br><span class='text-muted'>" + esc(l.detail) + "</span>" : "") + "</div>").join("")
      : '<span class="text-muted">Nothing yet.</span>';
  }

  /* ----------------------------------------------------------------- farm / stock */
  async function onFarm(keepBatch) {
    const farm = farmOf(S.farm);
    $("f-farmer").value = farm ? farm.farmer_name : ""; $("f-farmer-code").value = farm ? farm.farmer_code : "";
    if (!keepBatch) { S.batch = ""; S.shed = ""; S.shedName = ""; }
    S.stock = null; renderStock();
    if (!S.farm) { batchOptions = []; renderBatches(); return; }
    try {
      const r = await fetch(CFG.urls.farmLookup + "?farm=" + encodeURIComponent(S.farm) + (S.batch ? "&batch=" + encodeURIComponent(S.batch) : ""), { credentials: "same-origin" });
      const j = await r.json(); batchOptions = j.batches || [];
      if (!S.batch && j.batch) { S.batch = String(j.batch); S.batchName = j.batch_name; }
      renderBatches();
    } catch (e) { /* the farm still saves; the batch is chosen by the server */ }
    await loadStock();
  }
  async function loadStock() {
    if (!S.farm) return;
    try {
      const st = await api("GET", CFG.urls.api + "stock/?farm=" + encodeURIComponent(S.farm) + (S.batch ? "&batch=" + encodeURIComponent(S.batch) : ""));
      S.stock = st; if (st.shed && !S.shed) S.shed = String(st.shed); S.shedName = st.shed_name || "";
      if (!S.batch && st.batch) { S.batch = String(st.batch); S.batchName = st.batch_name; renderBatches(); }
      renderStock();
    } catch (e) { /* stock shows as unknown */ }
  }

  function bindHeader() {
    const on = (id, ev, fn) => $(id).addEventListener(ev, fn);
    on("f-date", "change", (e) => { S.date = e.target.value; changed(true); });
    on("f-branch", "change", async (e) => {
      S.branch = e.target.value;
      const farm = farmOf(S.farm);
      if (farm && String(farm.branch) !== String(S.branch)) { S.farm = ""; renderFarms(); changed(true); await onFarm(false); }
      else renderFarms();
      changed(true);
    });
    on("f-farm", "change", async (e) => { S.farm = e.target.value; changed(true); await onFarm(false); changed(true); });
    on("f-batch", "change", async (e) => { S.batch = e.target.value; S.batchName = ""; changed(true); await loadStock(); });
    on("f-customer", "change", (e) => { S.customer = e.target.value; const c = custOf(S.customer); $("f-customer-code").value = c ? c.code : ""; changed(true); });
    on("f-vehicle", "input", (e) => { S.vehicle = e.target.value.toUpperCase(); changed(true); });
    on("f-driver", "input", (e) => { S.driver = e.target.value; changed(true); });
    on("f-supervisor", "change", (e) => { S.supervisor = e.target.value; $("f-supervisor-other-wrap").classList.toggle("d-none", S.supervisor !== OTHER); changed(true); });
    on("f-supervisor-other", "input", (e) => { S.supervisorOther = e.target.value; changed(true); });
    on("f-start", "change", (e) => { S.liftStart = fromLocalInput(e.target.value) || ""; changed(true); });
    on("f-end", "change", (e) => { S.liftEnd = fromLocalInput(e.target.value) || ""; changed(true); });
    on("f-out", "change", (e) => { S.vehicleOut = fromLocalInput(e.target.value) || ""; changed(true); });
    on("f-out-now", "click", () => { if (isLocked()) return; S.vehicleOut = nowIso(); setVal("f-out", localInput(S.vehicleOut)); changed(true); });
    on("f-remarks", "input", (e) => { S.remarks = e.target.value; changed(true); });
    // Select2 (added to every select by main.js) forwards its choices as native change events.
  }

  function bindLive() {
    $("lv-accept").addEventListener("click", acceptLive);
    $("lv-manual").addEventListener("click", () => { $("lv-weight").value = ""; focusLive("lv-weight"); });
    $("lv-birds").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); focusLive("lv-weight"); } });
    $("lv-birds").addEventListener("input", (e) => { S.newBirds = e.target.value; });
    $("lv-preset").addEventListener("change", (e) => {
      const raw = e.target.value.trim();
      if (raw && parseBirds(raw) === null) { alertBox("The preset must be a whole number of birds."); e.target.value = preset(); return; }
      alertBox("");
      try { if (raw) localStorage.setItem(PRESET_KEY, String(parseBirds(raw))); else localStorage.removeItem(PRESET_KEY); } catch (err) { /* unavailable */ }
      e.target.value = preset();
      applyPreset();                                  // cleared: the box falls back to the row above
    });
    $("lv-weight").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); acceptLive(); } });
    $("sc-connect").addEventListener("click", () => scaleConnect(true));
    $("sc-reconnect").addEventListener("click", async () => { await scaleDisconnect(true); await scaleConnect(false); });
    $("sc-disconnect").addEventListener("click", () => scaleDisconnect(false));
    $("sc-settings").addEventListener("click", () => {
      const c = cfgScale(); $("ss-baud").value = String(c.baud); $("ss-unit").value = c.unit; $("ss-repeat").value = String(c.repeat);
      if (window.jQuery) window.jQuery("#ss-baud, #ss-unit, #ss-repeat").trigger("change.select2");
      new bootstrap.Modal($("m-scale")).show();
    });
    ["ss-baud", "ss-unit", "ss-repeat"].forEach((id) => $(id).addEventListener("change", () => {
      localStorage.setItem("rbl:baud", $("ss-baud").value); localStorage.setItem("rbl:unit", $("ss-unit").value); localStorage.setItem("rbl:repeat", $("ss-repeat").value); }));
    document.addEventListener("keydown", (e) => {
      if (e.key === "F2") { e.preventDefault(); acceptLive(); }
      if (e.key === "Insert") { e.preventDefault(); $("g-add").click(); }
    });
    // A scale that goes quiet is a disconnect, not a frozen number.
    setInterval(() => { if (live.open && live.lastRead && Date.now() - live.lastRead > 8000) { live.stable = false; scaleUi("err", "No reading from the scale", live.name); showReading(); } }, 2000);
    if ("serial" in navigator) {
      navigator.serial.addEventListener("disconnect", () => { if (live.open) { live.open = false; scaleUi("err", "Scale disconnected", live.name); $("sc-note").textContent = "The scale was unplugged. Reconnect, or enter weights by hand."; } });
      navigator.serial.getPorts().then((p) => { if (p.length) $("sc-note").textContent = "A scale you used before is available — press Connect."; });
    } else { $("sc-note").textContent = "Scale connection needs Chrome or Edge. Weights can be typed in."; }
  }

  /* ------------------------------------------------------------- bottom bar */
  async function ensureSaved() {
    if (!S.id || dirtyHeader || saving) { clearTimeout(timer); for (let n = 0; n < 5 && saving; n += 1) await new Promise((r) => setTimeout(r, 250)); }
    const ok = await persist(); if (!ok) return false;
    try { await saveSignatures(); } catch (e) { alertBox(e.message); return false; }
    return !!S.id;
  }
  async function reload() {
    const c = await api("GET", CFG.urls.api + S.id + "/"); loadFromServer(c); renderAll();
  }
  function loadFromServer(c) {
    adopt(c);
    S.date = c.date; S.farm = String(c.farm || ""); S.batch = c.batch ? String(c.batch) : ""; S.shed = c.shed ? String(c.shed) : "";
    S.customer = c.customer ? String(c.customer) : ""; S.vehicle = c.vehicle || ""; S.driver = c.driver || "";
    S.supervisor = c.lifting_supervisor ? String(c.lifting_supervisor) : (c.lifting_supervisor_other ? OTHER : "");
    S.supervisorOther = c.lifting_supervisor_other || ""; S.liftStart = c.lift_start || ""; S.liftEnd = c.lift_end || ""; S.vehicleOut = c.vehicle_out || "";
    S.remarks = c.remarks || ""; S.sig = { farmer: c.farmer_signature || null, buyer: c.buyer_signature || null, supervisor: c.supervisor_signature || null };
    S.paper = c.paper_signatures || []; S.checklist = c.checklist || {};
    S.rows = (c.weighments || []).map((w) => ({ uuid: w.client_uuid || uuid(), birds: String(w.birds), weight: String(w.weight), source: w.source, device: w.device_id || "", at: w.captured_at }));
    S.synced = S.rows.map((r) => r.uuid); S.birdSale = c.bird_sale_no || (c.bird_sale ? "Bird Sale" : null);
    if (c.bird_sale && !c.bird_sale_no) S.birdSale = c.bird_sale_label || "Bird Sale";
  }

  function bindBar() {
    $("b-draft").addEventListener("click", async () => {
      alertBox(""); const ok = await ensureSaved();
      if (ok) { barState("Draft saved " + (S.challanNo || ""), "ok"); await refreshHistory(); }
    });
    $("b-print").addEventListener("click", async () => {
      const win = window.open("", "_blank");
      if (S.status !== "posted" && !isLocked()) { if (!(await ensureSaved())) { if (win) win.close(); alertBox(alertBoxText() || "Save the challan first."); return; } }
      if (!S.id) { if (win) win.close(); alertBox("Choose the farm and buyer, then save, to preview the challan."); return; }
      const url = CFG.urls.print.replace(/0\/print\/$/, S.id + "/print/");
      if (win) win.location = url; else window.open(url, "_blank");
    });
    $("b-sale").addEventListener("click", () => { if (S.status === "posted" && S.id) window.location = CFG.urls.saleAdd + "?challan=" + S.id; });
    $("b-post").addEventListener("click", openPost);
    $("b-reopen").addEventListener("click", () => { $("ro-reason").value = ""; $("ro-err").classList.add("d-none"); new bootstrap.Modal($("m-reopen")).show(); });
    $("b-cancel").addEventListener("click", () => { $("cn-reason").value = ""; $("cn-err").classList.add("d-none"); new bootstrap.Modal($("m-cancel")).show(); });
    $("cn-go").addEventListener("click", async () => {
      const reason = $("cn-reason").value.trim(); const err = $("cn-err");
      if (!reason) { err.textContent = "Give the reason."; err.classList.remove("d-none"); return; }
      try {
        clearTimeout(timer);
        await api("POST", CFG.urls.api + S.id + "/cancel/", { reason }); unstashClear();
        bootstrap.Modal.getInstance($("m-cancel")).hide(); await reload(); barState("Challan cancelled.", "ok");
      } catch (e) { err.textContent = e.message; err.classList.remove("d-none"); }
    });
    $("ro-go").addEventListener("click", async () => {
      const reason = $("ro-reason").value.trim(); const err = $("ro-err");
      if (!reason) { err.textContent = "Give the reason."; err.classList.remove("d-none"); return; }
      try { const c = await api("POST", CFG.urls.api + S.id + "/reopen/", { reason }); bootstrap.Modal.getInstance($("m-reopen")).hide(); await reload(); barState("Reopened — correct it and post again.", "ok"); }
      catch (e) { err.textContent = e.message; err.classList.remove("d-none"); }
    });
    $("mp-go").addEventListener("click", doPost);
    document.querySelectorAll(".mp-tick").forEach((t) => t.addEventListener("change", () => {
      $("mp-go").disabled = ![...document.querySelectorAll(".mp-tick")].every((x) => x.checked); }));
    $("rs-discard").addEventListener("click", () => {
      if (!window.confirm("Throw away the restored entries and start fresh?")) return;
      clearTimeout(timer); unstashClear(); window.__rblDiscard = true; window.location.reload();
    });
    // The page is going away (refresh, Back, closed tab): write the safety copy now, whatever the timers say.
    const flush = () => { if (!isLocked() && !window.__rblDiscard && hasWork() && (unsaved() || $("lv-weight").value)) stash(); };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flush(); });
    window.addEventListener("beforeunload", (e) => { if (!window.__rblDiscard && !isLocked() && (saving || timer && barDirty())) { e.preventDefault(); e.returnValue = ""; } });
  }
  const alertBoxText = () => $("rbl-alert").textContent;
  const barDirty = () => /Unsaved|Offline/.test($("b-state").textContent);
  async function refreshHistory() { try { const c = await api("GET", CFG.urls.api + S.id + "/"); S.history = c.history || []; renderHistory(); } catch (e) { /* later */ } }

  function openPost() {
    alertBox("");
    const t = totals();
    const problems = [];
    if (!S.farm) problems.push("Choose the farm."); if (!S.customer) problems.push("Choose the buyer.");
    if (!S.vehicle.trim()) problems.push("Enter the vehicle number."); if (!t.n) problems.push("Record at least one weighment.");
    if (S.rows.some((r) => !validRow(r) && (r.birds !== "" || r.weight !== ""))) problems.push("Fix the highlighted rows.");
    if (S.stock && t.birds > S.stock.available_birds) problems.push("The batch holds " + fmtInt(S.stock.available_birds) + " birds, fewer than " + fmtInt(t.birds) + ".");
    if (problems.length) { alertBox(problems.join(" ")); return; }
    $("mp-birds").textContent = fmtInt(t.birds); $("mp-weight").textContent = kg3(t.grams);
    $("mp-after").textContent = S.stock ? fmtInt(S.stock.available_birds - t.birds) : "—";
    document.querySelectorAll(".mp-tick").forEach((x) => { x.checked = false; }); $("mp-go").disabled = true; $("mp-err").classList.add("d-none");
    new bootstrap.Modal($("m-post")).show();
  }
  async function doPost() {
    const err = $("mp-err"); err.classList.add("d-none"); $("mp-go").disabled = true;
    try {
      if (!S.liftEnd) { S.liftEnd = nowIso(); dirtyHeader = true; }
      if (!(await ensureSaved())) throw new Error(alertBoxText() || "The challan could not be saved.");
      const ticks = {}; document.querySelectorAll(".mp-tick").forEach((x) => { ticks[x.dataset.key] = x.checked; });
      await api("PATCH", CFG.urls.api + S.id + "/", { checklist: ticks, lift_end: S.liftEnd, supervisor_signature: S.sig.supervisor, buyer_signature: S.sig.buyer, farmer_signature: S.sig.farmer, paper_signatures: S.paper });
      const t = totals();
      await api("POST", CFG.urls.api + S.id + "/post/", { expected_birds: t.birds, expected_weight: kg3(t.grams) });
      bootstrap.Modal.getInstance($("m-post")).hide();
      await reload(); unstashClear(); barState("Posted " + S.challanNo + ". The birds have left the batch.", "ok");
    } catch (e) { err.textContent = e.message; err.classList.remove("d-none"); $("mp-go").disabled = false; }
  }

  /* --------------------------------------------------------------------- start */
  async function start() {
    renderMasters(); bindHeader(); bindGrid(); bindLive(); bindSignatures(); bindFiles(); bindBar();
    if (S.id) {
      try { loadFromServer(await api("GET", CFG.urls.api + S.id + "/")); }
      catch (e) { alertBox("This challan could not be opened: " + e.message); return; }
    }
    // Work that never reached the server (a closed tab, a dropped connection) comes back.
    // A refresh, a Back / Forward by mistake or a closed tab must not cost the entries: whatever
    // was not yet saved comes back by itself, and says so.
    const kept = unstash();
    let restored = null;
    if (kept && kept.S && !isLocked()) {
      if (Date.now() - (kept.at || 0) > STASH_MAX_AGE || !((kept.S.rows || []).length || kept.S.farm || kept.S.customer || kept.S.vehicle)) unstashClear();
      else {
        Object.assign(S, kept.S); if (kept.uuid) S.uuid = kept.uuid; dirtyHeader = true; schedule(1500);
        restored = kept;
      }
    }
    if (S.farm) { await onFarm(true); }
    renderAll();
    if (restored) {
      $("rs-at").textContent = new Date(restored.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
      $("rbl-restored").classList.remove("d-none");
    }
    if (!S.id && !S.rows.length) { S.newBirds = ""; }
    $("lv-preset").value = preset();
    S.newBirds = preset() || (S.rows.length ? S.rows[S.rows.length - 1].birds : "");
    $("lv-birds").value = S.newBirds;
    if (restored && restored.live) {              // a weight typed but not yet accepted
      if (restored.live.birds) { $("lv-birds").value = restored.live.birds; S.newBirds = restored.live.birds; }
      if (restored.live.weight) $("lv-weight").value = restored.live.weight;
    }
    if (S.id) renderHistory();
    if (view.paged) { view.page = Math.ceil((S.rows.length + 1) / PAGE_SIZE); renderGrid(); }
    setTimeout(scrollToNew, 80);                  // open on the last filled row, not the top of 60
    if (!isLocked()) setTimeout(() => focusLive(S.farm ? "lv-birds" : (S.branch ? "f-farm" : "f-branch")), 50);
    barState(S.id ? "Opened " + S.challanNo : "Choose the farm and buyer to start; entries save as you go.");
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
