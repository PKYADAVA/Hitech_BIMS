import { createBottomTabNavigator } from "@react-navigation/bottom-tabs";
import { DarkTheme, DefaultTheme, NavigationContainer } from "@react-navigation/native";
import { createNativeStackNavigator } from "@react-navigation/native-stack";
import React from "react";
import { Platform, Pressable, Text, useWindowDimensions, View } from "react-native";

import { AlertBell } from "@/components/AlertBell";
import { AppIcon } from "@/components/AppIcon";
import { SideNav } from "@/components/SideNav";
import { PushTapHandler } from "@/navigation/PushTapHandler";
import { useSideNav } from "@/store/sideNavStore";
import { Loading } from "@/components/ui";
import { MODULES, ModuleKey, RESOURCES } from "@/config/catalog";
import { isEditable } from "@/config/forms";
import { ModuleTabBar } from "@/components/ModuleTabBar";
import { MODULE_ICON } from "@/config/modulePrimary";
import { openRecordForm } from "@/navigation/openForm";
import { BatchFormScreen } from "@/screens/BatchFormScreen";
import { RearingChargesFormScreen } from "@/screens/RearingChargesFormScreen";
import { BirdSaleFormScreen } from "@/screens/BirdSaleFormScreen";
import { BirdSalePhotosScreen } from "@/screens/BirdSalePhotosScreen";
import { LiftingCompletedScreen } from "@/screens/lifting/LiftingCompletedScreen";
import { LiftingDashboardScreen } from "@/screens/lifting/LiftingDashboardScreen";
import { LiftingRegisterScreen } from "@/screens/lifting/LiftingRegisterScreen";
import { LiftingWizardScreen } from "@/screens/lifting/LiftingWizardScreen";
import { SendWhatsappScreen } from "@/screens/SendWhatsappScreen";
import { ModuleKeyContext, withSectionTabs } from "@/components/SectionTabs";
import { BirdSaleReceiptFormScreen } from "@/screens/BirdSaleReceiptFormScreen";
import { RecordFilesScreen } from "@/screens/RecordFilesScreen";
import { TransactionHistoryScreen } from "@/screens/TransactionHistoryScreen";
import { DailyEntryGridScreen } from "@/screens/DailyEntryGridScreen";
import { DocumentFormScreen } from "@/screens/DocumentFormScreen";
import { FarmCaptureFillScreen } from "@/screens/FarmCaptureFillScreen";
import { FarmCaptureFormScreen } from "@/screens/FarmCaptureFormScreen";
import { ChickSaleFormScreen } from "@/screens/ChickSaleFormScreen";
import { DocumentPrintScreen } from "@/screens/DocumentPrintScreen";
import { DeliveryChallanFormScreen } from "@/screens/DeliveryChallanFormScreen";
import { SalesInvoiceFormScreen } from "@/screens/SalesInvoiceFormScreen";
import { ChickReceiptFormScreen, SalesReceiptFormScreen } from "@/screens/ReceiptFormScreen";
import { EmployeeAdvanceFormScreen } from "@/screens/EmployeeAdvanceFormScreen";
import { EmployeePaymentFormScreen, SupplierPaymentFormScreen } from "@/screens/SupplierPaymentFormScreen";
import {
  CreditNoteFormScreen, CustomerCreditNoteFormScreen, CustomerDebitNoteFormScreen, DebitNoteFormScreen,
} from "@/screens/CustomerNoteFormScreen";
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
import { PunchGateScreen } from "@/screens/PunchGateScreen";
import { usePunchGate } from "@/attendance/usePunchGate";
import { MedicineEntryFormScreen } from "@/screens/MedicineEntryFormScreen";
import { ModuleHubScreen } from "@/screens/ModuleHubScreen";
import { ProfileScreen } from "@/screens/ProfileScreen";
import { RecordDetailScreen } from "@/screens/RecordDetailScreen";
import { ManageAccessScreen } from "@/screens/ManageAccessScreen";
import { MyDevicesScreen } from "@/screens/MyDevicesScreen";
import { SecurityDeviceScreen } from "@/screens/SecurityDeviceScreen";
import { SecurityDevicesScreen } from "@/screens/SecurityDevicesScreen";
import { SecurityPolicyScreen } from "@/screens/SecurityPolicyScreen";
import { SecurityRulesScreen } from "@/screens/SecurityRulesScreen";
import { FarmFinderScreen } from "@/screens/FarmFinderScreen";
import { FarmPlannerScreen } from "@/screens/FarmPlannerScreen";
import { FarmRouteScreen } from "@/screens/FarmRouteScreen";
import { RouteHistoryScreen } from "@/screens/RouteHistoryScreen";
import { RouteReportsScreen } from "@/screens/RouteReportsScreen";
import { VisitAnalyticsScreen } from "@/screens/VisitAnalyticsScreen";
import { NotificationsScreen } from "@/screens/NotificationsScreen";
import { ReportScreen } from "@/screens/ReportScreen";
import { ReportWebViewScreen } from "@/screens/ReportWebViewScreen";
import { SyncStatusChip, syncIsQuiet } from "@/components/SyncStatusChip";
import { useSyncSummary } from "@/offline/useSync";
import { HomeTabBar } from "@/components/HomeTabBar";
import { SUB_MENU_SCREENS } from "@/navigation/subMenu";
import { LayerStack } from "@/layer/LayerStack";
import { GlobalSearchButton, GlobalSearchPill } from "@/components/GlobalSearch";
import { HeaderEnd, searchBack } from "@/components/headerBack";
import { SearchScreen } from "@/screens/SearchScreen";
import { SyncCenterScreen } from "@/screens/SyncCenterScreen";
import { ResourceListScreen } from "@/screens/ResourceListScreen";
import { SmsHistoryScreen } from "@/screens/SmsHistoryScreen";
import { SmsSendScreen } from "@/screens/SmsSendScreen";
import { SmsSettingsScreen } from "@/screens/SmsSettingsScreen";
import { SmsTemplateFormScreen } from "@/screens/SmsTemplateFormScreen";
import { SmsTransactionScreen } from "@/screens/SmsTransactionScreen";
import { SupervisorTripFormScreen } from "@/screens/SupervisorTripFormScreen";
import { WhatsappConversationsScreen } from "@/screens/WhatsappConversationsScreen";
import { WhatsappHistoryScreen } from "@/screens/WhatsappHistoryScreen";
import { WhatsappSettingsScreen } from "@/screens/WhatsappSettingsScreen";
import { WhatsappTemplateFormScreen } from "@/screens/WhatsappTemplateFormScreen";
import { WhatsappTemplateSendScreen } from "@/screens/WhatsappTemplateSendScreen";
import { WhatsappThreadScreen } from "@/screens/WhatsappThreadScreen";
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

/**
 * A list's title, kept clear of the status, search and close buttons beside it: a long name is set
 * a little smaller, then cut short.
 */
function ListTitle({ icon, title }: { icon: string; title: string }) {
  const { width } = useWindowDimensions();
  const badge = !syncIsQuiet(useSyncSummary());
  return (
    <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
      <AppIcon emoji={icon} size={19} color={colors.onDark} />
      <Text numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.8}
            style={{ color: colors.onDark, fontSize: 17, fontWeight: "800", maxWidth: width - 184 - (badge ? 48 : 0) }}>
        {title}
      </Text>
    </View>
  );
}

function headerTitleWithIcon(icon: string, title: string) {
  return () => <ListTitle icon={icon} title={title} />;
}

// The screens a hub tile opens carry their section's other tabs under the header.
const TabbedResourceListScreen = withSectionTabs(ResourceListScreen);
const TabbedReportScreen = withSectionTabs(ReportScreen);
const TabbedMyAttendanceScreen = withSectionTabs(MyAttendanceScreen);
const TabbedMarkAttendanceScreen = withSectionTabs(MarkAttendanceScreen);
const TabbedPettyExpenseListScreen = withSectionTabs(PettyExpenseListScreen);
const TabbedVoucherListScreen = withSectionTabs(VoucherListScreen);
const TabbedFarmPlannerScreen = withSectionTabs(FarmPlannerScreen);
const TabbedFarmFinderScreen = withSectionTabs(FarmFinderScreen);
const TabbedRouteHistoryScreen = withSectionTabs(RouteHistoryScreen);
const TabbedRouteReportsScreen = withSectionTabs(RouteReportsScreen);
const TabbedVisitAnalyticsScreen = withSectionTabs(VisitAnalyticsScreen);
const TabbedTransferChargeListScreen = withSectionTabs(TransferChargeListScreen);
const TabbedLiftingDashboardScreen = withSectionTabs(LiftingDashboardScreen);
const TabbedLiftingRegisterScreen = withSectionTabs(LiftingRegisterScreen);
const TabbedSmsTransactionScreen = withSectionTabs(SmsTransactionScreen);
const TabbedSmsHistoryScreen = withSectionTabs(SmsHistoryScreen);
const TabbedSmsSettingsScreen = withSectionTabs(SmsSettingsScreen);
const TabbedWhatsappHistoryScreen = withSectionTabs(WhatsappHistoryScreen);
const TabbedWhatsappSettingsScreen = withSectionTabs(WhatsappSettingsScreen);
const TabbedWhatsappConversationsScreen = withSectionTabs(WhatsappConversationsScreen);
const TabbedManageAccessScreen = withSectionTabs(ManageAccessScreen);
const TabbedSecurityDevicesScreen = withSectionTabs(SecurityDevicesScreen);
const TabbedSecurityRulesScreen = withSectionTabs(SecurityRulesScreen);
const TabbedSecurityPolicyScreen = withSectionTabs(SecurityPolicyScreen);


/**
 * One native stack per module (Hub → List → Detail), branded in the module
 * color, with an icon-led header. Used both by bottom-tab modules and by the
 * Root-presented ones (Accounts, Inventory), which return via the swipe/back
 * gesture rather than a header button.
 */
function ModuleStackScreen({ moduleKey }: { moduleKey: ModuleKey }) {
  const { colors } = useTheme();
  const mod = MODULES[moduleKey];
  return (
    <View style={{ flex: 1 }}>
    <ModuleKeyContext.Provider value={moduleKey}>
    <ModuleStack.Navigator
      screenOptions={({ route, navigation }) => ({
        ...searchBack(route, navigation, colors.onDark),
        headerStyle: { backgroundColor: mod.color },
        headerTintColor: colors.onDark,
        headerTitleStyle: { fontWeight: "800" },
        headerShadowVisible: false,
        contentStyle: { backgroundColor: colors.bg },
        // Sits on every screen so the state of the queue is never more than a
        // glance away — the moment it matters is mid-round, not on the way to
        // a settings page.
        headerRight: ({ tintColor }) => (
          <HeaderEnd navigation={navigation} tint={tintColor}>
            {/* Quiet when all is well, so the title keeps the room. */}
            <SyncStatusChip tint={colors.onDark} compact />
            {SUB_MENU_SCREENS.includes(route.name)
              ? <GlobalSearchButton navigation={navigation} tint={colors.onDark} /> : null}
          </HeaderEnd>
        ),
      })}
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
          // module bar with Menu on it, and Home has the Menu tab
          // in the bottom bar. One control for the sidebar, always within a
          // thumb's reach, rather than an icon in the far top-left corner.
          headerBackVisible: false,
          headerRight: () => (
            <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
              <GlobalSearchPill title={mod.title} />
              <SyncStatusChip tint={colors.onDark} />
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
        // No add button up here: the list has its own at the bottom, in reach.
        options={({ route }) => {
          const key = route.params.resourceKey;
          return {
            title: RESOURCES[key].title,
            headerTitle: headerTitleWithIcon(RESOURCES[key].icon, RESOURCES[key].title),
          };
        }}
      />
      <ModuleStack.Screen name="Detail" component={RecordDetailScreen} options={{ title: "" }} />
      <ModuleStack.Screen name="Form" component={FormScreen} />
      <ModuleStack.Screen name="BatchForm" component={BatchFormScreen} />
      <ModuleStack.Screen name="RearingChargesForm" component={RearingChargesFormScreen} />
      <ModuleStack.Screen name="BirdSaleForm" component={BirdSaleFormScreen} />
      <ModuleStack.Screen name="BirdSalePhotos" component={BirdSalePhotosScreen} />
      <ModuleStack.Screen name="LiftingDashboard" component={TabbedLiftingDashboardScreen}
        options={{ title: "Ready Bird Lifting" }} />
      <ModuleStack.Screen name="LiftingRegister" component={TabbedLiftingRegisterScreen}
        options={{ title: "Lifting Register" }} />
      <ModuleStack.Screen name="LiftingWizard" component={LiftingWizardScreen} options={{ title: "New Lifting" }} />
      <ModuleStack.Screen name="LiftingCompleted" component={LiftingCompletedScreen}
        options={{ title: "Lifting Completed", headerBackVisible: false }} />
      <ModuleStack.Screen name="SendWhatsapp" component={SendWhatsappScreen} />
      <ModuleStack.Screen name="BirdSaleReceiptForm" component={BirdSaleReceiptFormScreen} />
      <ModuleStack.Screen name="RecordFiles" component={RecordFilesScreen} />
      <ModuleStack.Screen name="TransactionHistory" component={TransactionHistoryScreen} />
      <ModuleStack.Screen name="DailyEntryGrid" component={DailyEntryGridScreen} />
      <ModuleStack.Screen name="MedicineEntryForm" component={MedicineEntryFormScreen} />
      <ModuleStack.Screen name="MyAttendance" component={TabbedMyAttendanceScreen}
                          options={{ title: "My Attendance" }} />
      <ModuleStack.Screen name="MarkAttendance" component={TabbedMarkAttendanceScreen}
        options={{ title: "Mark Attendance" }} />
      <ModuleStack.Screen name="PettyExpenseList" component={TabbedPettyExpenseListScreen}
        options={{ title: "Petty Expenses" }} />
      <ModuleStack.Screen name="FarmPlanner" component={TabbedFarmPlannerScreen}
        options={{ title: "Map & Route Planner" }} />
      <ModuleStack.Screen name="FarmFinder" component={TabbedFarmFinderScreen}
        options={{ title: "Farm Distance Finder" }} />
      <ModuleStack.Screen name="RouteHistory" component={TabbedRouteHistoryScreen}
        options={{ title: "Route History" }} />
      <ModuleStack.Screen name="RouteReports" component={TabbedRouteReportsScreen}
        options={{ title: "Route & Visit Reports" }} />
      <ModuleStack.Screen name="VisitAnalytics" component={TabbedVisitAnalyticsScreen}
        options={{ title: "Visit Analytics" }} />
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
      <ModuleStack.Screen name="DeliveryChallanForm" component={DeliveryChallanFormScreen} />
      <ModuleStack.Screen name="SalesInvoiceForm" component={SalesInvoiceFormScreen} />
      <ModuleStack.Screen name="SalesReceiptForm" component={SalesReceiptFormScreen} />
      <ModuleStack.Screen name="ChickReceiptForm" component={ChickReceiptFormScreen} />
      <ModuleStack.Screen name="CustomerDebitNoteForm" component={CustomerDebitNoteFormScreen} />
      <ModuleStack.Screen name="CustomerCreditNoteForm" component={CustomerCreditNoteFormScreen} />
      <ModuleStack.Screen name="DebitNoteForm" component={DebitNoteFormScreen} />
      <ModuleStack.Screen name="CreditNoteForm" component={CreditNoteFormScreen} />
      <ModuleStack.Screen name="SupplierPaymentForm" component={SupplierPaymentFormScreen} />
      <ModuleStack.Screen name="EmployeePaymentForm" component={EmployeePaymentFormScreen} />
      <ModuleStack.Screen name="EmployeeAdvanceForm" component={EmployeeAdvanceFormScreen} />
      <ModuleStack.Screen name="ChickSaleForm" component={ChickSaleFormScreen} />
      <ModuleStack.Screen name="DocumentPrint" component={DocumentPrintScreen} />
      <ModuleStack.Screen name="GeneralPurchaseForm" component={GeneralPurchaseFormScreen} />
      <ModuleStack.Screen name="HatchSettingForm" component={HatchSettingFormScreen} />
      <ModuleStack.Screen name="SupervisorTripForm" component={SupervisorTripFormScreen} />
      <ModuleStack.Screen name="DocumentForm" component={DocumentFormScreen} />
      <ModuleStack.Screen name="SmsSend" component={SmsSendScreen} />
      <ModuleStack.Screen name="SmsTransaction" component={TabbedSmsTransactionScreen} />
      <ModuleStack.Screen name="SmsHistory" component={TabbedSmsHistoryScreen} />
      <ModuleStack.Screen name="SmsSettings" component={TabbedSmsSettingsScreen} />
      <ModuleStack.Screen name="SmsTemplateForm" component={SmsTemplateFormScreen} />
      <ModuleStack.Screen name="WhatsappHistory" component={TabbedWhatsappHistoryScreen} />
      <ModuleStack.Screen name="WhatsappSettings" component={TabbedWhatsappSettingsScreen} />
      <ModuleStack.Screen name="WhatsappConversations" component={TabbedWhatsappConversationsScreen} />
      <ModuleStack.Screen name="WhatsappThread" component={WhatsappThreadScreen} />
      <ModuleStack.Screen name="WhatsappTemplateForm" component={WhatsappTemplateFormScreen} />
      <ModuleStack.Screen name="WhatsappTemplateSend" component={WhatsappTemplateSendScreen} />
      <ModuleStack.Screen name="Report" component={TabbedReportScreen} />
      <ModuleStack.Screen name="ReportWebView" component={ReportWebViewScreen}
        options={{ headerShown: false }} />
      <ModuleStack.Screen name="ManageAccess" component={TabbedManageAccessScreen} />
      <ModuleStack.Screen name="SecurityDevices" component={TabbedSecurityDevicesScreen} />
      <ModuleStack.Screen name="SecurityDevice" component={SecurityDeviceScreen} />
      <ModuleStack.Screen name="SecurityRules" component={TabbedSecurityRulesScreen} />
      <ModuleStack.Screen name="SecurityPolicy" component={TabbedSecurityPolicyScreen} />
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

function AppTabs() {
  const { colors } = useTheme();
  const canModule = usePermissionsStore((s) => s.canModule);
  const permsLoaded = usePermissionsStore((s) => s.loaded);
  const show = (m: string) => !permsLoaded || canModule(m);
  return (
    <Tab.Navigator
      // Home has its own bar. The other tabs are modules, which draw theirs under their own stack.
      tabBar={({ state, navigation }) =>
        state.routes[state.index].name === "Home" ? <HomeTabBar navigation={navigation} /> : null}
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
    </Tab.Navigator>
  );
}

export function RootNavigator() {
  const status = useAuthStore((s) => s.status);
  const { scheme, colors } = useTheme();
  const gated = usePunchGate(status === "signedIn");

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
        {status === "signedIn" && gated ? (
          <Root.Screen
            name="PunchGate"
            component={PunchGateScreen}
            options={{
              headerShown: true,
              title: "Punch In",
              headerStyle: { backgroundColor: colors.tint },
              headerTintColor: colors.onDark,
              headerTitleStyle: { fontWeight: "800" },
              headerShadowVisible: false,
            }}
          />
        ) : status === "signedIn" ? (
          <>
            <Root.Screen name="App" component={AppTabs} />
            <Root.Screen name="Search" component={SearchScreen} />
            {/* Modules reached from Home tiles (not bottom tabs) — presented as cards. */}
            {/* Broiler and Hatchery are bottom tabs too; these present them over the search, so
                Back returns to its results. */}
            <Root.Screen name="BroilerModule" component={BroilerStack} />
            <Root.Screen name="HatcheryModule" component={HatcheryStack} />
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
              options={({ navigation }) => ({
                headerRight: () => <HeaderEnd navigation={navigation} />,
                headerShown: true,
                title: "Map & Route",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              })}
            />
            <Root.Screen
              name="Notifications"
              component={NotificationsScreen}
              options={({ navigation }) => ({
                headerRight: () => <HeaderEnd navigation={navigation} />,
                headerShown: true,
                title: "Alerts & Notifications",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              })}
            />
            {/* Reached from the avatar in the Home header. A Root screen, not
                a tab: it was a tab doing the same job as that avatar, and one
                way in is enough. */}
            <Root.Screen
              name="Profile"
              component={ProfileScreen}
              options={({ navigation }) => ({
                headerRight: () => <HeaderEnd navigation={navigation} />,
                headerShown: true,
                title: "Profile",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              })}
            />
            <Root.Screen
              name="MyDevices"
              component={MyDevicesScreen}
              options={({ navigation }) => ({
                headerRight: () => <HeaderEnd navigation={navigation} />,
                headerShown: true,
                title: "My Devices",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              })}
            />
            <Root.Screen
              name="SyncCenter"
              component={SyncCenterScreen}
              options={({ navigation }) => ({
                headerRight: () => <HeaderEnd navigation={navigation} />,
                headerShown: true,
                title: "Sync Center",
                headerStyle: { backgroundColor: colors.tint },
                headerTintColor: colors.onDark,
                headerTitleStyle: { fontWeight: "800" },
                headerShadowVisible: false,
              })}
            />
          </>
        ) : (
          <Root.Screen name="Login" component={LoginScreen} />
        )}
      </Root.Navigator>
      {/* Rendered inside the container so it can navigate, and outside the
          navigator so it floats over whatever screen is showing. */}
      {status === "signedIn" && !gated ? <SideNav /> : null}
      {status === "signedIn" && !gated && Platform.OS !== "web" ? <PushTapHandler /> : null}
    </NavigationContainer>
  );
}
