# Location privacy and data-flow report (Phase 3)

Method: read of every outbound call in broiler/services/routing.py and geocoding.py, the three
browser scripts, base.html and settings. No configuration was changed. All routing and address
calls are made by the server. The browser itself calls only the map-tile servers and opens Google
Maps links when a person presses a button.

## 1. What leaves the system, by recipient

| Recipient | Who calls | What is sent | Identifying data sent? |
|---|---|---|---|
| Routing provider (public OSRM now; own server, OpenRouteService or Google later) | The server | Coordinates of the start, the farms and the stops, as latitude and longitude, in the URL (OSRM, Google) or body (OpenRouteService). A matrix sends every farm coordinate in the request. Google and OpenRouteService also receive the API key | No user name, id, branch, device or farm name. The provider sees the server's IP address and, if the provider is OSRM, the library's default user agent |
| Geocoding provider (public Nominatim now; Google possible) | The server | Address search: the text typed (for example "Tanda bypass"). Reverse lookup: the latitude and longitude of the chosen point. Country code "in". Google also receives the key | A User-Agent string. Default "erp-farm-distance/1.0" which names the application but not the company. Not the user, not the device |
| Map tile provider (Esri by default, set by MAP_TILE_URL; the satellite, hybrid and terrain layers are fixed to Esri) | The person's browser | Tile requests: map zoom and tile position, which reveal roughly where on the map the person is looking, plus the person's IP address, browser identification and the page address as Referer | Browser and IP of the person, not the ERP login. Nothing is sent about farms except what the viewed area reveals |
| Google Maps (only when a person presses a "Navigate" or "Open in Google Maps" link) | The person's browser, on a click | Destination or origin coordinates in the link | Whatever Google knows about that browser's own Google sign-in. The ERP adds nothing |
| WhatsApp (the planner's share button, on a click) | The person's browser | The route summary text the person chose to share | The person's choice |

Answers to the specific questions:

- Pickup point coordinates: sent to the routing provider (as part of routes and matrices) and,
  when "reverse address" is used, to the geocoding provider. Saved pickup points are stored in the
  company database; the point's name is never sent out.
- Farm coordinates: sent to the routing provider with every calculation. A "compare" or the
  dashboard range search sends every visible farm's coordinates. Farm name, code, owner and
  branch are not sent.
- Search addresses: sent to the geocoding provider, as typed.
- Route origin and destination: as above; saved routes are stored locally.
- User identification: not sent to any third party. No user id, name, e-mail, branch or session
  value is added to a provider request. The provider can see only the server's network address
  (and the person's, for tiles).
- Device identification: not sent by the server. The tile provider sees the person's browser
  as any web server would.

## 2. What is stored and logged on the company side

- Saved pickup points: name, coordinates, address text, owner, times. Deleted with the user
  (cascade, see the database section of the release notes).
- Saved routes: stops, distances, route line. Routes are in the existing audit trail.
- The alerts audit log records changes to pickup points and routes, with the coordinates and the
  user who made them (existing automatic behaviour). The routing call counter (RoutingUsage) is
  excluded from it.
- Application logs: when a provider fails, a warning is written with the error text. The routing
  code hides the key by design (tested: the key reaches neither the message nor the log). The
  geocoding code does not use the same protection (security audit, finding L1).
- Coordinates are not written to the web server access log by the finder, because it uses POST
  with a JSON body. The planner's "farms in range" call is a GET, so the start point's coordinates
  do appear in the request line of web server and proxy logs.

## 3. Risks to be aware of

1. While the public OSRM and Nominatim servers are in use, company coordinates go to servers the
   company does not control, under policies that forbid heavy or commercial use. Setting
   ROUTING_ALLOW_PUBLIC_SERVICE=False blocks the public routing server; there is no equivalent
   block for the public address search.
2. The map tiles reveal the viewing area and the person's IP to Esri, a company the ERP has no
   contract with. Esri's free tile terms for business use are not confirmed here. This is how the
   existing maps in the ERP already work, not new with this feature.
3. Farm positions are commercially sensitive (they locate the partner farms). A provider that
   receives a full matrix learns the cluster of all farm positions even without names.

## 4. Recommendations

1. Server-side routing: keep it. Already so. The key is never in the page, the app or the repo.
2. Minimal transmission: send only coordinates, and only for farms inside the requested range
   (the straight-line pre-filter in the provider assessment also reduces what is shared).
   Round coordinates to five decimals (about a metre) before sending; the code already rounds for
   cache keys but sends the stored precision.
3. Provider configuration: prefer a company-run OSRM (nothing leaves) and a company-run or
   paid geocoder; set GEOCODING_USER_AGENT to an identifying string with a contact address; set
   GEOCODING_PROVIDER=off until a geocoder is approved (people can still pick on the map).
4. Privacy notice: add a short sentence where staff capture or search locations, and in the
   employee privacy policy: "Farm and pickup locations you enter or select are sent to our map
   and routing service providers to calculate distances. Your name and login are not sent."
   Wording for legal review; not drafted as final.
5. User access controls: already in place. The finder is a tab in the permission matrix, saving
   pickup points needs the Add right, export needs the Print right, and farms are limited to the
   user's branches. Keep the tab off for roles that do not plan trips.
6. Logging: do not log request URLs or coordinates for provider calls; give geocoding the same
   key protection as routing (L1); turn the planner's range search into a POST or exclude its
   query string from the proxy log; keep the alerts audit log's access limited to administrators.

Not changed in this task: no provider setting, no code.
