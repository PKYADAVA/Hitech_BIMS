import { BottomTabScreenProps } from "@react-navigation/bottom-tabs";
import { useFocusEffect } from "@react-navigation/native";
import React, { useCallback } from "react";
import { Modal, Platform, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { AlertBell } from "@/components/AlertBell";
import { askToPunchIn, useNeedsPunchIn } from "@/attendance/tripGate";
import { AttendanceCard } from "@/components/AttendanceCard";
import { GlobalSearchBar } from "@/components/GlobalSearch";
import { ModuleStrip } from "@/components/ModuleStrip";
import { DatePicker } from "@/components/DatePicker";
import { Collapsible, HideOnScrollProvider, useHideOnScroll } from "@/components/HideOnScroll";
import { SyncStatusChip } from "@/components/SyncStatusChip";
import { AppIcon, IconName } from "@/components/AppIcon";
import { Badge, Card, Screen, SectionHeader, withAlpha } from "@/components/ui";
import { ActionRequiredCard } from "@/components/dashboard/ActionRequiredCard";
import { AlertsCard } from "@/components/dashboard/AlertsCard";
import { FieldTeamCard } from "@/components/dashboard/FieldTeamCard";
import { WidgetCard } from "@/components/dashboard/WidgetCard";
import { colors, makeStyles, radius, shadow, spacing, type, useTheme } from "@/theme";
import { TabParams } from "@/navigation/types";
import { AuthUser, Row } from "@/api/types";
import { useOverview } from "@/api/stats";
import { DashboardWidget, useDashboardWidgets } from "@/api/dashboardWidgets";
import { useDashboardPanels } from "@/api/dashboard";
import { HomeSection, homeSections } from "@/domain/dashboard";
import { useQueryClient } from "@tanstack/react-query";
import { useTodayTrip } from "@/api/trips";
import { describeTodayTrip } from "@/domain/todayTrip";
import { useAuthStore } from "@/store/authStore";
import { RESOURCE_TABS } from "@/api/permissions";
import { usePermissionsStore } from "@/store/permissionsStore";
import { NotificationNotice } from "@/components/NotificationNotice";

/** The Mobile Access tab behind the trip register, taken from the one map that
 *  already pairs screens with tabs rather than spelled out a second time. */
const TRIP_RESOURCE = "hr-supervisor-trips";
const TRIP_TAB = RESOURCE_TABS[TRIP_RESOURCE];
const ATTENDANCE_TAB = RESOURCE_TABS["hr-my-attendance"];

type Props = BottomTabScreenProps<TabParams, "Home">;

/** A route the sidebar and the quick actions can both reach. */
type NavTarget =
  | keyof TabParams
  | "AccountModule" | "InventoryModule" | "SalesModule"
  | "PurchaseModule" | "HrModule" | "UserModule";

/**
 * The web dashboard's Quick Actions: the same seven, names, lines and order as
 * `user/templates/home.html`, so someone who works both screens learns one set.
 */
interface QuickAction {
  label: string;
  sub: string;
  icon: IconName;
  color: string;
  tab: NavTarget;
  resourceKey: string;
}

const QUICK_ACTIONS: QuickAction[] = [
  { label: "Batch Creation", sub: "Create new batch", icon: "layers-outline", color: "#2563eb",
    tab: "Broiler", resourceKey: "broiler-batches" },
  { label: "Chicks Placement", sub: "Record placement", icon: "bird", color: "#7c3aed",
    tab: "Broiler", resourceKey: "broiler-chicks-placement" },
  { label: "Stock Transfer", sub: "Move stock between farms", icon: "truck-fast-outline", color: "#d97706",
    tab: "InventoryModule", resourceKey: "inventory-stock-transfers" },
  { label: "Daily Entry", sub: "Record daily data", icon: "square-edit-outline", color: "#078b75",
    tab: "Broiler", resourceKey: "broiler-daily-entries" },
  { label: "Medicine & Vaccine", sub: "Log consumption", icon: "needle", color: "#dc465b",
    tab: "Broiler", resourceKey: "broiler-medicine-vaccine" },
  { label: "Bird Sale", sub: "Record sales", icon: "cart-outline", color: "#0087a5",
    tab: "Broiler", resourceKey: "broiler-bird-sales" },
  { label: "Bird Receipt", sub: "Receive birds", icon: "receipt-text-outline", color: "#078b75",
    tab: "Broiler", resourceKey: "broiler-sale-receipts" },
];

/** Where a card's "Open" goes: the app's own list where it has one, else the web page. */
type OpenTarget = [tab: NavTarget, screen: "List" | "ReportWebView", params: Record<string, string>];

const page = (tab: NavTarget, title: string, webReportName: string): OpenTarget =>
  [tab, "ReportWebView", { title, webReportName }];
const list = (tab: NavTarget, resourceKey: string): OpenTarget => [tab, "List", { resourceKey }];

const OPEN: Record<string, OpenTarget> = {
  live_flock: page("Broiler", "Live Flock Summary", "live_flock_summary_report"),
  flock_ages: page("Broiler", "Live Flock Summary", "live_flock_summary_report"),
  daily_entries: list("Broiler", "broiler-daily-entries"),
  liftings: list("Broiler", "broiler-bird-sales"),
  sale_overview: list("Broiler", "broiler-bird-sales"),
  broiler_activity: page("Broiler", "Recent Activity Log", "activity_log"),
  farm_route: page("HrModule", "Route History", "route_history"),
  receivables: page("SalesModule", "Customer Balance", "customer_balance"),
  payables: page("PurchaseModule", "Supplier Balance", "supplier_balance"),
  stock_alerts: page("InventoryModule", "Negative Stock Report", "negative_stock_report"),
  duplicates: page("UserModule", "Duplicate Check", "duplicate_analyser"),
};

/**
 * Today's Trip — the first thing a driver sees, before the dashboard proper.
 *
 * Whoever spends the day on the road opens this app to do one thing, and
 * hunting for it through HR > Supervisor Daily Trip every morning is three
 * taps too many. So the day's own trip is pinned above everything else, in
 * whichever of its three states it is in, with the single action that state
 * needs: start it, close it, or nothing at all once it is closed.
 *
 * Shown only to a login that maps to an employee record — a back-office login
 * has no "my trip" to show — and only when Mobile Access grants the tab.
 */
function TodayTrip({
  trip,
  linked,
  loading,
  onStart,
  onEnd,
  onPunch,
}: {
  trip: Row | null | undefined;
  linked: boolean;
  loading: boolean;
  onStart: () => void;
  onEnd: () => void;
  /** Where a punch in is done, for a start that comes too early. */
  onPunch: () => void;
}) {
  const styles = useStyles();
  const view = describeTodayTrip(trip, linked);
  // Only starting waits for the punch: an open trip can always be ended.
  const unpunched = useNeedsPunchIn();
  const start = unpunched ? () => askToPunchIn(onPunch) : onStart;
  // Greyed, yet still tappable: the tap is what explains why.
  const greyed = view.action === "start" && unpunched;

  return (
    <Card own style={styles.tripCard}>
      <View style={styles.tripTop}>
        <View style={[styles.tripIcon, { backgroundColor: withAlpha(colors.hr, 0.14) }]}>
          <AppIcon name="car-side" size={18} color={colors.hr} />
        </View>
        <View style={styles.panelMain}>
          <Text style={styles.tripTitle} numberOfLines={1}>{view.title}</Text>
          {/* Two lines, because the not-linked explanation needs them and the
              other states never reach a second. */}
          <Text style={styles.panelMeta} numberOfLines={2}>{view.detail}</Text>
        </View>
        <Badge label={view.badge.label} tone={view.badge.tone} />
      </View>
      {loading || !view.action ? null : (
        <Pressable style={({ pressed }) => [styles.tripButton, greyed && styles.tripGreyed, pressed && styles.pressed]}
                   onPress={view.action === "start" ? start : onEnd} accessibilityRole="button">
          <Text style={styles.tripButtonText}>{view.action === "start" ? "Start Trip" : "End Trip"}</Text>
        </Pressable>
      )}
    </Card>
  );
}

/** One filter chip that cycles through, or opens, its choices. */
function FilterChip({
  label,
  onPress,
}: {
  label: string;
  onPress: () => void;
}) {
  const styles = useStyles();
  return (
    <Pressable style={styles.chip} onPress={onPress} accessibilityRole="button">
      <Text style={styles.chipText} numberOfLines={1}>{label}</Text>
      <AppIcon name="chevron-down" size={16} color={colors.onDark} />
    </Pressable>
  );
}

function initialsOf(user: AuthUser | null): string {
  return (user?.full_name || user?.username || "?")
    .split(" ")
    .map((p) => p[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();
}

/**
 * Branded top app bar for Home. Bleeds into the status-bar safe area with the
 * brand charcoal, then rounds off into the light page below — same onDark/white
 * language as the per-module stack headers, so the app reads as one system.
 */
/** "Good morning/afternoon/evening" for the current local hour. */
function greetingFor(date = new Date()): string {
  const h = date.getHours();
  if (h < 12) return "Good morning";
  if (h < 17) return "Good afternoon";
  return "Good evening";
}

function HomeTopBar({
  user,
  onProfile,
}: {
  user: AuthUser | null;
  onProfile: () => void;
}) {
  const styles = useStyles();
  const insets = useSafeAreaInsets();

  return (
    <View style={[styles.topBar, { paddingTop: insets.top + spacing.md }]}>
      {/* Brand row */}
      <View style={styles.brandRow}>
        {/* No hamburger. The Menu tab in the bar below opens the same side
            navigation, and a thumb is already there. */}
        <View style={styles.brand}>
          <View>
            <Text style={styles.brandName}>Hi Tech BIMS</Text>
            <Text style={styles.brandTag}>Farm management</Text>
          </View>
        </View>

        <View style={styles.headerActions}>
          {/* The dashboard is the screen the app opens on, and the one a
              supervisor checks before setting out — so it is where "have my
              entries gone?" is asked first. It sits outside the stack
              navigators, so it needs the chip placed by hand. */}
          <SyncStatusChip tint="#fff" />
          <AlertBell />
          {/* A bare circle of initials reads as a label, not a button. The
              ring and the caret are what say it opens something — the same
              two cues the ERP's own top-right avatar uses, so the habit
              carries between the desk and the phone. */}
          <Pressable
            onPress={onProfile}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="Open profile"
            style={({ pressed }) => [styles.avatarBtn, pressed && styles.pressed]}
          >
            <View style={styles.avatar}>
              <Text style={styles.avatarText}>{initialsOf(user)}</Text>
            </View>
            <AppIcon name="chevron-down" size={14} color={colors.onDark} />
          </Pressable>
        </View>
      </View>

      {/* The modules make way while the page is being read and come back on the way up; the
          search stays where it is. */}
      <Collapsible>
        <ModuleStrip />
      </Collapsible>

      {/* The website's global search, reached from the same place: the top of the page. */}
      <GlobalSearchBar />
    </View>
  );
}

function HomeGreeting({ user, filters }: { user: AuthUser | null; filters?: React.ReactNode }) {
  const styles = useStyles();
  const today = new Date().toLocaleDateString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
  });
  const firstName = (user?.full_name || user?.username || "there").split(" ")[0];

  return (
    <View style={styles.header}>
      {/* Greeting */}
      <Text style={styles.date}>{today}</Text>
      <Text style={styles.hello} numberOfLines={1}>
        {greetingFor()}, {firstName} 👋
      </Text>
      {user?.role || user?.department ? (
        <View style={styles.rolePill}>
          <Text style={styles.roleText} numberOfLines={1}>
            {user?.role || "User"}
            {user?.department ? ` · ${user.department}` : ""}
          </Text>
        </View>
      ) : null}
      {filters}
    </View>
  );
}

export function HomeScreen(props: Props) {
  return (
    <HideOnScrollProvider>
      <HomeContent {...props} />
    </HideOnScrollProvider>
  );
}

function HomeContent({ navigation }: Props) {
  const styles = useStyles();
  const { scrollProps } = useHideOnScroll();
  const { colors: theme } = useTheme();
  const user = useAuthStore((s) => s.user);
  const canModule = usePermissionsStore((s) => s.canModule);
  const queryClient = useQueryClient();
  const canTab = usePermissionsStore((s) => s.canTab);
  const permsLoaded = usePermissionsStore((s) => s.loaded);
  const navOrder = usePermissionsStore((s) => s.navOrder);
  const refreshPerms = usePermissionsStore((s) => s.refresh);
  const [farm, setFarm] = React.useState("");
  const [branch, setBranch] = React.useState("");
  const [line, setLine] = React.useState("");
  const [supervisor, setSupervisor] = React.useState("");
  const [date, setDate] = React.useState("");
  /** Which picker sheet is open, if any. */
  const [picking, setPicking] =
    React.useState<null | "when" | "farm" | "branch" | "line" | "supervisor">(null);
  const [showCalendar, setShowCalendar] = React.useState(false);
  // The filter bar's choices come with the day's figures.
  const { data: ov, refetch: refetchOptions } =
    useOverview({ farm, branch, line, supervisor, date, period: "today" });
  const { data: widgets, isFetching } =
    useDashboardWidgets({ date, branch, line, supervisor, farm });
  const { data: panels } = useDashboardPanels();
  const sections = homeSections(panels);

  const refetch = useCallback(() => {
    refetchOptions();
    ["dashboard-panels", "dashboard-widgets", "action-required", "field-team", "field-route",
     "field-farms", "alerts"]
      .forEach((key) => queryClient.invalidateQueries({ queryKey: [key] }));
  }, [refetchOptions, queryClient]);

  // Whoever is granted the trip tab gets the card. Whether their login maps to
  // an employee decides what it *says* — not whether it appears at all: an
  // unlinked login used to see nothing, which looked like a broken dashboard
  // rather than a setup step nobody had done yet.
  const drives = canTab(TRIP_TAB);
  const linked = !!user?.employee;
  const { data: trip, isLoading: tripLoading, refetch: refetchTrip } =
    useTodayTrip(drives && linked);
  const openTrip = (params: { row?: Row; ending?: boolean }) =>
    navigation.navigate("HrModule" as any, { screen: "SupervisorTripForm", params });

  const nameFrom = (
    options: { id: number | string; name: string }[] | undefined,
    value: string,
    all: string
  ) => (value ? options?.find((o) => String(o.id) === value)?.name ?? all : all);

  const farmName = nameFrom(ov?.farm_options, farm, "All Farms");
  const branchName = nameFrom(ov?.branch_options, branch, "All Branches");
  const lineName = nameFrom(ov?.line_options, line, "All Lines");
  const supervisorName = nameFrom(ov?.supervisor_options, supervisor, "All Supervisors");
  const whenLabel = date
    ? new Date(`${date}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" })
    : "Today";
  const anyFilter = !!(farm || branch || line || supervisor || date);
  const clearFilters = () => {
    setFarm(""); setBranch(""); setLine(""); setSupervisor(""); setDate("");
  };

  const openCard = (w: DashboardWidget) => {
    const target = OPEN[w.key];
    // The server leaves the address blank for somebody who may not open the page.
    if (!target || !w.url) return undefined;
    const [tab, screen, params] = target;
    return () => (navigation as any).navigate(tab, { screen, params });
  };
  const quickActions = QUICK_ACTIONS.filter((a) => !permsLoaded
    || (RESOURCE_TABS[a.resourceKey]
      ? canTab(RESOURCE_TABS[a.resourceKey])
      : canModule(String(a.tab).replace(/Module$/, "").toLowerCase())));

  /** Each block of the web dashboard, placed by the order Dashboard Access gives. */
  const blocks: Record<HomeSection, () => React.ReactNode> = {
    quick_actions: () => (
      <View key="quick_actions">
        <SectionHeader title="Quick Actions" subtitle="Start a transaction without hunting through the menus." />
        <View style={styles.quickGrid}>
          {quickActions.map((a) => (
            <Pressable
              key={a.resourceKey}
              style={styles.quickCard}
              onPress={() => (navigation as any).navigate(a.tab, {
                screen: "List", params: { resourceKey: a.resourceKey },
              })}
              accessibilityRole="button"
              accessibilityLabel={a.label}
            >
              <View style={[styles.quickIcon, { backgroundColor: withAlpha(a.color, 0.14) }]}>
                <AppIcon name={a.icon} size={18} color={a.color} />
              </View>
              <View style={styles.panelMain}>
                <Text style={styles.quickLabel} numberOfLines={1}>{a.label}</Text>
                <Text style={styles.quickSub} numberOfLines={1}>{a.sub}</Text>
              </View>
            </Pressable>
          ))}
        </View>
      </View>
    ),
    action_required: () => (
      <ActionRequiredCard key="action_required"
                          onViewAll={() => (navigation as any).navigate("Notifications")} />
    ),
    alerts_widget: () => (
      <AlertsCard key="alerts_widget" onOpen={() => (navigation as any).navigate("Notifications")} />
    ),
    widgets: () => (
      <View key="widgets">
        {widgets?.map((w) => <WidgetCard key={w.key} w={w} onOpen={openCard(w)} />)}
      </View>
    ),
    field_team: () => (
      <FieldTeamCard
        key="field_team"
        onPage={(title, webReportName) => (navigation as any).navigate("HrModule", {
          screen: "ReportWebView", params: { title, webReportName },
        })}
      />
    ),
  };

  // Re-pull KPIs whenever Home regains focus (e.g. after sending an SMS on
  // another tab) — the tab isn't remounted, so a mount-only fetch goes stale.
  // Permissions ride along: an access change made on the web should apply on
  // the next glance at the app, not on the next login.
  useFocusEffect(
    useCallback(() => {
      refetch();
      refreshPerms();
      // Coming back from starting or ending a trip lands here, so the card has
      // to re-read rather than show the state the driver just left behind.
      if (drives) refetchTrip();
    }, [refetch, refreshPerms, refetchTrip, drives])
  );

  return (
    <Screen edges={["left", "right"]}>
      {/* Profile is a Root screen now, not a sibling tab, so the name bubbles up to the parent
          navigator — the same cast the module tiles below use for the same reason. */}
      <HomeTopBar
        user={user}
        onProfile={() => navigation.navigate("Profile" as any)}
      />
      {/* Under the top bar, not above the navigator: with the app drawn edge to edge, a bar at the
          very top of the window sits under the phone's status bar. */}
      <NotificationNotice />
      <ScrollView
        {...scrollProps}
        // With the Field Team search open, the first tap on Clear or a name must reach it
        // rather than only closing the keyboard.
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={styles.scroll}
        showsVerticalScrollIndicator={false}
        refreshControl={
          <RefreshControl refreshing={isFetching} onRefresh={refetch} tintColor={theme.primary} />
        }
      >
        <HomeGreeting
          user={user}
          filters={
            /* One row, in the ERP filter bar's order, scrolled rather than
               wrapped. Five dropdowns and two buttons do not fit across a
               phone at a readable size — laid out as a grid they would push
               the day's figures below the fold, which is the one thing the
               dashboard exists to show. Scrolling keeps it a single row and
               keeps the first two filters, the ones actually changed daily,
               where the thumb already is. */
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              contentContainerStyle={styles.filterRow}
              keyboardShouldPersistTaps="handled"
            >
              {/* The ERP's Date box: the three windows people ask for daily,
                  and a calendar for the day they occasionally need. */}
              <FilterChip label={whenLabel} onPress={() => setPicking("when")} />
              <FilterChip label={branchName} onPress={() => setPicking("branch")} />
              <FilterChip label={lineName} onPress={() => setPicking("line")} />
              <FilterChip label={supervisorName} onPress={() => setPicking("supervisor")} />
              <FilterChip label={farmName} onPress={() => setPicking("farm")} />
              {anyFilter ? (
                <Pressable
                  onPress={clearFilters}
                  style={styles.filterReset}
                  accessibilityRole="button"
                  accessibilityLabel="Clear filters"
                >
                  <AppIcon name="refresh" size={16} color={colors.onDark} />
                </Pressable>
              ) : null}
            </ScrollView>
          }
        />

        {/* First on the page: the day starts with a check-in. */}
        {user?.employee && canTab(ATTENDANCE_TAB) ? (
          <View style={styles.compact}>
            <AttendanceCard
              onOpen={() => navigation.navigate("HrModule" as any, { screen: "MyAttendance" })}
            />
          </View>
        ) : null}

        {drives ? (
          <View style={styles.compact}>
            <SectionHeader widget title="Today's Trip" subtitle="Your day on the road" />
            <TodayTrip
              trip={trip}
              linked={linked}
              loading={tripLoading}
              onStart={() => openTrip({})}
              onPunch={() => navigation.navigate("HrModule" as any, { screen: "MyAttendance" })}
              onEnd={() => openTrip({ row: trip ?? undefined, ending: true })}
            />
          </View>
        ) : null}

        <View style={styles.body}>
          {sections.map((key) => blocks[key]())}
        </View>
      </ScrollView>

      {/* One sheet for whichever chip was tapped. The four lists differ only
          in their title, their options and where the choice lands, and four
          near-identical modals is four places for them to drift apart. */}
      {picking === "when" ? (
        <Modal visible animationType="slide" onRequestClose={() => setPicking(null)}>
          <Screen edges={["top", "left", "right"]}>
            <View style={styles.sheetHead}>
              <Text style={styles.sheetTitle}>Date</Text>
              <Pressable onPress={() => setPicking(null)} hitSlop={8}>
                <Text style={styles.sheetClose}>Close</Text>
              </Pressable>
            </View>
            <ScrollView>
              <Pressable style={styles.sheetRow} onPress={() => { setDate(""); setPicking(null); }}>
                <Text style={styles.sheetRowText}>Today</Text>
                {!date ? <AppIcon name="check" size={18} color={colors.tint} /> : null}
              </Pressable>
              {/* A specific day, for "what did the 3rd look like?". */}
              <Pressable style={styles.sheetRow} onPress={() => setShowCalendar(true)}>
                <Text style={styles.sheetRowText}>
                  {date ? `Change day (${whenLabel})` : "Pick a day…"}
                </Text>
                <AppIcon name="calendar" size={18} color={colors.tint} />
              </Pressable>
            </ScrollView>
            {showCalendar ? (
              <View style={styles.sheetRow}>
                <DatePicker
                  value={date}
                  // Tomorrow's figures do not exist; offering the date is a
                  // way to be shown an empty dashboard and wonder what broke.
                  maximumDate={new Date()}
                  onPick={(iso) => {
                    setShowCalendar(false);
                    if (iso) {
                      setDate(iso);
                      setPicking(null);
                    }
                  }}
                />
              </View>
            ) : null}
          </Screen>
        </Modal>
      ) : null}

      {picking && picking !== "when" ? (() => {
        const sheet = {
          farm: { title: "Farm", all: "All Farms",
                  options: ov?.farm_options, value: farm, set: setFarm },
          branch: { title: "Branch", all: "All Branches",
                    options: ov?.branch_options, value: branch, set: setBranch },
          line: { title: "Line", all: "All Lines",
                  options: ov?.line_options, value: line, set: setLine },
          supervisor: { title: "Supervisor", all: "All Supervisors",
                        options: ov?.supervisor_options, value: supervisor,
                        set: setSupervisor },
        }[picking];
        return (
          <Modal visible animationType="slide" onRequestClose={() => setPicking(null)}>
            <Screen edges={["top", "left", "right"]}>
              <View style={styles.sheetHead}>
                <Text style={styles.sheetTitle}>{sheet.title}</Text>
                <Pressable onPress={() => setPicking(null)} hitSlop={8}>
                  <Text style={styles.sheetClose}>Close</Text>
                </Pressable>
              </View>
              <ScrollView>
                {/* "All" leads, because it is the default and the one somebody
                    comes back to. */}
                {[{ id: "", name: sheet.all }, ...(sheet.options ?? [])].map((o) => {
                  const value = o.id === "" ? "" : String(o.id);
                  return (
                    <Pressable
                      key={value || "all"}
                      style={styles.sheetRow}
                      onPress={() => { sheet.set(value); setPicking(null); }}
                    >
                      <Text style={styles.sheetRowText}>{o.name}</Text>
                      {sheet.value === value ? (
                        <AppIcon name="check" size={18} color={colors.tint} />
                      ) : null}
                    </Pressable>
                  );
                })}
              </ScrollView>
            </Screen>
          </Modal>
        );
      })() : null}
    </Screen>
  );
}

const GAP = spacing.md;
const ON_DARK_SOFT = withAlpha(colors.onDark, 0.75);

const useStyles = makeStyles((colors) => ({
  scroll: { paddingBottom: spacing.xxl },

  headerActions: { flexDirection: "row", alignItems: "center", gap: spacing.lg },
  // Stays put above the page. The padding is on what it holds, so the module row can reach the edges.
  topBar: { backgroundColor: colors.primary },
  header: {
    backgroundColor: colors.primary,
    paddingHorizontal: spacing.lg,
    paddingBottom: spacing.xl,
    borderBottomLeftRadius: radius.xl,
    borderBottomRightRadius: radius.xl,
    ...shadow(2),
  },
  brandRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    marginHorizontal: spacing.lg,
    marginBottom: spacing.lg,
  },
  brand: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  logoGlyph: { fontSize: 22 },
  brandName: { ...type.h3, color: colors.onDark },
  brandTag: { ...type.caption, color: ON_DARK_SOFT },

  // The pill around the avatar and its caret are the affordance: a circle of
  // initials on its own is read as a name badge, and people did not try
  // tapping it.
  avatarBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingLeft: 3,
    paddingRight: 7,
    paddingVertical: 3,
    borderRadius: 24,
    backgroundColor: withAlpha(colors.onDark, 0.12),
    borderWidth: 1,
    borderColor: withAlpha(colors.onDark, 0.28),
  },
  avatar: {
    width: 34,
    height: 34,
    borderRadius: 17,
    backgroundColor: withAlpha(colors.onDark, 0.22),
    alignItems: "center",
    justifyContent: "center",
  },
  avatarText: { ...type.label, color: colors.onDark, fontWeight: "800" },
  pressed: { opacity: 0.85, transform: [{ scale: 0.97 }] },

  date: { ...type.caption, color: ON_DARK_SOFT, textTransform: "uppercase", letterSpacing: 0.5 },
  hello: { ...type.h1, color: colors.onDark, marginTop: 2 },
  rolePill: {
    alignSelf: "flex-start",
    marginTop: spacing.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: 4,
    borderRadius: radius.pill,
    backgroundColor: withAlpha(colors.onDark, 0.16),
  },
  roleText: { ...type.caption, color: colors.onDark, fontWeight: "600" },

  body: { padding: spacing.md, gap: spacing.sm },
  kpiRow: { flexDirection: "row", gap: spacing.sm },
  chartCard: { marginTop: spacing.sm },
  chartTitle: { ...type.label, color: colors.textMuted, marginBottom: spacing.md },

  grid: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", rowGap: GAP },
  menuButton: { paddingRight: spacing.xs },
  // A scrolling row: paddingRight so the last chip clears the screen edge.
  filterRow: {
    flexDirection: "row", gap: spacing.sm, marginTop: spacing.md,
    paddingRight: spacing.md, alignItems: "center",
  },
  filterReset: {
    width: 34, height: 34, borderRadius: 17,
    alignItems: "center", justifyContent: "center",
    backgroundColor: "rgba(255,255,255,0.16)",
  },
  sheetHead: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    padding: spacing.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  sheetTitle: { ...type.h3, color: colors.text },
  sheetClose: { ...type.title, color: colors.tint },
  sheetRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingVertical: spacing.md,
    paddingHorizontal: spacing.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  sheetRowText: { ...type.body, color: colors.text },
  chip: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.xs,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xs,
    borderRadius: radius.pill ?? 999,
    backgroundColor: "rgba(255,255,255,0.16)",
    maxWidth: "48%",
  },
  chipText: { ...type.label, color: colors.onDark },
  panel: { marginBottom: spacing.lg, paddingVertical: spacing.xs },
  panelRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingVertical: spacing.sm,
    gap: spacing.sm,
  },
  panelMain: { flex: 1 },
  panelMeta: { ...type.caption, color: colors.textMuted, marginTop: 1 },

  // Attendance and the trip: the usual layout, drawn smaller.
  compact: { paddingHorizontal: spacing.md, paddingTop: spacing.sm },
  tripCard: { padding: spacing.sm + 2, gap: spacing.sm },
  tripTop: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  tripIcon: { width: 34, height: 34, borderRadius: radius.sm, alignItems: "center", justifyContent: "center" },
  tripTitle: { ...type.label, color: colors.text, fontWeight: "700" },
  tripButton: {
    height: 38, borderRadius: radius.sm, alignItems: "center", justifyContent: "center",
    backgroundColor: colors.primary,
  },
  tripButtonText: { ...type.label, color: "#fff", fontWeight: "800" },
  // Faded, not blank: it must still look like the button it is.
  tripGreyed: { opacity: 0.45 },
  quickGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
    marginBottom: spacing.lg,
  },
  quickCard: {
    // Two to a line, each with its icon beside the two lines of words.
    width: "48%",
    flexGrow: 1,
    flexDirection: "row",
    alignItems: "center",
    padding: spacing.sm,
    gap: spacing.sm,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.surface,
  },
  quickIcon: {
    width: 32,
    height: 32,
    borderRadius: radius.sm,
    alignItems: "center",
    justifyContent: "center",
  },
  quickLabel: { ...type.label, color: colors.text },
  quickSub: { fontSize: 11, color: colors.textMuted },
  tileShadow: {
    width: "48%",
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
    ...shadow(1),
  },
  // flex:1 fills the (row-stretched) wrapper so no wrapper background shows
  // below the accent bar; tileInner then grows to keep the bar at the bottom.
  tile: { flex: 1, overflow: "hidden" },
  tileInner: { flex: 1, padding: spacing.md, gap: 2, minHeight: 96, justifyContent: "flex-start" },
  tileIcon: {
    width: 40,
    height: 40,
    borderRadius: radius.md,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: spacing.xs,
  },
  tileTitle: { ...type.title, color: colors.text },
  tileSub: { ...type.caption, color: colors.textMuted },
  soon: { position: "absolute", top: spacing.sm, right: spacing.sm },
  tileBar: { height: 4, width: "100%" },
}));
