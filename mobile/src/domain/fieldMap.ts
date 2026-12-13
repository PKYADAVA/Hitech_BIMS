/**
 * The Field Team map, as a small web page: the people, the farm pins and one person's route, drawn
 * as the web dashboard draws them. Every name is escaped before it reaches the page.
 */
import { TEARDROP_JS } from "./mapPin";

export interface MapPerson {
  latitude: number;
  longitude: number;
  name: string;
  designation?: string;
  warehouse?: string;
  status: string;
}

export interface MapFarm {
  latitude: number;
  longitude: number;
  name: string;
  farmer?: string;
  branch?: string;
  supervisor?: string;
  status?: string;
}

export interface MapRoute {
  polyline?: string;
  stops: { latitude: number; longitude: number; label: string; type: string }[];
}

/** Where the reader has moved the map to. */
export interface MapView { lat: number; lng: number; zoom: number }

/** Text placed inside the page's script: nothing in it can close the tag early. */
const inScript = (value: unknown) => JSON.stringify(value).replace(/</g, "\\u003c");

export function fieldMapHtml(people: MapPerson[], farms: MapFarm[], route: MapRoute | null,
                             view: MapView | null = null): string {
  return `<!doctype html><html><head>
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
  html,body,#m{height:100%;margin:0}
  .e{background:#fff;border:1px solid #93c5fd;border-radius:999px;padding:1px 8px;white-space:nowrap;
     font:600 11px sans-serif;color:#1e3a8a;box-shadow:0 1px 3px rgba(0,0,0,.18)}
  .f{background:#fff;border:1px solid #cbd5e1;border-radius:4px;padding:0 4px;white-space:nowrap;
     font:600 10px sans-serif}
</style></head><body><div id="m"></div><script>
  var people = ${inScript(people.filter((p) => p.latitude || p.longitude))};
  var farms = ${inScript(farms)};
  var route = ${inScript(route)};
  var view = ${inScript(view)};
  function esc(t) {
    return String(t == null ? '' : t).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function gmaps(lat, lng) {
    return '<div><a href="https://www.google.com/maps/search/?api=1&query=' + lat + ',' + lng +
      '">Open in Google Maps</a></div>';
  }
  ${TEARDROP_JS}
  function label(cls, html, at) {
    return L.divIcon({ className: '', html: '<span class="' + cls + '">' + html + '</span>',
                       iconSize: [0, 0], iconAnchor: at });
  }
  function dot(lat, lng, colour, radius) {
    return L.circleMarker([lat, lng], { radius: radius, weight: 2, color: '#fff', fillOpacity: 1,
                                        fillColor: colour });
  }
  function decode(encoded) {
    var i = 0, lat = 0, lng = 0, points = [];
    while (i < encoded.length) {
      for (var k = 0; k < 2; k++) {
        var result = 0, shift = 0, b;
        do { b = encoded.charCodeAt(i++) - 63; result |= (b & 31) << shift; shift += 5; } while (b >= 32);
        var delta = (result & 1) ? ~(result >> 1) : (result >> 1);
        if (k === 0) lat += delta; else lng += delta;
      }
      points.push([lat / 1e5, lng / 1e5]);
    }
    return points;
  }
  var map = L.map('m', { attributionControl: false }).setView([22.9734, 78.6569], 4);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19 }).addTo(map);
  map.on('click', function (e) {
    L.popup().setLatLng(e.latlng).setContent(gmaps(e.latlng.lat.toFixed(6), e.latlng.lng.toFixed(6))).openOn(map);
  });

  farms.forEach(function (f) {
    var active = String(f.status || '').toLowerCase() === 'active';
    L.marker([f.latitude, f.longitude], { icon: teardrop(active ? '#fd7e14' : '#94a3b8', '', 18) }).addTo(map)
      .bindPopup('<b>' + esc(f.name) + '</b><br>' + esc(f.branch || '') +
                 (f.supervisor ? ' · ' + esc(f.supervisor) : '') + gmaps(f.latitude, f.longitude));
    if (f.farmer) L.marker([f.latitude, f.longitude], { icon: label('f', esc(f.farmer), [-12, 8]),
                                                       interactive: false }).addTo(map);
  });

  // People standing close enough on screen to hide one another share a label.
  var pins = L.layerGroup().addTo(map);
  function drawPeople() {
    pins.clearLayers();
    var groups = [];
    people.forEach(function (p) {
      var px = map.latLngToContainerPoint([p.latitude, p.longitude]);
      var near = groups.filter(function (g) {
        return g.some(function (m) { return m.px.distanceTo(px) <= 28; });
      })[0];
      if (near) near.push({ p: p, px: px }); else groups.push([{ p: p, px: px }]);
    });
    groups.forEach(function (g) {
      var first = g[0].p;
      var popup = g.map(function (m) {
        return '<b>' + esc(m.p.name) + '</b><br>' + esc(m.p.designation || '') +
               (m.p.warehouse ? ' · ' + esc(m.p.warehouse) : '');
      }).join('<hr>') + gmaps(first.latitude, first.longitude);
      L.marker([first.latitude, first.longitude]).addTo(pins).bindPopup(popup);
      var text = esc(first.name) + (g.length > 1 ? ' +' + (g.length - 1) : '');
      L.marker([first.latitude, first.longitude], { icon: label('e', text, [-16, 29]), interactive: false })
        .addTo(pins);
    });
  }

  var bounds = [];
  if (route) {
    var path = route.polyline ? decode(route.polyline) : [];
    if (path.length) L.polyline(path, { weight: 4, opacity: 0.8, color: '#0d6efd' }).addTo(map);
    bounds = path.slice();
    route.stops.forEach(function (s) {
      var colour = s.type === 'check_in' ? '#198754' : s.type === 'check_out' ? '#dc3545' : '#fd7e14';
      dot(s.latitude, s.longitude, colour, 6).addTo(map).bindPopup(esc(s.label));
      bounds.push([s.latitude, s.longitude]);
    });
  } else {
    bounds = people.map(function (p) { return [p.latitude, p.longitude]; });
  }
  if (view && !route) map.setView([view.lat, view.lng], view.zoom);
  else if (bounds.length) map.fitBounds(L.latLngBounds(bounds), { padding: [44, 44], maxZoom: route ? 15 : 13 });
  if (!route) {
    map.on('zoomend', drawPeople);
    drawPeople();
    // Told to the app, so that a refresh or the Farms switch leaves the map where it was.
    map.on('moveend', function () {
      var c = map.getCenter();
      window.ReactNativeWebView.postMessage(JSON.stringify({ lat: c.lat, lng: c.lng, zoom: map.getZoom() }));
    });
  }
</script></body></html>`;
}
