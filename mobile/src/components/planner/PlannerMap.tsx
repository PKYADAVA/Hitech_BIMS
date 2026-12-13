/** The planner's map: loaded once, then redrawn in place as the screen changes. */
import React, { useEffect, useMemo, useRef, useState } from "react";
import { WebView } from "react-native-webview";

import { drawScript, MapMessage, MapState, MapTiles, plannerMapHtml } from "@/domain/plannerMap";

export function PlannerMap({ tiles, state, onFarm, onTap }: {
  tiles: MapTiles;
  state: MapState;
  onFarm: (id: number) => void;
  onTap: (lat: number, lng: number) => void;
}) {
  const web = useRef<WebView>(null);
  const [ready, setReady] = useState(false);
  const html = useMemo(() => plannerMapHtml(tiles), [tiles.url, tiles.max_zoom, tiles.attribution]);

  useEffect(() => {
    if (ready) web.current?.injectJavaScript(drawScript(state));
  }, [ready, state]);

  return (
    <WebView
      ref={web}
      originWhitelist={["*"]}
      source={{ html }}
      nestedScrollEnabled
      onMessage={(event) => {
        const message = JSON.parse(event.nativeEvent.data) as MapMessage;
        if (message.type === "ready") setReady(true);
        else if (message.type === "farm") onFarm(message.id);
        else onTap(message.lat, message.lng);
      }}
    />
  );
}
