/* The dashboard's Farm Distance Finder: a map of the farms, a start point, the
 * road distance to one farm, and the farms within a range of the start point.
 * It asks the Finder's own endpoints, so it shows the same figures the Finder
 * would. Nothing is measured, and no location is asked for, until a button is
 * pressed; the map itself only draws the farms the list already returned. */
(function () {
  "use strict";

  var box = document.getElementById("fdw");
  if (!box) return;

  function $(id) { return document.getElementById(id); }
  var fromSel = $("fdw-from"), farmSel = $("fdw-farm"), go = $("fdw-go"), result = $("fdw-result");
  var listBox = $("fdw-list"), note = $("fdw-near-note"), plan = $("fdw-plan"), hint = $("fdw-hint");
  var HINT = "Orange dot: start. Click a farm to measure it.";

  var map = null, farmLayer = null, routeLayer = null, startMarker = null;
  var farms = [];            // every visible farm that has a GPS position
  var start = null;          // {label, latitude, longitude, accuracy?}
  var picking = false;
  var route = null;          // the last single-farm answer
  var nearby = null;         // {rows, basis}: the last "farms near the start" answer
  var range = null;          // {min, max} applied to nearby, or null
  var chosen = null;         // id of the farm being looked at
  var epoch = 0;             // goes up when the card is cleared; an answer still on its way is dropped
  var CANCELLED = { cancelled: true };
  var resting = "";          // what the result line says when nothing has been asked
  var DEFAULT_CENTRE = [26.43, 82.53], DEFAULT_ZOOM = 7;

  function esc(text) {
    var d = document.createElement("div");
    d.textContent = text === null || text === undefined ? "" : String(text);
    return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function say(text, tone) {
    result.className = "fdw-result small" + (tone ? " text-" + tone : "");
    result.textContent = text;
    syncClear();
  }
  function noteSay(text, tone) {
    note.className = "small" + (tone ? " text-" + tone : "");
    note.textContent = text;
    syncClear();
  }
  /* When the figure was measured. A shared answer keeps its original time, so a figure
   * that was remembered is never passed off as measured just now. */
  function measured(iso) {
    var d = new Date(iso);
    if (!iso || isNaN(d.getTime())) return "";
    function two(n) { return String(n).padStart(2, "0"); }
    return " Measured " + two(d.getDate()) + "-" + two(d.getMonth() + 1) + "-" + d.getFullYear() +
      " " + two(d.getHours()) + ":" + two(d.getMinutes()) + ".";
  }
  function km(value) { return Number(value).toFixed(1) + " km"; }
  function duration(minutes) {
    var h = Math.floor(minutes / 60), m = Math.round(minutes % 60);
    return h ? h + " h " + m + " min" : m + " min";
  }
  function json(response) {
    return response.json().catch(function () { return {}; }).then(function (data) {
      if (!response.ok) throw new Error(data.error || "The request was refused (" + response.status + ").");
      return data;
    });
  }
  function post(url, body) {
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json",
                 "X-CSRFToken": box.querySelector("input[name=csrfmiddlewaretoken]").value },
      body: JSON.stringify(body)
    }).then(json);
  }
  function option(select, value, label, lat, lng) {
    var node = new Option(label, value);
    if (lat !== undefined) { node.dataset.lat = lat; node.dataset.lng = lng; }
    select.appendChild(node);
  }
  function setSelect(select, value) {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function straight(a, b) { return FarmGeo.metresBetween(a, b) / 1000; }

  // ---- the start point ------------------------------------------------------

  function setStart(point) {
    start = point;
    route = null; nearby = null; range = null;
    if (!map) return;
    if (startMarker) { map.removeLayer(startMarker); startMarker = null; }
    drawRoute(); renderNearby(); drawFarms();
    if (start) {
      startMarker = L.marker([start.latitude, start.longitude], {
        icon: L.divIcon({ className: "", html: '<div class="fdw-start"></div>', iconSize: [16, 16], iconAnchor: [8, 8] }),
        title: start.label, keyboard: false
      }).addTo(map).bindTooltip(esc(start.label), { direction: "top", offset: [0, -8] });
      map.setView([start.latitude, start.longitude], Math.max(map.getZoom(), 10));
    }
  }

  function fromList() {
    var node = fromSel.options[fromSel.selectedIndex];
    if (!node || fromSel.value === "gps") return null;
    return { label: node.text, latitude: Number(node.dataset.lat), longitude: Number(node.dataset.lng) };
  }

  function locate() {
    return new Promise(function (resolve, reject) {
      if (!navigator.geolocation || !window.isSecureContext) {
        reject(new Error(FarmGeo.gpsFailure(null, false)));
        return;
      }
      navigator.geolocation.getCurrentPosition(function (p) {
        if (!FarmGeo.validPoint(p.coords.latitude, p.coords.longitude)) {
          reject(new Error("The device gave a location that cannot be right. Try again, or choose an office or a saved point."));
          return;
        }
        resolve({ label: "My Location", latitude: p.coords.latitude, longitude: p.coords.longitude,
                  accuracy: p.coords.accuracy });
      }, function (error) {
        reject(new Error(FarmGeo.gpsFailure(error, true)));
      }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
    });
  }

  /* The start point to measure from; the location is asked for only if it is the one chosen. */
  function ensureStart() {
    if (start) return Promise.resolve(start);
    var listed = fromList();
    if (listed) { setStart(listed); return Promise.resolve(start); }
    var asked = epoch;
    return locate().then(function (here) {
      if (asked !== epoch) throw CANCELLED;     // cleared while the device was still looking
      setStart(here);
      return here;
    });
  }

  // ---- the map ----------------------------------------------------------------

  function pin(colour) {
    return L.divIcon({
      className: "fdw-pin", iconSize: [22, 30], iconAnchor: [11, 30], popupAnchor: [0, -26],
      html: '<svg width="22" height="30" viewBox="0 0 28 36"><path d="M14 0C6.3 0 0 6.3 0 14c0 10.5 14 22 14 22s14-11.5 14-22C28 6.3 21.7 0 14 0z" fill="' +
        colour + '"/><circle cx="14" cy="14" r="5" fill="#fff"/></svg>'
    });
  }

  function inRange(row) {
    if (row.distance_km === null || row.distance_km === undefined) return false;
    return !range || (row.distance_km >= range.min && row.distance_km <= range.max);
  }
  function figures(farm) {
    if (route && route.farm.id === farm.id) return { distance_km: route.distance_km };
    return nearby ? nearby.rows.filter(function (r) { return r.id === farm.id; })[0] || null : null;
  }

  function drawFarms() {
    syncClear();
    if (!map) return;
    farmLayer.clearLayers();
    farms.forEach(function (farm) {
      var row = figures(farm);
      var picked = String(farm.id) === String(chosen);
      var fade = !picked && nearby && !(row && inRange(row));
      var colour = picked ? "#2563eb" : fade ? "#cbd5e1" : farm.active ? "#16a34a" : "#94a3b8";
      L.marker([farm.latitude, farm.longitude], { icon: pin(colour), title: farm.name, riseOnHover: true })
        .on("click", function () { chooseFarm(farm.id, true); })
        .addTo(farmLayer);
      if ($("fdw-names").checked && !fade) {
        MapTags.marker([farm.latitude, farm.longitude], {
          id: farm.id, name: farm.name, colour: colour,
          detail: row && row.distance_km !== null && row.distance_km !== undefined ? km(row.distance_km) : "",
          rank: picked ? 3 : row ? 2 : 1
        }).addTo(farmLayer);
      }
    });
    MapTags.refresh(map);
  }

  function linePoints(geometry) {
    if (!geometry) return [];
    if (geometry.type === "points") return geometry.coordinates;
    if (geometry.type === "geojson") return geometry.coordinates.map(function (c) { return [c[1], c[0]]; });
    return geometry.encoded ? decodePolyline(geometry.encoded) : [];
  }
  function decodePolyline(text) {
    var index = 0, lat = 0, lng = 0, out = [], shift, value, byte;
    function next() {
      shift = 0; value = 0;
      do { byte = text.charCodeAt(index++) - 63; value |= (byte & 0x1f) << shift; shift += 5; } while (byte >= 0x20);
      return (value & 1) ? ~(value >> 1) : (value >> 1);
    }
    while (index < text.length) { lat += next(); lng += next(); out.push([lat / 1e5, lng / 1e5]); }
    return out;
  }

  function drawRoute() {
    if (!map) return;
    routeLayer.clearLayers();
    if (!route) return;
    var points = route.basis === "road" ? linePoints(route.geometry) : [];
    var ends = [[start.latitude, start.longitude], [route.farm.latitude, route.farm.longitude]];
    L.polyline(points.length ? points : ends, {
      color: "#1d4ed8", weight: 4, opacity: .85, dashArray: points.length ? null : "6 8"
    }).addTo(routeLayer);
    map.fitBounds(L.latLngBounds(points.length ? points : ends), { padding: [40, 40], maxZoom: 14 });
  }

  // ---- one farm -------------------------------------------------------------

  function plannerUrl(ids) {
    return box.dataset.planner + "?start_lat=" + start.latitude.toFixed(6) + "&start_lng=" +
      start.longitude.toFixed(6) + "&start_label=" + encodeURIComponent(start.label) + "&farms=" + ids.join(",");
  }

  function chooseFarm(id, measure) {
    chosen = id;
    setSelect(farmSel, String(id));
    drawFarms(); markRows();
    if (!measure) return;
    if (start || fromList()) { measureChosen(); }
    else { say("Press Find Distance, or the crosshairs, to measure from your location.", "muted"); }
  }

  var GAP_WORTH_SAYING = 100;   // metres, as in the Finder

  /* Metres from where the road route ends to the farm itself. A road that stops short
   * of the farm is not shown as reaching its entrance. */
  function roadGap(data) {
    var points = data.basis === "road" ? linePoints(data.geometry) : [];
    if (!points.length) return 0;
    return FarmGeo.metresBetween(points[points.length - 1], [data.farm.latitude, data.farm.longitude]);
  }

  function show(data) {
    var road = data.basis === "road";
    result.className = "fdw-result small" + (road ? "" : " text-warning");
    result.innerHTML = "";
    var head = document.createElement("div");
    head.className = "fdw-headline";
    // A straight-line estimate has no travel time (the server sends none): show the distance alone.
    var timed = data.minutes !== null && data.minutes !== undefined;
    head.textContent = (road ? "" : "Estimate only: ") + km(data.distance_km) + (timed ? " · " + duration(data.minutes) : "") + " one way";
    var back = document.createElement("div");
    back.className = "fw-semibold text-secondary";
    back.textContent = "Round trip: " + km(data.distance_km * 2) + (timed ? " · " + duration(data.minutes * 2) : "");
    // The farm, the road and the straight line, on one muted paragraph.
    var detail = document.createElement("div");
    detail.className = "text-muted";
    detail.textContent = data.farm.name + (data.farm.branch ? " (" + data.farm.branch + ")" : "") + ". " +
      (road ? "By road" : "Straight-line estimate. " + (data.estimate_reason || "The routing service was not reached.")) +
      (data.summary ? " via " + data.summary : "") + "; straight line " + data.straight_km.toFixed(1) + " km." + measured(data.calculated_at) +
      (start && start.accuracy ? " Location accurate to about " + Math.round(start.accuracy) + " m." : "");
    var gap = roadGap(data);
    var short = document.createElement("div");
    short.className = "text-warning-emphasis";
    if (gap >= GAP_WORTH_SAYING) {
      short.textContent = "The road ends about " + Math.round(gap).toLocaleString("en-IN") +
        " m from the farm; that last stretch is not in the road distance.";
    }
    var snapNote = document.createElement("div");
    snapNote.className = "text-warning-emphasis";
    var warnings = (data.snap && data.snap.warnings) || [];
    snapNote.textContent = warnings.join(" ");
    var links = document.createElement("div");
    links.className = "d-flex flex-wrap gap-1 mt-1";
    function link(text, href, icon) {
      var a = document.createElement("a");
      a.className = "btn btn-sm btn-outline-secondary py-0";
      a.href = href; a.rel = "noopener";
      if (href.indexOf("http") === 0) a.target = "_blank";
      a.innerHTML = '<i class="fas ' + icon + '"></i> ' + text;
      links.appendChild(a);
    }
    link("Google Maps", "https://www.google.com/maps/dir/?api=1&origin=" + start.latitude + "," + start.longitude +
         "&destination=" + data.farm.latitude + "," + data.farm.longitude, "fa-diamond-turn-right");
    link("Plan in Planner", plannerUrl([data.farm.id]), "fa-route");
    result.append(head, back, detail);
    if (gap >= GAP_WORTH_SAYING) result.append(short);
    if (warnings.length) result.append(snapNote);
    result.append(links);
  }

  function measureChosen() {
    if (!farmSel.value) { say("Select a farm first.", "danger"); return Promise.resolve(); }
    var asked = epoch;
    go.disabled = true;
    say("Calculating…", "muted");
    return ensureStart().then(function (origin) {
      return post(box.dataset.calculate, { origin: origin, farm_id: Number(farmSel.value) });
    }).then(function (data) {
      if (asked !== epoch) throw CANCELLED;     // cleared while the road was being measured
      route = data; chosen = data.farm.id;
      show(data); drawRoute(); drawFarms(); markRows();
    }).catch(function (error) { if (error !== CANCELLED) say(error.message, "danger"); })
      .then(function () { go.disabled = false; syncClear(); });
  }

  // ---- farms near the start point -----------------------------------------------

  function readRange() {
    var lowText = $("fdw-min").value, highText = $("fdw-max").value;
    var low = lowText === "" ? 0 : Number(lowText), high = highText === "" ? Infinity : Number(highText);
    if (!(low >= 0) || !(high > 0) || high < low) return false;
    return (lowText === "" && highText === "") ? null : { min: low, max: high };
  }

  function findNearby() {
    var wanted = readRange();
    if (wanted === false) {
      noteSay("Enter the farthest distance in km. The nearest is optional and cannot be more than the farthest.", "danger");
      return;
    }
    var button = $("fdw-near");
    var asked = epoch;
    button.disabled = true;
    noteSay("Measuring the roads…", "muted");
    ensureStart().then(function (origin) {
      var here = [origin.latitude, origin.longitude];
      // A road is never shorter than the straight line, so a farm farther than the
      // limit in a straight line cannot be within it by road: it is not asked about,
      // which is what a provider would bill for.
      var limit = wanted && wanted.max !== Infinity ? wanted.max : Infinity;
      var pool = farms.filter(function (f) { return f.active || $("fdw-idle").checked; })
        .filter(function (f) { return straight(here, [f.latitude, f.longitude]) <= limit; })
        .sort(function (a, b) {
          return straight(here, [a.latitude, a.longitude]) - straight(here, [b.latitude, b.longitude]);
        }).slice(0, 500);
      if (!pool.length) {
        if (limit === Infinity) throw new Error("No farm with a GPS position and a running batch.");
        return { rows: [], basis: "road", estimate_reason: "" };   // none can be in range: nothing to ask
      }
      return post(box.dataset.compare, { origin: origin, farm_ids: pool.map(function (f) { return f.id; }) });
    }).then(function (data) {
      if (asked !== epoch) throw CANCELLED;     // cleared while the roads were being measured
      nearby = { rows: data.rows, basis: data.basis, estimate_reason: data.estimate_reason || "",
                 calculated_at: data.calculated_at || "" };
      range = wanted;
      renderNearby(); drawFarms();
      var inside = nearby.rows.filter(inRange);
      if (inside.length) {
        var bounds = L.latLngBounds(inside.map(function (r) { return [r.latitude, r.longitude]; }));
        bounds.extend([start.latitude, start.longitude]);
        map.fitBounds(bounds, { padding: [40, 40], maxZoom: 13 });
      }
    }).catch(function (error) { if (error !== CANCELLED) noteSay(error.message, "danger"); })
      .then(function () { button.disabled = false; });
  }

  function renderNearby() {
    plan.classList.add("d-none");
    if (!nearby) { listBox.classList.add("d-none"); listBox.innerHTML = ""; noteSay(""); return; }
    var rows = nearby.rows.filter(inRange);
    var estimated = nearby.basis !== "road";
    if (rows.length) {
      noteSay(rows.length + (rows.length === 1 ? " farm" : " farms") +
        (range ? " from " + range.min + " to " + (range.max === Infinity ? "any distance" : range.max + " km") : " reachable") +
        " from " + start.label + ", one way by road, nearest first." + measured(nearby.calculated_at) +
        (estimated ? " Straight-line estimates. " + (nearby.estimate_reason || "The routing service was not reached.") : ""),
        estimated ? "warning" : "");
    } else {
      var first = nearby.rows.filter(function (r) { return r.distance_km !== null; })[0];
      noteSay("No farm is in that range, one way, from " + start.label + "." +
        (first ? " The nearest is " + first.name + " at " + km(first.distance_km) + "." : ""), "warning");
    }
    listBox.classList.toggle("d-none", !rows.length);
    listBox.innerHTML = rows.map(function (r) {
      var check = r.needs_correction ? ' <i class="fas fa-triangle-exclamation text-warning" title="' +
        esc(r.snap_note || "Check this farm's recorded position") + '"></i>' : "";
      return '<button type="button" class="fdw-row" data-id="' + r.id + '"><span class="nm">' + esc(r.name) + check +
        '</span><span class="km">' + km(r.distance_km) + '</span><span class="mn">' +
        (r.minutes === null ? "" : duration(r.minutes)) + "</span></button>";
    }).join("");
    markRows();
    if (rows.length) {
      var ids = rows.slice(0, 25).map(function (r) { return r.id; });
      plan.href = plannerUrl(ids);
      plan.innerHTML = '<i class="fas fa-route"></i> Plan a route with ' +
        (rows.length > ids.length ? "the nearest " + ids.length : (ids.length === 1 ? "this farm" : "these " + ids.length + " farms"));
      plan.classList.remove("d-none");
    }
  }

  function markRows() {
    Array.prototype.forEach.call(listBox.querySelectorAll(".fdw-row"), function (row) {
      row.classList.toggle("is-on", String(row.dataset.id) === String(chosen));
    });
  }

  // ---- clear --------------------------------------------------------------------
  //
  // Puts the card back as it opened: no start point, farm, range, result or message, the
  // idle-farm filter off, and the map framed on the farms. Nothing stored is touched:
  // saved points, routes and farms are only read by this card. The Farm names switch is a
  // display choice and stays as it is.

  function hasWork() {
    return !!(start || route || nearby || range || chosen !== null || picking ||
      farmSel.value || fromSel.value !== "gps" || $("fdw-min").value || $("fdw-max").value ||
      $("fdw-idle").checked || result.textContent !== resting || note.textContent);
  }

  function syncClear() {
    var button = $("fdw-clear");
    if (button) button.disabled = !hasWork();
  }

  function clearAll() {
    epoch += 1;
    if (picking) stopPicking();
    hint.textContent = HINT;
    chosen = null;
    farmSel.value = "";
    fromSel.value = "gps";
    $("fdw-min").value = ""; $("fdw-max").value = ""; $("fdw-idle").checked = false;
    go.disabled = false; $("fdw-near").disabled = false;
    say(resting, resting ? "muted" : "");
    noteSay("");
    setStart(null);            // drops the start marker, route, list and plan link, and redraws the farms
    if (map) {
      map.setView(DEFAULT_CENTRE, DEFAULT_ZOOM, { animate: false });
      fitFarms();
    }
    syncClear();
  }

  // ---- wiring -------------------------------------------------------------------

  function fitFarms() {
    if (!map || !farms.length) return;
    map.fitBounds(L.latLngBounds(farms.map(function (f) { return [f.latitude, f.longitude]; })), { padding: [30, 30] });
  }

  function startMap() {
    map = L.map("fdw-map", { scrollWheelZoom: false }).setView([26.43, 82.53], 7);
    L.tileLayer(BIMS_MAP.url, { maxZoom: BIMS_MAP.maxZoom, attribution: BIMS_MAP.attribution }).addTo(map);
    routeLayer = L.layerGroup().addTo(map);
    farmLayer = L.layerGroup().addTo(map);
    MapTags.watch(map);
    // The map fills the height of the controls beside it, which change as results arrive.
    if (window.ResizeObserver) {
      new ResizeObserver(function () { map.invalidateSize(); }).observe($("fdw-map"));
    }
    // The page scrolls with the wheel; the map zooms only once it has been clicked.
    map.on("click", function (event) {
      map.scrollWheelZoom.enable();
      if (!picking) return;
      stopPicking();
      setSelect(fromSel, "gps");
      setStart({ label: "Point on map", latitude: event.latlng.lat, longitude: event.latlng.lng });
    });
    drawFarms();
    fitFarms();
    var listed = fromList();     // a branch office is the first thing offered when GPS is not
    if (listed === null && fromSel.options.length > 1) { /* GPS stays chosen until a button is pressed */ }
  }

  function stopPicking() {
    picking = false;
    $("fdw-pick").classList.remove("active");
    hint.textContent = HINT;
    if (map) map.getContainer().style.cursor = "";
  }

  function wire() {
    fromSel.addEventListener("change", function () {
      if (picking) stopPicking();
      var listed = fromList();
      // A listed place is known at once; a GPS fix waits for a button.
      if (listed) { setStart(listed); }
      else if (start && start.label !== "My Location" && start.label !== "Point on map") { setStart(null); }
    });
    $("fdw-locate").addEventListener("click", function () {
      var asked = epoch;
      setSelect(fromSel, "gps");
      say("Finding your location…", "muted");
      locate().then(function (here) {
        if (asked !== epoch) return;
        setStart(here); say("Start point set to your location.", "muted");
      }).catch(function (error) { if (asked === epoch) say(error.message, "danger"); });
    });
    $("fdw-pick").addEventListener("click", function () {
      if (picking) { stopPicking(); return; }
      picking = true;
      this.classList.add("active");
      hint.textContent = "Click the map to set the start point.";
      map.getContainer().style.cursor = "crosshair";
    });
    farmSel.addEventListener("change", function () {
      chosen = farmSel.value ? Number(farmSel.value) : null;
      drawFarms(); markRows();
    });
    go.addEventListener("click", measureChosen);
    $("fdw-near").addEventListener("click", findNearby);
    $("fdw-clear").addEventListener("click", clearAll);
    box.addEventListener("input", syncClear);
    box.addEventListener("change", syncClear);
    ["fdw-min", "fdw-max"].forEach(function (id) {
      $(id).addEventListener("keydown", function (e) { if (e.key === "Enter") findNearby(); });
    });
    $("fdw-names").addEventListener("change", drawFarms);
    listBox.addEventListener("click", function (event) {
      var row = event.target.closest(".fdw-row");
      if (row) chooseFarm(Number(row.dataset.id), true);
    });
  }

  function whenLeaflet(then) {
    if (window.L) { then(); return; }
    var script = document.createElement("script");
    script.src = box.dataset.leaflet;
    script.onload = then;
    document.head.appendChild(script);
  }

  fetch(box.dataset.points, { credentials: "same-origin" }).then(json).then(function (data) {
    data.points.forEach(function (p) { option(fromSel, "saved:" + p.id, p.name, p.latitude, p.longitude); });
  }).catch(function () { /* the offices and GPS are still offered */ });

  fetch(box.dataset.farms, { credentials: "same-origin" }).then(json).then(function (data) {
    farms = data.farms.filter(function (f) { return FarmGeo.validPoint(f.latitude, f.longitude); });
    farmSel.innerHTML = "";
    option(farmSel, "", "Select a farm");
    farms.filter(function (f) { return f.active; }).forEach(function (f) {
      option(farmSel, f.id, f.name + (f.code ? " (" + f.code + ")" : ""), f.latitude, f.longitude);
    });
    if (farmSel.options.length === 1) {
      say("No farm with an open batch has a GPS position.", "muted");
      resting = result.textContent;
    }
    wire();
    whenLeaflet(startMap);
  }).catch(function (error) { farmSel.innerHTML = ""; say(error.message, "danger"); });
})();
