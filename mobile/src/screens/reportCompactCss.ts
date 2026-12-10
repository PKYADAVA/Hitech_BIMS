/**
 * The stylesheet the report browser injects into every web report / web page, to make the desktop ERP
 * page readable on a phone held sideways.
 *
 * Why it is written this way (each point was measured, not assumed):
 *
 *  - The web pages size almost everything from design-system.css custom properties (--ds-grid-data,
 *    --ds-input, --ds-control-h …) and under 1024px wide switch every input to 16px and every control to
 *    44px "for touch". A phone held sideways is ~850px wide, so it gets the touch sizes, which is exactly
 *    what makes a report look huge. So the properties are overridden first (one place moves the whole
 *    page), and the few rules that hard-code a size are overridden by name after that.
 *  - Every rule carries !important: the page's own rules are written later in the cascade, in several files.
 *  - The table is never forced narrower (width:auto, wrapping): a 50-column report cannot fit, and
 *    letting columns collapse leaves one letter per line. Smaller type and tighter cells shrink the same
 *    layout instead, so more of it fits before the sideways scroll starts.
 *  - Chrome that only exists to navigate the desktop ERP is hidden: the top navbar, module bar, sub-nav,
 *    breadcrumb, tab row and footer. This screen has its own Close button, and that chrome cost about a
 *    third of the height of a 390px-tall landscape screen before any data showed.
 *  - A plain <style> tag, not per-element inline styles, so it also reaches rows the pages build after
 *    load.
 */
export const REPORT_COMPACT_CSS = `
  .ds, .ds form {
    --ds-kpi-number: 16px !important;   --ds-kpi-title: 9px !important;
    --ds-page-heading: 13px !important; --ds-module-heading: 12px !important;
    --ds-card-heading: 11px !important; --ds-section-heading: 11px !important;
    --ds-group-heading: 10px !important;
    --ds-label: 9px !important;         --ds-input: 10px !important;
    --ds-button: 10px !important;
    --ds-grid-header: 9px !important;   --ds-grid-data: 10px !important;
    --ds-footer-total: 10px !important;
    --ds-caption: 9px !important;       --ds-badge: 9px !important;
    --ds-nav: 10px !important;
    --ds-lh-heading: 1.2 !important;    --ds-lh-text: 1.3 !important;   --ds-lh-table: 1.2 !important;
    --ds-control-h: 26px !important;    --ds-entry-h: 24px !important;  --ds-button-h: 26px !important;
    --ds-row-h: 18px !important;        --ds-grid-header-h: 20px !important;
    --ds-field-gap: 6px !important;     --ds-form-gap: 8px !important;  --ds-section-gap: 10px !important;
  }
  html, body { font-size: 10px !important; line-height: 1.3 !important; }
  body { padding-top: 0 !important; margin: 0 !important; }

  /* Desktop navigation chrome (this screen has its own Close button). */
  #mainNavbar, nav.navbar, .navbar, .bims-navbar, .bims-modulebar, .module-subnav, .ra-tabs,
  .ds-breadcrumb, footer, .sidebar, #sidebar, .bims-sidebar { display: none !important; }
  .content, .container-cstm, main, .container-fluid, .container {
    padding-top: 2px !important; padding-bottom: 2px !important; margin-top: 0 !important;
  }
  .container-cstm, .container-fluid { padding-left: 4px !important; padding-right: 4px !important; }

  /* Letterhead: the company address and the generated-by stamp are print furniture. */
  .rpt-head { padding: 1px 6px !important; margin-bottom: 2px !important; }
  .rpt-head .co-name { font-size: 9px !important; }
  .rpt-head .co-meta, .rpt-head .co-stamp { display: none !important; }
  .rpt-head .co-crit { font-size: 8px !important; }
  .rpt-head .co-title { font-size: 11px !important; }

  /* Page headings / titles / sub-titles. */
  h1, h2, h3, h4, h5, h6, .ds-page-title, .ds-module-title, .page-title, .ds-card-title,
  .ds-section-title { font-size: 11px !important; margin: 2px 0 !important; line-height: 1.2 !important; }
  .ds-subtitle, .text-muted, small, .small { font-size: 9px !important; }
  .ds-page-header, .page-header, .ds-page-head { margin: 0 0 2px !important; padding: 0 !important; gap: 4px !important; }

  /* Filter bar and every form control. */
  .rpt-filter { padding: 2px 4px !important; margin-bottom: 3px !important; }
  .rpt-filter .row { --bs-gutter-y: 2px; --bs-gutter-x: 4px; }
  .rpt-filter .rpt-grid { gap: 2px 4px !important; }
  label, .form-label, .rpt-filter .form-label {
    font-size: 8px !important; margin: 0 0 1px !important; line-height: 1.1 !important;
  }
  .form-control, .form-select, input:not([type=checkbox]):not([type=radio]), select, textarea,
  .form-control-sm, .form-select-sm, .ds .form-control, .ds .form-select, .ds input, .ds select,
  .ds .rpt-filter .form-control, .rpt-filter .form-control-sm, .rpt-filter .form-select-sm,
  div.dataTables_wrapper div.dataTables_filter input.form-control,
  div.dataTables_wrapper div.dataTables_length select.form-select {
    font-size: 10px !important; height: 24px !important; min-height: 0 !important;
    padding: 0 6px !important; line-height: 22px !important;
  }
  .form-select, .form-select-sm { padding-right: 20px !important; background-size: 10px 8px !important; }
  textarea { height: auto !important; line-height: 1.3 !important; padding: 2px 6px !important; }
  /* Select2 draws its own box over every select (main.js upgrades them all). */
  .select2-container--bootstrap-5 .select2-selection, .select2-container .select2-selection,
  .rpt-filter .select2-container .select2-selection {
    min-height: 0 !important; height: 24px !important; padding: 0 !important;
  }
  .select2-container--bootstrap-5 .select2-selection--single .select2-selection__rendered,
  .select2-container .select2-selection--single .select2-selection__rendered,
  .rpt-filter .select2-container .select2-selection--single .select2-selection__rendered {
    font-size: 10px !important; line-height: 22px !important; padding: 0 18px 0 6px !important;
  }
  .select2-container .select2-selection--single .select2-selection__arrow,
  .rpt-filter .select2-container .select2-selection--single .select2-selection__arrow { height: 22px !important; }
  .select2-container--bootstrap-5 .select2-search__field { font-size: 11px !important; }
  .select2-container--bootstrap-5 .select2-results__option,
  .select2-results__option { font-size: 11px !important; padding: 3px 8px !important; }
  .btn, button, .ds .btn, .rpt-filter .btn, .rpt-filter .btn-sm, .rpt-toolbar .btn-sm, .btn-sm {
    font-size: 10px !important; height: 24px !important; min-height: 0 !important;
    padding: 0 8px !important; line-height: 22px !important; gap: 3px !important;
  }
  .rpt-toolbar { margin-bottom: 2px !important; gap: 3px !important; }
  /* DataTables' own length / search / paging / export bar. */
  .dataTables_wrapper, .dataTables_wrapper .dataTables_length, .dataTables_wrapper .dataTables_filter,
  .dataTables_wrapper .dataTables_info, .dataTables_wrapper .dataTables_paginate {
    font-size: 9px !important; padding-top: 0 !important; margin: 0 !important;
  }
  .dt-buttons .btn, .dt-buttons button, .dataTables_paginate .paginate_button,
  .page-link { font-size: 9px !important; padding: 0 6px !important; height: 22px !important; line-height: 20px !important; }
  .dataTables_wrapper > .row { margin: 0 0 2px !important; }
  .dataTables_wrapper > .row > div { padding: 0 2px !important; }

  /* Check boxes (the Detailed Daily Entry column picker alone has 45 of them). */
  input[type=checkbox], input[type=radio], .form-check-input {
    width: 12px !important; height: 12px !important; min-height: 0 !important; margin-top: 0 !important;
  }
  .form-check { min-height: 0 !important; margin: 0 4px 0 0 !important; padding-left: 16px !important; }
  .col-picker { max-height: 44px !important; overflow-y: auto !important; padding: 2px 4px !important; line-height: 1.3 !important; }
  .col-picker label { font-size: 8px !important; margin: 0 6px 0 0 !important; white-space: nowrap !important; }

  /* Cards, KPI tiles, alerts. */
  .card, .ds-card { margin-bottom: 4px !important; border-radius: 6px !important; }
  .card-body, .ds-card-body, .ds .ds-card-body { padding: 4px !important; }
  .card-header, .card-footer, .ds-card-header { padding: 2px 6px !important; font-size: 10px !important; }
  .ds .ds-kpi { min-height: 0 !important; padding: 4px 6px !important; gap: 0 !important; border-radius: 6px !important; }
  .rpt-kpis { grid-template-columns: repeat(auto-fill, minmax(120px, 1fr)) !important; gap: 3px !important; margin-bottom: 3px !important; }
  .rpt-kpi { padding: 2px 5px !important; gap: 4px !important; }
  .rpt-kpi .k-ico { width: 18px !important; height: 18px !important; font-size: 9px !important; }
  .rpt-kpi .k-label { font-size: 8px !important; }
  .rpt-kpi .k-num { font-size: 11px !important; }
  .rpt-kpi .k-sub { font-size: 7px !important; }
  /* The pages' own tile classes (tracking, environment, access, analytics, duplicate analyser). */
  .stat-card, .trk-tile, .home-trk-tile, .sa-kpi, .pr-kpi, .att-kpi, .em-kpi, .dup-tile, .rpt-stat,
  .qa-card, .quick-card {
    min-height: 0 !important; height: auto !important; padding: 4px 6px !important; gap: 5px !important;
    border-radius: 6px !important; margin-bottom: 3px !important;
  }
  .stat-card-value, .rpt-stat-value, .dup-tile-val, .trk-tile .v, .trk-tile .num, .em-kpi .v,
  .sa-kpi .v, .pr-kpi .v, .att-kpi .v { font-size: 14px !important; line-height: 1.1 !important; }
  .stat-card-label, .rpt-stat-label, .dup-tile-lab, .dup-tile-note, .trk-tile .l { font-size: 8px !important; line-height: 1.1 !important; }
  .stat-card-icon, .dup-tile-icon { width: 22px !important; height: 22px !important; font-size: 10px !important; border-radius: 5px !important; }
  /* Rows the pages keep on one line (kpi strip, filter form) wrap instead of scrolling the whole page
     sideways; their cards drop to a phone-sized tile. */
  .kpi-row, form.flex-nowrap, .fs-filter-form, .filter-panel-form { flex-wrap: wrap !important; overflow: visible !important; gap: 3px !important; }
  .kpi-col { flex: 1 1 110px !important; min-width: 100px !important; }
  .kpi-card { padding: 4px 6px !important; gap: 5px !important; align-items: center !important; border-radius: 6px !important; }
  .kpi-icon { width: 22px !important; height: 22px !important; flex: 0 0 22px !important; font-size: 10px !important; }
  .kpi-value { font-size: 13px !important; }
  .kpi-label, .kpi-sub { font-size: 8px !important; margin: 0 !important; }
  .filter-panel-form .filter-field { min-width: 70px !important; flex: 1 1 70px !important; }
  .filter-panel-header { margin-bottom: 2px !important; }
  /* Activity Log's own cards. */
  .al-card { padding: 6px 8px !important; border-radius: 8px !important; margin-bottom: 4px !important; }
  .al-head { margin-bottom: 4px !important; gap: 6px !important; }
  .al-head-icon, .al-kpi-icon { width: 22px !important; height: 22px !important; flex: 0 0 22px !important; font-size: 10px !important; border-radius: 6px !important; }
  .al-kpis { grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)) !important; gap: 4px !important; margin-bottom: 4px !important; }
  .al-kpi { gap: 6px !important; }
  .al-kpi-value { font-size: 14px !important; }
  .al-kpi-label, .al-kpi-delta { font-size: 8.5px !important; }
  /* Trip report's summary figures are bare spans: lay them out as small chips. */
  .rpt-stat { display: inline-flex !important; align-items: baseline !important; gap: 4px !important; margin: 0 4px 3px 0 !important;
    background: #fff !important; border: 1px solid #e3e8ef !important; border-radius: 6px !important; padding: 2px 8px !important; }
  .rpt-stat-value { font-size: 12px !important; font-weight: 700 !important; }
  .rpt-stat-label { font-size: 8.5px !important; }
  /* The tap target that opens a collapsed filter bar (added by the script below). */
  .bims-filter-toggle { display: block !important; width: 100% !important; text-align: left !important; margin: 0 0 3px !important;
    background: #f4eefc !important; border: 1px solid #e7e0f3 !important; border-radius: 6px !important; color: #1b3a6b !important;
    font-weight: 600 !important; }
  table img { max-height: 32px !important; width: auto !important; max-width: 60px !important; }
  .bims-nw { white-space: nowrap !important; }
  .alert { padding: 2px 6px !important; margin: 2px 0 !important; font-size: 9px !important; }
  .badge, .ds-badge, .rpt-pill { font-size: 8px !important; padding: 1px 4px !important; }
  .row { --bs-gutter-x: 4px !important; --bs-gutter-y: 4px !important; }
  .mb-3, .mb-4, .my-3, .my-4 { margin-bottom: 4px !important; }
  .mt-3, .mt-4, .my-3, .my-4 { margin-top: 4px !important; }
  .p-3, .p-4 { padding: 6px !important; }

  /* The data tables. The design system sets th/td sizes itself, so the cells are named, not just the table. */
  table, .table, .rpt-table, .lfs-table { font-size: 10px !important; }
  table th, table td, .rpt-table th, .rpt-table td, .lfs-table th, .lfs-table td,
  .ds table.ds-grid thead th, .ds table.ds-grid tbody td, .ds table.ds-grid tfoot td,
  .ds table.ds-entry thead th, .ds table.ds-entry tbody td {
    font-size: 10px !important; line-height: 1.2 !important; padding: 2px 4px !important;
    height: auto !important; min-height: 0 !important;
  }
  table thead th { font-size: 9px !important; }
  table th .btn, table td .btn, table td .form-control, table td .form-select { height: 20px !important; line-height: 18px !important; }
  .rpt-scroll { max-height: 82vh !important; }
  .table-responsive { margin-bottom: 2px !important; }
  hr { margin: 3px 0 !important; }
  .modal-body, .modal-header, .modal-footer { padding: 4px 8px !important; }
`;

/**
 * Pages size some small print (KPI captions, legends, chips) in rem, which the stylesheet above cannot
 * name one by one: the set is open-ended and some of it is 6px once the page's own rules are shrunk. So a
 * pass raises anything that is drawn smaller than MIN_PX to MIN_PX, on load and again (debounced) as the
 * page builds more rows. It only ever raises a size, so it cannot undo the compacting.
 */
export const MIN_TEXT_PX = 8.5;

/** The script that adds the stylesheet and the floor. Re-adding is harmless. */
export const INJECT_REPORT_COMPACT_CSS = `
  (function() {
    if (window.__bimsCompact) return;
    window.__bimsCompact = true;
    var s = document.createElement("style");
    s.id = "bims-compact-css";
    s.innerHTML = ${JSON.stringify(REPORT_COMPACT_CSS)};
    document.head.appendChild(s);

    var MIN = ${MIN_TEXT_PX};
    function floorText() {
      var els = document.body ? document.body.getElementsByTagName("*") : [];
      for (var i = 0; i < els.length; i++) {
        var e = els[i], own = false;
        for (var n = e.firstChild; n; n = n.nextSibling) {
          if (n.nodeType === 3 && n.nodeValue.trim()) { own = true; break; }
        }
        if (!own) continue;
        var fs = parseFloat(getComputedStyle(e).fontSize);
        if (fs && fs < MIN) e.style.setProperty("font-size", MIN + "px", "important");
      }
    }
    /* A short cell (a date, a code, an amount) never wraps: a date broken over three lines is
       unreadable, and short text cannot make a column wide. Long text (names, narration) still wraps. */
    function keepShortCellsWhole() {
      var cells = document.querySelectorAll("td:not([data-bims]), th:not([data-bims])");
      for (var i = 0; i < cells.length; i++) {
        var c = cells[i];
        c.setAttribute("data-bims", "1");
        if (c.children.length === 0 && c.textContent.length <= 24) c.classList.add("bims-nw");
      }
    }
    /* Once a report is showing rows, its filter bar (up to 250px of a 390px-tall screen) folds into a
       one-line "Filters" bar. Before any rows it stays open, since the filters are what the page is for. */
    function foldFilters() {
      var bar = document.querySelector(".rpt-filter");
      if (!bar || bar.getAttribute("data-bims-fold")) return;
      var row = document.querySelector(".rpt-table tbody tr td:nth-child(2), table.dataTable tbody tr td:nth-child(2)");
      if (!row) return;
      bar.setAttribute("data-bims-fold", "1");
      var t = document.createElement("button");
      t.type = "button";
      t.className = "bims-filter-toggle";
      var open = false;
      function paint() {
        t.textContent = (open ? "\u25B4 Hide filters" : "\u25BE Filters");
        bar.style.setProperty("display", open ? "" : "none", "important");
        if (open) bar.style.removeProperty("display");
      }
      t.addEventListener("click", function () { open = !open; paint(); });
      bar.parentNode.insertBefore(t, bar);
      paint();
    }
    function tidy() { floorText(); keepShortCellsWhole(); foldFilters(); }
    var timer = null;
    function later() { clearTimeout(timer); timer = setTimeout(tidy, 400); }
    tidy();
    if (window.MutationObserver && document.body) {
      new MutationObserver(later).observe(document.body, { childList: true, subtree: true });
    }
  })();
  true;
`;
