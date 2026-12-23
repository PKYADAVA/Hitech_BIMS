/* Farm Map & Route Planner — the browser half.
 *
 * Leaflet draws; the server decides. Nothing here works out a distance: every
 * kilometre on this screen came off a road network through
 * broiler.services.routing, because a straight line between two pins
 * understates a hill road by half and this page is what a travel claim is
 * settled against. When the server says the figures are estimates
 * (`estimated: true`, the straight-line fallback) the panel says so in as
 * many words rather than letting them pass as measurements.
 *
 * Route calculation is deliberate — a button, not a filter change. Providers
 * charge per call and a planner that recalculated on every keystroke would
 * cost money to think with.
 */
window.FarmMapPlanner = (function () {
  "use strict";

  var map = null;
  var markerLayer = null;
  var routeLayer = null;
  var farms = [];          // every mapped farm currently shown
  var missing = [];        // farms with no usable pin
  var coverage = null;     // [south, west, north, east] the router serves; the map frames only inside it
  var selected = new Set();
  var plan = null;         // the last calculated route
  var startPoint = null;   // {label, latitude, longitude} — where the day begins
  var pickingStart = false;
  var startMarker = null;
  var labelLayer = null;   // farm names and leg distances, toggled together
  var baseLayers = {};     // street and satellite
  var page = 1;
  var PAGE_SIZE = 12;

  var farmDistances = {};      // farm_id → km from start (road)
  var distBasis = "";          // "road" or "straight"

  var PRIORITY_COLOUR = { critical: "#dc2626", high: "#ea580c", normal: "#2563eb" };
  var INACTIVE_COLOUR = "#94a3b8";
  var colourMode = "priority"; // "priority" or "visit"

  var VISIT_THRESHOLDS = [
    { days: 3,  colour: "#16a34a" }, // green — visited in last 3 days
    { days: 7,  colour: "#65a30d" }, // lime
    { days: 14, colour: "#ca8a04" }, // yellow
    { days: 21, colour: "#ea580c" }, // orange
    { days: 30, colour: "#dc2626" }, // red
  ];
  var VISIT_NEVER = "#6b7280";       // gray — never visited
  var VISIT_OVERDUE = "#991b1b";     // dark red — >30 days

  // ---- small helpers ------------------------------------------------------

  // The saved route being edited (?edit=<id>), or null when planning a new one.
  var editing = null;
  var distanceAsk = 0;

  function el(id) { return document.getElementById(id); }

  function setSaveEnabled(on) {
    el("fmp-save").disabled = !on;
    var tmpl = el("fmp-save-template");
    if (tmpl) tmpl.disabled = !on;
  }

  function esc(text) {
    // main.js publishes escapeHtml globally; fall back so this file also
    // works on a page that has not loaded it.
    if (window.escapeHtml) return window.escapeHtml(text);
    var d = document.createElement("div");
    d.textContent = text === null || text === undefined ? "" : String(text);
    return d.innerHTML;
  }

  function km(value) {
    return (value === null || value === undefined) ? "—" : Number(value).toFixed(1) + " km";
  }


  function hhmm(minutes) {
    if (minutes === null || minutes === undefined) return "—";
    var m = Math.round(Number(minutes));
    var h = Math.floor(m / 60);
    var rest = m % 60;
    if (h && rest) return h + "h " + String(rest).padStart(2, "0") + "m";
    return h ? h + "h" : rest + "m";
  }

  function csrf() {
    var field = document.querySelector("input[name=csrfmiddlewaretoken]");
    if (field && field.value) return field.value;
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  /* Read a reply that ought to be JSON, and say something useful when it is
     not. A 403 from the CSRF middleware is a page of HTML; parsing it throws,
     and reporting that as "check the network" sends somebody to look at their
     wifi over a missing token. */
  function readJson(response) {
    return response.text().then(function (body) {
      try {
        return { ok: response.ok, data: JSON.parse(body) };
      } catch (err) {
        return { ok: false, data: { error: response.status === 403
          ? "Your session has expired, or this page was left open too long. Reload and try again."
          : "The server returned an unexpected response (" + response.status + ")." } };
      }
    });
  }

  function notify(message, tone) {
    var box = el("fmp-alert");
    box.className = "alert alert-" + (tone || "info");
    box.innerHTML = message;
    box.classList.remove("d-none");
    if (tone === "success") {
      window.setTimeout(function () { box.classList.add("d-none"); }, 6000);
    }
  }

  function clearNotice() { el("fmp-alert").classList.add("d-none"); }

  // ---- map ----------------------------------------------------------------

  function pin(colour, label) {
    var text = (label === undefined || label === "") ? ""
      : '<circle cx="14" cy="14" r="9.5" fill="#fff"/>' +
        '<text x="14" y="18.5" text-anchor="middle" fill="' + colour + '" font-size="13" font-weight="700" font-family="sans-serif">' + label + '</text>';
    var svg = '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="24" viewBox="0 0 28 36">' +
      '<path d="M14 0C6.27 0 0 6.27 0 14c0 10.5 14 22 14 22s14-11.5 14-22C28 6.27 21.73 0 14 0z" fill="' + colour + '"/>' +
      '<circle cx="14" cy="14" r="5" fill="#fff"/>' +
      text + '</svg>';
    return L.divIcon({
      className: "fmp-pin",
      html: svg,
      iconSize: [18, 24], iconAnchor: [9, 24]
    });
  }

  function markerColour(farm) {
    if ((farm.status || "").toLowerCase() !== "active") return INACTIVE_COLOUR;
    if (colourMode === "visit") return visitColour(farm);
    return PRIORITY_COLOUR[farm.priority] || PRIORITY_COLOUR.normal;
  }

  function visitColour(farm) {
    if (!farm.last_visit) return VISIT_NEVER;
    var days = Math.floor((Date.now() - new Date(farm.last_visit).getTime()) / 86400000);
    for (var i = 0; i < VISIT_THRESHOLDS.length; i++) {
      if (days <= VISIT_THRESHOLDS[i].days) return VISIT_THRESHOLDS[i].colour;
    }
    return VISIT_OVERDUE;
  }

  function drawMarkers() {
    markerLayer.clearLayers();
    labelLayer.clearLayers();
    var bounds = [];
    farms.forEach(function (farm) {
      var stop = plan ? planStopFor(farm.id) : null;
      // A farm on the route wears the route pin's colour, so tag and pin agree.
      var colour = stop ? "#2563eb" : selected.has(farm.id) ? "#16a34a" : markerColour(farm);
      var marker = L.marker([farm.latitude, farm.longitude], {
        icon: pin(colour, stop ? stop.sequence : ""),
        title: farm.name
      });
      // Never taller than the map: past that it scrolls inside itself.
      marker.bindPopup(popupShell(farm), {
        minWidth: 250,
        maxHeight: Math.max(160, map.getSize().y - 90),
        autoPanPadding: [20, 20]
      });
      marker.on("popupopen", function () { fillPopup(farm, marker); });
      marker.addTo(markerLayer);
      // The name sits beside the pin permanently rather than on hover: a
      // planner is read to decide which farm to send somebody to, and a map of
      // anonymous dots cannot answer that.
      MapTags.marker([farm.latitude, farm.longitude], {
        id: farm.id, name: farm.name, colour: colour,
        detail: distanceText(farm.id), rank: selected.has(farm.id) ? 2 : 1
      }).addTo(labelLayer);
      bounds.push([farm.latitude, farm.longitude]);
    });
    // Every farm keeps its pin, but a position the router would refuse (swapped, out of
    // range, outside the country) must not decide where the map looks: one swapped pair
    // used to put the whole view over the Arctic.
    if (!plan) frame(bounds, [30, 30]);
    MapTags.refresh(map);
  }

  /* Frame [lat, lng] points on the map without the unusable ones. No usable point keeps
     the view as it is; one centres on it. */
  function frame(points, padding) {
    var shown = FarmGeo.mapView(points, coverage);
    if (shown.mode === "point") map.setView(shown.points[0], 13);
    else if (shown.mode === "bounds") map.fitBounds(shown.points, { padding: padding });
    return shown;
  }

  function distanceText(farmId) {
    return farmDistances[farmId] != null ? km(farmDistances[farmId]) : "";
  }

  function planStopFor(farmId) {
    if (!plan) return null;
    return plan.stops.filter(function (s) { return s.farm_id === farmId; })[0] || null;
  }

  function popupShell(farm) {
    return '<div class="fmp-popup" data-farm="' + farm.id + '">' +
      '<div class="fw-semibold">' + esc(farm.name) + "</div>" +
      '<div class="small text-muted">' + esc(farm.code) + "</div>" +
      '<div class="small mt-1">' +
        "<div><b>Branch:</b> " + esc(farm.branch || "—") + "</div>" +
        "<div><b>Supervisor:</b> " + esc(farm.supervisor || "—") + "</div>" +
        "<div><b>Farmer:</b> " + esc(farm.farmer || "—") + "</div>" +
        "<div><b>Location:</b> " + esc(farm.location || "—") + "</div>" +
        "<div><b>Active batches:</b> " + esc(farm.active_batches) + "</div>" +
      "</div>" +
      '<div class="small mt-2 fmp-popup-batch text-muted">Loading flock…</div>' +
      '<div class="d-flex gap-1 flex-wrap mt-2">' +
        '<a class="btn btn-sm btn-outline-primary" href="' + window.FMP_URLS.farm + '">View Farm</a>' +
        '<button class="btn btn-sm btn-outline-success fmp-pick" data-farm="' + farm.id + '">' +
          (selected.has(farm.id) ? "Remove" : "Add to route") + "</button>" +
        '<a class="btn btn-sm btn-outline-secondary" target="_blank" rel="noopener" ' +
          'href="https://www.google.com/maps/dir/?api=1&destination=' +
          farm.latitude + "," + farm.longitude + '">Navigate</a>' +
      "</div></div>";
  }

  /* The flock arrives after the popup has opened and been panned into view, and
     makes it taller. Handing the filled markup back to Leaflet measures it
     again and moves the map so all of it shows. */
  function refit(marker) {
    var popup = marker.getPopup();
    var node = popup.getElement();
    var body = node && node.querySelector(".fmp-popup");
    if (body && popup.isOpen()) popup.setContent(body.outerHTML);
  }

  function fillPopup(farm, marker) {
    var url = window.FMP_URLS.batch.replace(/0\/batch\/$/, farm.id + "/batch/");
    fetch(url, { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var node = marker.getPopup().getElement();
        if (!node) return;
        var box = node.querySelector(".fmp-popup-batch");
        if (!box) return;
        if (!data.batches || !data.batches.length) {
          box.innerHTML = "No active flock." +
            (data.last_visit ? "<br><b>Last visit:</b> " +
             esc(new Date(data.last_visit).toLocaleDateString()) : "");
          refit(marker);
          return;
        }
        box.innerHTML = data.batches.map(function (b) {
          return '<div class="border-top pt-1 mt-1">' +
            "<div><b>Batch:</b> " + esc(b.batch_no) + "</div>" +
            "<div><b>Age:</b> " + esc(b.age === null ? "—" : b.age + " days") + "</div>" +
            "<div><b>Bird type:</b> " + esc(b.bird_type || "—") + " / " + esc(b.breed || "—") + "</div>" +
            "<div><b>Shed:</b> " + esc(b.shed || "—") + "</div>" +
            "<div><b>Opening:</b> " + esc(b.opening_birds) + " &nbsp; <b>Live:</b> " + esc(b.live_birds) + "</div>" +
            "<div><b>Mortality:</b> " + esc(b.mortality_pct) + "% &nbsp; <b>Avg wt:</b> " + esc(b.avg_weight) + " kg</div>" +
            "<div><b>FCR:</b> " + esc(b.fcr) + " &nbsp; <b>CFCR:</b> " + esc(b.cfcr) + "</div>" +
            "</div>";
        }).join("") +
        (data.last_visit ? '<div class="mt-1"><b>Last visit:</b> ' +
          esc(new Date(data.last_visit).toLocaleDateString()) + "</div>" : "");
        refit(marker);
      })
      .catch(function () {
        var node = marker.getPopup().getElement();
        var box = node && node.querySelector(".fmp-popup-batch");
        if (box) box.textContent = "Could not load the flock details.";
      });
  }

  function drawRoute() {
    routeLayer.clearLayers();
    if (!plan) return;
    var line = decodeGeometry(plan.geometry);
    if (line && line.length) {
      L.polyline(line, { color: "#1d4ed8", weight: 4, opacity: .8 }).addTo(routeLayer);
      frame(line, [30, 30]);
    }
    // A numbered pin per stop, and the leg distance written on the leg — the
    // "distance labels between stops" the summary panel repeats in words.
    var previous = null;
    plan.stops.forEach(function (stop) {
      if (stop.latitude === null || stop.longitude === null) return;
      // A round trip ends where it began: one pin there, still numbered as the start.
      var first = plan.stops[0];
      var backAtStart = stop !== first && stop.kind !== "farm" &&
        stop.latitude === first.latitude && stop.longitude === first.longitude;
      if (!backAtStart) {
        L.marker([stop.latitude, stop.longitude], {
          icon: pin(stop.kind === "farm" ? "#2563eb" : "#16a34a", stop.sequence)
        }).bindTooltip(stop.label, { direction: "top" }).addTo(routeLayer);
      }
      // The leg distance written on the leg, halfway along it. The panel says
      // the same numbers, but a distance beside the road it belongs to is the
      // thing somebody actually reads off a map.
      if (previous && stop.leg_distance_km) {
        L.marker([(previous[0] + stop.latitude) / 2,
                  (previous[1] + stop.longitude) / 2], {
          icon: L.divIcon({ className: "", html: '<span class="fmp-leg">' +
                            km(stop.leg_distance_km) + "</span>",
                            iconSize: [0, 0], iconAnchor: [18, 7] }),
          interactive: false
        }).addTo(labelLayer);
      }
      previous = [stop.latitude, stop.longitude];
    });
    MapTags.refresh(map);
  }

  function decodeGeometry(geometry) {
    if (!geometry) return null;
    if (geometry.type === "points") return geometry.coordinates;
    if (geometry.type === "geojson") {
      return geometry.coordinates.map(function (c) { return [c[1], c[0]]; });
    }
    if (geometry.type === "polyline" && geometry.encoded) {
      return decodePolyline(geometry.encoded);
    }
    return null;
  }

  // Google's encoded-polyline format, which OSRM also speaks. Small enough to
  // carry here rather than add a dependency for.
  function decodePolyline(str, precision) {
    var index = 0, lat = 0, lng = 0, coordinates = [], shift, result, byte;
    var factor = Math.pow(10, precision === undefined ? 5 : precision);
    while (index < str.length) {
      byte = null; shift = 0; result = 0;
      do { byte = str.charCodeAt(index++) - 63; result |= (byte & 0x1f) << shift; shift += 5; }
      while (byte >= 0x20);
      lat += ((result & 1) ? ~(result >> 1) : (result >> 1));
      shift = 0; result = 0;
      do { byte = str.charCodeAt(index++) - 63; result |= (byte & 0x1f) << shift; shift += 5; }
      while (byte >= 0x20);
      lng += ((result & 1) ? ~(result >> 1) : (result >> 1));
      coordinates.push([lat / factor, lng / factor]);
    }
    return coordinates;
  }

  // ---- panels -------------------------------------------------------------

  /* What the search box leaves standing. Name, code and supervisor, because
     those are the three things somebody knows about a farm when they are
     looking for it — and a selected farm is never hidden, or unticking it
     would mean clearing the search first. */
  function pickerRows() {
    var term = (el("fmp-search").value || "").trim().toLowerCase();
    if (!term) return farms;
    return farms.filter(function (f) {
      if (selected.has(f.id)) return true;
      return (f.name + " " + f.code + " " + (f.supervisor || ""))
        .toLowerCase().indexOf(term) !== -1;
    });
  }

  function renderPicker() {
    var box = el("fmp-picker");
    var rows = pickerRows();
    if (!farms.length) {
      box.innerHTML = '<div class="text-muted small p-2">No farms match these filters.</div>';
      return;
    }
    if (!rows.length) {
      box.innerHTML = '<div class="text-muted small p-2">No farm matches that search.</div>';
      return;
    }
    box.innerHTML = rows.map(function (f) {
      return '<label class="d-flex align-items-start gap-2 py-1 px-1">' +
        '<input type="checkbox" class="form-check-input fmp-check" value="' + f.id + '"' +
        (selected.has(f.id) ? " checked" : "") + ">" +
        '<span class="small"><span class="fw-semibold">' + esc(f.name) + "</span>" +
        '<span class="d-block text-muted">' + esc(f.code) + " · " + esc(f.supervisor || "—") + "</span></span>" +
        (f.priority !== "normal"
          ? '<span class="badge ms-auto badge-priority-' + esc(f.priority) + '">' + esc(f.priority) + "</span>"
          : "") +
        "</label>";
    }).join("");
  }

  function renderSummary() {
    var box = el("fmp-summary");
    if (!plan) {
      box.innerHTML = '<div class="text-muted small p-2">Select farms and choose ' +
        "<strong>Calculate Route</strong>.</div>";
      return;
    }
    var estimate = plan.estimated
      ? '<div class="alert alert-warning py-2 px-2 small mb-2">' +
        "These distances are <b>estimates</b>: " +
        (plan.estimate_reason ? esc(plan.estimate_reason).replace(/\.$/, "") : "the routing service could not be reached") +
        ", so they are straight-line figures with a road allowance, not " +
        "road distances. Do not settle a travel claim on them.</div>"
      : "";
    var snaps = (plan.snap_warnings || []).length
      ? '<div class="alert alert-' + (plan.snap_review ? "warning" : "info") + ' py-2 px-2 small mb-2"><b>' +
        (plan.snap_review ? "Check these positions" : "Position note") + "</b><ul class=\"mb-0 ps-3\">" +
        plan.snap_warnings.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") + "</ul></div>"
      : "";
    var notes = (plan.priority_notes || []).length
      ? '<div class="alert alert-info py-2 px-2 small mb-2"><b>Priority route</b><ul class="mb-0 ps-3">' +
        plan.priority_notes.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") +
        "</ul></div>"
      : "";
    var last = plan.stops[plan.stops.length - 1];
    var head = '<div class="small mb-2">' +
      line("fa-flag", "Start Point", esc(plan.stops[0].label), "text-success") +
      line("fa-flag-checkered", "End Point", esc(last.label), "text-danger") +
      line("fa-tractor", "Total Farms", plan.farm_count) +
      line("fa-road", "Total Distance", km(plan.distance_km)) +
      line("fa-clock", "Estimated Time", hhmm(plan.minutes)) +
      line("fa-route", "Route Mode", esc(modeLabel())) +
      line("fa-satellite-dish", "Measured By",
           esc(plan.basis === "road" ? plan.provider + " (road)" : "straight line")) +
      (plan.calculated_at
        ? line("fa-clock-rotate-left", "Calculated At",
               esc(new Date(plan.calculated_at).toLocaleString()))
        : "") +
      line("fa-traffic-light", "Live Traffic",
           plan.traffic && plan.traffic !== "none" ? esc(plan.traffic) : "Not included") +
      "</div>";
    var order = '<div class="fw-semibold small mt-2 mb-1">Visit Order (' +
      (plan.arranged ? "as you arranged it" : "suggested by the planner") + ")</div>" +
      (plan.arranged ? "" : '<div class="text-muted small mb-1">The suggested order comes from a heuristic ' +
        "(a good order, not a proven shortest tour).</div>") +
      // What the figures are, said from the answer itself: road distances only when a
      // router measured them, straight-line estimates when it fell back.
      '<div class="text-muted small mb-1" id="fmp-basis-note">' + esc(FarmGeo.basisSentence(plan)) + "</div>" +
      '<div class="text-muted small mb-1">Drag a farm, or use the arrows, to change the order.</div>' +
      plan.stops.map(function (s) {
        var move = s.kind !== "farm" ? "" :
          '<span class="ms-2 text-nowrap">' +
          '<button type="button" class="btn btn-sm btn-link p-0" data-move="-1" data-farm="' + s.farm_id + '" title="Visit earlier"><i class="fas fa-arrow-up"></i></button> ' +
          '<button type="button" class="btn btn-sm btn-link p-0" data-move="1" data-farm="' + s.farm_id + '" title="Visit later"><i class="fas fa-arrow-down"></i></button> ' +
          '<button type="button" class="btn btn-sm btn-link p-0 text-danger" data-move="0" data-farm="' + s.farm_id + '" title="Remove this stop"><i class="fas fa-xmark"></i></button></span>';
        return '<div class="fmp-seq ' + (s.kind === "farm" ? "" : "is-" + s.kind) + '"' +
          (s.kind === "farm" ? ' draggable="true" data-stop="' + s.farm_id + '"' : "") + ">" +
          '<span class="no">' + s.sequence + "</span>" +
          '<span class="nm">' + esc(s.label) +
          (s.kind === "start" ? " (Start)" : s.kind === "end" ? " (End)" : "") + "</span>" +
          '<span class="km">' + (s.leg_distance_km ? km(s.leg_distance_km) : "—") +
          (s.leg_minutes ? '<span class="d-block text-muted fw-normal">' + hhmm(s.leg_minutes) + "</span>" : "") +
          "</span>" + move +
          "</div>";
      }).join("");
    var share = '<div class="d-flex gap-2 mt-3 pt-2 border-top">' +
      '<button class="btn btn-sm btn-outline-success flex-fill" data-share="whatsapp" title="Share via WhatsApp">' +
        '<i class="fab fa-whatsapp me-1"></i>Share</button>' +
      '<button class="btn btn-sm btn-outline-primary flex-fill" data-share="navigate" title="Open in Google Maps">' +
        '<i class="fas fa-map-location-dot me-1"></i>Navigate</button>' +
      '<button class="btn btn-sm btn-outline-secondary flex-fill" data-share="copy" title="Copy route text">' +
        '<i class="fas fa-copy me-1"></i>Copy</button>' +
      '<button class="btn btn-sm btn-outline-secondary flex-fill" data-share="csv" title="Download the route plan">' +
        '<i class="fas fa-download me-1"></i>CSV</button>' +
      "</div>";
    box.innerHTML = estimate + snaps + notes + head + order + share;
  }

  function line(icon, label, value, tone) {
    return '<div class="d-flex justify-content-between align-items-center py-1">' +
      '<span class="text-muted"><i class="fas ' + icon + ' me-2"></i>' + label + "</span>" +
      '<b class="' + (tone || "") + '">' + value + "</b></div>";
  }

  function modeLabel() {
    var select = el("f-mode");
    return select.options[select.selectedIndex].textContent.trim();
  }

  function renderTable() {
    var body = el("fmp-body");
    var rows = farms.concat([]);
    if (!rows.length) {
      body.innerHTML = '<tr><td colspan="14" class="text-center text-muted py-4">' +
        "No farms match these filters.</td></tr>";
      el("fmp-count").textContent = "";
      el("fmp-pager").innerHTML = "";
      return;
    }
    // With a route in hand the list reads in visiting order, because that is
    // the order the day happens in.
    var seq = {};
    if (plan) {
      plan.stops.forEach(function (s) { if (s.farm_id) seq[s.farm_id] = s.sequence; });
      rows.sort(function (a, b) {
        return (seq[a.id] || 9999) - (seq[b.id] || 9999) || a.name.localeCompare(b.name);
      });
    }

    var pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
    if (page > pages) page = pages;
    var slice = rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

    body.innerHTML = slice.map(function (f) {
      var stop = planStopFor(f.id);
      return "<tr>" +
        '<td class="text-center">' +
          (stop ? '<span class="badge bg-primary">' + stop.sequence + "</span>"
                : '<span class="text-muted">—</span>') + "</td>" +
        "<td>" + esc(f.code) + "</td><td>" + esc(f.name) + "</td>" +
        "<td>" + esc(f.branch || "—") + "</td><td>" + esc(f.supervisor || "—") + "</td>" +
        "<td>" + esc(f.batch_code || "—") +
          (f.batch_age !== null && f.batch_age !== undefined
            ? '<span class="d-block text-muted small">' + f.batch_age + " days</span>" : "") +
        "</td>" +
        '<td class="ds-num text-end">' + (f.live_birds ? Number(f.live_birds).toLocaleString("en-IN") : "—") + "</td>" +
        '<td class="ds-mid"><span class="badge badge-priority-' + esc(f.priority) + '">' +
          esc(f.priority.charAt(0).toUpperCase() + f.priority.slice(1)) + "</span></td>" +
        '<td class="ds-num text-end">' +
          (farmDistances[f.id] != null
            ? km(farmDistances[f.id]) + (distBasis === "straight" ? ' <span class="badge bg-warning text-dark" style="font-size:.55rem">est</span>' : "")
            : "—") + "</td>" +
        '<td class="ds-num text-end">' + (stop ? km(stop.leg_distance_km) : "—") + "</td>" +
        '<td class="ds-num text-end">' + (stop ? km(stop.cumulative_distance_km) : "—") + "</td>" +
        '<td class="ds-num text-end">' + (stop ? hhmm(stop.leg_minutes) : "—") + "</td>" +
        '<td class="ds-mid">' + (f.last_visit
            ? esc(new Date(f.last_visit).toLocaleDateString("en-GB")) : "—") + "</td>" +
        '<td class="ds-mid text-center"><div class="btn-group btn-group-sm">' +
          '<button class="btn btn-outline-secondary fmp-focus" data-farm="' + f.id +
            '" title="Show on map"><i class="fas fa-eye"></i></button>' +
          '<a class="btn btn-outline-secondary" target="_blank" rel="noopener" title="Navigate" href="' +
            "https://www.google.com/maps/dir/?api=1&destination=" + f.latitude + "," + f.longitude +
          '"><i class="fas fa-paper-plane"></i></a>' +
        "</div></td></tr>";
    }).join("");

    var from = (page - 1) * PAGE_SIZE + 1;
    var to = Math.min(page * PAGE_SIZE, rows.length);
    el("fmp-count").textContent = "Showing " + from + " to " + to + " of " +
      rows.length + " farms";
    renderPager(pages);
  }

  function renderPager(pages) {
    var list = el("fmp-pager");
    if (pages < 2) { list.innerHTML = ""; return; }
    var html = '<li class="page-item ' + (page === 1 ? "disabled" : "") +
      '"><a class="page-link fmp-page" data-page="' + (page - 1) + '" href="#">&lsaquo;</a></li>';
    for (var i = 1; i <= pages; i++) {
      html += '<li class="page-item ' + (i === page ? "active" : "") +
        '"><a class="page-link fmp-page" data-page="' + i + '" href="#">' + i + "</a></li>";
    }
    html += '<li class="page-item ' + (page === pages ? "disabled" : "") +
      '"><a class="page-link fmp-page" data-page="' + (page + 1) + '" href="#">&rsaquo;</a></li>';
    list.innerHTML = html;
  }

  function renderMissing() {
    var card = el("fmp-missing-card");
    var body = el("fmp-missing-body");
    // The count rides on the card's own header rather than a summary tile:
    // farms without a pin are an exception to deal with, not a statistic to
    // watch, and the card only appears when there are any.
    var header = card.querySelector(".card-header");
    // A count beside the map as well as the card below it. The card sits under
    // the farm list, which on a phone is a long way from the thing the reader
    // is looking at when they wonder why a farm is not on it.
    var chip = el("fmp-missing-chip");
    var chipCount = el("fmp-missing-count");
    if (chip) chip.classList.toggle("d-none", !missing.length);
    if (chipCount) chipCount.textContent = missing.length;

    if (!missing.length) { card.classList.add("d-none"); return; }
    card.classList.remove("d-none");
    if (header) {
      header.innerHTML = '<i class="fas fa-location-crosshairs"></i> GPS Missing ' +
        '<span class="badge bg-danger ms-1">' + missing.length + "</span>";
    }
    body.innerHTML = missing.map(function (f) {
      return "<tr><td>" + esc(f.code) + "</td><td>" + esc(f.name) + "</td>" +
        "<td>" + esc(f.branch || "—") + "</td><td>" + esc(f.supervisor || "—") + "</td>" +
        '<td class="text-center"><a class="btn btn-sm btn-outline-danger" href="' +
        window.FMP_URLS.capture + '">Capture GPS</a></td></tr>';
    }).join("");
  }

  function renderCounts() {
    el("s-selected").textContent = selected.size;
    el("s-visits").textContent = plan ? plan.farm_count : selected.size;
    el("s-distance").textContent = plan ? km(plan.distance_km) : "—";
    el("s-time").textContent = plan ? hhmm(plan.minutes) : "—";
    el("s-distance-sub").textContent = plan
      ? (plan.estimated ? "straight-line estimate" : "by road")
      : "Planned distance";
    // Distance per stop, which is the figure that says whether a round is a
    // tight morning or a day of driving between three farms.
    el("s-avg").textContent = (plan && plan.farm_count)
      ? km(plan.distance_km / plan.farm_count) : "—";
  }

  function renderAll() {
    renderPicker(); renderSummary(); renderTable(); renderMissing(); renderCounts();
    drawMarkers(); drawRoute();
  }

  /* Where the round starts. The chosen branch's own pin by default — that is
     the head office, and it is what a supervisor's day actually begins from —
     but a start dropped on the map wins, because somebody setting off from
     home is a normal Tuesday and not an exception worth a master record. */
  function branchStart() {
    var id = el("f-branch").value;
    var point = id && window.FMP_BRANCH_POINTS ? window.FMP_BRANCH_POINTS[id] : null;
    if (!point) return null;
    return { label: point.name, latitude: point.latitude, longitude: point.longitude };
  }

  function currentStart() { return startPoint || branchStart(); }

  /* The other way to set the start point — this device's own GPS fix, for a
     supervisor whose day genuinely starts wherever they are standing rather
     than at the branch office or a point picked by eye on the map. */
  function useMyLocation() {
    var button = el("fmp-my-location");
    if (!navigator.geolocation) {
      notify("This browser cannot provide a GPS location. Use “Set on map” instead.", "warning");
      return;
    }
    // Browsers refuse the GPS prompt entirely on a plain http:// origin that
    // is not localhost — e.g. this page opened by IP over the office Wi-Fi
    // (http://192.168.x.x:8000). That refusal looks identical to "permission
    // denied" from getCurrentPosition, so it is caught here first, where it
    // can be named for what it actually is rather than blamed on the user.
    if (!window.isSecureContext) {
      notify("Your device's location can only be shared over a secure (https://) "
        + "connection — this page is open over plain http. Use “Set on map” instead, "
        + "or open this page over https.", "warning");
      return;
    }
    if (pickingStart) { el("fmp-set-start").click(); }
    clearNotice();
    button.disabled = true;
    var original = button.innerHTML;
    button.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Locating…';
    navigator.geolocation.getCurrentPosition(function (position) {
      startPoint = { label: "My Location", source: "gps",
                     latitude: Number(position.coords.latitude.toFixed(6)),
                     longitude: Number(position.coords.longitude.toFixed(6)) };
      plan = null;
      setSaveEnabled(false);
      map.setView([startPoint.latitude, startPoint.longitude], Math.max(map.getZoom(), 12));
      renderStart(); renderSummary(); renderTable(); drawRoute();
      fetchDistances();
      button.disabled = false;
      button.innerHTML = original;
    }, function (error) {
      // POSITION_UNAVAILABLE is what a desktop browser reports when the OS
      // itself has location turned off (Windows Settings > Privacy >
      // Location) — the site permission can be "Allow" and this still fires,
      // so it needs its own message rather than folding into a generic one.
      button.disabled = false;
      button.innerHTML = original;
      if (error.code === error.PERMISSION_DENIED) {
        // A browser also says "denied" when the device's Location switch is off; the
        // site's own permission state, where offered, tells the two apart.
        var asked = navigator.permissions && navigator.permissions.query
          ? navigator.permissions.query({ name: "geolocation" }).then(function (s) { return s.state; }, function () { return ""; })
          : Promise.resolve("");
        asked.then(function (state) { notify(esc(FarmGeo.gpsFailure(error, true, state)), "warning"); });
        return;
      }
      var message = error.code === error.POSITION_UNAVAILABLE
        ? "This device could not get a location — check that Location is turned on "
          + "in your device's system settings (on a computer, Windows: Settings > Privacy & security "
          + "> Location), then try again. Or use “Set on map” instead."
        : "Timed out waiting for a location. Try again, or use “Set on map” instead.";
      notify(message, "warning");
    }, { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
  }

  function renderStart() {
    var point = currentStart();
    var label = el("fmp-start-label");
    var hint = el("fmp-start-hint");
    if (point) {
      label.textContent = point.label;
      label.className = "badge bg-dark";
      hint.textContent = !startPoint ? "(branch office)"
        : startPoint.source === "gps" ? "(this device's location)"
        : startPoint.source === "handover" ? "(from Farm Distance Finder)"
        : startPoint.source === "saved" ? "(saved with the route)" : "(set on the map)";
    } else {
      label.textContent = "not set";
      label.className = "badge bg-danger";
      hint.textContent = "Choose a branch that has a location, or set one on the map.";
    }
    if (startMarker) { map.removeLayer(startMarker); startMarker = null; }
    if (point) {
      startMarker = L.marker([point.latitude, point.longitude],
                             { icon: pin("#0f172a", "S") })
        .bindTooltip(point.label + " (start)", { direction: "top" }).addTo(map);
    }
  }

  // ---- data ---------------------------------------------------------------

  function filters() {
    return {
      branch: el("f-branch").value,
      supervisor: el("f-supervisor").value,
      farm_status: el("f-status").value,
      batch_status: el("f-batch").value,
      priority: el("f-priority").value
    };
  }

  function load() {
    var query = new URLSearchParams(filters()).toString();
    return fetch(window.FMP_URLS.data + "?" + query, { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        farms = data.farms || [];
        missing = data.gps_missing || [];
        coverage = data.coverage || null;
        el("s-total").textContent = data.counts.total;
        // A farm that has dropped out of the filter cannot stay selected, or a
        // route would be calculated over something nobody can see.
        var visible = new Set(farms.map(function (f) { return f.id; }));
        selected = new Set(Array.from(selected).filter(function (id) { return visible.has(id); }));
        plan = null;
        page = 1;
        setSaveEnabled(false);
        renderAll();
        fetchDistances();
        // Said once, by name. Their recorded positions are not touched here.
        var wrong = farms.filter(function (f) { return !FarmGeo.plausible(f.latitude, f.longitude, coverage); });
        if (wrong.length) {
          notify("<b>" + wrong.length + " farm(s) have a position outside the area the routing map covers</b> " +
            "(swapped or wrong) and are left out of the map view: " +
            wrong.slice(0, 6).map(function (f) { return esc(f.name); }).join(", ") +
            (wrong.length > 6 ? " and " + (wrong.length - 6) + " more" : "") +
            ". Correct them in Farm Geo Positioning.", "warning");
        }
      })
      .catch(function () { notify("Could not load the farms for this map.", "danger"); });
  }

  function calculate(keepOrder) {
    if (!selected.size) {
      notify("Select at least one farm before calculating a route.", "warning");
      return;
    }
    clearNotice();
    var button = el("fmp-calculate");
    button.disabled = true;
    button.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Calculating…';
    // A calculation saves nothing, and this page words its own failure just below, so it
    // carries X-Bims-Own-Errors: otherwise main.js answers a 5xx with "The server could not
    // save that", which is false here.
    return fetch(window.FMP_URLS.calculate, FarmGeo.postInit(csrf(), Object.assign({
      farm_ids: Array.from(selected),
      branch: el("f-branch").value,
      mode: el("f-mode").value,
      roundtrip: el("fmp-roundtrip").checked,
      keep_order: keepOrder === true
    }, startPoint ? {
      start_label: startPoint.label,
      start_latitude: startPoint.latitude,
      start_longitude: startPoint.longitude
    } : {}))).then(readJson).then(function (result) {
      if (!result.ok) {
        notify(esc(result.data.error || "The route could not be calculated."), "danger");
        return;
      }
      plan = result.data;
      plan.arranged = keepOrder === true;
      setSaveEnabled(true);
      if (plan.estimated) {
        notify("Routing service unavailable — showing straight-line estimates.", "warning");
      }
      renderAll();
    }).catch(function () {
      notify("The route could not be calculated. Check the network and try again.", "danger");
    }).finally(function () {
      button.disabled = false;
      button.innerHTML = '<i class="fas fa-route"></i> Calculate Route';
    });
  }

  function save() {
    if (!plan) return;
    var body = {
      plan: plan,
      branch: el("f-branch").value,
      supervisor: el("f-supervisor").value,
      mode: el("f-mode").value,
      date: window.FMP_TODAY,
      roundtrip: el("fmp-roundtrip").checked
    };
    if (editing) {
      // The filters are for choosing farms; "All" must not strip the route of
      // the branch and supervisor it was saved under.
      body.branch = body.branch || editing.branch_id;
      body.supervisor = body.supervisor || editing.supervisor_id;
      body.name = el("fmp-edit-name").value;
      body.date = el("fmp-edit-date").value;
      body.version = editing.version;
    }
    var button = el("fmp-save");
    button.disabled = true;
    fetch(editing ? window.FMP_URLS.update : window.FMP_URLS.save, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: JSON.stringify(body)
    }).then(readJson).then(function (result) {
      button.disabled = !plan;
      if (!result.ok) {
        notify(esc(result.data.error || "The route could not be saved."), "danger");
        return;
      }
      var told = "Route <b>" + esc(result.data.route_no) + "</b> " +
        (editing ? "updated" : "saved") + " — " + km(result.data.distance_km) + ".";
      if (editing) {
        editing.version = result.data.version;
        told += ' <a class="alert-link" href="' + window.FMP_URLS.history +
                '">Back to Route History</a>';
      }
      notify(told, "success");
    }).catch(function () {
      button.disabled = !plan;
      notify("The route could not be saved.", "danger");
    });
  }

  // ---- editing a saved route ------------------------------------------------

  function readEditing() {
    var node = el("fmp-edit");
    return node ? JSON.parse(node.textContent) : null;
  }

  /* Before the farms load: the round's own start, mode and return leg. */
  function prepareEditing() {
    el("f-mode").value = editing.mode;
    el("fmp-roundtrip").checked = editing.roundtrip;
    if (editing.start) {
      startPoint = { label: editing.start.label, source: "saved",
                     latitude: editing.start.latitude, longitude: editing.start.longitude };
    }
  }

  /* After they load: tick its farms in their saved order and measure it. */
  function openForEditing() {
    var visible = new Set(farms.map(function (f) { return f.id; }));
    var kept = editing.farm_ids.filter(function (id) { return visible.has(id); });
    selected = new Set(kept);
    page = 1;
    renderAll();
    if (kept.length) calculate(true);
    var gone = editing.farm_ids.length - kept.length;
    if (gone) {
      notify(gone + " farm(s) on this route are no longer on the map (no GPS position " +
             "or no longer available). Applying changes will remove them.", "warning");
    }
  }

  // ---- templates -----------------------------------------------------------

  function loadTemplates() {
    fetch(window.FMP_URLS.templates, { credentials: "same-origin" })
      .then(readJson)
      .then(function (result) {
        if (!result.ok) return;
        var select = el("f-template");
        var val = select.value;
        select.innerHTML = '<option value="">— Load Template —</option>';
        (result.data.templates || []).forEach(function (t) {
          var opt = document.createElement("option");
          opt.value = t.id;
          opt.textContent = t.name + " (" + t.farm_count + " farms, " + t.distance_km + " km)";
          select.appendChild(opt);
        });
        if (val) select.value = val;
      });
  }

  function loadTemplate(templateId) {
    if (!templateId) return;
    var url = window.FMP_URLS.loadTemplate.replace(/\/0\//, "/" + templateId + "/");
    fetch(url, { credentials: "same-origin" })
      .then(readJson)
      .then(function (result) {
        if (!result.ok) {
          notify(esc(result.data.error || "Could not load the template."), "danger");
          return;
        }
        var data = result.data;
        if (data.branch_id) el("f-branch").value = data.branch_id;
        if (data.supervisor_id) el("f-supervisor").value = data.supervisor_id;
        if (data.mode) el("f-mode").value = data.mode;
        selected.clear();
        (data.farm_ids || []).forEach(function (id) { selected.add(id); });
        plan = null;
        page = 1;
        renderAll();
        notify("Template <b>" + esc(data.template_name) + "</b> loaded — " +
          data.farm_ids.length + " farms selected. Press <b>Calculate Route</b> to plan.", "info");
      })
      .catch(function () { notify("Could not load the template.", "danger"); });
  }

  function saveAsTemplate() {
    var name = window.prompt("Template name:");
    if (!name || !name.trim()) return;
    var body = {
      template_name: name.trim(),
      plan: plan,
      branch: el("f-branch").value,
      supervisor: el("f-supervisor").value,
      mode: el("f-mode").value,
      date: window.FMP_TODAY,
      roundtrip: el("fmp-roundtrip").checked
    };
    fetch(window.FMP_URLS.saveTemplate, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: JSON.stringify(body)
    }).then(readJson).then(function (result) {
      if (!result.ok) {
        notify(esc(result.data.error || "Could not save template."), "danger");
        return;
      }
      notify("Template <b>" + esc(result.data.template_name) + "</b> saved.", "success");
      loadTemplates();
    }).catch(function () { notify("Could not save the template.", "danger"); });
  }

  // ---- live supervisor overlay ---------------------------------------------

  var liveLayer = null;
  var liveInterval = null;
  var liveActive = false;

  function supervisorIcon(name, status) {
    var bg = status === "moving" ? "#16a34a" : status === "idle" ? "#ca8a04" : "#64748b";
    return L.divIcon({
      className: "",
      html: '<div style="background:' + bg + ';color:#fff;padding:2px 6px;border-radius:1rem;' +
        'font-size:.7rem;font-weight:600;white-space:nowrap;border:2px solid #fff;' +
        'box-shadow:0 1px 4px rgba(0,0,0,.3);display:flex;align-items:center;gap:4px;">' +
        '<i class="fas fa-user" style="font-size:.6rem"></i>' + esc(name) + "</div>",
      iconSize: null, iconAnchor: [12, 12]
    });
  }

  function refreshLiveOverlay() {
    fetch(window.FMP_URLS.liveSupervisors, { credentials: "same-origin" })
      .then(readJson)
      .then(function (result) {
        if (!result.ok || !liveActive) return;
        liveLayer.clearLayers();
        (result.data.supervisors || []).forEach(function (s) {
          var ago = s.recorded_at ? timeSince(s.recorded_at) : "";
          var tip = s.name + " — " + s.route_no +
            (s.speed_kmh ? " · " + s.speed_kmh + " km/h" : "") +
            (s.battery_pct !== null ? " · " + s.battery_pct + "%" : "") +
            (ago ? " · " + ago : "");
          L.marker([s.latitude, s.longitude], { icon: supervisorIcon(s.name, s.status) })
            .bindTooltip(tip, { direction: "top" })
            .addTo(liveLayer);
        });
      });
  }

  function timeSince(iso) {
    var diff = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
    if (diff < 60) return diff + "s ago";
    if (diff < 3600) return Math.floor(diff / 60) + "m ago";
    return Math.floor(diff / 3600) + "h ago";
  }

  function toggleLiveOverlay() {
    liveActive = !liveActive;
    var btn = el("fmp-live-overlay");
    btn.className = "btn btn-sm " + (liveActive ? "btn-success" : "btn-outline-secondary");
    btn.innerHTML = liveActive
      ? '<i class="fas fa-satellite-dish me-1"></i>Live <span class="spinner-grow spinner-grow-sm ms-1"></span>'
      : '<i class="fas fa-satellite-dish me-1"></i>Live';
    if (liveActive) {
      if (!liveLayer) liveLayer = L.layerGroup().addTo(map);
      else liveLayer.addTo(map);
      refreshLiveOverlay();
      liveInterval = window.setInterval(refreshLiveOverlay, 30000);
    } else {
      if (liveInterval) { window.clearInterval(liveInterval); liveInterval = null; }
      if (liveLayer) map.removeLayer(liveLayer);
    }
  }

  // ---- farm distances from start -------------------------------------------

  /* Road distance from the start to each farm. Resolves true once they are in. */
  function fetchDistances() {
    var sp = currentStart();
    var asked = ++distanceAsk;
    if (!sp) { farmDistances = {}; distBasis = ""; return Promise.resolve(false); }
    var params = new URLSearchParams({
      lat: sp.latitude, lng: sp.longitude,
      branch: el("f-branch").value,
      supervisor: el("f-supervisor").value
    });
    return fetch(window.FMP_URLS.distances + "?" + params.toString(), { credentials: "same-origin" })
      .then(readJson)
      .then(function (result) {
        // An answer for a start point that has since moved is dropped.
        if (!result.ok || asked !== distanceAsk) return false;
        farmDistances = result.data.distances || {};
        distBasis = result.data.basis || "";
        renderTable();
        Array.prototype.forEach.call(el("fmp-map").querySelectorAll(".map-tag"), function (tag) {
          tag.querySelector(".map-tag-detail").textContent = distanceText(tag.dataset.farm);
        });
        MapTags.refresh(map);
        return true;
      })
      .catch(function () { return false; });
  }

  // ---- farms within a distance of the start --------------------------------

  function suggestByDistance() {
    var start = currentStart();
    if (!start) {
      notify("Set a start point first: choose a branch, use your location, or set it on the map.", "warning");
      return;
    }
    var min = Number(el("fmp-min-km").value || 0);
    var max = Number(el("fmp-max-km").value);
    if (!el("fmp-max-km").value || !(max > 0) || !(min >= 0) || max < min) {
      notify("Enter how far, in km, one way from the start. The nearest distance is optional but cannot be more than the farthest.", "warning");
      return;
    }
    clearNotice();
    var button = el("fmp-by-distance");
    button.disabled = true;
    function done() { button.disabled = false; }

    fetchDistances().then(function (ok) {
      if (!ok) { notify("The distances could not be worked out. Try again.", "danger"); return null; }
      var measured = farms.filter(function (f) { return farmDistances[f.id] != null; })
        .sort(function (a, b) { return farmDistances[a.id] - farmDistances[b.id]; });
      var near = measured.filter(function (f) {
        return farmDistances[f.id] >= min && farmDistances[f.id] <= max;
      });
      if (!near.length) {
        notify("No farm is " + min + " to " + max + " km one way from " + esc(start.label) + "." +
               (measured.length ? " The nearest is " + esc(measured[0].name) + " at " +
                km(farmDistances[measured[0].id]) + "." : ""), "warning");
        return null;
      }
      var limit = window.FMP_MAX_STOPS || 25;
      var chosen = near.slice(0, limit);
      selected = new Set(chosen.map(function (f) { return f.id; }));
      plan = null; page = 1;
      setSaveEnabled(false);
      renderAll();
      return calculate(false).then(function () {
        if (!plan) return;
        var one = chosen.length === 1;
        var trip = el("fmp-roundtrip").checked
          ? "a round trip back to the start" : "one way, ending at the last farm";
        notify("<b>" + chosen.length + (one ? " farm</b> is " : " farms</b> are ") + min + " to " +
          max + " km from " + esc(start.label) + " (one way, by road). The route is drawn: <b>" +
          km(plan.distance_km) + "</b> as " + trip + ". Untick any farm you do not want." +
          (near.length > chosen.length
            ? " Only the nearest " + limit + " of " + near.length + " are on it: a round takes " +
              limit + " stops." : "") +
          (plan.estimated || distBasis === "straight" ? " Distances are straight-line estimates." : ""),
          "info");
      });
    }).then(done, done);
  }

  // ---- auto-suggest -------------------------------------------------------

  function autoSuggest() {
    var btn = el("fmp-auto-suggest");
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Suggesting…';
    var params = new URLSearchParams({
      branch: el("f-branch").value,
      supervisor: el("f-supervisor").value,
      limit: "15"
    });
    fetch(window.FMP_URLS.autoSuggest + "?" + params.toString(), { credentials: "same-origin" })
      .then(readJson)
      .then(function (result) {
        if (!result.ok) {
          notify(esc(result.data.error || "Auto-suggest failed."), "danger");
          return;
        }
        var suggested = result.data.farms || [];
        if (!suggested.length) {
          notify("No farms need a visit right now — all are recently visited.", "info");
          return;
        }
        var visible = new Set(farms.map(function (f) { return f.id; }));
        selected.clear();
        var matched = 0;
        suggested.forEach(function (s) {
          if (visible.has(s.id)) { selected.add(s.id); matched++; }
        });
        plan = null;
        page = 1;
        setSaveEnabled(false);
        renderAll();
        var details = suggested.slice(0, 5).map(function (s) {
          return s.name + " (" + s.days_since_visit + "d ago)";
        }).join(", ");
        notify("<b>" + matched + " farms</b> auto-selected by visit urgency. " +
          "Top picks: " + esc(details) +
          (suggested.length > 5 ? "…" : "") +
          " Press <b>Calculate Route</b> to plan.", "info");
      })
      .catch(function () { notify("Auto-suggest failed.", "danger"); })
      .finally(function () {
        btn.disabled = false;
        btn.innerHTML = '<i class="fas fa-wand-magic-sparkles"></i> Auto-Suggest';
      });
  }

  // ---- sharing ------------------------------------------------------------

  function buildGoogleMapsUrl() {
    if (!plan || !plan.stops || plan.stops.length < 2) return null;
    var parts = plan.stops
      .filter(function (s) { return s.latitude !== null && s.longitude !== null; })
      .map(function (s) { return s.latitude + "," + s.longitude; });
    if (parts.length < 2) return null;
    return "https://www.google.com/maps/dir/" + parts.join("/");
  }

  // ---- arranging the stops by hand -----------------------------------------

  function farmOrder() {
    return plan.stops.filter(function (s) { return s.kind === "farm"; })
      .map(function (s) { return s.farm_id; });
  }

  /* `selected` is a Set, which keeps the order it was filled in, and the server
     measures the farms in the order sent. So rearranging is refilling it. */
  function arrange(ids) {
    selected = new Set(ids);
    if (!ids.length) { plan = null; setSaveEnabled(false); renderAll(); return; }
    renderPicker(); renderCounts();
    calculate(true);
  }

  function moveStop(farmId, step) {
    if (!plan) return;
    var ids = farmOrder(), at = ids.indexOf(farmId);
    if (at < 0) return;
    if (step === 0) ids.splice(at, 1);
    else {
      var to = at + step;
      if (to < 0 || to >= ids.length) return;
      ids.splice(to, 0, ids.splice(at, 1)[0]);
    }
    arrange(ids);
  }

  function downloadPlan() {
    function cell(v) {
      var text = String(v === null || v === undefined ? "" : v);
      // A name starting with = + - @ would otherwise run as a formula.
      if (/^[=+\-@]/.test(text)) text = "'" + text;
      return '"' + text.replace(/"/g, '""') + '"';
    }
    var rows = [["Stop", "Name", "Leg distance (km)", "Leg time (min)", "Total distance (km)", "Total time (min)"]]
      .concat(plan.stops.map(function (s) {
        return [s.sequence, s.label, s.leg_distance_km, s.leg_minutes,
                s.cumulative_distance_km, s.cumulative_minutes];
      }));
    rows.push([plan.estimated ? "STRAIGHT-LINE ESTIMATE, not road distance" : "Road distances"]);
    var blob = new Blob(["\ufeff" + rows.map(function (r) { return r.map(cell).join(","); }).join("\r\n")],
                        { type: "text/csv;charset=utf-8" });
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "route-plan.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(function () { URL.revokeObjectURL(link.href); }, 5000);
  }

  /* The Farm Distance Finder hands over a pickup point and farms in the
     address: ?start_lat=&start_lng=&start_label=&farms=1,2,3 */
  function takeHandOver() {
    var params = new URLSearchParams(window.location.search);
    var lat = parseFloat(params.get("start_lat")), lng = parseFloat(params.get("start_lng"));
    if (!isNaN(lat) && !isNaN(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180) {
      startPoint = { label: (params.get("start_label") || "Pickup point").slice(0, 150),
                     source: "handover", latitude: lat, longitude: lng };
    }
    return (params.get("farms") || "").split(",").map(Number).filter(Boolean);
  }

  function shareRoute(method) {
    var url = buildGoogleMapsUrl();
    if (!url) {
      notify("Calculate a route first.", "warning");
      return;
    }
    var farmNames = plan.stops
      .filter(function (s) { return s.kind === "farm"; })
      .map(function (s, i) { return (i + 1) + ". " + s.label; })
      .join("\n");
    var text = "Farm Route (" + plan.farm_count + " farms, " +
      km(plan.distance_km) + ", ~" + hhmm(plan.minutes) + ")\n" +
      farmNames + "\n\nNavigate: " + url;

    if (method === "whatsapp") {
      window.open("https://wa.me/?text=" + encodeURIComponent(text), "_blank");
    } else if (method === "copy") {
      if (navigator.clipboard) {
        navigator.clipboard.writeText(text).then(function () {
          notify("Route copied to clipboard.", "success");
        });
      } else {
        notify("Clipboard not available — open the link directly.", "warning");
      }
    } else if (method === "csv") {
      downloadPlan();
    } else {
      window.open(url, "_blank");
    }
  }

  // ---- wiring -------------------------------------------------------------

  function setBase(which) {
    Object.keys(baseLayers).forEach(function (name) {
      if (name === which) { baseLayers[name].addTo(map); }
      else if (map.hasLayer(baseLayers[name])) { map.removeLayer(baseLayers[name]); }
    });
    el("fmp-base-map").className = "btn " + (which === "street" ? "btn-primary" : "btn-outline-secondary");
    el("fmp-base-sat").className = "btn " + (which === "satellite" ? "btn-primary" : "btn-outline-secondary");
  }

  function init() {
    map = L.map("fmp-map").setView([26.43, 82.53], 9);
    baseLayers.street = L.tileLayer(BIMS_MAP.url, {
      maxZoom: BIMS_MAP.maxZoom,
      attribution: BIMS_MAP.attribution
    }).addTo(map);
    // Imagery, for judging whether a pin is on the sheds or in the field next
    // to them — which a street map cannot show and a supervisor can.
    baseLayers.satellite = L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      { maxZoom: 19, attribution: "Imagery &copy; Esri" });
    markerLayer = L.layerGroup().addTo(map);
    routeLayer = L.layerGroup().addTo(map);
    labelLayer = L.layerGroup().addTo(map);
    MapTags.watch(map);

    ["f-branch", "f-supervisor", "f-status", "f-batch", "f-priority"].forEach(function (id) {
      el(id).addEventListener("change", function () {
        if (id === "f-branch") { narrowSupervisors(); startPoint = null; }
        renderStart();
        load();
      });
    });
    el("fmp-my-location").addEventListener("click", useMyLocation);
    el("fmp-set-start").addEventListener("click", function () {
      pickingStart = !pickingStart;
      this.classList.toggle("btn-primary", pickingStart);
      this.classList.toggle("btn-outline-secondary", !pickingStart);
      el("fmp-start-hint").textContent = pickingStart
        ? "Click the map to place the start point."
        : "";
      if (!pickingStart) renderStart();
    });
    map.on("click", function (event) {
      if (!pickingStart) return;
      startPoint = { label: "Start point", source: "map",
                     latitude: Number(event.latlng.lat.toFixed(6)),
                     longitude: Number(event.latlng.lng.toFixed(6)) };
      pickingStart = false;
      var button = el("fmp-set-start");
      button.classList.remove("btn-primary");
      button.classList.add("btn-outline-secondary");
      plan = null;
      setSaveEnabled(false);
      renderStart(); renderSummary(); renderTable(); drawRoute();
      fetchDistances();
    });

    el("fmp-base-map").addEventListener("click", function () { setBase("street"); });
    el("fmp-base-sat").addEventListener("click", function () { setBase("satellite"); });
    var colourBtn = el("fmp-colour-mode");
    if (colourBtn) {
      colourBtn.addEventListener("click", function () {
        colourMode = colourMode === "priority" ? "visit" : "priority";
        this.innerHTML = colourMode === "visit"
          ? '<i class="fas fa-calendar-check me-1"></i>Last Visit'
          : '<i class="fas fa-exclamation-triangle me-1"></i>Priority';
        this.className = "btn btn-sm " +
          (colourMode === "visit" ? "btn-success" : "btn-outline-secondary");
        var legend = el("fmp-visit-legend");
        if (legend) legend.classList.toggle("d-none", colourMode !== "visit");
        drawMarkers();
      });
    }
    el("fmp-show-labels").addEventListener("change", function () {
      if (this.checked) { labelLayer.addTo(map); } else { map.removeLayer(labelLayer); }
      MapTags.refresh(map);
    });
    el("fmp-fullscreen").addEventListener("click", function () {
      var node = el("fmp-map");
      if (document.fullscreenElement) {
        document.exitFullscreen();
      } else if (node.requestFullscreen) {
        node.requestFullscreen();
      }
      // Leaflet sizes itself to its container, and the container has just
      // changed size under it.
      window.setTimeout(function () { map.invalidateSize(); }, 300);
    });

    el("fmp-refresh").addEventListener("click", load);
    el("fmp-calculate").addEventListener("click", function () { calculate(false); });
    el("fmp-roundtrip").addEventListener("change", function () {
      plan = null; setSaveEnabled(false); renderSummary(); renderTable(); renderCounts(); drawRoute();
    });
    var summary = el("fmp-summary"), dragged = null;
    summary.addEventListener("click", function (e) {
      var button = e.target.closest("[data-move]");
      if (button) moveStop(Number(button.dataset.farm), Number(button.dataset.move));
    });
    summary.addEventListener("dragstart", function (e) {
      var row = e.target.closest("[data-stop]");
      if (!row) return;
      dragged = Number(row.dataset.stop);
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(dragged));
    });
    summary.addEventListener("dragover", function (e) {
      if (dragged !== null && e.target.closest("[data-stop]")) e.preventDefault();
    });
    summary.addEventListener("drop", function (e) {
      var row = e.target.closest("[data-stop]");
      if (!row || dragged === null) return;
      e.preventDefault();
      var ids = farmOrder(), from = ids.indexOf(dragged), to = ids.indexOf(Number(row.dataset.stop));
      dragged = null;
      if (from < 0 || to < 0 || from === to) return;
      ids.splice(to, 0, ids.splice(from, 1)[0]);
      arrange(ids);
    });
    summary.addEventListener("dragend", function () { dragged = null; });
    el("fmp-save").addEventListener("click", save);
    el("fmp-save-template").addEventListener("click", saveAsTemplate);
    el("fmp-live-overlay").addEventListener("click", toggleLiveOverlay);
    el("fmp-auto-suggest").addEventListener("click", autoSuggest);
    el("fmp-by-distance").addEventListener("click", suggestByDistance);
    ["fmp-min-km", "fmp-max-km"].forEach(function (id) {
      el(id).addEventListener("keydown", function (e) {
        if (e.key === "Enter") suggestByDistance();
      });
    });
    el("f-template").addEventListener("change", function () {
      if (this.value) loadTemplate(this.value);
      this.value = "";
    });
    loadTemplates();
    document.addEventListener("click", function (e) {
      var share = e.target.closest("[data-share]");
      if (share) shareRoute(share.dataset.share);
    });
    el("fmp-search").addEventListener("input", renderPicker);
    // "All" means all of what the search has left showing, which is what a
    // filtered list implies — otherwise searching would be a lie the moment
    // somebody pressed it.
    el("fmp-all").addEventListener("click", function () {
      pickerRows().forEach(function (f) { selected.add(f.id); });
      plan = null; page = 1; renderAll();
    });
    el("fmp-none").addEventListener("click", function () {
      selected.clear(); plan = null; renderAll();
    });

    document.addEventListener("change", function (event) {
      if (!event.target.classList.contains("fmp-check")) return;
      var id = Number(event.target.value);
      if (event.target.checked) selected.add(id); else selected.delete(id);
      plan = null;
      setSaveEnabled(false);
      renderCounts(); drawMarkers(); drawRoute(); renderSummary(); renderTable();
    });

    document.addEventListener("click", function (event) {
      var pick = event.target.closest(".fmp-pick");
      if (pick) {
        var id = Number(pick.dataset.farm);
        if (selected.has(id)) selected.delete(id); else selected.add(id);
        plan = null; renderAll();
        return;
      }
      var pager = event.target.closest(".fmp-page");
      if (pager) {
        event.preventDefault();
        var wanted = Number(pager.dataset.page);
        if (wanted >= 1) { page = wanted; renderTable(); }
        return;
      }
      var focus = event.target.closest(".fmp-focus");
      if (focus) {
        var farm = farms.filter(function (f) { return f.id === Number(focus.dataset.farm); })[0];
        if (farm) map.setView([farm.latitude, farm.longitude], 14);
      }
    });

    narrowSupervisors();
    editing = readEditing();
    var handed = editing ? [] : takeHandOver();
    if (editing) prepareEditing();
    renderStart();
    load().then(function () {
      if (editing) { openForEditing(); return; }
      if (!handed.length) return;
      var visible = new Set(farms.map(function (f) { return f.id; }));
      selected = new Set(handed.filter(function (id) { return visible.has(id); }));
      renderAll();
      notify(selected.size + " farm(s) brought over from Farm Distance Finder. Press <b>Calculate Route</b> to plan.", "info");
    });
  }

  /* Branch → Supervisor, the ERP's own hierarchy: choosing a branch must not
     leave another branch's supervisors on offer. */
  function narrowSupervisors() {
    var branch = el("f-branch").value;
    var select = el("f-supervisor");
    Array.prototype.forEach.call(select.options, function (option) {
      if (!option.value) return;
      var mine = !branch || option.dataset.branch === branch;
      option.hidden = !mine;
      option.disabled = !mine;
      if (!mine && select.value === option.value) select.value = "";
    });
  }

  return { init: init };
})();
