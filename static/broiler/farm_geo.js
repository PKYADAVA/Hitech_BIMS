/* Farm Distance Finder: the small pure pieces both screens share.
 *
 * Nothing here touches the page, so every rule can be tested on its own
 * (static/js/__tests__/farmGeo.test.js). Only straight-line sums live here; a road
 * distance always comes from the server.
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.FarmGeo = api;
})(typeof window !== "undefined" ? window : this, function () {
  "use strict";

  var EARTH_M = 6371008.8;

  /* A usable position: two real numbers inside the earth's range. Empty text, null,
   * NaN and the 0,0 a device reports when it has no fix are all refused. */
  function validPoint(lat, lng) {
    if (lat === null || lat === undefined || lng === null || lng === undefined) return false;
    if (typeof lat === "string" && lat.trim() === "") return false;
    if (typeof lng === "string" && lng.trim() === "") return false;
    var a = Number(lat), b = Number(lng);
    if (!isFinite(a) || !isFinite(b)) return false;
    if (Math.abs(a) > 90 || Math.abs(b) > 180) return false;
    return !(a === 0 && b === 0);
  }

  function metresBetween(a, b) {
    var rad = Math.PI / 180;
    var dLat = (b[0] - a[0]) * rad, dLng = (b[1] - a[1]) * rad;
    var h = Math.pow(Math.sin(dLat / 2), 2) +
      Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.pow(Math.sin(dLng / 2), 2);
    return 2 * EARTH_M * Math.asin(Math.sqrt(Math.min(1, h)));
  }

  /* Is the pickup inside the farm's circle?
   *   inside   the whole GPS error circle is within the fence (or the point is on the edge)
   *   outside  the whole GPS error circle is beyond it
   *   uncertain the fence edge falls inside the GPS error, so the device cannot say
   * A point exactly on the radius is inside. Without an accuracy the point is exact. */
  function fenceVerdict(pickup, farm, radius) {
    if (!pickup || !validPoint(pickup.latitude, pickup.longitude)) return { state: "invalid-pickup" };
    if (!farm || !validPoint(farm.latitude, farm.longitude)) return { state: "invalid-farm" };
    var r = Number(radius);
    if (!(r >= 10) || !isFinite(r)) return { state: "invalid-radius" };
    var metres = metresBetween([Number(pickup.latitude), Number(pickup.longitude)],
                               [Number(farm.latitude), Number(farm.longitude)]);
    var accuracy = pickup.accuracy > 0 && isFinite(pickup.accuracy) ? Number(pickup.accuracy) : 0;
    var state = "uncertain";
    if (metres + accuracy <= r) state = "inside";
    else if (metres - accuracy > r) state = "outside";
    else if (!accuracy) state = metres <= r ? "inside" : "outside";
    return { state: state, metres: metres, accuracy: accuracy, radius: r };
  }

  /* The sentence for a failed location request, from the browser's error code.
   *
   * A browser reports code 1 (permission denied) both when this site has been refused
   * and when the device's own Location switch is off, so the code alone cannot say
   * which. `permission` is the site's state from navigator.permissions ("granted",
   * "denied", "prompt") when the browser can tell us, and lets the sentence name the
   * real cause; without it the sentence names both. */
  function gpsFailure(error, secure, permission) {
    if (secure === false) {
      return "This browser can share a location only over a secure (https) connection. Choose a place another way.";
    }
    var code = error && error.code;
    if (code === 1) {
      if (permission === "denied") {
        // Android Chrome reports "denied" both for a site that was refused and for a device whose
        // Location switch is off (found on a real phone), so this state cannot name one cause.
        return "Location is blocked: either this site is not allowed to use it (browser site settings) or Location is switched off on this device (device settings). Check both, or choose a place another way.";
      }
      if (permission === "granted") {
        return "This site may use your location, but Location is switched off on this device. Turn Location on in the device settings, or choose a place another way.";
      }
      return "Location permission was denied, or Location is switched off on this device. Allow it for this site and check the device's Location setting, or choose a place another way.";
    }
    if (code === 3) return "Getting your location took too long. Move to open sky and try again, or choose a place another way.";
    return "This device could not get a location. Check that Location is switched on, or choose a place another way.";
  }

  /* A request that never got an answer (offline, tunnel down, server stopped). The
   * browser's own words for it ("Failed to fetch", "Load failed", "NetworkError ...")
   * mean nothing to a farm supervisor. Anything else keeps its own message. */
  var CONNECTION_LOST = "Could not reach the server. Check your connection and try again.";

  function isConnectionError(error) {
    if (!error) return false;
    if (error.connection) return true;                    // a page marked it so itself
    if (error.status) return false;                       // the server did answer
    var text = String(error.message || "");
    return error.name === "TypeError" ||
      /failed to fetch|networkerror|load failed|network request failed/i.test(text);
  }

  function connectionMessage(error) {
    return isConnectionError(error) ? CONNECTION_LOST : String((error && error.message) || CONNECTION_LOST);
  }

  /* The sentence for an address lookup (find the address of a point, or the point of an
   * address) that did not work. A lookup that is switched off or whose provider is down
   * is "unavailable", never "not found" and never a failed save: the pickup point
   * itself stands, and distances do not need an address. */
  function addressFailure(error) {
    var status = error && error.status;
    if (isConnectionError(error)) return CONNECTION_LOST + " The pickup point is still set.";
    var said = error ? String(error.message || "").trim() : "";
    if (status && status < 500 && status !== 429) return said || "The address could not be looked up.";
    return "Address lookup is unavailable" + (said ? ": " + said : ".") +
      " The pickup point is still set, and distances do not need an address.";
  }

  /* What a fetch must carry so main.js's save guard leaves it alone. The guard turns any
   * 5xx on a button-pressed POST into "The server could not save that. Press Save to try
   * again."; a lookup or a calculation saves nothing, and the page already words its own
   * failures, so it says so with this header. */
  var OWN_ERRORS = "X-Bims-Own-Errors";

  function postInit(csrfToken, body) {
    var headers = { "Content-Type": "application/json", "X-CSRFToken": csrfToken || "",
                    "X-Requested-With": "XMLHttpRequest" };
    headers[OWN_ERRORS] = "1";
    return { method: "POST", credentials: "same-origin", headers: headers, body: JSON.stringify(body) };
  }

  /* ---- what the map frames ----------------------------------------------------
   * A pin the router would refuse (out of range, swapped, or outside the country it
   * serves) must not decide where the map looks: one swapped pair put the view over the
   * Arctic. `box` is [south, west, north, east] from the server, or null. */
  function plausible(lat, lng, box) {
    if (!validPoint(lat, lng)) return false;
    if (!box || box.length !== 4) return true;
    var a = Number(lat), b = Number(lng);
    return a >= box[0] && a <= box[2] && b >= box[1] && b <= box[3];
  }

  /* `points` is [[lat, lng], ...]. Returns the usable ones, how many were left out, and
   * how to frame them: "none" (keep the current view), "point" (centre on it) or
   * "bounds". Several pins on one spot are one point: fitting bounds to them would zoom
   * to the map's limit. */
  function mapView(points, box) {
    var usable = [], seen = {};
    (points || []).forEach(function (p) {
      if (p && plausible(p[0], p[1], box)) {
        usable.push([Number(p[0]), Number(p[1])]);
        seen[Number(p[0]).toFixed(6) + "," + Number(p[1]).toFixed(6)] = true;
      }
    });
    var distinct = Object.keys(seen).length;
    return { points: usable, skipped: (points || []).length - usable.length,
             mode: !usable.length ? "none" : distinct === 1 ? "point" : "bounds" };
  }

  /* ---- the "nearest" badge ----------------------------------------------------
   * A road figure for a farm whose recorded position was moved a long way to reach a
   * road ("review"), refused ("rejected") or unusable ("invalid") is not verified. */
  function needsCheck(row) {
    var s = row && row.snap_status;
    return s === "review" || s === "rejected" || s === "invalid";
  }

  /* The farm to call nearest: the shortest road distance among the farms whose position
   * checked out. When none did, the shortest of the rest, flagged as unverified.
   * `rows` carry distance_km (null when no road) and snap_status. */
  function nearestRow(rows) {
    var reached = (rows || []).filter(function (r) { return r.distance_km !== null && r.distance_km !== undefined; });
    function shortest(list) {
      return list.slice().sort(function (a, b) { return a.distance_km - b.distance_km; })[0] || null;
    }
    var sure = shortest(reached.filter(function (r) { return !needsCheck(r); }));
    if (sure) {
      var closer = reached.filter(function (r) { return needsCheck(r) && r.distance_km < sure.distance_km; });
      return { id: sure.id, verified: true, closerUnverified: closer.map(function (r) { return r.id; }) };
    }
    var any = shortest(reached);
    return any ? { id: any.id, verified: false, closerUnverified: [] } : null;
  }

  /* One sentence under the planner's suggested order, saying what its figures are. */
  function basisSentence(plan) {
    if (plan && plan.estimated) {
      return "The distances along it are straight-line estimates with a road allowance, not road distances.";
    }
    if (plan && plan.basis === "road") {
      return "The distances along it are road distances" + (plan.provider ? " (" + plan.provider + ")" : "") + ".";
    }
    return "The distances along it are straight-line estimates, not road distances.";
  }

  return {
    validPoint: validPoint, metresBetween: metresBetween, fenceVerdict: fenceVerdict, gpsFailure: gpsFailure,
    isConnectionError: isConnectionError, connectionMessage: connectionMessage, addressFailure: addressFailure,
    postInit: postInit, OWN_ERRORS: OWN_ERRORS, plausible: plausible, mapView: mapView,
    needsCheck: needsCheck, nearestRow: nearestRow, basisSentence: basisSentence
  };
});
