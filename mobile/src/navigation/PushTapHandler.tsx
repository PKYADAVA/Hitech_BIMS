import { useNavigation } from "@react-navigation/native";
import * as Notifications from "expo-notifications";
import { useEffect, useRef } from "react";

import { fetchAlert, markAlertRead } from "@/api/alerts";
import { UNREAD_ALERTS_KEY } from "@/components/AlertBell";
import { pushedAlertId } from "@/domain/alertTarget";
import { openAlert } from "@/navigation/openAlert";
import { usePages } from "@/navigation/usePages";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";

/**
 * A tapped push opens what it is about, or the alerts list when there is no screen for it.
 * Draws nothing. Also covers the tap that started the app.
 */
export function PushTapHandler() {
  const navigation = useNavigation<any>();
  const response = Notifications.useLastNotificationResponse();
  const pages = usePages();
  // Which pages this user may open is not known until their rights have arrived.
  const ready = usePermissionsStore((s) => s.loaded);
  const handled = useRef("");

  useEffect(() => {
    const request = response?.notification.request;
    const id = pushedAlertId(request?.content.data);
    if (!request || !id || !ready) return;
    const tap = `${request.identifier}:${id}`;
    if (handled.current === tap) return;
    handled.current = tap;
    // Otherwise the same tap would be replayed at the next sign-in.
    void Notifications.clearLastNotificationResponseAsync();

    void (async () => {
      try {
        const alert = await fetchAlert(id);
        markAlertRead(id)
          .then((unread) => queryClient.setQueryData(UNREAD_ALERTS_KEY, unread))
          .catch(() => {});
        if (await openAlert(navigation, alert, pages)) return;
      } catch {
        // Offline, or no longer theirs: the list is the next best place.
      }
      navigation.navigate("Notifications");
    })();
  }, [response, ready, pages, navigation]);

  return null;
}
