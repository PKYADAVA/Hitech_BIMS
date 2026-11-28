/* The backup notice, on every page: warns before entries pause, says while they are paused, and says how it
   ended. It also holds back a form while entries are paused, so what was typed stays on screen. The server
   refuses saves during a pause whatever this script does. */
(function () {
  'use strict';
  if (window.__backupNotice) return;
  window.__backupNotice = true;

  var script = document.currentScript;
  var URL_STATUS = (script && script.getAttribute('data-status-url')) || '/data-backup/status/';
  var QUIET_MS = 30000, BUSY_MS = 5000;
  // Forms that go on working during a pause.
  var OPEN_FORMS = ['/data-backup/', '/login/', '/logout/', '/stop-viewing-as/', '/admin/login/', '/admin/logout/'];
  var SEEN = 'bimsBackupSeen';

  var state = { phase: 'idle', kept: false, run: null, deadline: null, message: '' };
  var timer = null, ticker = null, bar = null, outcomeUntil = 0;

  function paused() { return state.phase === 'paused' || state.phase === 'held'; }

  function remember(value) {
    try {
      if (value === null) sessionStorage.removeItem(SEEN); else sessionStorage.setItem(SEEN, String(value));
    } catch (e) { /* private browsing */ }
  }
  function remembered() {
    try { return sessionStorage.getItem(SEEN); } catch (e) { return null; }
  }

  function element() {
    if (bar) return bar;
    bar = document.createElement('div');
    bar.id = 'backupNotice';
    bar.setAttribute('role', 'status');
    bar.setAttribute('aria-live', 'polite');
    bar.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:2000;padding:.7rem 1rem;'
      + 'text-align:center;font-weight:600;box-shadow:0 -4px 14px rgba(0,0,0,.18);display:none;';
    document.body.appendChild(bar);
    return bar;
  }

  function show(kind, text) {
    var el = element();
    var look = { warn: ['#fde68a', '#422006'], stop: ['#b91c1c', '#ffffff'], good: ['#15803d', '#ffffff'] }[kind];
    el.style.background = look[0];
    el.style.color = look[1];
    if (el.textContent !== text) el.textContent = text;
    el.style.display = 'block';
    document.body.style.paddingBottom = el.offsetHeight + 'px';
  }

  function hide() {
    if (!bar) return;
    bar.style.display = 'none';
    document.body.style.paddingBottom = '';
  }

  function clock(seconds) {
    var m = Math.floor(seconds / 60), s = seconds % 60;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }

  function draw() {
    if (state.phase === 'warning') {
      var left = Math.max(0, Math.round((state.deadline - Date.now()) / 1000));
      show('warn', 'Backup starts in ' + clock(left) + '. Please save your work.'
        + (state.kept ? ' Entries will then stay paused for a system update.' : ''));
      if (left === 0) poll();
    } else if (paused()) {
      show('stop', state.message);
    } else if (Date.now() > outcomeUntil) {
      hide();
    }
  }

  function apply(data) {
    var before = state.phase;
    state = {
      phase: data.phase, kept: data.kept, run: data.run, message: data.message,
      deadline: data.starts_in === null ? null : Date.now() + data.starts_in * 1000
    };
    if (state.phase !== 'idle') {
      outcomeUntil = 0;
      remember(state.run);
    } else {
      // Say how it went to anyone who saw it announced, on this page or the one before.
      var seen = remembered();
      if (seen !== null && data.last && String(data.last.id) === seen) {
        var text = { success: 'Backup completed. You can save again.',
                     failed: 'Backup failed. You can save again.',
                     cancelled: 'Backup cancelled. You can save again.' }[data.last.status];
        if (before === 'held') text = 'Entries have resumed. You can save again.';
        if (text) {
          outcomeUntil = Date.now() + 20000;
          show(data.last.status === 'failed' ? 'stop' : 'good', text);
        }
      } else if (seen !== null && before !== 'idle') {
        outcomeUntil = Date.now() + 20000;
        show('good', 'You can save again.');
      }
      remember(null);
    }
    draw();
    if (state.phase === 'warning' && !ticker) ticker = setInterval(draw, 1000);
    if (state.phase !== 'warning' && ticker) { clearInterval(ticker); ticker = null; }
    document.dispatchEvent(new CustomEvent('bims:backup-status', { detail: data }));
  }

  function again() {
    clearTimeout(timer);
    timer = setTimeout(poll, state.phase === 'idle' && Date.now() > outcomeUntil ? QUIET_MS : BUSY_MS);
  }

  var asking = false;
  function poll() {
    if (asking) return;
    if (document.hidden) { again(); return; }
    asking = true;
    // Without cookies: asking must not keep an idle sign-in alive.
    window.fetch(URL_STATUS, { credentials: 'omit', cache: 'no-store' })
      .then(function (response) { return response.ok ? response.json() : null; })
      .then(function (data) { if (data) apply(data); })
      .catch(function () { /* no connection: try again later */ })
      .then(function () { asking = false; draw(); again(); });
  }

  function tell() {
    var text = (paused() && state.message) || 'Entries are paused for a backup.';
    if (typeof window.showToast === 'function') {
      window.showToast('warning', text + ' Nothing was saved; keep this page open and press Save again afterwards.');
    }
  }

  // First to hear a submit, before any page's own handler.
  window.addEventListener('submit', function (event) {
    var form = event.target;
    if (!paused() || !form || form.tagName !== 'FORM') return;
    if ((form.getAttribute('method') || '').toLowerCase() !== 'post') return;
    var path = new URL(form.getAttribute('action') || window.location.href, window.location.href).pathname;
    if (OPEN_FORMS.some(function (open) { return path.indexOf(open) === 0; })) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    tell();
  }, true);

  // A save sent by script that the server refused.
  document.addEventListener('bims:entries-paused', function () { tell(); poll(); });

  document.addEventListener('visibilitychange', function () { if (!document.hidden) poll(); });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', poll); else poll();
})();
