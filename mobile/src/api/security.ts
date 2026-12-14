/** Security & Access: the same addresses the website's three tabs use (/api/security/). */
import { http } from "./client";
import { Envelope } from "./types";

export interface SecurityMe {
  permissions: string[];
  is_admin: boolean;
}

export interface Page<T> {
  rows: T[];
  total: number;
  page: number;
  pages: number;
}

export interface Summary {
  active_sessions: number;
  registered_users: number;
  registered_devices: number;
  untrusted_devices: number;
  locked_users: number;
  pending_approvals: number;
}

export interface DeviceRow {
  id: number;
  user_id: number;
  username: string;
  employee: string;
  device_name: string;
  device_model: string;
  platform: "web" | "android" | "ios";
  os_version: string;
  app_version: string;
  status: "pending" | "approved" | "rejected" | "blocked" | "revoked";
  status_label: string;
  is_trusted: boolean;
  locked: boolean;
  active_sessions: number;
  push: boolean;
  /** The device this request came from. */
  current: boolean;
  registered_at: string;
  last_seen_at: string;
}

export interface SessionRow {
  id: number;
  user_id: number;
  username: string;
  employee: string;
  device_id: number | null;
  device_name: string;
  device_model: string;
  os: string;
  client: string;
  app_version: string;
  login_at: string;
  last_activity_at: string;
  ip_address: string;
  location: string;
  trust: string;
  device_status: DeviceRow["status"] | "";
  is_trusted: boolean;
  status: "active" | "expired" | "revoked" | "logged_out";
  status_label: string;
  reason: string;
  current: boolean;
}

export interface HistoryRow {
  id: number;
  time: string;
  username: string;
  event: string;
  login_type: string;
  ip_address: string;
  details: string;
}

export interface AuditRow {
  id: number;
  time: string;
  action: string;
  by: string;
  user: string;
  old: string;
  new: string;
  ip_address: string;
}

export interface DeviceDetail extends DeviceRow {
  sessions: SessionRow[];
  history?: HistoryRow[];
}

export interface RuleRow {
  user_id: number;
  username: string;
  employee: string;
  has_rule: boolean;
  lock_to_one_phone: boolean;
  locked_device_id: number | null;
  locked_device: string;
  app_only: boolean;
  web_only: boolean;
  max_devices: number | null;
  default_max_devices: number;
  require_approval: boolean;
  is_enabled: boolean;
  phones: { id: number; name: string }[];
  protected: boolean;
}

export type RuleChange = Partial<Pick<RuleRow,
  "lock_to_one_phone" | "app_only" | "web_only" | "require_approval" | "is_enabled" | "max_devices">>
  & { locked_device_id?: number; release?: boolean };

export interface PolicySetting {
  key: string;
  kind: "bool" | "int" | "str";
  label: string;
  help: string;
}

export interface PolicyData {
  values: Record<string, boolean | number | string>;
  settings: PolicySetting[];
}

export interface RoleGrants {
  id: number;
  name: string;
  codes: string[];
  suggested: string[];
}

export interface RolePermissions {
  permissions: { code: string; label: string }[];
  roles: RoleGrants[];
}

export type DeviceAction = "approve" | "reject" | "block" | "revoke" | "trust" | "untrust";

const get = async <T>(path: string, params?: Record<string, unknown>) =>
  (await http.get<Envelope<T>>(`/security/${path}`, { params })).data.data;
const post = async <T>(path: string, body: unknown = {}) =>
  (await http.post<Envelope<T>>(`/security/${path}`, body)).data.data;

export const fetchSecurityMe = () => get<SecurityMe>("me");
export const fetchSummary = () => get<Summary>("summary");
export const fetchSessions = (params: Record<string, unknown>) => get<Page<SessionRow>>("sessions", params);
export const fetchDevices = (params: Record<string, unknown>) => get<Page<DeviceRow>>("devices", params);
export const fetchDevice = (id: number) => get<DeviceDetail>(`devices/${id}`);
export const fetchLoginHistory = (params: Record<string, unknown>) => get<Page<HistoryRow>>("login-history", params);
export const fetchAuditLog = (params: Record<string, unknown>) => get<Page<AuditRow>>("audit-logs", params);
/** The open list as CSV text, with the same search and filters. */
export const fetchExport = async (
  list: "sessions" | "devices" | "login-history" | "audit-logs", params: Record<string, unknown>,
) => (await http.get<string>(`/security/${list}/export`, { params, responseType: "text" })).data;
export const fetchMine = () => get<{ devices: DeviceRow[]; sessions: SessionRow[] }>("mine");

export const deviceAction = (action: DeviceAction, deviceId: number, reason = "") =>
  post<DeviceRow>(`devices/${action === "untrust" ? "trust" : action}`,
    { device_id: deviceId, reason, trusted: action === "trust" });
export const signOutSessions = (ids: number[]) =>
  post<{ revoked: number }>("sessions/revoke", { session_ids: ids });
/** Everyone's sessions, or one user's, except the one asking. */
export const signOutAll = (userId?: number) =>
  post<{ revoked: number }>("sessions/revoke-all", userId ? { user_id: userId } : {});

export const fetchRules = (params: Record<string, unknown>) => get<Page<RuleRow>>("signin-rules", params);
export const saveRule = async (userId: number, change: RuleChange) =>
  (await http.put<Envelope<RuleRow>>(`/security/signin-rules/${userId}`, change)).data.data;
export const resetRule = async (userId: number) =>
  (await http.delete<Envelope<RuleRow>>(`/security/signin-rules/${userId}`)).data.data;

export const fetchPolicy = () => get<PolicyData>("policies");
export const savePolicy = async (values: PolicyData["values"]) =>
  (await http.put<Envelope<PolicyData>>("/security/policies", { values })).data.data;
export const resetPolicy = () => post<PolicyData>("policies/reset");

export const fetchRolePermissions = () => get<RolePermissions>("role-permissions");
export const saveRolePermissions = async (groupId: number, codes: string[]) =>
  (await http.put<Envelope<{ roles: RoleGrants[] }>>("/security/role-permissions", { group_id: groupId, codes }))
    .data.data;
