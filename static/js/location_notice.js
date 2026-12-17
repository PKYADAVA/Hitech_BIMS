/* The box shown when the browser refuses location: how to allow it, or punch in from the phone app. The server
   decides who sees it (not admins, not anyone already punched in) and tells their phone. */
(function () {
  'use strict';
  if (window.__locationNotice) return;
  window.__locationNotice = true;

  var script = document.currentScript;
  var URL_REPORT = script.getAttribute('data-url'), CSRF = script.getAttribute('data-csrf');
  var box = null, asking = false;

  function close() {
    if (box) { box.remove(); box = null; }
  }

  function add(parent, tag, css, text) {
    var el = document.createElement(tag);
    el.style.cssText = css;
    if (text) el.textContent = text;
    parent.appendChild(el);
    return el;
  }

  function retry(note) {
    note.textContent = 'Checking…';
    navigator.geolocation.getCurrentPosition(function () {
      close();
      // Where a Punch In window is waiting, have it read the location again.
      var again = document.querySelector('#navWizLocRetry:not(.d-none), #sa-wiz-loc-retry:not(.d-none)');
      if (again) again.click();
    }, function () {
      note.textContent = 'Location is still blocked. Allow it, then reload this page.';
    }, { timeout: 10000 });
  }

  function show(notified) {
    if (box) return;
    box = add(document.body, 'div', 'position:fixed;inset:0;z-index:3000;background:rgba(0,0,0,.55);'
      + 'display:flex;align-items:center;justify-content:center;padding:1rem;');
    box.id = 'locationNotice';
    box.setAttribute('role', 'alertdialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-labelledby', 'locationNoticeTitle');
    var card = add(box, 'div', 'background:#fff;color:#1f2937;border-radius:.75rem;max-width:26rem;width:100%;'
      + 'padding:1.25rem 1.4rem;box-shadow:0 20px 50px rgba(0,0,0,.35);text-align:left;');
    add(card, 'h5', 'margin:0 0 .6rem;font-weight:700;color:#b91c1c;', 'Location is blocked')
      .id = 'locationNoticeTitle';
    add(card, 'p', 'margin:0 0 .6rem;', 'BIMS needs your location to punch in and out.');
    add(card, 'p', 'margin:0 0 .6rem;', 'To allow it, click the icon left of the web address, set Location to Allow, '
      + 'then press Retry.');
    add(card, 'p', 'margin:0 0 .6rem;font-weight:600;', notified
      ? 'Or punch in from the BIMS app. We have sent a notification to your phone.'
      : 'Or punch in from the BIMS phone app.');
    var note = add(card, 'p', 'margin:0 0 .6rem;color:#b91c1c;min-height:1.2em;');
    var row = add(card, 'div', 'display:flex;gap:.5rem;justify-content:flex-end;');
    var shut = add(row, 'button', '', 'Close');
    shut.type = 'button';
    shut.className = 'btn btn-outline-secondary';
    shut.addEventListener('click', close);
    var go = add(row, 'button', '', 'Retry');
    go.type = 'button';
    go.className = 'btn btn-success';
    go.addEventListener('click', function () { retry(note); });
    go.focus();
  }

  // punching: a Punch In was just refused (the phone is told), not merely a page opened with location blocked.
  function report(punching) {
    if (asking || box) return;
    asking = true;
    var fields = new FormData();
    if (punching) fields.append('punch', '1');
    fetch(URL_REPORT, {
      method: 'POST', credentials: 'same-origin', body: fields,
      headers: { 'X-CSRFToken': CSRF, 'X-Requested-With': 'XMLHttpRequest' }
    })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (body) { if (body && body.popup) show(body.notified); })
      .catch(function () {})
      .then(function () { asking = false; });
  }

  document.addEventListener('bims:location-denied', function () { report(true); });
  // Already blocked when the page opens. Only asks the browser what it has on record; nothing is prompted.
  if (navigator.permissions && navigator.permissions.query) {
    navigator.permissions.query({ name: 'geolocation' })
      .then(function (status) { if (status.state === 'denied') report(false); })
      .catch(function () {});
  }
})();
