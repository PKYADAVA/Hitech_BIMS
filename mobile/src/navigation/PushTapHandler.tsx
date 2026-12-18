import { useNavigation } from "@react-navigation/native";
import * as Notifications from "expo-notifications";
import { useEffect, useRef } from "react";
import { AppState } from "react-native";

import { fetchAlert, markAlertRead } from "@/api/alerts";
import { fetchMyAttendance } from "@/api/myAttendance";
import { isPunchedIn } from "@/attendance/tripGate";
import { UNREAD_ALERTS_KEY } from "@/components/AlertBell";
import { isPunchInPush, isStillWorkingPush, pushedAlertId } from "@/domain/alertTarget";
import { openAlert } from "@/navigation/openAlert";
import { usePages } from "@/navigation/usePages";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";

/**
 * A tapped push opens what it is about, or the alerts list when there is no screen for it. One asking
 * for a punch in opens My Attendance, unless that has been done meanwhile. Draws nothing. Also covers the tap that started the app.
 *
 * Opening the app also empties its notifications from the phone's shade: they are all in the alerts
 * list. The route recording notice is Android's own for a running service and is not touched.
 */
export function PushTapHandler() {
  const navigation = useNavigation<any>();
  const response = Notifications.useLastNotificationResponse();
  const pages = usePages();

  useEffect(() => {
    const tidy = () => void Notifications.dismissAllNotificationsAsync().catch(() => {});
    tidy();
    const watching = AppState.addEventListener("change", (state) => {
      if (state === "active") tidy();
    });
    return () => watching.remove();
  }, []);

  // Which pages this user may open is not known until their rights have arrived.
  const ready = usePermissionsStore((s) => s.loaded);
  const handled = useRef("");

  useEffect(() => {
    const request = response?.notification.request;
    const id = pushedAlertId(request?.content.data);
    const punch = isPunchInPush(request?.content.data);
    const stillWorking = isStillWorkingPush(request?.content.data);
    if (!request || (!id && !punch && !stillWorking) || !ready) return;
    const tap = `${request.identifier}:${id ?? "punch"}`;
    if (handled.current === tap) return;
    handled.current = tap;
    // Otherwise the same tap would be replayed at the next sign-in.
    void Notifications.clearLastNotificationResponseAsync();

    void (async () => {
      if (stillWorking) {
        // The day is still open, so the screen with the "Still working" button is the answer.
        navigation.navigate("HrModule", { screen: "MyAttendance" });
        return;
      }
      if (!id) {
        // With no signal nothing is known, and the screen itself says what is possible.
        const today = await fetchMyAttendance().catch(() => undefined);
        if (!isPunchedIn(today, new Date())) navigation.navigate("HrModule", { screen: "MyAttendance" });
        return;
      }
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
