/**
 * The planner's map, as a web page the app feeds. The page is loaded once; every change is drawn
 * into it (``window.draw``), so choosing a farm does not reload the map or lose the reader's zoom.
 * It tells the app when it is ready, which pin was tapped, and where a start point was placed.
 */

import { TEARDROP_JS } from "./mapPin";

export interface MapTiles { url: string; attribution: string; max_zoom: number }

export interface MapState {
  pins: { id: number; lat: number; lng: number; name: string; colour: string; seq: number | null }[];
  labels: boolean;
  satellite: boolean;
  /** True while the next tap places the start point. */
  picking: boolean;
  start: { lat: number; lng: number; label: string } | null;
  plan: {
    geometry: unknown;
    stops: { lat: number; lng: number; seq: number; kind: string; label: string; leg: string }[];
  } | null;
  live: { lat: number; lng: number; name: string; status: string; tip: string }[];
  /** The map moves to fit what it shows only when this changes. */
  fit: string;
  focus: { lat: number; lng: number; key: number } | null;
}

export type MapMessage =
  | { type: "ready" }
  | { type: "farm"; id: number }
  | { type: "tap"; lat: number; lng: number };

/** The script that hands the page its next picture. */
export const drawScript = (state: MapState) =>
  `window.draw && window.draw(${JSON.stringify(state)}); true;`;

const SATELLITE = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";

export function plannerMapHtml(tiles: MapTiles): string {
  const config = JSON.stringify(tiles).replace(/</g, "\\u003c");
  return `<!doctype html><html><head>
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
  html,body,#m{height:100%;margin:0}
  .f{background:#fff;border:1px solid #cbd5e1;border-radius:4px;padding:0 4px;white-space:nowrap;
     font:600 11px sans-serif;box-shadow:0 1px 2px rgba(0,0,0,.12)}
  .leg{background:#2563eb;color:#fff;border-radius:4px;padding:0 4px;white-space:nowrap;font:600 10px sans-serif}
  .sup{color:#fff;padding:2px 7px;border-radius:999px;white-space:nowrap;border:2px solid #fff;
       font:600 11px sans-serif;box-shadow:0 1px 4px rgba(0,0,0,.3)}
</style></head><body><div id="m"></div><script>
  var tiles = ${config};
  function tell(message) { window.ReactNativeWebView.postMessage(JSON.stringify(message)); }
  function esc(t) {
    return String(t == null ? '' : t).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  var map = L.map('m').setView([26.43, 82.53], 9);
  var street = L.tileLayer(tiles.url, { maxZoom: tiles.max_zoom, attribution: tiles.attribution }).addTo(map);
  map.attributionControl.setPrefix(false);
  var satellite = L.tileLayer('${SATELLITE}', { maxZoom: 19, attribution: 'Imagery &copy; Esri' });
  var routeLayer = L.layerGroup().addTo(map), pinLayer = L.layerGroup().addTo(map);
  var labelLayer = L.layerGroup().addTo(map), liveLayer = L.layerGroup().addTo(map);
  var picking = false, lastFit = null, lastFocus = null;

  map.on('click', function (e) {
    if (picking) tell({ type: 'tap', lat: Number(e.latlng.lat.toFixed(6)), lng: Number(e.latlng.lng.toFixed(6)) });
  });

  ${TEARDROP_JS}
  function pin(colour, text) { return teardrop(colour, text, 24); }
  function tag(cls, html, anchor, style) {
    return L.divIcon({ className: '', iconSize: [0, 0], iconAnchor: anchor,
      html: '<span class="' + cls + '"' + (style ? ' style="' + style + '"' : '') + '>' + html + '</span>' });
  }
  function decodePolyline(str) {
    var i = 0, lat = 0, lng = 0, points = [];
    while (i < str.length) {
      for (var k = 0; k < 2; k++) {
        var result = 0, shift = 0, b;
        do { b = str.charCodeAt(i++) - 63; result |= (b & 31) << shift; shift += 5; } while (b >= 32);
        var delta = (result & 1) ? ~(result >> 1) : (result >> 1);
        if (k === 0) lat += delta; else lng += delta;
      }
      points.push([lat / 1e5, lng / 1e5]);
    }
    return points;
  }
  function path(geometry) {
    if (!geometry) return [];
    if (geometry.type === 'points') return geometry.coordinates;
    if (geometry.type === 'geojson') return geometry.coordinates.map(function (c) { return [c[1], c[0]]; });
    if (geometry.type === 'polyline' && geometry.encoded) return decodePolyline(geometry.encoded);
    return [];
  }

  window.draw = function (s) {
    picking = s.picking;
    var wanted = s.satellite ? satellite : street, other = s.satellite ? street : satellite;
    if (map.hasLayer(other)) map.removeLayer(other);
    if (!map.hasLayer(wanted)) wanted.addTo(map);

    routeLayer.clearLayers(); pinLayer.clearLayers(); labelLayer.clearLayers(); liveLayer.clearLayers();
    var bounds = [];
    s.pins.forEach(function (p) {
      L.marker([p.lat, p.lng], { icon: pin(p.colour, p.seq) })
        .on('click', function () { if (!picking) tell({ type: 'farm', id: p.id }); }).addTo(pinLayer);
      if (s.labels) L.marker([p.lat, p.lng], { icon: tag('f', esc(p.name), [-12, 24]), interactive: false })
        .addTo(labelLayer);
      bounds.push([p.lat, p.lng]);
    });

    if (s.plan) {
      var line = path(s.plan.geometry);
      if (line.length) {
        L.polyline(line, { color: '#1d4ed8', weight: 4, opacity: 0.8 }).addTo(routeLayer);
        bounds = line.slice();
      }
      var previous = null;
      s.plan.stops.forEach(function (stop) {
        if (stop.kind !== 'farm') {
          L.marker([stop.lat, stop.lng], { icon: pin('#16a34a', stop.seq) }).bindTooltip(esc(stop.label))
            .addTo(routeLayer);
        }
        if (s.labels && previous && stop.leg) {
          L.marker([(previous[0] + stop.lat) / 2, (previous[1] + stop.lng) / 2],
                   { icon: tag('leg', esc(stop.leg), [18, 7]), interactive: false }).addTo(labelLayer);
        }
        previous = [stop.lat, stop.lng];
      });
    }

    if (s.start) {
      L.marker([s.start.lat, s.start.lng], { icon: pin('#0f172a', 'S') })
        .bindTooltip(esc(s.start.label) + ' (start)').addTo(routeLayer);
    }
    s.live.forEach(function (p) {
      var colour = p.status === 'moving' ? '#16a34a' : p.status === 'idle' ? '#ca8a04' : '#64748b';
      L.marker([p.lat, p.lng], { icon: tag('sup', esc(p.name), [12, 12], 'background:' + colour) })
        .bindPopup(esc(p.tip)).addTo(liveLayer);
    });

    if (s.fit !== lastFit && bounds.length) {
      lastFit = s.fit;
      map.fitBounds(bounds, { padding: [30, 30], maxZoom: 14 });
    }
    if (s.focus && s.focus.key !== lastFocus) {
      lastFocus = s.focus.key;
      map.setView([s.focus.lat, s.focus.lng], 14);
    }
  };
  tell({ type: 'ready' });
</script></body></html>`;
}
