/**
 * The website's teardrop map pin, as script for the app's map pages, so a place is marked the same
 * way on the phone as on the web. ``teardrop(colour, text, width)`` gives a Leaflet icon whose tip
 * sits on the place; ``text`` is the number written in the middle, if any.
 */
export const TEARDROP_JS = `
  function teardrop(colour, text, width) {
    var height = Math.ceil(width * 36 / 28);
    var shown = String(text == null ? '' : text).replace(/&/g, '&amp;').replace(/</g, '&lt;');
    var label = shown ? '<text x="14" y="18" text-anchor="middle" fill="#111827" font-size="10" ' +
      'font-weight="700" font-family="sans-serif">' + shown + '</text>' : '';
    return L.divIcon({ className: '', iconSize: [width, height], iconAnchor: [width / 2, height],
      html: '<span style="display:block;line-height:0;filter:drop-shadow(0 1px 3px rgba(0,0,0,.35))">' +
        '<svg xmlns="http://www.w3.org/2000/svg" width="' + width + '" height="' + height +
        '" viewBox="0 0 28 36">' +
        '<path d="M14 0C6.27 0 0 6.27 0 14c0 10.5 14 22 14 22s14-11.5 14-22C28 6.27 21.73 0 14 0z" fill="' +
        colour + '"/><circle cx="14" cy="14" r="' + (shown ? 8 : 5) + '" fill="#fff"/>' + label +
        '</svg></span>' });
  }
`;
