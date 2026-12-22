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

  /* The sentence for a failed location request, from the browser's error code. */
  function gpsFailure(error, secure) {
    if (secure === false) {
      return "This browser can share a location only over a secure (https) connection. Choose a place another way.";
    }
    var code = error && error.code;
    if (code === 1) return "Location permission was denied. Allow it for this site, or choose a place another way.";
    if (code === 3) return "Getting your location took too long. Move to open sky and try again, or choose a place another way.";
    return "This device could not get a location. Check that Location is switched on, or choose a place another way.";
  }

  return { validPoint: validPoint, metresBetween: metresBetween, fenceVerdict: fenceVerdict, gpsFailure: gpsFailure };
});
