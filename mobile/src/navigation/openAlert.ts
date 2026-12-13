import { StackActions } from "@react-navigation/native";

import { getResource } from "@/api/resources";
import { RESOURCE_TABS } from "@/api/permissions";
import { RESOURCES } from "@/config/catalog";
import { alertPage, AlertLink, alertRecord } from "@/domain/alertTarget";
import { MODULE_ROUTE, ROOT_SCREENS, SearchPage } from "@/domain/globalSearch";

/** Open what an alert is about. False when the app has no screen for it that this user may open. */
export async function openAlert(navigation: any, alert: AlertLink, pages: SearchPage[]): Promise<boolean> {
  const page = alertPage(alert, pages);
  if (!page) return false;

  // A fresh page over wherever the user was, so Back returns there.
  const open = (route: string, screen: string, params?: object) =>
    ROOT_SCREENS.includes(screen)
      ? navigation.navigate(screen, params)
      : navigation.dispatch(StackActions.push(route, { screen, params: { ...params, fromSearch: true } }));

  const record = alertRecord(alert, page, RESOURCE_TABS);
  if (record) {
    const resource = RESOURCES[record.resourceKey];
    try {
      const row = await getResource(resource.path, record.id);
      open(MODULE_ROUTE[resource.module], "Detail", { resourceKey: record.resourceKey, row });
      return true;
    } catch {
      // Gone, or outside this user's scope: the list still answers.
    }
  }
  open(page.route, page.target.screen, page.target.params);
  return true;
}
