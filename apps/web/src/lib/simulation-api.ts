/**
 * Simulation API client — typed wrappers for the /api/v1/labs/simulations/ endpoints.
 */

import { apiFetch, apiPostText, apiStream } from "./api";
import type { CloudConfig, DeviceSavedState, HostIpv6Settings } from "./deviceTypes";

// ── Types ─────────────────────────────────────────────────────────────────────

export interface TopologyNode {
  id: string;
  model: "host" | "switch" | "router";
  hostname?: string;
  catalogId?: string;
  interfaces: {
    name: string;
    mac_seed?: number;
    ip?: string;
    gateway?: string;
    dns?: string;
  }[];
  /** What the device kept from the last run (see DeviceSavedState). */
  config?: DeviceSavedState;
  /** A hub's port count (4, 8 or 16). */
  ports?: number;
  /** A PC that used DHCP asks for an address again at start. */
  dhcp?: boolean;
}

export interface TopologyLink {
  id: string;
  device_a: string;
  interface_a: string;
  device_b: string;
  interface_b: string;
}

export interface TopologyDocument {
  nodes: TopologyNode[];
  links: TopologyLink[];
}

export interface SimulationSession {
  id: string;
  seed: number;
  clock: number;
  device_count: number;
  link_count: number;
  /** Saved configuration lines that did not load, by device id. */
  config_errors?: Record<string, string[]>;
}

export interface TraceEvent {
  type: string;
  time: number;
  seq: number;
  device_id?: string;
  switch_id?: string;
  src_device_id?: string;
  dst_device_id?: string;
  interface_name?: string;
  reason?: string;
  mac_address?: string;
  ip_address?: string;
  vlan?: number;
  message_type?: string;
  operation?: string;
  sender_ip?: string;
  target_ip?: string;
  icmp_type?: string;
  sequence?: number;
  limit?: number;
  /** The device's hostname (the trace feed adds it). */
  hostname?: string;
  /** Frame events: what the frame carries (ARP, ICMP, DHCP, DNS, Syslog, CDP, STP, ...). */
  protocol?: string;
  /** Frame events: one line, as a packet capture shows it. */
  summary?: string;
  /** Frame events: source and destination (IP addresses, or MACs for non-IP frames). */
  src?: string;
  dst?: string;
  /** Frame events: the size of the real frame in bytes. */
  length?: number;
  /** Frame events: the lab time in seconds when the frame was sent or dropped. */
  lab_time?: number;
  /** Frame events: Wireshark field names and their values, for display filters. */
  fields?: Record<string, (string | number)[]>;
}

/** One decoded field of a captured packet ("Time to Live: 64"). */
export interface CaptureField {
  label: string;
  value: string;
  /** The Wireshark field name (ip.ttl), when it can be filtered on. */
  field?: string;
  /** The value as a display filter compares it. */
  filter?: string;
  children?: CaptureField[];
}

/** One protocol layer of a captured packet (Ethernet II, Internet Protocol Version 4, ...). */
export interface CaptureLayer {
  title: string;
  field: string;
  fields: CaptureField[];
}

export interface CapturedPacket {
  seq: number;
  layers: CaptureLayer[];
  /** Device and port the frame was captured at ("SW1 Fa0/1"). */
  where: string;
  /** Why the frame was dropped, for a drop. */
  dropped?: string;
}

/** One frame of the trace decoded layer by layer. */
export async function getCapturedPacket(sessionId: string, seq: number): Promise<CapturedPacket> {
  return apiFetch<CapturedPacket>(`/labs/simulations/${sessionId}/capture/${seq}/`);
}

/** The most packets one text export holds. */
export const MAX_CAPTURE_EXPORT = 2000;

/** Packets as plain text with their decoded layers (Wireshark's "Export Packet Dissections"). */
export async function exportCapture(sessionId: string, title: string,
                                    packets: { seq: number; no: number; time: number }[]): Promise<string> {
  return apiPostText(`/labs/simulations/${sessionId}/capture/export/`, { title, packets });
}

/** New events since a point in the trace (see getTraceSince). */
export interface TraceFeed {
  trace: TraceEvent[];
  /** Number of the first event returned (higher than asked when old events were dropped). */
  start: number;
  /** Ask for this number next time. */
  next: number;
}

/** Events recorded from event number *since* on: everything that happened in the lab since. */
export async function getTraceSince(sessionId: string, since: number): Promise<TraceFeed> {
  return apiFetch<TraceFeed>(`/labs/simulations/${sessionId}/trace/?since=${since}`);
}

export interface DeviceState {
  id: string;
  hostname: string;
  model: string;
  interfaces: Record<string, {
    name: string;
    mac: string;
    admin_state: string;
    oper_state: string;
    ip: string | null;
    gateway: string | null;
    rx_frames: number;
    tx_frames: number;
  }>;
  arp_cache?: Record<string, string>;
  mac_table?: { mac: string; vlan: number; interface: string }[];
}

// ── API calls ─────────────────────────────────────────────────────────────────

export async function createSimulation(
  topology: TopologyDocument,
  seed: number = 42,
  /** The saved lab being started, so administrators can see which it is. */
  labId?: string | null,
): Promise<SimulationSession> {
  return apiFetch<SimulationSession>("/labs/simulations/", {
    method: "POST",
    body: JSON.stringify({ ...topology, seed, ...(labId ? { lab_id: labId } : {}) }),
  });
}

/**
 * The lab isn't running on the server any more: left idle too long, ended
 * by an administrator, replaced by a newer lab of the same person, or lost
 * when the server restarted.  Returns the message to show, else null.
 */
export function simulationGone(err: unknown): string | null {
  const error = (err as { error?: { code?: string; message?: string; detail?: { ended?: string | null } } })?.error;
  if (error?.code !== "not_found") return null;
  if (error.detail && "ended" in error.detail && error.detail.ended) return error.message ?? "This lab was stopped.";
  return "This lab isn't running on the server any more (the server may have restarted). Start it again to carry on.";
}

/** The caller's running lab: rejects (see simulationGone) once it has ended. */
export async function getSimulation(sessionId: string): Promise<SimulationSession> {
  return apiFetch<SimulationSession>(`/labs/simulations/${sessionId}/`);
}

/** Where a tab remembers its running lab, so a reload finds it still running instead of showing it stopped. */
export const RUNNING_KEY = "netlab_running_session";
export const examRunningKey = (attemptId: string, position: number) => `${RUNNING_KEY}:${attemptId}:${position}`;

export function loadRunningSession(key: string): string | null {
  try { return sessionStorage.getItem(key); } catch { return null; }
}

export function storeRunningSession(key: string, id: string | null) {
  try {
    if (id) sessionStorage.setItem(key, id);
    else sessionStorage.removeItem(key);
  } catch { /* storage unavailable */ }
}

export async function deleteSimulation(sessionId: string): Promise<void> {
  await apiFetch<void>(`/labs/simulations/${sessionId}/`, {
    method: "DELETE",
  });
}

export async function getDeviceState(
  sessionId: string,
  deviceId: string
): Promise<DeviceState> {
  return apiFetch<DeviceState>(
    `/labs/simulations/${sessionId}/devices/${deviceId}/`
  );
}

/// ── Live cabling and logs ─────────────────────────────────────────────────────

/** One IOS-style syslog message from a device in the running lab. */
export interface SyslogEntry {
  seq: number;
  tick: number;
  device_id: string;
  hostname: string;
  facility: string;
  severity: number;
  mnemonic: string;
  message: string;
  text: string; // "%LINK-3-UPDOWN: Interface FastEthernet0/1, changed state to up"
}

/** Cable two devices in a running lab (ports come up, messages are logged). */
export async function addSimulationLink(sessionId: string, link: TopologyLink): Promise<void> {
  await apiFetch<TopologyLink>(`/labs/simulations/${sessionId}/links/`, {
    method: "POST",
    body: JSON.stringify(link),
  });
}

/**
 * Power a new device up in a running lab (dropped on the canvas while it
 * runs): factory settings, no cables yet.  Rejects with the reason.
 */
export async function addSimulationDevice(sessionId: string, node: TopologyNode): Promise<void> {
  await apiFetch(`/labs/simulations/${sessionId}/devices/`, {
    method: "POST",
    body: JSON.stringify(node),
  });
}

/** Take a device out of a running lab (its cables are unplugged first). */
export async function removeSimulationDevice(sessionId: string, deviceId: string): Promise<void> {
  await apiFetch<void>(`/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/`, {
    method: "DELETE",
  });
}

/** Unplug a cable in a running lab. */
export async function removeSimulationLink(sessionId: string, linkId: string): Promise<void> {
  await apiFetch<void>(`/labs/simulations/${sessionId}/links/${encodeURIComponent(linkId)}/`, {
    method: "DELETE",
  });
}

/** Lab-wide syslog entries newer than `since`. */
export async function getSyslog(
  sessionId: string, since: number,
): Promise<{ entries: SyslogEntry[]; last_seq: number }> {
  return apiFetch(`/labs/simulations/${sessionId}/syslog/?since=${since}`);
}

/** Console messages for one device not yet shown on its console. */
export async function getConsoleMessages(
  sessionId: string, deviceId: string,
): Promise<{ console: string[]; prompt: string }> {
  return apiFetch(`/labs/simulations/${sessionId}/console/${encodeURIComponent(deviceId)}/`);
}

// ── Server appliance services (DHCP, DNS, syslog, AAA, files, SNMP) ───────────

export interface DHCPPoolData {
  name: string;
  network: string;
  mask: string;
  default_router: string;
  dns_server: string;
  domain_name: string;
  /** Option 150: where IP phones find their call server (CUCM); "" for none. */
  tftp_server: string;
  start: string;
  max_users: number | null;
  /** Addresses currently leased from the pool (read only). */
  leased?: number;
}

export const DNS_TYPES = ["A", "AAAA", "CNAME", "MX", "NS", "PTR", "SRV", "TXT"] as const;
export type DNSType = (typeof DNS_TYPES)[number];

/** One DNS record; ``priority`` on MX and SRV, ``weight`` and ``port`` on SRV; null: the default. */
export interface DNSRecordData {
  name: string;
  type: DNSType;
  value: string;
  ttl: number | null;
  priority?: number | null;
  weight?: number | null;
  port?: number | null;
}

export interface DNSServiceData {
  enabled: boolean;
  records: DNSRecordData[];
  /** Domains this server is authoritative for. */
  zones: string[];
  /** The DNS server asked for every other name; "" for none. */
  forwarder: string;
  /** Read only: questions received, answers kept from the forwarder, and the last questions. */
  queries?: number;
  cache?: { name: string; type: string; value: string; expires_in: number }[];
  log?: {
    seq: number; time: number; client: string; name: string; type: string; result: string; source: string;
  }[];
}

export interface SyslogEntryData {
  seq: number;
  received: number;
  source: string;
  hostname: string;
  severity: number;
  text: string;
}

/** A router or switch allowed to ask the AAA server, with its shared key. */
export interface AAAClientData {
  address: string;
  key: string;
}

/** An AAA user: the password is write-only (empty on save keeps the current one). */
export interface AAAUserData {
  username: string;
  privilege: number;
  password?: string;
  password_set?: boolean;
}

export interface AAALogEntryData {
  seq: number;
  received: number;
  protocol: "tacacs" | "radius";
  client: string;
  username: string;
  kind: "authen" | "author" | "acct";
  result: "pass" | "fail" | "error" | "dropped" | "record";
  detail: string;
}

export interface AAAServiceData {
  tacacs: boolean;
  radius: boolean;
  clients: AAAClientData[];
  users: AAAUserData[];
  log?: AAALogEntryData[];
}

/** An FTP account: the password is write-only (empty on save keeps the current one). */
export interface FTPAccountData {
  username: string;
  write: boolean;
  password?: string;
  password_set?: boolean;
}

/** A file on the server: a configuration text (kind "config") or an IOS image reference. */
export interface StoredFileData {
  name: string;
  kind: "config" | "image";
  size: number;
  source: string;
  received: number | null;
  readonly: boolean;
}

export interface FileTransferLogData {
  seq: number;
  received: number;
  protocol: "tftp" | "ftp";
  client: string;
  filename: string;
  direction: "upload" | "download";
  size: number;
  result: string;
  username: string;
}

export interface FileServiceData {
  tftp: boolean;
  ftp: boolean;
  anonymous: boolean;
  accounts: FTPAccountData[];
  // Read only: Save leaves them out, which keeps the files.
  files?: StoredFileData[];
  log?: FileTransferLogData[];
}

/** A v3 user the trap receiver accepts: passwords are write-only (empty keeps the key). */
export interface SnmpReceiverUserData {
  name: string;
  auth: "" | "md5" | "sha";
  priv: "" | "des" | "3des" | "aes128" | "aes192" | "aes256";
  auth_password?: string;
  priv_password?: string;
  auth_set?: boolean;
  priv_set?: boolean;
}

export interface SnmpTrapData {
  seq: number;
  received: number;
  source: string;
  version: "1" | "2c" | "3";
  kind: "trap" | "inform";
  name: string;
  level: string;
  trap: string;
  varbinds: [string, string, string][];
  result: string;
}

export interface SnmpServiceData {
  enabled: boolean;
  users: SnmpReceiverUserData[];
  log?: SnmpTrapData[];
}

/** How the manager talks to an agent (passwords are used for the one request). */
export interface SnmpCredentials {
  version: "1" | "2c" | "3";
  community?: string;
  user?: string;
  level?: "noauth" | "auth" | "priv";
  auth?: "md5" | "sha";
  auth_password?: string;
  priv?: "des" | "3des" | "aes128" | "aes192" | "aes256";
  priv_password?: string;
}

export interface SnmpVarbind {
  oid: string;
  name: string;
  type: string;
  value: string;
}

export interface SnmpPollResult {
  ok: boolean;
  error: string;
  varbinds: SnmpVarbind[];
}

export type SnmpPoll =
  | { action: "snmp_get"; oids?: string[] }
  | { action: "snmp_walk"; subtree: string }
  | { action: "snmp_set"; oid: string; value: string };

export interface WebPageData {
  name: string;
  type: string;
  size: number;
  /** One of the pages every server starts with, and whether it was edited. */
  default: boolean;
  changed: boolean;
}

export interface WebRequestLogData {
  seq: number;
  received: number;
  client: string;
  protocol: "http" | "https";
  method: string;
  host: string;
  path: string;
  status: number;
  size: number;
}

export interface WebServiceData {
  http: boolean;
  https: boolean;
  // Read only: Save leaves them out, which keeps the pages (webPageAction edits them).
  pages?: WebPageData[];
  missing_defaults?: string[];
  log?: WebRequestLogData[];
}

/** What a PC's browser got: a page, or why it couldn't be reached ("error"). */
export interface BrowserPage {
  url: string;
  error: "" | "name" | "refused" | "timed out" | "unreachable" | "no route" | "tls" | "lost";
  address: string;
  status: number;
  reason: string;
  content_type: string;
  size: number;
  text: string;
  /** https: who the server's self-signed certificate is issued to. */
  certificate: string;
  /** The style sheets the page links to: the link's href and its text. */
  styles: Record<string, string>;
}

export interface ServerServices {
  web?: WebServiceData;
  aaa?: AAAServiceData;
  files?: FileServiceData;
  snmp?: SnmpServiceData;
  dhcp: {
    enabled: boolean;
    pools: DHCPPoolData[];
    bindings?: { ip: string; mac: string; pool: string; expires_in: number | null }[];
  };
  dns: DNSServiceData;
  syslog: { enabled: boolean; entries?: SyslogEntryData[] };
}

function servicesUrl(sessionId: string, deviceId: string): string {
  return `/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/services/`;
}

export async function getServerServices(sessionId: string, deviceId: string): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId));
}

/** Replace the server's service configuration; rejects with the reason when a field is invalid. */
export async function saveServerServices(
  sessionId: string, deviceId: string, config: ServerServices,
): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "PUT",
    body: JSON.stringify(config),
  });
}

/** Empty the DNS server's query log, or the answers it keeps from its forwarder. */
export async function clearServerDns(
  sessionId: string, deviceId: string, what: "log" | "cache",
): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: `clear_dns_${what}` }),
  });
}

export async function clearServerSnmpLog(sessionId: string, deviceId: string): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "clear_snmp_log" }),
  });
}

/** Poll an agent from the server's SNMP manager. */
export async function snmpPoll(
  sessionId: string, deviceId: string, target: string, credentials: SnmpCredentials, poll: SnmpPoll,
): Promise<SnmpPollResult> {
  return apiFetch<SnmpPollResult>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ ...poll, ...credentials, target }),
  });
}

export async function clearServerFileLog(sessionId: string, deviceId: string): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "clear_file_log" }),
  });
}

export async function deleteServerFile(sessionId: string, deviceId: string, name: string): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "delete_file", name }),
  });
}

/** The text of a configuration file on the server. */
export async function readServerFile(
  sessionId: string, deviceId: string, name: string,
): Promise<{ name: string; text: string }> {
  return apiFetch(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "read_file", name }),
  });
}

export async function clearServerWebLog(sessionId: string, deviceId: string): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "clear_web_log" }),
  });
}

/** The text of one of the server's web pages. */
export async function readWebPage(
  sessionId: string, deviceId: string, name: string,
): Promise<{ name: string; text: string }> {
  return apiFetch(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "read_page", name }),
  });
}

/** Save a page, delete it, or put a default page back as it was. */
export async function changeWebPage(
  sessionId: string, deviceId: string,
  change: { action: "save_page"; name: string; text: string } | { action: "delete_page" | "restore_page"; name: string },
): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify(change),
  });
}

/** Open a web address on a PC or server, through the lab's network. */
export async function browse(sessionId: string, deviceId: string, url: string): Promise<BrowserPage> {
  return apiFetch<BrowserPage>(
    `/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/browse/`,
    { method: "POST", body: JSON.stringify({ url }) });
}

export async function clearServerAaaLog(sessionId: string, deviceId: string): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "clear_aaa_log" }),
  });
}

export async function clearServerSyslog(sessionId: string, deviceId: string): Promise<ServerServices> {
  return apiFetch<ServerServices>(servicesUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify({ action: "clear_syslog" }),
  });
}

// ── CUCM Administration ───────────────────────────────────────────────────────

/** What CUCM Administration edits (Save sends all of it). */
export interface CucmConfig {
  auto_registration: { enabled: boolean; start: string; end: string };
  directory_numbers: { number: string; name: string }[];
  phones: { mac: string; description: string; number: string }[];
  /** Route patterns: X is one digit, ! is one or more digits (2XXX, 9!). */
  sip_trunks: { name: string; destination: string; route_patterns: string[] }[];
}

export interface CucmPhoneStatus {
  mac: string;
  description: string;
  number: string;
  status: "registered" | "unregistered";
  ip: string | null;
  line_state: string | null;
}

export interface CucmStatus extends CucmConfig {
  phones: CucmPhoneStatus[];
  calls: { id: number; calling: string; called: string; state: string; trunk: string | null }[];
  server: { address: string | null; registered: number; phones: number; max_phones: number };
}

function cucmUrl(sessionId: string, deviceId: string): string {
  return `/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/cucm/`;
}

export async function getCucm(sessionId: string, deviceId: string): Promise<CucmStatus> {
  return apiFetch<CucmStatus>(cucmUrl(sessionId, deviceId));
}

/** Replace the CUCM's configuration; rejects with the reason when a field is invalid. */
export async function saveCucm(sessionId: string, deviceId: string, config: CucmConfig): Promise<CucmStatus> {
  return apiFetch<CucmStatus>(cucmUrl(sessionId, deviceId), { method: "PUT", body: JSON.stringify(config) });
}

/** Reset one phone (by MAC) or every phone: they register again and take their new lines. */
export async function resetCucmPhones(sessionId: string, deviceId: string, mac?: string): Promise<CucmStatus> {
  return apiFetch<CucmStatus>(cucmUrl(sessionId, deviceId), {
    method: "POST",
    body: JSON.stringify(mac ? { action: "reset", mac } : { action: "reset" }),
  });
}

// ── The Internet cloud ────────────────────────────────────────────────────────

function cloudUrl(sessionId: string, deviceId: string): string {
  return `/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/cloud/`;
}

// ── Generic switch and router panels, the hub's status ─────────────────────────
// simulator_core.generic: settings in, the device's view of the network out.

export interface GenericSwitchPort {
  name: string; enabled: boolean; description: string;
  mode: "access" | "trunk"; vlan: number; allowed: string; native: number;
  edge: boolean; cost: number | null;
  security: { max: number; violation: "shutdown" | "restrict" | "protect"; sticky: boolean } | null;
}

export interface GenericLag {
  id: number; mode: "lacp-active" | "lacp-passive" | "static"; members: string[];
  port_mode: "access" | "trunk"; vlan: number; allowed: string; native: number;
}

export interface GenericRoute { prefix: string; next_hop: string }

export interface GenericSwitchSettings {
  ports: GenericSwitchPort[];
  vlans: { id: number; name: string }[];
  lags: GenericLag[];
  stp: { enabled: boolean; priority: number };
  lldp: boolean;
  mirror: { sources: string[]; direction: "both" | "rx" | "tx"; destination: string } | null;
  interfaces: { vlan: number; address: string }[];
  gateway: string;
  routing: boolean;
  routes: GenericRoute[];
}

export interface GenericRouterInterface {
  name: string; enabled: boolean; description: string;
  mode: "static" | "dhcp" | "none"; address: string; nat: "none" | "inside" | "outside";
}

export interface GenericFirewallRule {
  action: "allow" | "deny"; protocol: "any" | "icmp" | "tcp" | "udp";
  source: string; destination: string; port: number | null;
}

export interface GenericRouterSettings {
  interfaces: GenericRouterInterface[];
  routes: GenericRoute[];
  dhcp: { interface: string; start: string; end: string; dns: string }[];
  nat: { masquerade: boolean;
         forwards: { protocol: "tcp" | "udp"; port: number; to: string; to_port: number }[] };
  ospf: { enabled: boolean; router_id: string; advertise_default: boolean;
          interfaces: { name: string; area: number; passive: boolean }[] };
  firewall: { interface: string; direction: "in" | "out"; default: "allow" | "deny";
              rules: GenericFirewallRule[] }[];
  lldp: boolean;
}

export type PortState = "up" | "down" | "disabled" | "err-disabled";

export interface GenericLldpRow {
  port: string; system: string; remote_port: string; description: string; address: string;
  capabilities: string;
}

export interface GenericRouteRow {
  network: string; next_hop: string; interface: string; source: string; metric: number;
}

export interface GenericSwitchStatus {
  kind: "switch";
  ports: { name: string; state: PortState; mode: "access" | "trunk"; vlan: number; lag: number | null;
           stp_role: string; stp_state: string; speed: number; connected: string; error: string }[];
  lags: { id: number; name: string; protocol: string; up: boolean;
          members: { name: string; state: string }[] }[];
  stp: { vlan: number; root: string; bridge: string; is_root: boolean; root_port: string; cost: number }[];
  macs: { mac: string; vlan: number; port: string }[];
  lldp: GenericLldpRow[];
  routes: GenericRouteRow[];
}

export interface GenericRouterStatus {
  kind: "router";
  interfaces: { name: string; state: PortState; address: string; method: string; connected: string }[];
  routes: GenericRouteRow[];
  arp: { address: string; mac: string }[];
  leases: { address: string; mac: string; pool: string; expires: number | null }[];
  nat: { protocol: string; inside: string; outside: string; remote: string; static: boolean }[];
  ospf: { router_id: string; address: string; interface: string; state: string; area: number }[];
  lldp: GenericLldpRow[];
}

export interface HubStatus {
  kind: "hub";
  repeated: number;
  /** The hubs (hostnames) of the loop this hub is on: a broadcast storm. Empty: no loop. */
  storm: string[];
  /** Frames lost to the storm. */
  storm_drops: number;
  ports: { name: string; state: PortState; connected: string; rx: number; tx: number }[];
}

export type GenericDevice =
  | { kind: "switch"; ports: string[]; settings: GenericSwitchSettings; status: GenericSwitchStatus; errors?: string[] }
  | { kind: "router"; ports: string[]; settings: GenericRouterSettings; status: GenericRouterStatus; errors?: string[] }
  | { kind: "hub"; ports: string[]; settings: null; status: HubStatus };

function genericUrl(sessionId: string, deviceId: string): string {
  return `/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/generic/`;
}

export async function getGeneric(sessionId: string, deviceId: string): Promise<GenericDevice> {
  return apiFetch<GenericDevice>(genericUrl(sessionId, deviceId));
}

/** Apply a generic device's settings; rejects with the reason when a field is invalid. */
export async function saveGeneric(
  sessionId: string, deviceId: string, settings: GenericSwitchSettings | GenericRouterSettings,
): Promise<GenericDevice> {
  return apiFetch<GenericDevice>(genericUrl(sessionId, deviceId), { method: "PUT", body: JSON.stringify(settings) });
}

export async function getCloud(sessionId: string, deviceId: string): Promise<CloudConfig> {
  return apiFetch<CloudConfig>(cloudUrl(sessionId, deviceId));
}

/** Replace the cloud's ISP addresses and hosts; rejects with the reason when a field is invalid. */
export async function saveCloud(sessionId: string, deviceId: string, config: CloudConfig): Promise<CloudConfig> {
  return apiFetch<CloudConfig>(cloudUrl(sessionId, deviceId), { method: "PUT", body: JSON.stringify(config) });
}

// ── Live state (what the canvas shows while the lab runs) ─────────────────────

/**
 * A cabled port's state: shut down, err-disabled, down, STP blocking /
 * learning, monitoring (a SPAN destination), or up.
 */
export type PortLiveState =
  "admin-down" | "err-disabled" | "down" | "blocking" | "learning" | "monitoring" | "up";

export interface LiveDevice {
  hostname: string;
  /** Powering on, reloading or stopped in its boot loader: its ports are down. */
  booting: boolean;
  /** Hosts only: the address now configured (static or from DHCP), CIDR. */
  ip?: string | null;
  gateway?: string | null;
  /** The DNS server the host uses (static, or from DHCP). */
  dns?: string | null;
  dhcp?: boolean;
  /** On DHCP but no server answered: `ip` is a 169.254.x.x address it gave itself. */
  autoconfigured?: boolean;
  /** IP phones: voice VLAN (CDP), DHCP, call server and what the screen shows. */
  phone?: PhoneScreen;
  /** A CUCM: phones registered, phones in its database, calls up now. */
  cucm?: { registered: number; phones: number; calls: number };
  /** The Internet cloud: the ISP address of each port. */
  cloud?: Pick<CloudConfig, "ports">;
  /** PCs using IPv6: their settings and the addresses in use now (SLAAC included). */
  ipv6?: HostIpv6Settings & {
    current: { link_local: string; addresses: string[]; gateway: string | null } | null;
  };
}

/**
 * An IP phone: what its screen shows.  ``registration``: "no address",
 * "no tftp" (DHCP gave no option 150), "tftp" (asking for its
 * configuration), "registering", "registered" or "rejected".  ``state``:
 * the call ("onhook", "offhook" waiting for dial tone, "dialing",
 * "ringback", "ringing", "connected", "failed").
 */
export interface PhoneScreen {
  voice_vlan: number | "dot1p" | null;
  dhcp: "bound" | "waiting" | "no answer";
  registration: "no address" | "no tftp" | "tftp" | "registering" | "registered" | "rejected";
  registration_text: string;
  reason: string;
  attempts: number;
  tftp_server: string | null;
  call_server: string | null;
  lines: { number: string; name: string }[];
  state: "onhook" | "offhook" | "dialing" | "ringback" | "ringing" | "connected" | "failed";
  dialled: string;
  remote_number: string;
  remote_name: string;
  call_id: number;
  peer: string | null;
  /** Only in a key press's answer: seconds since the call connected. */
  connected_for?: number | null;
  rtp_sent: number;
  rtp_received: number;
  notice: string;
  last_dialled: string;
}

export type PhoneAction =
  | { action: "offhook" | "onhook" | "answer" | "redial" }
  | { action: "press"; key: string }
  | { action: "dial"; number: string };

/** Press a key on an IP phone; the call server and the other phone answer in the same request. */
export async function phoneAction(
  sessionId: string, deviceId: string, body: PhoneAction,
): Promise<{ phone: PhoneScreen }> {
  return apiFetch(`/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/phone/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export interface LiveLink {
  /** The worse of the two ends. */
  state: PortLiveState;
  /** End on the link's source device (device_a) and target device (device_b). */
  a: PortLiveState;
  b: PortLiveState;
}

export interface LiveState {
  devices: Record<string, LiveDevice>;
  links: Record<string, LiveLink>;
}

export async function getLiveState(sessionId: string): Promise<LiveState> {
  return apiFetch<LiveState>(`/labs/simulations/${sessionId}/live/`);
}

/** Everything the open workspace refreshes, in one request. */
export interface LabUpdates {
  live: LiveState;
  syslog: { entries: SyslogEntry[]; last_seq: number };
  trace: TraceFeed;
}

export type LabStreamEvent =
  | { kind: "update"; data: LabUpdates }
  | { kind: "ended"; message: string };

/**
 * Read the running lab's server-sent events (/stream/): what getLabUpdates
 * returns, pushed when something changes.  Calls onEvent for each event and
 * resolves when the server closes the stream (it asks for a reconnect every
 * few minutes).  Throws the API error (as apiFetch does) when the stream
 * can't be opened, e.g. a 404 for a lab that's gone.
 */
export async function readLabStream(
  sessionId: string, syslogSince: number, traceSince: number,
  signal: AbortSignal, onEvent: (event: LabStreamEvent) => void,
): Promise<void> {
  const res = await apiStream(
    `/labs/simulations/${sessionId}/stream/?syslog_since=${syslogSince}&trace_since=${traceSince}`, signal);
  if (!res.ok || !res.body) {
    throw await res.json().catch(() => ({ error: { code: "unknown", message: res.statusText } }));
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let name = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (!data.length) continue;            // comments (": ping"), retry hints
      const payload = JSON.parse(data.join("\n"));
      if (name === "update") onEvent({ kind: "update", data: payload as LabUpdates });
      else if (name === "ended") onEvent({ kind: "ended", message: String(payload.message ?? "This lab was stopped.") });
      else if (name === "reconnect") return;
    }
  }
}

/** Live state, lab log entries after `syslogSince` and trace events from `traceSince` on. */
export async function getLabUpdates(
  sessionId: string, syslogSince: number, traceSince: number,
): Promise<LabUpdates> {
  return apiFetch<LabUpdates>(
    `/labs/simulations/${sessionId}/updates/?syslog_since=${syslogSince}&trace_since=${traceSince}`);
}

// ── What devices keep between runs ────────────────────────────────────────────

/** What one device keeps when the lab stops (GET .../configs/). */
export interface DeviceKeptState extends DeviceSavedState {
  /** PCs and servers: their addressing now, and whether DHCP gave it. */
  ip?: string | null;
  gateway?: string | null;
  dns?: string | null;
  dhcp?: boolean;
}

export async function getLabConfigs(sessionId: string): Promise<{ devices: Record<string, DeviceKeptState> }> {
  return apiFetch(`/labs/simulations/${sessionId}/configs/`);
}

/** The same, as if "write memory" had just been typed on every router and switch. */
export async function getRunningConfigs(sessionId: string): Promise<{ devices: Record<string, DeviceKeptState> }> {
  return apiFetch(`/labs/simulations/${sessionId}/running-configs/`);
}

// ── Editing a running device ──────────────────────────────────────────────────

export interface LiveDeviceEdit {
  hostname?: string;
  /** PCs and servers: static settings, or DHCP (asks for a lease now). */
  addressing?: { mode: "static"; ip?: string; gateway?: string; dns?: string } | { mode: "dhcp" };
  /** PCs: IPv6 settings ({} turns IPv6 off). */
  ipv6?: Partial<HostIpv6Settings>;
}

/** Apply the Edit dialog to the running device; rejects with the reason for a bad value. */
export async function updateLiveDevice(
  sessionId: string, deviceId: string, edit: LiveDeviceEdit,
): Promise<LiveDevice & { dhcp_bound?: boolean }> {
  return apiFetch(`/labs/simulations/${sessionId}/devices/${encodeURIComponent(deviceId)}/`, {
    method: "PATCH",
    body: JSON.stringify(edit),
  });
}
