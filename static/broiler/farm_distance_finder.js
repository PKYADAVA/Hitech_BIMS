/* Farm Distance Finder — the browser half.
 *
 * Every road distance and travel time comes from the server. The only sums done
 * here are straight-line ones (nearest farms on the Location view, the geofence
 * test), and each is labelled as straight line where it is shown.
 *
 * Anything that calls a routing or address service waits for a button press.
 */
(function () {
  "use strict";

  var cfg = JSON.parse(document.getElementById("fd-config").textContent);
  var COLOUR = { farm: "#16a34a", chosen: "#dc2626", inactive: "#94a3b8", pickup: "#2563eb" };

  var farms = [], missing = [], saved = [];
  var coverage = null;        // [south, west, north, east] the router serves; the map frames only inside it
  var view = cfg.view;
  var pickup = null;          // {label, latitude, longitude, address, accuracy}
  var picking = false;
  var picked = new Set();     // farms ticked for compare and matrix
  var origins = new Set();    // place keys ticked for the matrix
  var route = null;           // the last single-farm answer
  var compared = null;        // the last compare answer
  var matrix = null;
  var sortKey = "distance_km", sortDown = false;
  var stamp = 0;              // goes up when the pickup moves; late answers are dropped
  var epoch = 0;              // goes up when the screen is cleared; a GPS fix or address list still on its way is dropped
  var DEFAULT_CENTRE = [26.43, 82.53], DEFAULT_ZOOM = 8;
  var CONFIRM_FARMS = 10;     // a longer hand-ticked list is asked about before it is cleared

  var map, bases = {}, farmLayer, routeLayer, fenceLayer, pickupMarker, testCircle;

  function el(id) { return document.getElementById(id); }
  function all(selector) { return Array.prototype.slice.call(document.querySelectorAll(selector)); }

  function esc(text) {
    var d = document.createElement("div");
    d.textContent = text === null || text === undefined ? "" : String(text);
    return d.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function km(v) { return v === null || v === undefined ? "No road" : Number(v).toFixed(1) + " km"; }

  function hhmm(minutes) {
    if (minutes === null || minutes === undefined) return "—";
    var m = Math.round(minutes), h = Math.floor(m / 60), rest = m % 60;
    if (h && rest) return h + " h " + rest + " min";
    return h ? h + " h" : rest + " min";
  }

  function when(iso) {
    var d = new Date(iso);
    function two(n) { return String(n).padStart(2, "0"); }
    return two(d.getDate()) + "-" + two(d.getMonth() + 1) + "-" + d.getFullYear() +
      " " + two(d.getHours()) + ":" + two(d.getMinutes());
  }

  var metresBetween = FarmGeo.metresBetween;

  function notify(message, tone) {
    var box = el("fd-alert");
    box.className = "alert py-2 alert-" + (tone || "warning");
    box.textContent = message;
    box.scrollIntoView({ block: "nearest" });
    syncClear();
  }
  function quiet() { el("fd-alert").className = "alert d-none"; syncClear(); }

  function csrf() {
    var field = document.querySelector("input[name=csrfmiddlewaretoken]");
    return field ? field.value : "";
  }

  // Every POST here is read by this page, which words its own failures (see api() and
  // problem()), so each carries X-Bims-Own-Errors: without it main.js answers any 5xx
  // with "The server could not save that", which is false for a lookup or a calculation.
  function send(url, body) {
    return fetch(url, body === undefined ? { credentials: "same-origin" } : FarmGeo.postInit(csrf(), body));
  }

  function problem(response) {
    return response.text().then(function (text) {
      try {
        var data = JSON.parse(text);
        if (data.error) return data.error;
      } catch (e) { /* not JSON: a login or error page */ }
      return response.status === 403
        ? "You do not have the right to do that, or the page was open too long. Reload and try again."
        : "The server returned an unexpected response (" + response.status + ").";
    });
  }

  // An Error that remembers the HTTP status, so a caller can tell "the lookup service is
  // down" (5xx) from "that request was refused" (4xx).
  function failure(message, status) {
    var error = new Error(message);
    error.status = status;
    return error;
  }

  function api(url, body) {
    return send(url, body).then(function (response) {
      if (!response.ok) return problem(response).then(function (m) { throw failure(m, response.status); });
      return response.json().catch(function () {
        throw new Error("The session has ended. Reload the page and sign in again.");
      });
    }, function (error) {
      // No answer at all: the browser's own "Failed to fetch" becomes a sentence.
      var lost = new Error(FarmGeo.connectionMessage(error));
      lost.connection = true;
      throw lost;
    });
  }

  function busy(button, work) {
    var html = button.innerHTML;
    button.disabled = true;
    button.innerHTML = '<span class="spinner-border spinner-border-sm"></span> ' + html;
    return work.catch(function (error) { notify(error.message, "danger"); })
      .then(function () { button.disabled = false; button.innerHTML = html; });
  }

  // ---- farms ---------------------------------------------------------------

  function farmById(id) { return farms.filter(function (f) { return f.id === id; })[0] || null; }

  function shownFarms() {
    var inactive = el("fd-show-inactive").checked;
    return farms.filter(function (f) { return inactive || f.active; });
  }

  function matches(farm, branch, term) {
    if (branch && String(farm.branch_id) !== branch) return false;
    return !term || (farm.name + " " + farm.code).toLowerCase().indexOf(term) !== -1;
  }

  function pickerFarms() {
    var branch = el("fd-branch").value, term = el("fd-farm-search").value.trim().toLowerCase();
    return shownFarms().filter(function (f) { return matches(f, branch, term); });
  }

  function mapFarms() {
    if (view !== "map") return shownFarms();
    var branch = el("fd-map-branch").value, term = el("fd-map-search").value.trim().toLowerCase();
    return shownFarms().filter(function (f) { return matches(f, branch, term); });
  }

  function destination() { return view === "geofence" ? el("fd-fence-farm").value : el("fd-farm").value; }

  function fillFarmSelects() {
    ["fd-farm", "fd-fence-farm"].forEach(function (id) {
      var select = el(id), was = select.value;
      select.innerHTML = '<option value="">Select a farm</option>' + shownFarms().map(function (f) {
        return '<option value="' + f.id + '">' + esc(f.name) + (f.code ? " (" + esc(f.code) + ")" : "") + "</option>";
      }).join("");
      select.value = shownFarms().some(function (f) { return String(f.id) === was; }) ? was : "";
    });
  }

  function renderPicker() {
    var rows = pickerFarms();
    el("fd-picker").innerHTML = rows.length ? rows.map(function (f) {
      return '<label class="d-flex gap-2 small py-1"><input type="checkbox" class="form-check-input fd-check" value="' + f.id + '"' +
        (picked.has(f.id) ? " checked" : "") + '><span><span class="fw-semibold">' + esc(f.name) + "</span>" +
        '<span class="d-block text-muted">' + esc(f.code) + " · " + esc(f.branch) + "</span></span></label>";
    }).join("") : '<div class="small text-muted">No farm matches.</div>';
    el("fd-picked").textContent = picked.size;
  }

  function renderMissing() {
    var box = el("fd-missing"), wrong = misplaced();
    box.classList.toggle("d-none", !missing.length && !wrong.length);
    if (!missing.length && !wrong.length) return;
    var html = "";
    if (missing.length) {
      var names = missing.slice(0, 8).map(function (f) { return esc(f.name); }).join(", ");
      html += '<i class="fas fa-triangle-exclamation"></i> <strong>' + missing.length +
        " farm(s) have no GPS position</strong> and cannot be measured: " + names +
        (missing.length > 8 ? " and " + (missing.length - 8) + " more" : "") + "." +
        (cfg.urls.capture ? ' <a href="' + cfg.urls.capture + '">Capture GPS</a>' : "");
    }
    if (wrong.length) {
      // Not changed here: the recorded position stays as it is, and is fixed where it is kept.
      html += (html ? "<br>" : "") + '<i class="fas fa-triangle-exclamation"></i> <strong>' + wrong.length +
        " farm(s) have a position outside the area the routing map covers</strong> (swapped or wrong) " +
        "and are left out of the map view: " +
        wrong.slice(0, 8).map(function (f) { return esc(f.name); }).join(", ") +
        (wrong.length > 8 ? " and " + (wrong.length - 8) + " more" : "") + "." +
        (cfg.urls.capture ? ' <a href="' + cfg.urls.capture + '">Capture GPS</a>' : "");
    }
    box.innerHTML = html;
  }

  // ---- map -----------------------------------------------------------------

  function pin(colour) {
    return L.divIcon({
      className: "fd-pin", iconSize: [22, 30], iconAnchor: [11, 30], popupAnchor: [0, -26],
      html: '<svg width="22" height="30" viewBox="0 0 28 36"><path d="M14 0C6.3 0 0 6.3 0 14c0 10.5 14 22 14 22s14-11.5 14-22C28 6.3 21.7 0 14 0z" fill="' +
        colour + '"/><circle cx="14" cy="14" r="5" fill="#fff"/></svg>'
    });
  }

  function isChosen(farm) {
    if (view === "compare" || view === "matrix") return picked.has(farm.id);
    return String(farm.id) === destination();
  }

  function known(farm) {
    if (route && route.farm.id === farm.id) return route;
    if (!compared) return null;
    return compared.rows.filter(function (r) { return r.id === farm.id; })[0] || null;
  }

  function popup(farm) {
    var figures = known(farm);
    var box = document.createElement("div");
    box.className = "small";
    box.innerHTML = "<div class='fw-bold'>" + esc(farm.name) + "</div>" +
      "<div class='text-muted'>" + esc(farm.code) + (farm.active ? "" : " · inactive") + "</div>" +
      "<div><b>Branch:</b> " + esc(farm.branch || "—") + "</div>" +
      "<div><b>Address:</b> " + esc(farm.address || "—") + "</div>" +
      "<div><b>Coordinates:</b> " + farm.latitude.toFixed(6) + ", " + farm.longitude.toFixed(6) + "</div>" +
      (figures
        ? "<div><b>" + (basisOf(figures) === "road" ? "Road distance" : "Estimate") + ":</b> " + km(figures.distance_km) +
          "</div><div><b>Time:</b> " + hhmm(figures.minutes) + "</div>"
        : "<div class='text-muted'>Distance not calculated yet.</div>") +
      "<div class='d-flex gap-1 mt-2'>" +
      (cfg.urls.farmMaster ? "<a class='btn btn-sm btn-outline-secondary' href='" + cfg.urls.farmMaster + "'>View Farm</a>" : "") +
      "<button type='button' class='btn btn-sm btn-primary'>Calculate Route</button></div>";
    box.querySelector("button").addEventListener("click", function () { routeTo(farm.id); });
    return box;
  }

  function basisOf(figures) {
    return figures.basis || (compared ? compared.basis : "road");
  }

  function drawFarms() {
    farmLayer.clearLayers();
    fenceLayer.clearLayers();
    var list = el("fd-show-farms").checked ? mapFarms()
      : farms.filter(isChosen);
    var cluster = list.length > 80 && map.getZoom() < 12;
    var cells = {};
    list.forEach(function (farm) {
      if (cluster && !isChosen(farm)) {
        var point = map.project([farm.latitude, farm.longitude], map.getZoom());
        var key = Math.floor(point.x / 60) + ":" + Math.floor(point.y / 60);
        (cells[key] = cells[key] || []).push(farm);
        return;
      }
      addPin(farm);
    });
    Object.keys(cells).forEach(function (key) {
      var group = cells[key];
      if (group.length === 1) { addPin(group[0]); return; }
      var bounds = L.latLngBounds(group.map(function (f) { return [f.latitude, f.longitude]; }));
      L.marker(bounds.getCenter(), {
        icon: L.divIcon({ className: "fd-cluster", iconSize: [34, 34], html: String(group.length) })
      }).on("click", function () { map.fitBounds(bounds.pad(.3), { maxZoom: 13 }); }).addTo(farmLayer);
    });
    if (el("fd-show-fence").checked) {
      var radius = cfg.geofenceRadius || Number(el("fd-fence-radius").value) || 0;
      if (radius) {
        list.forEach(function (f) {
          L.circle([f.latitude, f.longitude], { radius: radius, color: "#7c3aed", weight: 1, fillOpacity: .08 }).addTo(fenceLayer);
        });
      }
    }
    MapTags.refresh(map);
  }

  function addPin(farm) {
    var colour = isChosen(farm) ? COLOUR.chosen : farm.active ? COLOUR.farm : COLOUR.inactive;
    L.marker([farm.latitude, farm.longitude], { icon: pin(colour), title: farm.name })
      .bindPopup(function () { return popup(farm); })
      .addTo(farmLayer);
    if (el("fd-show-names").checked) {
      var figures = known(farm);
      MapTags.marker([farm.latitude, farm.longitude], {
        id: farm.id, name: farm.name, colour: colour,
        detail: figures && figures.distance_km != null ? km(figures.distance_km) : "",
        rank: isChosen(farm) ? 2 : farm.active ? 1 : 0
      }).addTo(farmLayer);
    }
  }

  function drawPickup() {
    if (pickupMarker) { map.removeLayer(pickupMarker); pickupMarker = null; }
    if (!pickup) return;
    pickupMarker = L.marker([pickup.latitude, pickup.longitude],
      { icon: pin(COLOUR.pickup), draggable: true, zIndexOffset: 1000 })
      .bindTooltip("Pickup point — drag to adjust", { direction: "top", offset: [0, -28] })
      .on("dragend", function (event) {
        var at = event.target.getLatLng();
        setPickup({ label: "Point on map", latitude: at.lat, longitude: at.lng }, { lookUp: true });
      })
      .addTo(map);
  }

  function decodePolyline(text) {
    var index = 0, lat = 0, lng = 0, out = [], shift, result, byte;
    function next() {
      shift = 0; result = 0;
      do { byte = text.charCodeAt(index++) - 63; result |= (byte & 0x1f) << shift; shift += 5; } while (byte >= 0x20);
      return (result & 1) ? ~(result >> 1) : (result >> 1);
    }
    while (index < text.length) { lat += next(); lng += next(); out.push([lat / 1e5, lng / 1e5]); }
    return out;
  }

  function linePoints(geometry) {
    if (!geometry) return [];
    if (geometry.type === "points") return geometry.coordinates;
    if (geometry.type === "geojson") return geometry.coordinates.map(function (c) { return [c[1], c[0]]; });
    return geometry.encoded ? decodePolyline(geometry.encoded) : [];
  }

  var GAP_WORTH_SAYING = 100;   // metres

  // Metres from where the road route ends to the farm's own position.
  function roadGap(answer) {
    var points = answer.basis === "road" ? linePoints(answer.geometry) : [];
    if (!points.length) return 0;
    return metresBetween(points[points.length - 1], [answer.farm.latitude, answer.farm.longitude]);
  }

  function drawRoute() {
    routeLayer.clearLayers();
    if (!route || view !== "single" || !el("fd-show-route").checked) return;
    var points = linePoints(route.geometry);
    if (!points.length) return;
    L.polyline(points, {
      color: "#1d4ed8", weight: 5, opacity: .85,
      dashArray: route.basis === "road" ? null : "8 8"
    }).addTo(routeLayer);
    // A road router stops at the nearest road. The last stretch is drawn dotted,
    // so it does not look as though the road figure reaches the farm itself.
    if (roadGap(route) >= GAP_WORTH_SAYING) {
      L.polyline([points[points.length - 1], [route.farm.latitude, route.farm.longitude]],
        { color: "#64748b", weight: 3, dashArray: "3 7", interactive: false }).addTo(routeLayer);
    }
    var middle = points[Math.floor(points.length / 2)];
    L.marker(middle, {
      interactive: false,
      icon: L.divIcon({
        className: "", iconSize: [0, 0], iconAnchor: [40, 10],
        html: '<span class="fd-distance-label">' + km(route.distance_km) + " · " + hhmm(route.minutes) + "</span>"
      })
    }).addTo(routeLayer);
  }

  /* Frame a list of [lat, lng] on the map, leaving out any position the router would
   * refuse. Nothing usable keeps the view as it is; one usable spot centres on it. The
   * pins themselves are not touched: a wrong pin is still drawn (and still opens its
   * popup), it just does not decide where the map looks. */
  function frame(points, padding, maxZoom) {
    var shown = FarmGeo.mapView(points, coverage);
    if (shown.mode === "point") map.setView(shown.points[0], maxZoom || 13);
    else if (shown.mode === "bounds") map.fitBounds(shown.points, { padding: padding || [30, 30] });
    return shown;
  }

  // Farms whose position the router would refuse (swapped, out of range, outside the area).
  function misplaced() {
    return farms.filter(function (f) { return !FarmGeo.plausible(f.latitude, f.longitude, coverage); });
  }

  // Farms the last comparison could not place on a road: left out of the framing too.
  function unplaced() {
    var out = {};
    if (compared) {
      compared.rows.forEach(function (r) {
        if (r.snap_status === "rejected" || r.snap_status === "invalid") out[r.id] = true;
      });
    }
    return out;
  }

  function fit() {
    var skip = unplaced();
    var points = mapFarms().filter(function (f) { return !skip[f.id]; })
      .map(function (f) { return [f.latitude, f.longitude]; });
    if (pickup) points.push([pickup.latitude, pickup.longitude]);
    frame(points);
  }

  // ---- pickup point --------------------------------------------------------

  function setPicking(on) {
    picking = on;
    el("fd-on-map").classList.toggle("is-active", on);
    el("fd-map").classList.toggle("is-picking", on);
  }

  function clearResults() {
    stamp += 1;
    route = null;
    compared = null;
    matrix = null;
  }

  function setPickup(place, options) {
    options = options || {};
    quiet();
    clearResults();
    pickup = place ? {
      label: place.label || "Pickup point",
      latitude: Number(Number(place.latitude).toFixed(6)),
      longitude: Number(Number(place.longitude).toFixed(6)),
      address: place.address || "",
      accuracy: place.accuracy || null
    } : null;
    setPicking(false);
    drawPickup();
    render();
    if (!pickup) return;
    if (options.centre) map.setView([pickup.latitude, pickup.longitude], Math.max(map.getZoom(), 12));
    if (!options.lookUp) { remember(pickup); return; }
    var asked = stamp;
    api(cfg.urls.reverse, { latitude: pickup.latitude, longitude: pickup.longitude })
      .then(function (data) {
        if (asked !== stamp) return;
        pickup.address = data.address;
        remember(pickup);
        renderPickup();
      })
      .catch(function (error) {
        // The point stands without its address. Say what happened: a lookup that is
        // switched off or down is "unavailable", not "not found".
        if (asked !== stamp) return;
        remember(pickup);
        notify(FarmGeo.addressFailure(error));
      });
  }

  function renderPickup() {
    var box = el("fd-pickup");
    if (!pickup) {
      box.innerHTML = '<span class="text-muted">No pickup point chosen yet.</span>';
      return;
    }
    box.innerHTML = '<div class="fw-semibold">' + esc(pickup.label) + "</div>" +
      (pickup.address ? "<div>" + esc(pickup.address) + "</div>" : "") +
      '<div class="text-muted">Lat: ' + pickup.latitude + " Lon: " + pickup.longitude + "</div>" +
      (pickup.accuracy ? '<div class="text-muted">GPS accuracy: about ' + Math.round(pickup.accuracy) + " m</div>" : "") +
      '<div class="d-flex gap-1 mt-1">' +
      '<button type="button" class="btn btn-sm btn-outline-secondary" id="fd-edit">Edit</button>' +
      '<button type="button" class="btn btn-sm btn-outline-secondary" id="fd-clear">Clear</button>' +
      (cfg.can.add ? '<button type="button" class="btn btn-sm btn-outline-primary" id="fd-save">Save point</button>' : "") +
      "</div>";
    el("fd-edit").addEventListener("click", function () {
      el("fd-edit-label").value = pickup.label;
      el("fd-edit-lat").value = pickup.latitude;
      el("fd-edit-lng").value = pickup.longitude;
      el("fd-pickup-edit").classList.toggle("d-none");
    });
    el("fd-clear").addEventListener("click", function () { setPickup(null); });
    if (cfg.can.add) el("fd-save").addEventListener("click", savePoint);
  }

  function useMyLocation() {
    if (!navigator.geolocation || !window.isSecureContext) {
      notify(FarmGeo.gpsFailure(null, false));
      return;
    }
    var button = el("fd-gps");
    var wanted = epoch;
    button.disabled = true;
    navigator.geolocation.getCurrentPosition(function (position) {
      button.disabled = false;
      if (wanted !== epoch) return;     // the screen was cleared while the device was still looking
      if (!FarmGeo.validPoint(position.coords.latitude, position.coords.longitude)) {
        notify("The device gave a location that cannot be right. Try again, or use Select on Map.");
        return;
      }
      setPickup({
        label: "My Location", latitude: position.coords.latitude, longitude: position.coords.longitude,
        accuracy: position.coords.accuracy
      }, { lookUp: true, centre: true });
      notify("Location found, accurate to about " + Math.round(position.coords.accuracy) +
        " m. Drag the blue pin if it is not where you are.", "info");
    }, function (error) {
      button.disabled = false;
      if (wanted !== epoch) return;
      // "Denied" is also what a browser says when the device's Location switch is off.
      // The site's own permission state, where the browser offers it, tells them apart.
      var permissions = navigator.permissions && navigator.permissions.query
        ? navigator.permissions.query({ name: "geolocation" }).then(function (s) { return s.state; }, function () { return ""; })
        : Promise.resolve("");
      permissions.then(function (state) { notify(FarmGeo.gpsFailure(error, true, state)); });
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  }

  function searchAddress() {
    var list = el("fd-search-results");
    list.innerHTML = "";
    quiet();
    var wanted = epoch;
    busy(el("fd-search-go"), api(cfg.urls.search, { q: el("fd-search").value }).then(function (data) {
      if (wanted !== epoch) return;     // cleared while the lookup was out: its list is not wanted
      if (!data.results.length) {
        list.innerHTML = '<div class="list-group-item text-muted">Nothing found. Try the village or town name alone.</div>';
        return;
      }
      data.results.forEach(function (found) {
        var item = document.createElement("button");
        item.type = "button";
        item.className = "list-group-item list-group-item-action px-1";
        item.textContent = found.label;
        item.addEventListener("click", function () {
          list.innerHTML = "";
          setPickup({ label: found.label.split(",")[0], latitude: found.latitude, longitude: found.longitude,
                      address: found.label }, { centre: true });
        });
        list.appendChild(item);
      });
    }).catch(function (error) { throw new Error(FarmGeo.addressFailure(error)); })).then(syncClear);
  }

  // ---- saved, recent and office points -------------------------------------

  var RECENT_KEY = "farmDistance.recent." + cfg.userId;

  function recent() {
    try { return JSON.parse(localStorage.getItem(RECENT_KEY)) || []; } catch (e) { return []; }
  }

  function remember(place) {
    var list = recent().filter(function (p) {
      return !(p.latitude === place.latitude && p.longitude === place.longitude);
    });
    list.unshift({ label: place.label, latitude: place.latitude, longitude: place.longitude, address: place.address });
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 6))); } catch (e) { /* storage is off */ }
    renderPlaces();
  }

  function places() {
    var out = [];
    saved.forEach(function (p) {
      out.push({ key: "saved:" + p.id, group: "Saved", label: p.name, latitude: p.latitude,
                 longitude: p.longitude, address: p.address, id: p.id });
    });
    cfg.offices.forEach(function (p, i) {
      out.push({ key: "office:" + i, group: "Branch offices", label: p.label, latitude: p.latitude, longitude: p.longitude });
    });
    recent().forEach(function (p, i) {
      out.push({ key: "recent:" + i, group: "Recently used", label: p.label, latitude: p.latitude,
                 longitude: p.longitude, address: p.address });
    });
    return out;
  }

  function placeByKey(key) { return places().filter(function (p) { return p.key === key; })[0] || null; }

  function renderPlaces() {
    var select = el("fd-places"), was = select.value, groups = {};
    places().forEach(function (p) { (groups[p.group] = groups[p.group] || []).push(p); });
    select.innerHTML = '<option value="">Choose a point</option>' + Object.keys(groups).map(function (name) {
      return '<optgroup label="' + name + '">' + groups[name].map(function (p) {
        return '<option value="' + p.key + '">' + esc(p.label) + "</option>";
      }).join("") + "</optgroup>";
    }).join("");
    select.value = placeByKey(was) ? was : "";
    renderOrigins();
  }

  function renderOrigins() {
    var list = places().filter(function (p) { return p.group !== "Recently used"; });
    if (pickup) list.unshift({ key: "current", label: "Current pickup: " + pickup.label });
    el("fd-origins").innerHTML = list.length ? list.map(function (p) {
      return '<label class="d-flex gap-2 small py-1"><input type="checkbox" class="form-check-input fd-origin" value="' + p.key + '"' +
        (origins.has(p.key) ? " checked" : "") + "><span>" + esc(p.label) + "</span></label>";
    }).join("") : '<div class="small text-muted">Choose a pickup point above, or save some.</div>';
  }

  function loadSaved() {
    return api(cfg.urls.points).then(function (data) { saved = data.points; renderPlaces(); })
      .catch(function (error) { notify(error.message, "danger"); });
  }

  function savePoint() {
    var name = window.prompt("Name this pickup point:", pickup.label);
    if (!name || !name.trim()) return;
    api(cfg.urls.pointCreate, { name: name, latitude: pickup.latitude, longitude: pickup.longitude, address: pickup.address })
      .then(function (point) {
        pickup.label = point.name;
        renderPickup();
        notify("Saved as " + point.name + ".", "success");
        return loadSaved();
      })
      .catch(function (error) { notify(error.message, "danger"); });
  }

  function chosenSaved() {
    var place = placeByKey(el("fd-places").value);
    if (!place || !place.id) { notify("Choose one of your saved points first."); return null; }
    return place;
  }

  function renamePoint() {
    var place = chosenSaved();
    if (!place) return;
    var name = window.prompt("New name:", place.label);
    if (!name || !name.trim()) return;
    api(cfg.urls.pointEdit.replace("/0/", "/" + place.id + "/"), { name: name })
      .then(loadSaved).catch(function (error) { notify(error.message, "danger"); });
  }

  function deletePoint() {
    var place = chosenSaved();
    if (!place || !window.confirm("Delete the saved point " + place.label + "?")) return;
    api(cfg.urls.pointDelete.replace("/0/", "/" + place.id + "/"), {})
      .then(function () { origins.delete(place.key); return loadSaved(); })
      .catch(function (error) { notify(error.message, "danger"); });
  }

  // ---- calculations --------------------------------------------------------

  function needPickup() {
    if (pickup) return true;
    notify("Choose a pickup point first: on the map, from your location, or by address.");
    return false;
  }

  function preference() {
    var chosen = document.querySelector("input[name=fd-pref]:checked");
    return chosen ? chosen.value : "fastest";
  }

  function calculate() {
    var id = Number(el("fd-farm").value);
    if (!needPickup()) return;
    if (!id) { notify("Select a farm."); return; }
    quiet();
    var asked = stamp;
    busy(el("fd-calculate"), api(cfg.urls.calculate, { origin: pickup, farm_id: id, preference: preference() })
      .then(function (data) {
        if (asked !== stamp) return;
        route = data;
        render();
        frame(linePoints(data.geometry), [40, 40]);
      }));
  }

  function routeTo(id) {
    map.closePopup();
    showView("single");
    el("fd-farm").value = String(id);
    route = null;
    render();
    calculate();
  }

  function compare(ids, button) {
    if (!needPickup()) return;
    if (!ids.length) { notify("Tick at least one farm."); return; }
    quiet();
    var asked = stamp;
    busy(button, api(cfg.urls.compare, { origin: pickup, farm_ids: ids }).then(function (data) {
      if (asked !== stamp) return;
      compared = data;
      sortKey = "distance_km";
      sortDown = false;
      render();
      fit();
    }));
  }

  function matrixOrigins() {
    var out = [];
    origins.forEach(function (key) {
      var p = key === "current" ? pickup : placeByKey(key);
      if (p) out.push({ label: p.label, latitude: p.latitude, longitude: p.longitude });
    });
    return out;
  }

  function buildMatrix() {
    var from = matrixOrigins();
    if (!from.length) { notify("Tick at least one pickup point for the matrix."); return; }
    if (!picked.size) { notify("Tick at least one farm."); return; }
    quiet();
    var asked = stamp;
    busy(el("fd-build-matrix"), api(cfg.urls.matrix, { origins: from, farm_ids: Array.from(picked) })
      .then(function (data) {
        if (asked !== stamp) return;
        matrix = data;
        matrix.request = from;
        renderMatrix();
      }));
  }

  function download(spec) {
    var parts = spec.split(":"), kind = parts[0], format = parts[1], body;
    if (kind === "matrix") {
      if (!matrix) { notify("Build the matrix first."); return; }
      body = { kind: kind, format: format, origins: matrix.request,
               farm_ids: matrix.farms.map(function (f) { return f.id; }) };
    } else {
      var rows = tableRows();
      if (!rows.length) { notify("Calculate the distances first."); return; }
      body = { kind: kind, format: format, origin: pickup, farm_ids: rows.map(function (r) { return r.id; }) };
    }
    send(cfg.urls.export, body).then(function (response) {
      if (!response.ok) return problem(response).then(function (m) { throw new Error(m); });
      return response.blob().then(function (blob) {
        var link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = "farm-distances." + format;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(function () { URL.revokeObjectURL(link.href); }, 5000);
      });
    }).catch(function (error) { notify(FarmGeo.connectionMessage(error), "danger"); });
  }

  // ---- panels --------------------------------------------------------------

  function mapsLink(farm) {
    return "https://www.google.com/maps/dir/?api=1&destination=" + farm.latitude + "," + farm.longitude +
      (pickup ? "&origin=" + pickup.latitude + "," + pickup.longitude : "");
  }

  /* What the router did to a position: moved to a road, how far, and whether to check it.
   * "review", "rejected" and "invalid" mean the figure beside it is not verified. */
  function needsCheck(r) { return FarmGeo.needsCheck(r); }

  function snapAlert(snap) {
    if (!snap || !snap.warnings || !snap.warnings.length) return "";
    var strong = snap.status === "review";
    return '<div class="alert alert-' + (strong ? "warning" : "info") + ' py-1 px-2 small mt-2 mb-0">' +
      "<b>" + (strong ? "Check these positions" : "Position note") + "</b><br>" +
      snap.warnings.map(esc).join("<br>") + "</div>";
  }

  function renderResult() {
    var box = el("fd-result");
    if (!route) { box.innerHTML = ""; return; }
    var road = route.basis === "road";
    box.innerHTML = (road ? "" : '<div class="alert alert-warning py-1 px-2 small mb-2">' + esc(route.estimate_reason || "The routing service could not be reached.") + ' These are <b>straight-line estimates</b>, not road distances.</div>') +
      '<div class="border rounded p-2">' +
      '<div class="fd-headline"><div><span>' + (road ? "Road Distance" : "Estimated Distance") + "</span><b>" + km(route.distance_km) + "</b></div>" +
      "<div><span>Estimated Time</span><b>" + hhmm(route.minutes) + "</b></div></div>" +
      '<div class="small">Straight line: ' + km(route.straight_km) + "</div>" +
      snapAlert(route.snap) +
      (roadGap(route) >= GAP_WORTH_SAYING
        ? '<div class="small text-warning-emphasis">The road ends about ' + Math.round(roadGap(route)).toLocaleString("en-IN") +
          " m from the farm; that last stretch is not in the road distance.</div>" : "") +
      (route.summary ? '<div class="small"><b>Via:</b> ' + esc(route.summary) + "</div>" : "") +
      '<div class="small"><b>From:</b> ' + esc(pickup.address || pickup.label) + "</div>" +
      '<div class="small"><b>To:</b> ' + esc(route.farm.name) + (route.farm.address ? ", " + esc(route.farm.address) : "") + "</div>" +
      '<div class="small text-muted">Calculated ' + when(route.calculated_at) + " · " + esc(route.provider) + " · no live traffic</div>" +
      "</div>" +
      '<div class="d-flex gap-1 mt-2"><a class="btn btn-sm btn-outline-primary flex-fill" target="_blank" rel="noopener" href="' + mapsLink(route.farm) + '"><i class="fas fa-location-arrow"></i> Open in Maps</a>' +
      (cfg.urls.planner ? '<a class="btn btn-sm btn-outline-secondary flex-fill" href="' + plannerLink([route.farm.id]) + '"><i class="fas fa-route"></i> Open in Planner</a>' : "") +
      "</div>";
  }

  function tableRows() {
    if (!compared) return [];
    var term = el("fd-table-search").value.trim().toLowerCase();
    var within = Number(el("fd-within").value) || 0;
    var rows = compared.rows.filter(function (r) {
      if (term && (r.name + " " + r.code).toLowerCase().indexOf(term) === -1) return false;
      return !within || (r.distance_km !== null && r.distance_km <= within);
    });
    rows.sort(function (a, b) {
      var x = a[sortKey], y = b[sortKey];
      if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1;
      var order = typeof x === "string" ? x.localeCompare(y) : x - y;
      return sortDown ? -order : order;
    });
    return rows;
  }

  function renderTable() {
    var body = el("fd-rows"), note = el("fd-table-note");
    all(".fd-sort").forEach(function (b) { b.classList.toggle("is-on", b.dataset.sort === sortKey); });
    if (!compared) {
      body.innerHTML = '<tr><td colspan="7" class="text-center text-muted py-3">' +
        (view === "compare" ? "Choose a pickup point, tick farms and press Compare Distances."
          : "Choose a pickup point, then Show distances to all farms.") + "</td></tr>";
      note.textContent = "";
      return;
    }
    // "Nearest" is a claim that this is the closest farm by road, so it goes to the closest
    // farm whose position checked out. A shorter figure for a farm whose pin had to be moved
    // a long way to reach a road is not a measurement of that farm, and is marked as such.
    var rows = tableRows(), near = FarmGeo.nearestRow(compared.rows), nearest = near && near.id;
    body.innerHTML = rows.length ? rows.map(function (r, i) {
      return '<tr class="' + (r.id === nearest && near.verified ? "is-nearest" : "") + '"><td>' + (i + 1) + "</td>" +
        "<td>" + esc(r.name) + ' <span class="text-muted">(' + esc(r.code) + ")</span>" +
        (r.id === nearest
          ? (near.verified ? ' <span class="badge bg-success">Nearest</span>'
            : ' <span class="badge bg-warning text-dark" title="Every road figure here is for a position that needs checking">Nearest (unverified)</span>')
          : "") +
        (needsCheck(r) ? ' <span class="badge bg-warning text-dark">Check position</span>' : "") +
        (r.snap_note && r.snap_status !== "ok" && r.snap_status !== "unknown"
          ? '<div class="small text-warning-emphasis">' + esc(r.snap_note) + "</div>" : "") + "</td>" +
        "<td>" + esc(r.branch) + "</td>" +
        '<td class="text-end">' + km(r.distance_km) + "</td>" +
        '<td class="text-end">' + km(r.straight_km) + "</td>" +
        '<td class="text-end">' + hhmm(r.minutes) + "</td>" +
        '<td class="text-center text-nowrap">' +
        '<button type="button" class="btn btn-sm btn-outline-secondary" data-see="' + r.id + '">View</button> ' +
        '<button type="button" class="btn btn-sm btn-outline-primary" data-route="' + r.id + '">Route</button> ' +
        '<a class="btn btn-sm btn-outline-secondary" target="_blank" rel="noopener" title="Open in Google Maps" href="' + mapsLink(r) + '"><i class="fas fa-location-arrow"></i></a>' +
        "</td></tr>";
    }).join("") : '<tr><td colspan="7" class="text-center text-muted py-3">No farm matches.</td></tr>';
    note.textContent = rows.length + " of " + compared.rows.length + " farms · " +
      (compared.basis === "road" ? "road distances" : "STRAIGHT-LINE ESTIMATES, " + (compared.estimate_reason || "the routing service was not reached")) +
      " · calculated " + when(compared.calculated_at) + " · " + compared.provider + " · no live traffic" +
      (compared.needs_correction ? " · " + compared.needs_correction + (compared.needs_correction === 1 ? " farm" : " farms") +
        " with a position to check in Farm Geo Positioning" : "") +
      (compared.pickup_snap && compared.pickup_snap.note ? " · " + compared.pickup_snap.note : "");
  }

  function stat(label, value) { return '<div class="fd-stat"><span>' + label + "</span><b>" + value + "</b></div>"; }

  function renderStats() {
    var s = compared && compared.summary;
    function named(id) {
      var r = compared.rows.filter(function (row) { return row.id === id; })[0];
      return esc(r.name) + " (" + km(r.distance_km) + ")";
    }
    var near = s && FarmGeo.nearestRow(compared.rows);
    el("fd-stats").innerHTML = stat("Total Farms", mapFarms().length) +
      stat("Nearest Farm", near ? named(near.id) + (near.verified ? "" : " · unverified") +
        (near.closerUnverified.length ? '<div class="small fw-normal text-warning-emphasis">' + near.closerUnverified.length +
          " closer farm(s) have a position to check</div>" : "") : "—") +
      stat("Farthest Farm", s ? named(s.farthest) : "—") +
      stat("Avg. Distance", s ? km(s.average_km) : "—") +
      stat("Avg. Time", s ? hhmm(s.average_minutes) : "—");
  }

  function renderMatrix() {
    var box = el("fd-matrix"), note = el("fd-matrix-note");
    if (!matrix) {
      box.innerHTML = '<div class="text-muted small p-3">Tick farms and pickup points, then press Build Matrix.</div>';
      note.textContent = "";
      return;
    }
    box.innerHTML = '<table class="table table-sm table-bordered mb-0 ds-grid"><thead><tr><th>Pickup Point</th>' +
      matrix.farms.map(function (f) {
        return '<th class="text-end">' + esc(f.name) +
          (needsCheck(f) ? ' <i class="fas fa-triangle-exclamation text-warning" title="' + esc(f.snap_note) + '"></i>' +
            '<div class="small fw-normal text-warning-emphasis">check position</div>' : "") + "</th>";
      }).join("") +
      "</tr></thead><tbody>" + matrix.origins.map(function (label, i) {
        return "<tr><th>" + esc(label) + "</th>" + matrix.distance_km[i].map(function (v, j) {
          return '<td class="text-end text-nowrap">' + km(v) +
            (v === null ? "" : '<div class="small text-muted">' + hhmm(matrix.minutes[i][j]) + "</div>") + "</td>";
        }).join("") + "</tr>";
      }).join("") + "</tbody></table>";
    note.textContent = (matrix.basis === "road" ? "Road distances" : "STRAIGHT-LINE ESTIMATES, " + (matrix.estimate_reason || "the routing service was not reached")) +
      " · calculated " + when(matrix.calculated_at) + " · " + matrix.provider + " · no live traffic" +
      (matrix.farms.some(needsCheck) ? " · farms marked check position need their recorded position checked" : "");
  }

  function renderNearest() {
    var box = el("fd-nearest");
    if (!pickup) { box.innerHTML = '<span class="text-muted">Choose a point above to see it and the farms around it.</span>'; return; }
    var here = [pickup.latitude, pickup.longitude];
    var rows = shownFarms().map(function (f) { return { farm: f, m: metresBetween(here, [f.latitude, f.longitude]) }; })
      .sort(function (a, b) { return a.m - b.m; }).slice(0, 8);
    box.innerHTML = rows.length ? rows.map(function (r) {
      return '<div class="d-flex justify-content-between border-bottom py-1"><span>' + esc(r.farm.name) +
        "</span><b>" + (r.m / 1000).toFixed(1) + " km</b></div>";
    }).join("") : '<span class="text-muted">No farms with a position.</span>';
  }

  function plannerLink(ids) {
    var params = new URLSearchParams();
    if (pickup) {
      params.set("start_lat", pickup.latitude);
      params.set("start_lng", pickup.longitude);
      params.set("start_label", pickup.label);
    }
    if (ids.length) params.set("farms", ids.join(","));
    var query = params.toString();
    return cfg.urls.planner + (query ? "?" + query : "");
  }

  // ---- tools ---------------------------------------------------------------

  function testFence() {
    var farm = farmById(Number(el("fd-fence-farm").value));
    var radius = Number(el("fd-fence-radius").value);
    var box = el("fd-fence-result");
    if (testCircle) { map.removeLayer(testCircle); testCircle = null; }
    box.innerHTML = "";
    if (!needPickup()) return;
    if (!farm) { notify("Select a farm."); return; }
    var verdict = FarmGeo.fenceVerdict(pickup, farm, radius);
    if (verdict.state === "invalid-pickup") { notify("The pickup point has no usable position. Choose it again."); return; }
    if (verdict.state === "invalid-farm") { notify(farm.name + " has no usable GPS position, so the fence cannot be tested."); return; }
    if (verdict.state === "invalid-radius") { notify("Enter a radius of at least 10 metres."); return; }
    quiet();
    var metres = verdict.metres, state = verdict.state;
    var colour = state === "inside" ? "#16a34a" : state === "outside" ? "#dc2626" : "#d97706";
    var tone = state === "inside" ? "success" : state === "outside" ? "danger" : "warning";
    testCircle = L.circle([farm.latitude, farm.longitude],
      { radius: radius, color: colour, weight: 2, fillOpacity: .1 }).addTo(map);
    map.fitBounds(testCircle.getBounds().extend([pickup.latitude, pickup.longitude]), { padding: [30, 30] });
    var heading = state === "inside" ? "Inside the fence." : state === "outside" ? "Outside the fence." :
      "Cannot tell: the fence edge is within the GPS error.";
    box.innerHTML = '<div class="alert alert-' + tone + ' py-2 small mb-0" data-state="' + state + '"><b>' + heading +
      "</b><br>" + Math.round(metres).toLocaleString("en-IN") +
      " m from " + esc(farm.name) + " in a straight line; radius " + radius + " m." +
      (verdict.accuracy ? " GPS accuracy about " + Math.round(verdict.accuracy) + " m." : "") + "</div>";
    syncClear();
  }

  function readCoordinates(text) {
    text = String(text || "").trim();
    var url = text.match(/[@=](-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)/) || text.match(/!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)/);
    if (url) return [Number(url[1]), Number(url[2])];
    var plain = text.match(/^(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)$/);
    if (plain) return [Number(plain[1]), Number(plain[2])];
    var part = /(\d+(?:\.\d+)?)\s*°\s*(?:(\d+(?:\.\d+)?)\s*['′]\s*)?(?:(\d+(?:\.\d+)?)\s*(?:"|″|'')\s*)?([NSEW])/gi;
    var found = [], m;
    while ((m = part.exec(text))) {
      var value = Number(m[1]) + Number(m[2] || 0) / 60 + Number(m[3] || 0) / 3600;
      var side = m[4].toUpperCase();
      found.push({ value: side === "S" || side === "W" ? -value : value, lat: side === "N" || side === "S" });
    }
    if (found.length !== 2 || found[0].lat === found[1].lat) return null;
    return found[0].lat ? [found[0].value, found[1].value] : [found[1].value, found[0].value];
  }

  function dms(value, positive, negative, secondsToo) {
    var side = value < 0 ? negative : positive;
    // Rounded once, in the smallest unit shown, so it cannot print 60.
    var units = Math.round(Math.abs(value) * (secondsToo ? 360000 : 600000));
    var perDegree = secondsToo ? 360000 : 600000;
    var degrees = Math.floor(units / perDegree), rest = units - degrees * perDegree;
    if (!secondsToo) return degrees + "° " + (rest / 10000).toFixed(4) + "' " + side;
    var minutes = Math.floor(rest / 6000);
    return degrees + "° " + minutes + "' " + ((rest - minutes * 6000) / 100).toFixed(2) + '" ' + side;
  }

  function convert() {
    var box = el("fd-converted");
    var at = readCoordinates(el("fd-coords").value);
    if (!at || Math.abs(at[0]) > 90 || Math.abs(at[1]) > 180) {
      box.innerHTML = '<div class="text-danger">Could not read that. Give latitude then longitude, in decimal or degrees-minutes-seconds, or a Google Maps link.</div>';
      syncClear();
      return;
    }
    var rows = [
      ["Decimal degrees", at[0].toFixed(6) + ", " + at[1].toFixed(6)],
      ["Degrees minutes seconds", dms(at[0], "N", "S", true) + ", " + dms(at[1], "E", "W", true)],
      ["Degrees decimal minutes", dms(at[0], "N", "S", false) + ", " + dms(at[1], "E", "W", false)],
      ["Google Maps link", "https://www.google.com/maps?q=" + at[0].toFixed(6) + "," + at[1].toFixed(6)]
    ];
    box.innerHTML = rows.map(function (r, i) {
      return '<div class="border-bottom py-1"><div class="text-muted">' + r[0] + '</div><div class="d-flex gap-1">' +
        '<span class="flex-fill text-break">' + esc(r[1]) + '</span><button type="button" class="btn btn-sm btn-outline-secondary" data-copy="' + i + '">Copy</button></div></div>';
    }).join("") + '<button type="button" class="btn btn-sm btn-outline-primary mt-2" id="fd-converted-use">Use as pickup point</button>';
    all("[data-copy]").forEach(function (button) {
      button.addEventListener("click", function () {
        var value = rows[Number(button.dataset.copy)][1];
        if (!navigator.clipboard) { window.prompt("Copy:", value); return; }
        navigator.clipboard.writeText(value).then(function () { button.textContent = "Copied"; });
      });
    });
    el("fd-converted-use").addEventListener("click", function () {
      showView("location");
      setPickup({ label: "Converted point", latitude: at[0], longitude: at[1] }, { lookUp: true, centre: true });
    });
    map.setView(at, 13);
    syncClear();
  }

  // ---- views ---------------------------------------------------------------

  function render() {
    renderPickup();
    renderOrigins();
    renderPicker();
    renderResult();
    renderTable();
    renderStats();
    renderMatrix();
    renderNearest();
    drawFarms();
    drawRoute();
    if (cfg.urls.planner) el("fd-open-planner").href = plannerLink(Array.from(picked));
    syncClear();
  }

  // ---- clear ---------------------------------------------------------------
  //
  // Puts the screen back as it was when it opened: no pickup point, no ticked farms or
  // pickup places, no result, no typed text, filters off, and the map framed on the farms.
  // It changes nothing that is stored: saved points, the "recently used" list, saved
  // routes, farms and their positions are all left as they are. The map's base layer and
  // the Show/Farm Names/Route/Geofence switches are display choices, not a search, so
  // they stay where the user set them.

  function typedEdit() {
    var open = !el("fd-pickup-edit").classList.contains("d-none");
    if (!open) return false;
    var label = el("fd-edit-label").value.trim(), lat = el("fd-edit-lat").value.trim(), lng = el("fd-edit-lng").value.trim();
    if (!pickup) return !!(label || lat || lng);
    return label !== pickup.label || lat !== String(pickup.latitude) || lng !== String(pickup.longitude);
  }

  function preferenceChanged() {
    return all("input[name=fd-pref]").some(function (r) { return r.checked !== r.defaultChecked; });
  }

  /* Is there anything on the screen that Clear would take away? */
  function hasWork() {
    var radius = el("fd-fence-radius");
    return !!(pickup || route || compared || matrix || picked.size || origins.size || testCircle ||
      !el("fd-alert").classList.contains("d-none") ||
      el("fd-search").value.trim() || el("fd-search-results").children.length || typedEdit() ||
      el("fd-farm").value || el("fd-fence-farm").value || el("fd-places").value ||
      el("fd-branch").value || el("fd-farm-search").value || el("fd-map-branch").value ||
      el("fd-map-search").value || el("fd-table-search").value || el("fd-within").value ||
      el("fd-show-inactive").checked || preferenceChanged() ||
      el("fd-coords").value.trim() || el("fd-converted").innerHTML || el("fd-fence-result").innerHTML ||
      radius.value !== radius.defaultValue);
  }

  function syncClear() {
    var button = el("fd-reset");
    if (button) button.disabled = !hasWork();
  }

  /* What would be hard to get back: coordinates typed but not yet applied, or a long list
   * of ticked farms. A pickup point is not on this list: every point used is kept in
   * "Recently used", and a calculation is only a button press away. */
  function lossWorthAsking() {
    var lost = [];
    if (typedEdit()) lost.push("the coordinates you typed have not been applied");
    if (picked.size >= CONFIRM_FARMS) lost.push(picked.size + " ticked farms will be unticked");
    return lost;
  }

  function clearAll(confirmed) {
    var lost = lossWorthAsking();
    if (lost.length && !confirmed &&
        !window.confirm("Clear this screen? " + lost.join(", and ") + ". " +
                        "Saved points, saved routes and farm records are not touched.")) return false;
    epoch += 1;
    picked.clear();
    origins.clear();
    sortKey = "distance_km";
    sortDown = false;
    ["fd-search", "fd-edit-label", "fd-edit-lat", "fd-edit-lng", "fd-farm-search", "fd-map-search",
     "fd-table-search", "fd-coords"].forEach(function (id) { el(id).value = ""; });
    el("fd-search-results").innerHTML = "";
    el("fd-search-box").classList.add("d-none");
    el("fd-pickup-edit").classList.add("d-none");
    el("fd-converted").innerHTML = "";
    el("fd-fence-result").innerHTML = "";
    if (testCircle) { map.removeLayer(testCircle); testCircle = null; }
    el("fd-fence-radius").value = el("fd-fence-radius").defaultValue;
    el("fd-show-inactive").checked = false;
    all("input[name=fd-pref]").forEach(function (r) { r.checked = r.defaultChecked; });
    fillFarmSelects();      // Inactive is off again, so the farm lists are the opening ones
    ["fd-farm", "fd-fence-farm", "fd-places", "fd-branch", "fd-map-branch", "fd-within"].forEach(function (id) {
      el(id).value = "";    // main.js keeps a searchable list in step with a value set here
    });
    el("fd-gps").disabled = false;
    map.closePopup();
    setPickup(null);        // quiets the message line, drops every result, redraws, and says "No pickup point"
    map.setView(DEFAULT_CENTRE, DEFAULT_ZOOM, { animate: false });
    fit();
    return true;
  }

  function showView(name) {
    view = name;
    all("[data-show]").forEach(function (node) {
      node.classList.toggle("d-none", node.dataset.show.split(" ").indexOf(view) === -1);
    });
    all(".fd-tabs button").forEach(function (b) { b.classList.toggle("is-active", b.dataset.view === view); });
    el("fd-pickup-title").textContent = view === "geofence" ? "1. Test Point"
      : view === "location" ? "Point to look at" : "1. Pickup Point (Starting Location)";
    if (testCircle && view !== "geofence") { map.removeLayer(testCircle); testCircle = null; }
    render();
    map.invalidateSize();
  }

  function init() {
    map = L.map("fd-map").setView([26.43, 82.53], 8);
    MapTags.watch(map);
    function tiles(layer, max, attribution) {
      return L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/" + layer + "/MapServer/tile/{z}/{y}/{x}",
        { maxZoom: max, attribution: attribution });
    }
    bases.map = L.tileLayer(BIMS_MAP.url, { maxZoom: BIMS_MAP.maxZoom, attribution: BIMS_MAP.attribution }).addTo(map);
    bases.satellite = tiles("World_Imagery", 19, "Imagery &copy; Esri");
    bases.hybrid = L.layerGroup([
      tiles("World_Imagery", 19, "Imagery &copy; Esri"),
      tiles("Reference/World_Transportation", 19, ""),
      tiles("Reference/World_Boundaries_and_Places", 19, "")
    ]);
    bases.terrain = tiles("World_Topo_Map", 19, "Map &copy; Esri");
    fenceLayer = L.layerGroup().addTo(map);
    routeLayer = L.layerGroup().addTo(map);
    farmLayer = L.layerGroup().addTo(map);

    map.on("click", function (event) {
      if (!picking) return;
      setPickup({ label: "Point on map", latitude: event.latlng.lat, longitude: event.latlng.lng }, { lookUp: true });
    });
    map.on("zoomend", drawFarms);

    all(".fd-tabs button").forEach(function (b) { b.addEventListener("click", function () { quiet(); showView(b.dataset.view); }); });
    all("#fd-base button").forEach(function (button) {
      button.addEventListener("click", function () {
        Object.keys(bases).forEach(function (k) { map.removeLayer(bases[k]); });
        bases[button.dataset.base].addTo(map);
        all("#fd-base button").forEach(function (b) {
          b.className = "btn " + (b === button ? "btn-primary" : "btn-outline-secondary");
        });
      });
    });

    el("fd-on-map").addEventListener("click", function () {
      setPicking(!picking);
      if (picking) notify("Click the map to place the pickup point.", "info"); else quiet();
    });
    el("fd-gps").addEventListener("click", useMyLocation);
    el("fd-by-address").addEventListener("click", function () {
      el("fd-search-box").classList.toggle("d-none");
      el("fd-search").focus();
    });
    el("fd-search-go").addEventListener("click", searchAddress);
    el("fd-search").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); searchAddress(); } });
    el("fd-edit-apply").addEventListener("click", function () {
      var lat = parseFloat(el("fd-edit-lat").value), lng = parseFloat(el("fd-edit-lng").value);
      if (!FarmGeo.validPoint(lat, lng)) { notify("Enter a valid latitude and longitude."); return; }
      var moved = !pickup || lat !== pickup.latitude || lng !== pickup.longitude;
      el("fd-pickup-edit").classList.add("d-none");
      setPickup({ label: el("fd-edit-label").value.trim() || "Pickup point", latitude: lat, longitude: lng,
                  address: moved ? "" : pickup.address }, { lookUp: moved, centre: true });
    });
    el("fd-place-use").addEventListener("click", function () {
      var place = placeByKey(el("fd-places").value);
      if (!place) { notify("Choose a point from the list first."); return; }
      setPickup(place, { centre: true });
    });
    if (el("fd-place-rename")) el("fd-place-rename").addEventListener("click", renamePoint);
    if (el("fd-place-delete")) el("fd-place-delete").addEventListener("click", deletePoint);

    el("fd-farm").addEventListener("change", function () { route = null; render(); });
    all("input[name=fd-pref]").forEach(function (r) { r.addEventListener("change", function () { route = null; render(); }); });
    el("fd-calculate").addEventListener("click", calculate);
    el("fd-compare").addEventListener("click", function () { compare(Array.from(picked), el("fd-compare")); });
    el("fd-measure-all").addEventListener("click", function () {
      compare(shownFarms().map(function (f) { return f.id; }), el("fd-measure-all"));
    });
    el("fd-build-matrix").addEventListener("click", buildMatrix);
    el("fd-branch").addEventListener("change", renderPicker);
    el("fd-farm-search").addEventListener("input", renderPicker);
    el("fd-all").addEventListener("click", function () {
      pickerFarms().forEach(function (f) { picked.add(f.id); });
      matrix = null; render();
    });
    el("fd-none").addEventListener("click", function () { picked.clear(); matrix = null; render(); });
    el("fd-map-branch").addEventListener("change", function () { render(); fit(); });
    el("fd-map-search").addEventListener("input", render);
    el("fd-table-search").addEventListener("input", renderTable);
    el("fd-within").addEventListener("change", renderTable);
    ["fd-show-farms", "fd-show-names", "fd-show-fence"].forEach(function (id) { el(id).addEventListener("change", drawFarms); });
    el("fd-show-route").addEventListener("change", drawRoute);
    el("fd-show-inactive").addEventListener("change", function () {
      if (!this.checked) farms.forEach(function (f) { if (!f.active) picked.delete(f.id); });
      fillFarmSelects(); render();
    });
    el("fd-fence-farm").addEventListener("change", drawFarms);
    el("fd-fence-test").addEventListener("click", testFence);
    el("fd-convert").addEventListener("click", convert);
    el("fd-recenter").addEventListener("click", function () {
      if (pickup) map.setView([pickup.latitude, pickup.longitude], Math.max(map.getZoom(), 12));
    });
    el("fd-fit").addEventListener("click", fit);
    el("fd-reset").addEventListener("click", function () { clearAll(false); });
    // Typing or choosing anywhere on the screen can give Clear something to do.
    el("fd").addEventListener("input", syncClear);
    el("fd").addEventListener("change", syncClear);
    el("fd-fullscreen").addEventListener("click", function () {
      if (document.fullscreenElement) document.exitFullscreen();
      else if (el("fd-map").requestFullscreen) el("fd-map").requestFullscreen();
    });
    document.addEventListener("fullscreenchange", function () { setTimeout(function () { map.invalidateSize(); }, 200); });

    el("fd").addEventListener("click", function (event) {
      var button = event.target.closest("[data-sort], [data-see], [data-route], [data-export]");
      if (!button) return;
      if (button.dataset.sort) {
        sortDown = sortKey === button.dataset.sort ? !sortDown : false;
        sortKey = button.dataset.sort;
        renderTable();
      } else if (button.dataset.see) {
        var farm = farmById(Number(button.dataset.see));
        if (!farm) return;
        el("fd-map").scrollIntoView({ block: "nearest" });
        map.setView([farm.latitude, farm.longitude], 14);
        L.popup({ offset: [0, -26] }).setLatLng([farm.latitude, farm.longitude]).setContent(popup(farm)).openOn(map);
      } else if (button.dataset.route) {
        routeTo(Number(button.dataset.route));
      } else {
        download(button.dataset.export);
      }
    });
    el("fd").addEventListener("change", function (event) {
      var target = event.target;
      if (target.classList.contains("fd-check")) {
        var id = Number(target.value);
        if (target.checked) picked.add(id); else picked.delete(id);
        matrix = null;
        render();
      } else if (target.classList.contains("fd-origin")) {
        if (target.checked) origins.add(target.value); else origins.delete(target.value);
        matrix = null;
        renderMatrix();
      }
    });

    renderPlaces();
    showView(view);
    loadSaved();
    api(cfg.urls.farms).then(function (data) {
      farms = data.farms;
      missing = data.gps_missing;
      coverage = data.coverage || null;
      fillFarmSelects();
      renderMissing();
      render();
      fit();
    }).catch(function (error) { notify(error.message, "danger"); });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
