import { createBottomTabNavigator } from "@react-navigation/bottom-tabs";
import { DarkTheme, DefaultTheme, NavigationContainer, useNavigation } from "@react-navigation/native";
import { createNativeStackNavigator } from "@react-navigation/native-stack";
import React from "react";
import { Pressable, Text, View } from "react-native";

import { AlertBell } from "@/components/AlertBell";
import { AppIcon } from "@/components/AppIcon";
import { SideNav } from "@/components/SideNav";
import { useSideNav } from "@/store/sideNavStore";
import { Loading } from "@/components/ui";
import { MODULES, ModuleKey, RESOURCES } from "@/config/catalog";
import { isEditable } from "@/config/forms";
import { ModuleTabBar } from "@/components/ModuleTabBar";
import { MODULE_ICON, MODULE_PRIMARY } from "@/config/modulePrimary";
import { openRecordForm } from "@/navigation/openForm";
import { BatchFormScreen } from "@/screens/BatchFormScreen";
import { BirdSaleFormScreen } from "@/screens/BirdSaleFormScreen";
import { BirdSalePhotosScreen } from "@/screens/BirdSalePhotosScreen";
import { SendWhatsappScreen } from "@/screens/SendWhatsappScreen";
import { ModuleKeyContext, withSectionTabs } from "@/components/SectionTabs";
import { BirdSaleReceiptFormScreen } from "@/screens/BirdSaleReceiptFormScreen";
import { RecordFilesScreen } from "@/screens/RecordFilesScreen";
import { DailyEntryGridScreen } from "@/screens/DailyEntryGridScreen";
import { DocumentFormScreen } from "@/screens/DocumentFormScreen";
import { FarmCaptureFillScreen } from "@/screens/FarmCaptureFillScreen";
import { FarmCaptureFormScreen } from "@/screens/FarmCaptureFormScreen";
import { EggPurchaseFormScreen } from "@/screens/EggPurchaseFormScreen";
import { GeneralPurchaseFormScreen } from "@/screens/GeneralPurchaseFormScreen";
import { PettyExpenseFormScreen } from "@/screens/PettyExpenseFormScreen";
import { TransferChargeFormScreen } from "@/screens/TransferChargeFormScreen";
import { TransferChargeListScreen } from "@/screens/TransferChargeListScreen";
import { VoucherDetailScreen } from "@/screens/VoucherDetailScreen";
import { VoucherFormScreen } from "@/screens/VoucherFormScreen";
import { VoucherListScreen } from "@/screens/VoucherListScreen";
import { PettyExpenseListScreen } from "@/screens/PettyExpenseListScreen";
import { MarkAttendanceScreen } from "@/screens/MarkAttendanceScreen";
import { MyAttendanceScreen } from "@/screens/MyAttendanceScreen";
import { HatchSettingFormScreen } from "@/screens/HatchSettingFormScreen";
import { FarmerFarmSetupRequestFormScreen } from "@/screens/FarmerFarmSetupRequestFormScreen";
import { FormScreen } from "@/screens/FormScreen";
import { HomeScreen } from "@/screens/HomeScreen";
import { LoginScreen } from "@/screens/LoginScreen";
import { MedicineEntryFormScreen } from "@/screens/MedicineEntryFormScreen";
import { ModuleHubScreen } from "@/screens/ModuleHubScreen";
import { ProfileScreen } from "@/screens/ProfileScreen";
import { RecordDetailScreen } from "@/screens/RecordDetailScreen";
import { ManageAccessScreen } from "@/screens/ManageAccessScreen";
import { FarmRouteScreen } from "@/screens/FarmRouteScreen";
import { NotificationsScreen } from "@/screens/NotificationsScreen";
import { ReportScreen } from "@/screens/ReportScreen";
import { ReportWebViewScreen } from "@/screens/ReportWebViewScreen";
import { SyncStatusChip } from "@/components/SyncStatusChip";
import { LayerStack } from "@/layer/LayerStack";
import { SyncCenterScreen } from "@/screens/SyncCenterScreen";
import { ReportsHubScreen, ReportsStackParams } from "@/screens/ReportsHubScreen";
import { ResourceListScreen } from "@/screens/ResourceListScreen";
import { SmsSendScreen } from "@/screens/SmsSendScreen";
import { SmsTransactionScreen } from "@/screens/SmsTransactionScreen";
import { SupervisorTripFormScreen } from "@/screens/SupervisorTripFormScreen";
import { useAuthStore } from "@/store/authStore";
import { usePermissionsStore } from "@/store/permissionsStore";
import { colors, shadow, useTheme } from "@/theme";
import { ModuleStackParams, TabParams } from "./types";

const Root = createNativeStackNavigator();
const Tab = createBottomTabNavigator<TabParams>();
const ModuleStack = createNativeStackNavigator<ModuleStackParams>();

/**
 * Bottom-tab icon with a clear "selected" affordance: the active tab gets a
 * filled pill behind its icon (Material-style), so the current tab reads at a
 * glance even in dark mode where the active/inactive tints are close.
 */
function TabBarIcon({ icon, focused, color }: { icon: string; focused: boolean; color: string }) {
  const { colors } = useTheme();
  return (
    <View
      style={{
        minWidth: 56,
        height: 30,
        borderRadius: 999,
        alignItems: "center",
        justifyContent: "center",
        backgroundColor: focused ? colors.primaryLight : "transparent",
      }}
    >
      <AppIcon emoji={icon} size={24} color={color} />
    </View>
  );
}

function tabIcon(icon: string) {
  return ({ focused, color }: { focused: boolean; color: string }) => (
    <TabBarIcon icon={icon} focused={focused} color={color} />
  );
}

/** Native header title that leads with the screen's icon, then its name. */
/** Header title with a glyph, for the module chrome (see MODULE_ICON). */
function headerTitleWithIconName(icon: string, title: string) {
  return () => (
    <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
      <AppIcon name={icon as any} size={19} color={colors.onDark} />
      <Text style={{ color: colors.onDark, fontSize: 17, fontWeight: "800" }}>{title}</Text>
    </View>
  );
}

function headerTitleWithIcon(icon: string, title: string) {
  return () => (
    <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
      <AppIcon emoji={icon} size={19} color={colors.onDark} />
      <Text style={{ color: colors.onDark, fontSize: 17, fontWeight: "800" }}>{title}</Text>
    </View>
  );
}

// The screens a hub tile opens carry their section's other tabs under the header.
const TabbedResourceListScreen = withSectionTabs(ResourceListScreen);
const TabbedReportScreen = withSectionTabs(ReportScreen);
const TabbedMyAttendanceScreen = withSectionTabs(MyAttendanceScreen);
const TabbedMarkAttendanceScreen = withSectionTabs(MarkAttendanceScreen);
const TabbedPettyExpenseListScreen = withSectionTabs(PettyExpenseListScreen);
const TabbedVoucherListScreen = withSectionTabs(VoucherListScreen);
const TabbedTransferChargeListScreen = withSectionTabs(TransferChargeListScreen);
const TabbedSmsTransactionScreen = withSectionTabs(SmsTransactionScreen);
const TabbedManageAccessScreen = withSectionTabs(ManageAccessScreen);

/**
 * One native stack per module (Hub → List → Detail), branded in the module
 * color, with an icon-led header. Used both by bottom-tab modules and by the
 * Root-presented ones (Accounts, Inventory), which return via the swipe/back
 * gesture rather than a header button.
 */
/** The module header's create button, or nothing. */
function ModulePrimaryButton({ moduleKey }: { moduleKey: ModuleKey }) {
  const navigation = useNavigation<any>();
  const { colors } = useTheme();
  const primary = MODULE_PRIMARY[moduleKey];
  const canResource = usePermissionsStore((s) => s.canResource);
  // A record with a screen of its own does not need a generic form to
  // exist before it can be created.
  if (!primary || (!primary.screen && !isEditable(primary.resourceKey))) return null;
  if (!canResource(primary.resourceKey, moduleKey, "add")) return null;
  return (
    <Pressable
      hitSlop={12}
      onPress={() =>
        primary.screen
          ? navigation.navigate(primary.screen)
          : openRecordForm(navigation, primary.resourceKey, "create")
      }
      accessibilityRole="button"
      accessibilityLabel={primary.label}
      style={{ flexDirection: "row", alignItems: "center", gap: 4 }}
    >
      <AppIcon name="plus" size={18} color={colors.onDark} />
      <Text style={{ color: colors.onDark, fontWeight: "700" }}>{primary.label}</Text>
    </Pressable>
  );
}

function ModuleStackScreen({ moduleKey }: { moduleKey: ModuleKey }) {
  const { colors } = useTheme();
  const mod = MODULES[moduleKey];
  return (
    <View style={{ flex: 1 }}>
    <ModuleKeyContext.Provider value={moduleKey}>
    <ModuleStack.Navigator
      screenOptions={{
        headerStyle: { backgroundColor: mod.color },
        headerTintColor: colors.onDark,
        headerTitleStyle: { fontWeight: "800" },
        headerShadowVisible: false,
        headerBackVisible: false,
        contentStyle: { backgroundColor: colors.bg },
        // Sits on every screen so the state of the queue is never more than a
        // glance away — the moment it matters is mid-round, not on the way to
        // a settings page.
        headerRight: () => <SyncStatusChip tint={colors.onDark} />,
      }}
    >
      <ModuleStack.Screen
        name="Hub"
        listeners={{ focus: () => useSideNav.getState().setActive(moduleKey) }}
        options={{
          title: mod.title,
          headerTitle: headerTitleWithIconName(MODULE_ICON[moduleKey], mod.title),
          // Root-presented modules (Accounts/Inventory) otherwise get a native
          // back button on this first screen — hide it; the bar below is the
          // way out, and swipe/back still works.
          //
          // No hamburger here, and none anywhere now: this screen carries a
          // module bar with Menu on it, and Home and Reports have the Menu tab
          // in the bottom bar. One control for the sidebar, always within a
          // thumb's reach, rather than an icon in the far top-left corner.
          headerBackVisible: false,
          // The module's one create action, beside its title as the reference
          // has it — hidden when the user may not add, and absent for modules
          // with nothing obvious to create.
          headerRight: () => (
            <View style={{ flexDirection: "row", alignItems: "center", gap: 16 }}>
              <SyncStatusChip tint={colors.onDark} />
              <ModulePrimaryButton moduleKey={moduleKey} />
              <AlertBell />
            </View>
          ),
        }}
      >
        {(props) => <ModuleHubScreen {...props} moduleKey={moduleKey} />}
      </ModuleStack.Screen>
      <ModuleStack.Screen
        name="List"
        component={TabbedResourceListScreen}
        options={({ route, navigation }) => {
          const key = route.params.resourceKey;
          return {
            title: RESOURCES[key].title,
            headerTitle: headerTitleWithIcon(RESOURCES[key].icon, RESOURCES[key].title),
            // The chip travels with the add button rather than replacing it,
            // and stays when there is nothing to add — a register is exactly
            // where somebody wonders whether what they are reading is live.
            headerRight: () => (
              <View style={{ flexDirection: "row", alignItems: "center", gap: 16 }}>
                <SyncStatusChip tint={colors.onDark} />
                {isEditable(key) &&
                usePermissionsStore.getState().canResource(key, RESOURCES[key].module, "add") ? (
                  <Pressable
                    hitSlop={12}
                    onPress={() => openRecordForm(navigation, key, "create")}
                  >
                    <AppIcon name="plus" size={24} color={colors.onDark} />
                  </Pressable>
                ) : null}
              </View>
            ),
          };
        }}
      />
      <ModuleStack.Screen name="Detail" component={RecordDetailScreen} options={{ title: "" }} />
      <ModuleStack.Screen name="Form" component={FormScreen} />
      <ModuleStack.Screen name="BatchForm" component={BatchFormScreen} />
      <ModuleStack.Screen name="BirdSaleForm" component={BirdSaleFormScreen} />
      <ModuleStack.Screen name="BirdSalePhotos" component={BirdSalePhotosScreen} />
      <ModuleStack.Screen name="SendWhatsapp" component={SendWhatsappScreen} />
      <ModuleStack.Screen name="BirdSaleReceiptForm" component={BirdSaleReceiptFormScreen} />
      <ModuleStack.Screen name="RecordFiles" component={RecordFilesScreen} />
      <ModuleStack.Screen name="DailyEntryGrid" component={DailyEntryGridScreen} />
      <ModuleStack.Screen name="MedicineEntryForm" component={MedicineEntryFormScreen} />
      <ModuleStack.Screen name="MyAttendance" component={TabbedMyAttendanceScreen}
                          options={{ title: "My Attendance" }} />
      <ModuleStack.Screen name="MarkAttendance" component={TabbedMarkAttendanceScreen}
        options={{ title: "Mark Attendance" }} />
      <ModuleStack.Screen name="PettyExpenseList" component={TabbedPettyExpenseListScreen}
        options={{ title: "Petty Expenses" }} />
      <ModuleStack.Screen name="VoucherList" component={TabbedVoucherListScreen}
        options={{ title: "Journal Vouchers" }} />
      <ModuleStack.Screen name="VoucherDetail" component={VoucherDetailScreen}
        options={{ title: "Voucher" }} />
      <ModuleStack.Screen name="VoucherForm" component={VoucherFormScreen}
        options={{ title: "New Voucher" }} />
      <ModuleStack.Screen name="PettyExpenseForm" component={PettyExpenseFormScreen}
        options={{ title: "Add Petty Expense" }} />
      <ModuleStack.Screen name="TransferChargeList" component={TabbedTransferChargeListScreen}
        options={{ title: "Transfer Charges" }} />
      <ModuleStack.Screen name="TransferChargeForm" component={TransferChargeFormScreen}
        options={{ title: "Add Transfer Charge" }} />
      <ModuleStack.Screen name="FarmCaptureForm" component={FarmCaptureFormScreen} />
      <ModuleStack.Screen name="FarmCaptureFill" component={FarmCaptureFillScreen} />
      <ModuleStack.Screen name="FarmerFarmSetupRequestForm" component={FarmerFarmSetupRequestFormScreen} />
      <ModuleStack.Screen name="EggPurchaseForm" component={EggPurchaseFormScreen} />
      <ModuleStack.Screen name="GeneralPurchaseForm" component={GeneralPurchaseFormScreen} />
      <ModuleStack.Screen name="HatchSettingForm" component={HatchSettingFormScreen} />
      <ModuleStack.Screen name="SupervisorTripForm" component={SupervisorTripFormScreen} />
      <ModuleStack.Screen name="DocumentForm" component={DocumentFormScreen} />
      <ModuleStack.Screen name="SmsSend" component={SmsSendScreen} />
      <ModuleStack.Screen name="SmsTransaction" component={TabbedSmsTransactionScreen} />
      <ModuleStack.Screen name="Report" component={TabbedReportScreen} />
      <ModuleStack.Screen name="ReportWebView" component={ReportWebViewScreen}
        options={{ headerShown: false }} />
      <ModuleStack.Screen name="ManageAccess" component={TabbedManageAccessScreen} />
    </ModuleStack.Navigator>
    </ModuleKeyContext.Provider>
    {/* One bar for the whole module, so pushing a list or a form keeps it. */}
    <ModuleTabBar moduleKey={moduleKey} />
    </View>
  );
}

const BroilerStack = () => <ModuleStackScreen moduleKey="broiler" />;
const HatcheryStack = () => <ModuleStackScreen moduleKey="hatchery" />;
const SmsStack = () => <ModuleStackScreen moduleKey="sms" />;
const AccountStack = () => <ModuleStackScreen moduleKey="account" />;
const InventoryStack = () => <ModuleStackScreen moduleKey="inventory" />;
const SalesStack = () => <ModuleStackScreen moduleKey="sales" />;
const PurchaseStack = () => <ModuleStackScreen moduleKey="purchase" />;
const HrStack = () => <ModuleStackScreen moduleKey="hr" />;
const UserStack = () => <ModuleStackScreen moduleKey="user" />;
const ChangeRequestStack = () => <ModuleStackScreen moduleKey="change_requests" />;

/** Reports & Analytics: the index, and whichever report is opened from it. */
const ReportsStackNav = createNativeStackNavigator<ReportsStackParams>();
function ReportsStack() {
  const { colors } = useTheme();
  return (
    <ReportsStackNav.Navigator
      screenOptions={{
        headerStyle: { backgroundColor: colors.tint },
        headerTintColor: colors.onDark,
        headerTitleStyle: { fontWeight: "800" },
        headerShadowVisible: false,
        contentStyle: { backgroundColor: colors.bg },
      }}
    >
      <ReportsStackNav.Screen
        name="ReportsHub"
        component={ReportsHubScreen}
        options={{
          title: "Reports & Analytics",
          // No hamburger: the Menu tab in the bar below opens the same side
          // navigation, and two controls for one drawer taught nobody where it
          // lived.
          headerRight: () => <SyncStatusChip tint={colors.onDark} />,
        }}
      />
      <ReportsStackNav.Screen
        name="Report"
        component={ReportScreen}
        options={({ route }) => ({ title: (route.params as any)?.title ?? "Report" })}
      />
      <ReportsStackNav.Screen
        name="ReportWebView"
        component={ReportWebViewScreen}
        options={{ headerShown: false }}
      />
    </ReportsStackNav.Navigator>
  );
}

function AppTabs() {
  const { colors } = useTheme();
  const canModule = usePermissionsStore((s) => s.canModule);
  const permsLoaded = usePermissionsStore((s) => s.loaded);
  const show = (m: string) => !permsLoaded || canModule(m);
  return (
    <Tab.Navigator
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.tint,
        tabBarInactiveTintColor: colors.textMuted,
        tabBarStyle: {
          backgroundColor: colors.surface,
          borderTopColor: colors.border,
          ...shadow(1),
        },
        tabBarLabelStyle: { fontSize: 11, fontWeight: "600" },
      }}
    >
      <Tab.Screen name="Home" component={HomeScreen} options={{ tabBarIcon: tabIcon("🏠") }} />
      {show("broiler") && (
        <Tab.Screen name="Broiler" component={BroilerStack} options={{ tabBarIcon: tabIcon("🐔"), tabBarStyle: { display: "none" } }} />
      )}
      {show("hatchery") && (
        <Tab.Screen name="Hatchery" component={HatcheryStack} options={{ tabBarIcon: tabIcon("🥚"), tabBarStyle: { display: "none" } }} />
      )}
      {/* Inventory rather than SMS: feed and medicine stock is what a
          supervisor opens between farm visits, and SMS is reached from the
          module list like every other occasional screen. */}
      {show("inventory") && (
        <Tab.Screen name="Inventory" component={InventoryStack} options={{ tabBarIcon: tabIcon("📦"), tabBarStyle: { display: "none" } }} />
      )}
      {/* Not a screen: pressing it opens the side navigation. Profile used to
          sit here and did the same job as the avatar in the Home header, so
          the tab is spent on the one thing that had no home of its own — the
          module list, which until now needed a hamburger in the header to
          reach. Profile moved to the Root stack, where the avatar opens it. */}
      <Tab.Screen
        name="Menu"
        component={MenuTabPlaceholder}
        // "menu", not "☰": the emoji is not in the map and would have rendered
        // as the neutral fallback ring — see the iconFor tests.
        options={{ tabBarIcon: tabIcon("menu") }}
        listeners={{
          tabPress: (e) => {
            e.preventDefault();
            useSideNav.getState().openNav();
          },
        }}
      />
    </Tab.Navigator>
  );
}

/**
 * Never rendered — `tabPress` is prevented above, so the navigator never
 * switches to this route. It exists because a Tab.Screen must name a
 * component, and it paints the app background rather than returning null so
 * that a deep link aimed here shows a page rather than a white flash.
 */
function MenuTabPlaceholder() {
  const { colors } = useTheme();
  return <View style={{ flex: 1, backgroundColor: colors.bg }} />;
}

export function RootNavigator() {
  const status = useAuthStore((s) => s.status);
  const { scheme, colors } = useTheme();

  if (status === "loading") return <Loading label="Starting…" />;

  // Theme the container so screen backgrounds (and transition flashes) match
  // the active palette instead of React Navigation's default white.
  const navTheme =
    scheme === "dark"
      ? { ...DarkTheme, colors: { ...DarkTheme.colors, background: colors.bg, card: colors.surface, border: colors.border, primary: colors.tint, text: colors.text } }
      : { ...DefaultTheme, colors: { ...DefaultTheme.colors, background: colors.bg, card: colors.surface, border: colors.border, primary: colors.tint, text: colors.text } };

  return (
    <NavigationContainer theme={navTheme}>
      <Root.Navigator screenOptions={{ headerShown: false }}>
        {status === "signedIn" ? (
          <>
            <Root.Screen name="App" component={AppTabs} />
            {/* Modules reached from Home tiles (not bottom tabs) — presented as cards. */}
            <Root.Screen name="AccountModule" component={AccountStack} />
            <Root.Screen name="InventoryModule" component={InventoryStack} />
            {/* SMS lost its bottom tab to Inventory, so it needs a route of
                its own for the sidebar to open. */}
            <Root.Screen name="SmsModule" component={SmsStack} />
            <Root.Screen name="SalesModule" component={SalesStack} />
            <Root.Screen name="PurchaseModule" component={PurchaseStack} />
            <Root.Screen name="HrModule" component={HrStack} />
            <Root.Screen name="UserModule" component={UserStack} />
            <Root.Screen name="ChangeRequestModule" component={ChangeRequestStack} />
            {/* Layer: its own stack, drawn from the server's description (src/layer). */}
            <Root.Screen name="LayerModule" component={LayerStack} />
            <Root.Screen name="ReportsModule" component={ReportsStack} />
            {/* Not a module: what this phone has saved that the ERP has not
                seen yet. Reachable from the sidebar whatever screen is open,
                because the moment it is wanted is when a round has just been
                filled out of range. */}
            {/* Alerts, reachable from wherever the bell is tapped — Home is a
                tab and the module hubs are their own stacks. */}
            {/* Map & Route: today's round, and the buttons pressed at each
                farm on it. Reached from the Broiler hub and the reports list. */}
            <Root.Screen
              name="FarmRoute"
              component={FarmRouteScreen}
              options={{
                headerShown: true,
                title: "Map & Route",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              }}
            />
            <Root.Screen
              name="Notifications"
              component={NotificationsScreen}
              options={{
                headerShown: true,
                title: "Alerts & Notifications",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              }}
            />
            {/* Reached from the avatar in the Home header. A Root screen, not
                a tab: it was a tab doing the same job as that avatar, and one
                way in is enough. */}
            <Root.Screen
              name="Profile"
              component={ProfileScreen}
              options={{
                headerShown: true,
                title: "Profile",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              }}
            />
            <Root.Screen
              name="SyncCenter"
              component={SyncCenterScreen}
              options={{
                headerShown: true,
                title: "Sync Center",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              }}
            />
          </>
        ) : (
          <Root.Screen name="Login" component={LoginScreen} />
        )}
      </Root.Navigator>
      {/* Rendered inside the container so it can navigate, and outside the
          navigator so it floats over whatever screen is showing. */}
      {status === "signedIn" ? <SideNav /> : null}
    </NavigationContainer>
  );
}
