/* Farm name tags, drawn the same way on every farm map.
 *
 * A tag sits beside its pin. Where farms are close, a tag that would cover
 * another tag, a pin or a distance, or run off the map, moves round its pin
 * (left, below, above); failing that it drops the distance, and it is hidden only
 * when the name alone does not fit either. Zooming in brings it back, and the pin
 * still names the farm on hover.
 */
window.MapTags = (function () {
  "use strict";

  var OBSTACLES = ".fmp-pin svg, .fd-pin svg, .fd-cluster, .fmp-leg, .fd-distance-label";
  var SIDES = ["", "is-left", "is-below", "is-above"];   // "" is to the right

  function esc(text) {
    var d = document.createElement("div");
    d.textContent = text === null || text === undefined ? "" : String(text);
    return d.innerHTML.replace(/"/g, "&quot;");
  }

  /* A marker that is only the tag. `rank` decides who keeps a crowded spot. */
  function marker(latlng, options) {
    return L.marker(latlng, {
      interactive: false,
      keyboard: false,
      icon: L.divIcon({
        className: "", iconSize: [0, 0], iconAnchor: [0, 0],
        html: '<span class="map-tag" data-farm="' + esc(options.id) + '" data-rank="' + (options.rank || 0) + '">' +
          '<span class="map-tag-dot" style="background:' + esc(options.colour) + '"></span>' +
          '<span class="map-tag-name">' + esc(options.name) + "</span>" +
          '<span class="map-tag-detail">' + esc(options.detail) + "</span></span>"
      })
    });
  }

  function overlap(a, b) {
    return a.left < b.right - 1 && a.right > b.left + 1 && a.top < b.bottom - 1 && a.bottom > b.top + 1;
  }

  function place(map) {
    var root = map.getContainer();
    var edge = root.getBoundingClientRect();
    var taken = Array.prototype.map.call(root.querySelectorAll(OBSTACLES), function (node) {
      return node.getBoundingClientRect();
    });
    Array.prototype.slice.call(root.querySelectorAll(".map-tag"))
      .sort(function (a, b) { return Number(b.dataset.rank) - Number(a.dataset.rank); })
      .forEach(function (tag) {
        var free = function () {
          var box = tag.getBoundingClientRect();
          if (box.left < edge.left || box.right > edge.right) return false;
          if (taken.some(function (other) { return overlap(box, other); })) return false;
          taken.push(box);
          return true;
        };
        tag.classList.remove("is-crowded");
        var fits = [false, true].some(function (short) {
          return SIDES.some(function (side) {
            tag.classList.remove("is-left", "is-below", "is-above");
            if (side) tag.classList.add(side);
            tag.classList.toggle("is-short", short);
            return free();
          });
        });
        if (!fits) {
          tag.classList.remove("is-left", "is-below", "is-above", "is-short");
          tag.classList.add("is-crowded");
        }
      });
  }

  /* Place the tags once the map has finished drawing and moving. */
  function refresh(map) {
    window.clearTimeout(map._tagTimer);
    map._tagTimer = window.setTimeout(function () { place(map); }, 80);
  }

  function watch(map) {
    map.on("moveend zoomend resize", function () { refresh(map); });
  }

  return { marker: marker, refresh: refresh, watch: watch };
})();
