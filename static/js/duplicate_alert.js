/*
 * Duplicate-entry alert for the Add pages.
 *
 *   DupAlert.watch({
 *     key:    'bird_sale',                 // which rule in Hitech_BIMS/duplicate_check.py
 *     table:  document.getElementById('row-table'),
 *     form:   document.getElementById('bird-sale-form'),
 *     params: tr => ({date: ..., farm: ...}),   // null/{} until the row says enough
 *     url:    '/layer/duplicate-check/',    // another endpoint, with the same answer shape (optional)
 *     single: true,                        // a one-document form: pass `rows: () => [el]`
 *                                          // and the notices say "This entry", not "Row n"
 *     exclude: 12,                         // record being edited (optional; a
 *                                          // params() `exclude` wins per row)
 *   });
 *
 * What it does: as a row is filled in it asks the server whether an entry with
 * the same identifying fields is already recorded, and whether another row on
 * the same sheet repeats it. Matches are listed in a banner above the table
 * and the row is outlined. On Save it asks once before going ahead.
 *
 * What it does not do: block anything. Two identical entries are sometimes
 * real, so the person decides.
 *
 * It never adds rows to the table body: the Add pages read `tbody tr` as the
 * entries, and a notice row would be saved as one.
 */
(function () {
  'use strict';

  var URL_BASE = '/duplicate-check/';
  var POLL_MS = 800;

  var style = document.createElement('style');
  style.textContent =
    '.dup-alert{margin:.5rem .75rem;font-size:.9rem}' +
    '.dup-alert ul{margin:.25rem 0 0;padding-left:1.1rem}' +
    '.dup-alert li{margin:.15rem 0}' +
    'tr.dup-row>td{background-color:rgba(255,193,7,.16)!important}' +
    'tr.dup-row>td:first-child{box-shadow:inset 3px 0 0 #ffc107}';
  document.head.appendChild(style);

  function sig(p) { return JSON.stringify(p); }

  function usable(p) {
    if (!p) return false;
    return Object.keys(p).some(function (k) { return k !== 'exclude' && p[k] !== '' && p[k] != null; });
  }

  function query(base, key, p) {
    var qs = Object.keys(p)
      .filter(function (k) { return p[k] !== '' && p[k] != null; })
      .map(function (k) { return encodeURIComponent(k) + '=' + encodeURIComponent(p[k]); })
      .join('&');
    return (base || URL_BASE) + encodeURIComponent(key) + '/?' + qs;
  }

  function watch(opts) {
    var table = typeof opts.table === 'string' ? document.querySelector(opts.table) : opts.table;
    if (!table) return null;
    var form = typeof opts.form === 'string' ? document.querySelector(opts.form) : opts.form;
    var rowsOf = opts.rows || function () {
      return Array.prototype.slice.call(table.querySelectorAll('tbody > tr'));
    };

    var single = !!opts.single;
    // Edit pages are /<something>/<id>/edit/ (or request-edit): the document
    // being edited must never be reported as its own twin.
    if (opts.exclude === undefined) {
      var at = location.pathname.match(/\/(\d+)\/(?:request-)?edit\/?$/);
      if (at) opts.exclude = at[1];
    }
    function who(n) { return single ? 'This entry' : 'Row ' + n; }

    var cache = {};      // signature -> matches[] (server answer)
    var pending = {};    // signature -> true while a request is out
    var lastDrawn = '';
    var banner = document.createElement('div');
    banner.className = 'dup-alert alert alert-warning d-none';
    banner.setAttribute('role', 'alert');
    var host = table.closest('.table-responsive') || table;
    host.parentNode.insertBefore(banner, host);

    function paramsFor(tr) {
      var p;
      try { p = opts.params(tr); } catch (e) { return null; }
      if (!usable(p)) return null;
      if (p.exclude == null || p.exclude === '') {
        if (opts.exclude != null) p.exclude = opts.exclude;
      }
      return p;
    }

    function fetchFor(p, s) {
      if (s in cache || pending[s]) return;
      pending[s] = true;
      fetch(query(opts.url, opts.key, p), {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
        .then(function (r) { return r.ok ? r.json() : {matches: []}; })
        .then(function (data) { cache[s] = data.matches || []; })
        .catch(function () { /* advisory: a failed check says nothing */ })
        .then(function () { delete pending[s]; draw(); });
    }

    // The findings for the sheet as it stands now.
    function findings() {
      var rows = rowsOf(), seen = {}, out = [];
      rows.forEach(function (tr, i) {
        var p = paramsFor(tr);
        var item = {tr: tr, n: i + 1, existing: [], twin: 0};
        if (p) {
          var s = sig(p);
          fetchFor(p, s);
          item.existing = cache[s] || [];
          if (s in seen) item.twin = seen[s]; else seen[s] = i + 1;
        }
        out.push(item);
      });
      return out;
    }

    function draw() {
      var items = findings();
      var flagged = items.filter(function (it) { return it.existing.length || it.twin; });
      var key = JSON.stringify(flagged.map(function (it) {
        return [it.n, it.twin, it.existing.map(function (m) { return m.id; })];
      }));
      items.forEach(function (it) {
        it.tr.classList.toggle('dup-row', !!(it.existing.length || it.twin));
      });
      if (key === lastDrawn) return flagged;
      lastDrawn = key;

      banner.textContent = '';
      if (!flagged.length) { banner.classList.add('d-none'); return flagged; }

      var head = document.createElement('strong');
      head.textContent = 'Possible duplicate' + (flagged.length > 1 ? 's' : '') +
        ' — you can still save, but check first.';
      banner.appendChild(head);
      var ul = document.createElement('ul');
      flagged.forEach(function (it) {
        if (it.twin) {
          var li = document.createElement('li');
          li.textContent = who(it.n) + ' repeats row ' + it.twin + ' on this sheet.';
          ul.appendChild(li);
        }
        it.existing.forEach(function (m) {
          var li = document.createElement('li');
          li.appendChild(document.createTextNode(
            who(it.n) + (m.number ? ': ' : ' is already recorded: ') + m.text +
            (m.date ? ' (' + m.date + ')' : '') + ' '));
          if (m.url) {
            var a = document.createElement('a');
            a.href = m.url; a.target = '_blank'; a.rel = 'noopener';
            a.textContent = 'open register';
            li.appendChild(a);
          }
          ul.appendChild(li);
        });
      });
      banner.appendChild(ul);
      banner.classList.remove('d-none');
      return flagged;
    }

    var timer = null;
    function soon() { clearTimeout(timer); timer = setTimeout(draw, 350); }
    table.addEventListener('input', soon);
    table.addEventListener('change', soon);
    // Rows change under the page's own scripts too (farm lookup fills the
    // batch and date without firing an event), so look again on a short beat.
    setInterval(draw, POLL_MS);

    if (form) {
      // Capture phase: this has to run before the page's own submit handler,
      // which saves. Cancelling here stops that handler from ever running.
      var agreed = false;
      form.addEventListener('submit', function (e) {
        if (e.target !== form) return;   // a modal's own sub-form is not this save
        if (agreed) return;              // already asked, and told to save
        var flagged = draw() || [];
        if (!flagged.length) flagged = findings().filter(function (it) {
          return it.existing.length || it.twin;
        });
        if (!flagged.length) return;
        var rows = flagged.map(function (it) { return it.n; }).join(', ');
        // The box does not stop the script, so stop this save and send the form
        // again if the answer is yes.
        e.preventDefault();
        e.stopImmediatePropagation();
        var button = e.submitter;
        window.bimsConfirm(single
          ? 'This entry looks like one that is already recorded.\n\nSave anyway?'
          : 'Row ' + rows + (flagged.length > 1 ? ' look' : ' looks') +
            ' like an entry that is already recorded.\n\nSave anyway?',
          { title: 'Possible duplicate', confirmText: 'Save anyway',
            cancelText: 'Go back', danger: false }
        ).then(function (ok) {
          if (!ok) return;
          agreed = true;
          try { form.requestSubmit(button || undefined); } finally { agreed = false; }
        });
      }, true);
    }

    return {refresh: draw};
  }

  window.DupAlert = {watch: watch};
})();
