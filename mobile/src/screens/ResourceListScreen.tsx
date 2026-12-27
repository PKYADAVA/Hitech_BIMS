import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useEffect, useMemo, useState } from "react";
import { ActivityIndicator, Alert, FlatList, Pressable, Text, View } from "react-native";

import { Collapsible, useHideOnScroll } from "@/components/HideOnScroll";
import { setTemplateActive } from "@/api/sms";
import { setWhatsappTemplateActive } from "@/api/whatsapp";
import { http } from "@/api/client";
import { createChangeRequest } from "@/api/changeRequests";
import { deleteDocument } from "@/api/documents";
import { deleteResource } from "@/api/resources";
import { DOCUMENTS, isDocumentForm } from "@/config/documents";
import { Row } from "@/api/types";
import { useOverview } from "@/api/stats";
import { toISODate } from "@/components/DatePicker";
import { CHANGE_REQUEST_MODULE } from "@/config/changeRequestModules";
import { LIST_KPIS } from "@/config/modulePrimary";
import { buildGroups, GroupItem } from "@/domain/grouping";
import { AppIcon } from "@/components/AppIcon";
import { RecordAction, RecordCard } from "@/components/RecordCard";
import { ListSkeleton } from "@/components/Skeleton";
import { EmptyOrError, SearchBar } from "@/components/ui";
import { ListFilterBar } from "@/components/ListFilterBar";
import { RESOURCES } from "@/config/catalog";
import { extraRowActions, orderActions } from "@/config/rowActions";
import { canProposeEdit, hasCreateForm, hasEditForm, openRecordForm } from "@/navigation/openForm";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { useResourceList } from "@/query/useResourceList";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, shadow, spacing, type, useTheme } from "@/theme";
import { formatDate, isEmpty } from "@/utils/format";
import { changeFilters, ListFilterValues, serverParams } from "@/utils/listFilters";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "List">;

/** The text once typing has paused, so each letter is not a request. */
function useSettled(value: string, wait = 400): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), wait);
    return () => clearTimeout(timer);
  }, [value, wait]);
  return settled;
}

const isGroup = (item: Row | GroupItem): item is GroupItem =>
  Array.isArray((item as GroupItem).rows);

function daysAgo(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return toISODate(d);
}

/** Read a dotted path out of the overview payload. */
const at = (obj: unknown, path: string): number | undefined =>
  path.split(".").reduce<any>((o, k) => (o == null ? o : o[k]), obj);

/**
 * The figures the reference puts above a list — today's purchase, this month's
 * — for the few lists that have any. A list with nothing worth stating shows
 * nothing rather than a count of its own rows.
 */
function ListKpiStrip({ resourceKey, accent }: { resourceKey: string; accent: string }) {
  const styles = useStyles();
  const cells = LIST_KPIS[resourceKey];
  const { data: ov } = useOverview();
  if (!cells?.length) return null;
  return (
    <View style={styles.kpiRow}>
      {cells.map((cell) => {
        const value = at(ov, cell.path);
        return (
          <View key={cell.label} style={[styles.kpiCell, { borderTopColor: accent }]}>
            <Text style={styles.kpiValue}>
              {value === undefined
                ? "–"
                : cell.money
                  ? `₹${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}`
                  : value.toLocaleString()}
            </Text>
            <Text style={styles.kpiLabel} numberOfLines={1}>{cell.label}</Text>
          </View>
        );
      })}
    </View>
  );
}

/**
 * How to say the range being asked about, including when only one end is set.
 *
 * "between  and 10 Sep" is what a naive join produces once someone clears the
 * From box, and a message that reads as broken undermines the very thing it
 * is there to explain.
 */
function rangeLabel(from: string, to: string): string {
  if (from && to) return `between ${formatDate(from)} and ${formatDate(to)}`;
  if (from) return `on or after ${formatDate(from)}`;
  return `on or before ${formatDate(to)}`;
}

/** Generic, config-driven list screen: search + infinite scroll + modern cards. */
export function ResourceListScreen({ route, navigation }: Props) {
  const config = RESOURCES[route.params.resourceKey];
  const [query, setQuery] = useState("");
  // A register with a date field opens on its last 7 days, not its entire
  // history — the same default the web reports use. A register with no date
  // field has no range UI at all, so there is nothing to default here.
  const opening = useMemo<ListFilterValues>(() => ({
    from: config.dateField ? daysAgo(6) : "",
    to: config.dateField ? toISODate(new Date()) : "",
    month: "", year: "", places: {},
  }), [config.dateField]);
  const [filters, setFilters] = useState(opening);
  const { from, to } = filters;
  const placed = Object.values(filters.places).some(Boolean);

  // A From/To is put to the server, so it is answered over every record and
  // not just the page already on the phone. A register with the web's filter
  // bar hands it the places and the search too.
  const search = useSettled(query.trim());
  const params = serverParams(config, filters, search);
  const asking = Object.values(params).some(Boolean);
  const all = useResourceList<Row>(config.path);
  const filtered = useResourceList<Row>(config.path, params, { enabled: asking, keepPrevious: true });
  // Offline, the saved copy of the register is still there to be filtered here.
  const answered = asking && filtered.hasData && !filtered.isError;
  const list = answered ? filtered : all;
  const can = usePermissionsStore((s) => s.canResource);
  const canAdd = !config.readOnly && can(config.key, config.module, "add");
  const canEdit = !config.readOnly && can(config.key, config.module, "edit");
  const canDelete = !config.readOnly && !config.noDelete
    && can(config.key, config.module, "delete");
  const canUpload = usePermissionsStore((s) => s.canUpload)(config.key);
  // The server lists the documents this user may send.
  const maySendWhatsapp = usePermissionsStore(
    (s) => !!config.whatsappModule && s.whatsappModules.includes(config.whatsappModule));
  const mayPrint = usePermissionsStore(
    (s) => !!config.printTab && s.printTabs.includes(config.printTab));
  const mayConvert = usePermissionsStore((s) => s.canResource)("hatchery-chick-sales", "hatchery", "add");
  const mayRelieve = config.key === "hr-employees" && can("hr-employees", "hr", "edit");
  const canTabAction = usePermissionsStore((s) => s.canTabAction);
  const maySendTemplate =
    (config.key === "sms-templates" && canTabAction("sms_transaction", "add"))
    || (config.key === "whatsapp-templates" && canTabAction("whatsapp_transaction", "add"));
  const { colors } = useTheme();
  const styles = useStyles();
  const { hidden, scrollProps } = useHideOnScroll();

  /**
   * The register's Actions column, as a row under each card.
   *
   * Same three the ERP registers offer, gated by the same permissions, so a
   * user who may only look sees only View. Reaching a record used to mean
   * knowing the card was tappable and that Edit and Delete lived one screen
   * further in; on the web they are right there on the row.
   */
  const actionsFor = (row: Row, isLastInGroup = true): RecordAction[] => {
    const actions: RecordAction[] = [{
      key: "view", label: "View", icon: "eye-outline",
      onPress: () => navigation.navigate("Detail", { resourceKey: config.key, row }),
    }];
    // A Farmer & Farm Setup Request draft belongs to no one in particular —
    // same rule as the web list — so whoever may add one may also pick up
    // and finish someone else's, without needing the module's edit right.
    const rowEditable = canEdit
      || (config.key === "broiler-farmer-farm-setup-request" && canAdd && row.status === "draft");
    if (rowEditable && hasEditForm(config.key)) {
      actions.push({
        key: "edit", label: "Edit", icon: "pencil-outline",
        onPress: () => openRecordForm(navigation, config.key, "edit", row),
      });
    } else if (canProposeEdit(config.key)) {
      // No edit right, but the web register offers "Request modification" on
      // this module — so the phone does too. It opens the same form; the
      // difference is only what happens on save. Without this, a restricted
      // user saw Request Deletion and no way to propose a correction, which
      // reads as "the only thing wrong with a record can be its existence".
      actions.push({
        key: "request-edit", label: "Request Edit", icon: "pencil-plus-outline",
        onPress: () => openRecordForm(navigation, config.key, "edit", row,
                                      { propose: true }),
      });
    }
    if (canDelete) {
      // Same tail-only rule the web register enforces on a grouped feed
      // (Daily Entry): only the newest row in the group may be deleted on
      // its own, since every earlier row is still chained into the running
      // stock/cumulative figures the ones after it were built from. Grey it
      // out rather than removing it — an absent button reads as "this
      // record has no Delete", not "not right now."
      actions.push({
        key: "delete", label: "Delete", icon: "trash-can-outline", danger: true,
        disabled: !isLastInGroup,
        onPress: () => confirmDelete(row),
      });
    } else if (CHANGE_REQUEST_MODULE[config.key]) {
      // No delete right, but the module has an approval-queue handler on
      // the web (see hatchery/change_requests.py) — the same fallback the
      // web register offers instead of Delete.
      actions.push({
        key: "request-delete", label: "Request Deletion", icon: "delete-clock-outline",
        danger: true, disabled: !isLastInGroup,
        onPress: () => confirmRequestDelete(row),
      });
    }
    // Resource-specific actions (ending a trip, filling a capture, uploading
    // a lifting's photographs) sit after the standard three. Each gates
    // itself: the ERP offers "+" to whoever may add and the eraser to whoever
    // may edit, and one shared check here made both of them follow whichever
    // right happened to be tested.
    actions.push(...extraRowActions(
      config.key, row,
      (screen, params) => (navigation.navigate as (s: string, p: unknown) => void)(
        screen, params),
      { add: canAdd, edit: canEdit, delete: canDelete, upload: canUpload,
        whatsapp: maySendWhatsapp ? config.whatsappModule : undefined,
        print: mayPrint, convert: mayConvert, relieve: mayRelieve, send: maySendTemplate },
      { clearLocation: confirmClearLocation, relieve: confirmRelieve, toggleActive: toggleTemplate }));
    return orderActions(config.key, actions);
  };

  /** The web list's pause / play button on a message template. */
  const toggleTemplate = async (row: Row) => {
    const sms = config.key === "sms-templates";
    try {
      await (sms ? setTemplateActive : setWhatsappTemplateActive)(row.id, !row.is_active);
      queryClient.invalidateQueries({ queryKey: ["list", config.path] });
      queryClient.invalidateQueries({ queryKey: [sms ? "sms-txn-options" : "wa-txn-options"] });
    } catch (e) {
      notify("Failed", (e as Error)?.message ?? "Could not update the template.");
    }
  };

  /**
   * Dropping a pin is destructive and off a small button, so it asks first.
   * The visit and its photographs stay — only the reading goes, which is what
   * the wording has to say or it reads like Delete.
   */
  const confirmClearLocation = async (row: Row) => {
    const label = config.card(row).title;
    const isSetupRequest = config.key === "broiler-farmer-farm-setup-request";
    if (!(await confirm({
      title: "Clear the location?",
      message: isSetupRequest
        ? `${label} keeps everything else. The GPS reading and the address it `
          + "filled in (State, District, Village, Full Address) are removed, "
          + "so the farm can be pinned again on reopening."
        : `${label} keeps its photos and documents. Only the GPS reading `
          + "is removed, so the farm can be pinned again on the next visit.",
      confirmLabel: "Clear Pin",
      destructive: true,
    }))) return;
    try {
      // Each resource's own eraser lives at its own path — the farm setup
      // register's draft pin is a different record (and a different
      // server-side rule: draft-only) from a location capture's.
      const clearPath = config.key === "broiler-farmer-farm-setup-request"
        ? `/broiler/farmer-farm-setup-requests/${row.id}/clear-location`
        : `/broiler/location-captures/${row.id}/clear`;
      await http.post(clearPath);
      queryClient.invalidateQueries({ queryKey: ["list", config.path] });
    } catch (e) {
      notify("Could not clear", (e as Error)?.message ?? "Please try again.");
    }
  };

  /** Relieving takes the employee out of payroll, payments and advances, so it asks first. */
  const confirmRelieve = async (row: Row) => {
    const label = config.card(row).title;
    if (!(await confirm({
      title: "Relieve employee?",
      message: `${label} will no longer be offered for payroll, payments or advances.`,
      confirmLabel: "Relieve",
      destructive: true,
    }))) return;
    try {
      await http.post(`/hr/employees/${row.id}/relieve`);
      queryClient.invalidateQueries({ queryKey: ["list", config.path] });
    } catch (e) {
      notify("Could not relieve", (e as Error)?.message ?? "Please try again.");
    }
  };

  /** Deleting is destructive and off a small button, so it always asks first. */
  const confirmDelete = async (row: Row) => {
    const label = config.card(row).title;
    if (!(await confirm({
      title: `Delete ${config.singular}?`,
      message: `${label} will be removed. This cannot be undone.`,
      confirmLabel: "Delete",
      destructive: true,
    }))) return;
    try {
      // A transaction document is deleted through its own save address, which runs the web's unposting
      // (the ledger voucher, the running balances); the plain resource address only removes the row.
      if (isDocumentForm(config.key)) {
        await deleteDocument(DOCUMENTS[config.key].savePath, row.id as number);
      } else {
        await deleteResource(config.path, row.id as number);
      }
      queryClient.invalidateQueries({ queryKey: ["list", config.path] });
    } catch (e) {
      notify("Could not delete", (e as Error)?.message ?? "Please try again.");
    }
  };

  /** No delete right on this module — propose it instead. Stays queued until
   *  someone who holds the right reviews it, the same as the web register's
   *  own Request Deletion button. */
  const confirmRequestDelete = async (row: Row) => {
    const module = CHANGE_REQUEST_MODULE[config.key];
    const label = config.card(row).title;
    if (!(await confirm({
      title: "Request deletion?",
      message: `${label} will stay on file until a reviewer approves the request.`,
      confirmLabel: "Request Deletion",
      destructive: true,
    }))) return;
    try {
      await createChangeRequest(module, row.id as number, "delete");
      notify("Requested", "Deletion request submitted for approval.");
    } catch (e) {
      notify("Could not submit", (e as Error)?.message ?? "Please try again.");
    }
  };

  /**
   * The group header's own Delete — wipes every row in the group at once,
   * same as the web register's "Delete entire batch". Safe to do in one
   * shot regardless of the tail-only rule on individual rows: nothing is
   * left behind still chained to what's being removed.
   */
  /** The wipe-everything action sits behind a menu, not on the row, so a
   *  stray tap while scrolling never reaches it; the confirm still follows. */
  const openGroupMenu = (group: GroupItem) =>
    Alert.alert(group.title, group.subtitle, [
      { text: "Delete all entries", style: "destructive", onPress: () => confirmGroupDelete(group) },
      { text: "Cancel", style: "cancel" },
    ]);

  const confirmGroupDelete = async (group: GroupItem) => {
    const sample = group.rows[0];
    const batchId = sample.batch;
    const farmId = sample.farm;
    if (!(await confirm({
      title: "Delete all entries?",
      message: `This will permanently delete every entry for ${group.title}${sample.batch_label ? ` (${sample.batch_label})` : ""}, `
             + "including any outside the dates and filters shown. This cannot be undone.",
      confirmLabel: "Delete All",
      destructive: true,
    }))) return;
    try {
      await http.delete("/broiler/daily-entries/group", {
        params: batchId ? { batch: String(batchId) } : { farm: String(farmId) },
      });
      queryClient.invalidateQueries({ queryKey: ["list", config.path] });
    } catch (e) {
      notify("Could not delete", (e as Error)?.message ?? "Please try again.");
    }
  };

  // Server feeds have no search_fields, so filter the loaded rows client-side.
  const data = useMemo(() => {
    const q = query.trim().toLowerCase();
    const field = config.dateField;
    return list.items.filter((row) => {
      if (q && !config.searchKeys.some((k) => {
        const v = row[k];
        return !isEmpty(v) && String(v).toLowerCase().includes(q);
      })) return false;
      if (!field || (!from && !to)) return true;
      // ISO dates compare correctly as strings, which is why the rows keep
      // them in that form rather than something friendlier.
      const on = String(row[field] ?? "").slice(0, 10);
      if (!on) return false;
      if (from && on < from) return false;
      if (to && on > to) return false;
      return true;
    });
  }, [list.items, query, from, to, config.searchKeys, config.dateField]);

  // Told apart so the empty state can be honest: nothing filed at all, or
  // nothing inside the dates being asked about. Only the second is worth
  // offering a way out of.
  const filterable = Boolean(config.dateField || config.placeFilters);
  const outOfRange = filterable && Boolean(from || to || placed)
    && (answered || list.items.length > 0) && data.length === 0;

  /**
   * Rows folded into their groups, newest group first and each group's own
   * days oldest-first — the order the web list uses, so a flock reads top to
   * bottom and the most recently worked flock is the one in reach.
   */
  // Day-by-day entries run to dozens a flock, so their rows are drawn tighter.
  const compactRows = config.key === "broiler-daily-entries";

  const groups = useMemo(
    () => (config.group ? buildGroups(data, config.group) : null),
    [data, config.group]
  );

  // Collapsed by default: the point of grouping is not to face every day at once.
  const [openKeys, setOpenKeys] = useState<Set<string>>(new Set());
  const toggleGroup = (key: string) =>
    setOpenKeys((cur) => {
      const next = new Set(cur);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const addButton = hasCreateForm(config.key) && canAdd ? (
    <Pressable
      style={({ pressed }) => [
        styles.fab,
        hidden && styles.fabSmall,
        { backgroundColor: config.accent },
        shadow(3),
        pressed && { opacity: 0.9, transform: [{ scale: 0.96 }] },
      ]}
      onPress={() => openRecordForm(navigation, config.key, "create")}
      accessibilityRole="button"
      accessibilityLabel={config.createLabel ?? `Add ${config.singular}`}
    >
      <AppIcon name="plus" size={22} color="#fff" />
      {hidden ? null : <Text style={styles.fabText}>{config.createLabel ?? "New"}</Text>}
    </Pressable>
  ) : null;

  if (list.isLoading) {
    return (
      <View style={styles.screen}>
        <View style={styles.searchWrap}>
<SearchBar value={query} onChangeText={setQuery} placeholder={`Search ${config.title}`} />
        </View>
        <ListSkeleton />
        {addButton}
      </View>
    );
  }
  if (list.isError) {
    const message = (list.error as Error)?.message ?? "Failed to load.";
    return (
      <View style={styles.screen}>
        <EmptyOrError
          icon="⚠️"
          accent={colors.danger}
          title="Couldn't load"
          message={message}
          onRetry={list.refresh}
        />
        {addButton}
      </View>
    );
  }


  return (
    <View style={styles.screen}>
      {/* The search stays put; what is above and below it makes room for the records. */}
      {filterable ? (
        <Collapsible>
          <View style={styles.filterWrap}>
            {/* A From/To range above the search, as the ERP reports have it: these
                registers are looked up by when, not by name. */}
            <ListFilterBar
              values={filters}
              optionsPath={config.filterOptionsPath}
              places={config.placeFilters}
              dated={Boolean(config.dateField)}
              changed={JSON.stringify(filters) !== JSON.stringify(opening)}
              onChange={(patch) => setFilters((f) => changeFilters(f, patch))}
              onReset={() => setFilters(opening)}
            />
            {placed && !answered && !filtered.isLoading ? (
              <Text style={styles.offlineNote}>
                Place filters need a connection; showing saved records.
              </Text>
            ) : null}
          </View>
        </Collapsible>
      ) : null}
      <View style={[styles.searchWrap, filterable && !hidden ? styles.underFilters : null]}>
        <SearchBar value={query} onChangeText={setQuery} placeholder={`Search ${config.title}`} />
      </View>
      <Collapsible>
        <ListKpiStrip resourceKey={config.key} accent={config.accent} />
      </Collapsible>
      <FlatList<Row | GroupItem>
        {...scrollProps}
        data={groups ?? data}
        keyExtractor={(item) =>
          isGroup(item) ? `g:${item.key}` : String(item.id)}
        contentContainerStyle={data.length === 0 ? styles.fill : styles.content}
        onRefresh={() => { all.refresh(); if (asking) filtered.refresh(); }}
        refreshing={list.isRefreshing}
        onEndReachedThreshold={0.4}
        onEndReached={list.loadMore}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        automaticallyAdjustKeyboardInsets
        ListEmptyComponent={
          query ? (
            <EmptyOrError icon="🔍" title="No matches" message="No results for your search." />
          ) : outOfRange ? (
            // Rows were loaded and the range filtered every one of them out.
            // Saying "none yet" here would be untrue, and a register that
            // opens on its last seven days says it most often to whoever has
            // not filed anything this week — exactly the person who then goes
            // looking for records that are sitting right there.
            <EmptyOrError
              icon="📅"
              accent={config.accent}
              title={placed ? "Nothing for these filters" : "Nothing in these dates"}
              message={placed
                ? `No ${config.title.toLowerCase()} match. Change or reset the filters.`
                : `No ${config.title.toLowerCase()} ${rangeLabel(from, to)}. `
                  + "Widen the range, or clear it to see everything."}
            />
          ) : (
            <EmptyOrError
              icon={config.icon}
              accent={config.accent}
              title={`No ${config.title.toLowerCase()} yet`}
              message={config.emptyMessage}
            />
          )
        }
        ListFooterComponent={
          list.isFetchingNextPage ? (
            <ActivityIndicator style={{ margin: spacing.lg }} color={config.accent} />
          ) : null
        }
        renderItem={({ item }) => {
          if (!isGroup(item)) {
            return (
              <RecordCard
                view={config.card(item)}
                icon={config.icon}
                accent={config.accent}
                actions={actionsFor(item)}
                onPress={() =>
                  navigation.navigate("Detail", { resourceKey: config.key, row: item })
                }
              />
            );
          }
          const open = openKeys.has(item.key);
          return (
            <View>
              <View style={[styles.groupHead, { borderLeftColor: config.accent }]}>
                <Pressable
                  style={styles.groupHeadMain}
                  onPress={() => toggleGroup(item.key)}
                  accessibilityRole="button"
                  accessibilityState={{ expanded: open }}
                  accessibilityLabel={`${item.title}, ${item.rows.length} entries`}
                >
                  <View style={styles.groupText}>
                    <Text style={styles.groupTitle} numberOfLines={2}>{item.title}</Text>
                    {item.subtitle ? (
                      <Text style={styles.groupSubtitle} numberOfLines={2}>{item.subtitle}</Text>
                    ) : null}
                  </View>
                  <AppIcon
                    name={open ? "chevron-down" : "chevron-right"}
                    size={20}
                    color={colors.textFaint}
                  />
                </Pressable>
                {/* Group-level Delete, same as the web register's "Delete
                    entire batch" — wipes every row in one shot rather than
                    the tail-only rule individual rows are held to. */}
                {canDelete ? (
                  <Pressable
                    style={styles.groupDelete}
                    onPress={() => openGroupMenu(item)}
                    hitSlop={8}
                    accessibilityRole="button"
                    accessibilityLabel={`More actions for ${item.title}`}
                  >
                    <AppIcon name="dots-vertical" size={20} color={colors.textMuted} />
                  </Pressable>
                ) : null}
              </View>
              {open
                ? item.rows.map((row) => (
                    <View key={String(row.id)}
                          style={[styles.groupChild, compactRows && styles.groupChildCompact]}>
                      <RecordCard
                        compact={compactRows}
                        view={config.card(row)}
                        icon={config.icon}
                        accent={config.accent}
                        actions={actionsFor(row, row === item.rows[item.rows.length - 1])}
                        onPress={() =>
                          navigation.navigate("Detail", { resourceKey: config.key, row })
                        }
                      />
                    </View>
                  ))
                : null}
            </View>
          );
        }}
      />

      {addButton}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  offlineNote: { ...type.caption, color: colors.textMuted, marginBottom: spacing.sm },
  filterWrap: { paddingHorizontal: spacing.md, paddingTop: spacing.md },
  searchWrap: { padding: spacing.md, paddingBottom: spacing.sm },
  // The filters already leave the gap above it.
  underFilters: { paddingTop: 0 },
  fill: { flexGrow: 1 },
  content: { padding: spacing.md, paddingTop: spacing.xs, gap: spacing.sm, paddingBottom: 96 },
  kpiRow: { flexDirection: "row", gap: spacing.sm,
            paddingHorizontal: spacing.md, marginBottom: spacing.sm },
  kpiCell: {
    flex: 1,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    // A hairline of the list's own colour, matching the module hubs.
    borderTopWidth: 3,
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.sm,
  },
  kpiValue: { ...type.h3, color: colors.text },
  kpiLabel: { ...type.caption, color: colors.textMuted, marginTop: 2 },
  groupHead: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    backgroundColor: colors.surface,
    borderRadius: radius.md,
    borderLeftWidth: 3,
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.md,
  },
  groupHeadMain: { flex: 1, flexDirection: "row", alignItems: "center", gap: spacing.sm },
  groupDelete: { padding: spacing.xs },
  groupText: { flex: 1 },
  groupTitle: { ...type.title, color: colors.text },
  groupSubtitle: { ...type.caption, color: colors.textMuted, marginTop: 2 },
  // Indented so an opened group reads as belonging to its heading.
  groupChild: { marginTop: spacing.sm, marginLeft: spacing.md },
  groupChildCompact: { marginTop: spacing.xs, marginLeft: spacing.sm },
  fab: {
    position: "absolute",
    right: spacing.lg,
    bottom: spacing.xl,
    height: 52,
    paddingHorizontal: spacing.lg,
    borderRadius: 26,
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  fabSmall: { width: 52, paddingHorizontal: 0, justifyContent: "center" },
  fabPlus: { color: "#fff", fontSize: 22, fontWeight: "700", marginTop: -2 },
  fabText: { color: "#fff", ...type.title, fontWeight: "800" },
}));
