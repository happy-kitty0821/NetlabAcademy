/**
 * Assignments client for /api/v1/courses/…/assignments/.
 *
 * A course's instructor sets assignments; each student starts one to get
 * their own copy of the starter lab, turns it in (which locks the lab) and
 * gets it back with a grade and feedback.
 */

import { apiFetch } from "./api";
import type { CoursePerson } from "./courses-api";

export type AssignmentStatus = "draft" | "published";
export type SubmissionStatus = "in_progress" | "submitted" | "returned";
/** Where a student stands: adds "not_started", and "missing" when overdue and not turned in. */
export type SubmissionState = "not_started" | "missing" | SubmissionStatus;

// ── Automatic checks ─────────────────────────────────────────────────────────

export type CheckKind =
  | "ping"
  | "show"
  | "config"
  | "address"
  | "interface"
  | "vlan"
  | "route"
  | "neighbor"
  | "stp_root"
  | "dhcp"
  | "ospf_neighbor"
  | "ospf_interface"
  | "ospf_router"
  | "acl"
  | "nat"
  | "ipv6_address"
  | "ra_guard"
  | "fhrp"
  | "remote_access"
  | "ntp"
  | "file"
  | "snmp";

export type FhrpProtocol = "hsrp" | "vrrp" | "glbp";
export type RemoteProtocol = "ssh" | "telnet";

export type AclProtocol = "ip" | "icmp" | "tcp" | "udp";

export type RouteSource =
  | "any"
  | "connected"
  | "static"
  | "ospf"
  | "ospf_intra"
  | "ospf_inter"
  | "ospf_external"
  | "ospf_nssa";

/**
 * One automatic check.  The course's managers get every field; students
 * only get ``id``, ``label`` (filled in from the check when it has none),
 * ``points``, and ``hint`` and ``group`` when set.
 */
export interface AssignmentCheck {
  id: string;
  kind?: CheckKind;
  /** Device id in the starting lab. */
  device?: string;
  points: number;
  label: string;
  /**
   * ping: reach | fail; show: contains | absent; config, route, neighbor:
   * present | absent; vlan: exists | absent; stp_root: root | not_root;
   * ospf_neighbor: present | absent; ospf_interface, ospf_router: match;
   * acl: permit | deny; nat: translated | untranslated; ipv6_address:
   * present | absent; ra_guard: blocks | allows; fhrp: active | standby |
   * listen (HSRP, GLBP), master | backup (VRRP), avf (GLBP); remote_access:
   * login | refused; ntp: synced | unsynced; file: present | absent;
   * snmp: answers | refused | trap.
   */
  expect?: string;
  /** Shown to the student when the check fails. */
  hint?: string;
  /** Checks with the same group are listed together. */
  group?: string;
  /** All checks in the group must pass to earn any of its points. */
  group_all?: boolean;
  // ping
  target?: string;
  // show
  command?: string;
  /** show: lines to find (each one), or patterns with match "regex". */
  text?: string;
  match?: "text" | "regex";
  // config
  line?: string;
  section?: string;
  // address, dhcp
  address?: string;
  gateway?: string;
  subnet?: string;
  // interface
  interface?: string;
  status?: "" | "up" | "down" | "admin-down";
  mode?: "" | "access" | "trunk" | "routed";
  access_vlan?: number | null;
  ip?: string;
  // vlan, stp_root (``name``: the VLAN name; file: the file on the server,
  // optionally containing ``line``)
  vlan?: number;
  name?: string;
  ports?: string[];
  // route
  prefix?: string;
  source?: RouteSource;
  next_hop?: string;
  // neighbor, ospf_neighbor (a device id)
  neighbor?: string;
  // ospf_neighbor
  state?: "full" | "2way" | "exstart" | "any";
  // ospf_interface
  area?: string;
  cost?: number | null;
  role?: "" | "DR" | "BDR" | "DROTHER" | "P2P";
  passive?: "" | "yes" | "no";
  network?: "" | "broadcast" | "point-to-point";
  // ospf_router
  router_id?: string;
  abr?: "" | "yes" | "no";
  asbr?: "" | "yes" | "no";
  // ospf_neighbor, ospf_interface, ospf_router: OSPFv3 (IPv6) instead of OSPFv2
  ipv6?: boolean;
  // acl: the packet the list applied to ``interface`` in ``direction`` is
  // checked against (an ICMP echo, or a new TCP / UDP connection)
  direction?: "in" | "out";
  /** acl, nat: the packet's protocol; fhrp: hsrp | vrrp | glbp; remote_access: ssh | telnet. */
  protocol?: AclProtocol | FhrpProtocol | RemoteProtocol;
  src?: string;
  dst?: string;
  port?: number | null;
  // nat: the address the inside host (src) should be translated to, on
  // its way to dst; empty = any translation
  global_ip?: string;
  // ipv6_address: ``address`` is the address/prefix, or with eui64 the /64
  // prefix the interface builds its EUI-64 address in
  eui64?: boolean;
  // fhrp: the group on ``interface`` (and ``ipv6`` for an IPv6 group), and
  // optionally its virtual address
  fhrp_group?: number;
  virtual_ip?: string;
  // remote_access: from ``device``, log in to ``target`` as ``username`` with
  // ``password`` (a lab value the student configures; never shown in
  // results), optionally landing at privileged EXEC (yes) or user EXEC (no)
  username?: string;
  password?: string;
  privileged?: "" | "yes" | "no";
  // ...and optionally authenticated by the local database or an AAA server
  via?: "" | "local" | "tacacs" | "radius";
  // ntp: optionally the server the clock must be synchronised to
  server?: string;
  // snmp: from the Server ``device``, a Get to ``target`` with a community
  // (v1, v2c) or a v3 ``username`` at ``level`` with its protocols and
  // passwords (lab values the student configures; never shown in results),
  // optionally answering ``object`` (= ``value``); or (trap) the Server
  // received ``trap`` (or any notification) from ``target``
  version?: "1" | "2c" | "3";
  community?: string;
  level?: "noauth" | "auth" | "priv";
  auth?: "md5" | "sha";
  auth_password?: string;
  priv?: "des" | "3des" | "aes128" | "aes192" | "aes256";
  priv_password?: string;
  object?: "" | "sysName" | "sysLocation" | "sysContact";
  value?: string;
  trap?: string;
}

const SNMP_LEVEL_NAMES = { noauth: "noAuthNoPriv", auth: "authNoPriv", priv: "authPriv" } as const;

const ROUTE_SOURCE_WORDS: Partial<Record<RouteSource, string>> = {
  connected: "connected ",
  static: "static ",
  ospf: "OSPF ",
  ospf_intra: "OSPF intra-area ",
  ospf_inter: "OSPF inter-area ",
  ospf_external: "OSPF external ",
  ospf_nssa: "OSPF NSSA external ",
};

export interface CheckResult {
  id: string;
  passed: boolean;
  earned: number;
  detail: string;
  /** In an all-or-nothing group where another check failed. */
  group_failed?: boolean;
}

export interface StarterDevice {
  id: string;
  hostname: string;
  model: "host" | "switch" | "router";
}

const quoteLines = (text = "") =>
  text
    .split("\n")
    .filter((l) => l.trim())
    .map((l) => `“${l}”`)
    .join(" and ");

const ACL_PROTOCOL_WORDS: Record<AclProtocol, string> = {
  ip: "IP",
  icmp: "ping (ICMP echo)",
  tcp: "TCP",
  udp: "UDP",
};

/** "TCP from 10.1.1.10 to 10.2.2.10 port 80", as the server words it. */
export function aclFlowText(check: AssignmentCheck): string {
  const proto = ACL_PROTOCOL_WORDS[(check.protocol ?? "ip") as AclProtocol];
  return `${proto} from ${check.src} to ${check.dst}${check.port ? ` port ${check.port}` : ""}`;
}

const FHRP_NAMES: Record<FhrpProtocol, string> = { hsrp: "HSRP", vrrp: "VRRP", glbp: "GLBP" };

function fhrpName(check: AssignmentCheck): string {
  const proto = (check.protocol ?? "hsrp") as FhrpProtocol;
  return FHRP_NAMES[proto] + (check.ipv6 && proto === "hsrp" ? "v6" : "");
}

/** "the active router", as the server words a check's role. */
function fhrpRoleText(check: AssignmentCheck): string {
  if (check.protocol === "glbp" && check.expect === "active") return "the active virtual gateway (AVG)";
  if (check.protocol === "glbp" && check.expect === "standby") return "the standby virtual gateway";
  return ({
    active: "the active router", standby: "the standby router", listen: "a listening router",
    master: "the master", backup: "a backup", avf: "a forwarder (AVF)",
  } as Record<string, string>)[check.expect ?? "active"] ?? check.expect ?? "";
}

/** What the check looks for, in words (as the server describes it). */
export function describeCheck(check: AssignmentCheck, devices: StarterDevice[]): string {
  const hostname = (id?: string) => devices.find((d) => d.id === id)?.hostname ?? id ?? "?";
  const name = hostname(check.device);
  const regex = check.match === "regex" ? "the pattern " : "";
  switch (check.kind) {
    case "ping":
      return `${name} ${check.expect === "fail" ? "can't ping" : "can ping"} ${check.target}`;
    case "show":
      return `“${check.command}” on ${name} ${check.expect === "absent" ? "doesn't show" : "shows"} ${regex}${quoteLines(check.text)}`;
    case "config":
      return (
        `${name}'s configuration ${check.expect === "absent" ? "doesn't have" : "has"} ${quoteLines(check.line)}` +
        (check.section ? ` under “${check.section}”` : "")
      );
    case "address":
      return `${name} has address ${check.address}${check.gateway ? ` and gateway ${check.gateway}` : ""}`;
    case "interface": {
      const parts: string[] = [];
      if (check.status)
        parts.push({ up: "is up", down: "is down", "admin-down": "is shut down" }[check.status]);
      if (check.mode) parts.push(`is ${check.mode === "access" ? "an" : "a"} ${check.mode} port`);
      if (check.access_vlan) parts.push(`is in VLAN ${check.access_vlan}`);
      if (check.ip) parts.push(`has address ${check.ip}`);
      return `${check.interface} on ${name} ${parts.join(", ")}`;
    }
    case "vlan":
      if (check.expect === "absent") return `${name} has no VLAN ${check.vlan}`;
      return (
        `${name} has VLAN ${check.vlan}` +
        (check.name ? ` named ${check.name}` : "") +
        (check.ports?.length ? ` on ${check.ports.join(", ")}` : "")
      );
    case "route": {
      const source = (check.source && ROUTE_SOURCE_WORDS[check.source]) ?? "";
      return (
        `${name} ${check.expect === "absent" ? "has no" : "has"} ${source}route to ${check.prefix}` +
        (check.next_hop ? ` via ${check.next_hop}` : "")
      );
    }
    case "neighbor":
      return (
        `${name} ${check.expect === "absent" ? "doesn't see" : "sees"} ${hostname(check.neighbor)} by CDP` +
        (check.interface ? ` on ${check.interface}` : "")
      );
    case "ospf_neighbor": {
      const ospf = check.ipv6 ? "OSPFv3" : "OSPF";
      const where = check.interface ? ` on ${check.interface}` : "";
      if (check.expect === "absent") return `${name} has no ${ospf} adjacency with ${hostname(check.neighbor)}${where}`;
      const state =
        check.state === "full"
          ? "a FULL"
          : check.state === "2way"
            ? "a 2WAY"
            : check.state === "exstart"
              ? "a stuck (EXSTART/EXCHANGE)"
              : "an";
      return `${name} has ${state} ${ospf} adjacency with ${hostname(check.neighbor)}${where}`;
    }
    case "ospf_interface": {
      const ospf = check.ipv6 ? "OSPFv3" : "OSPF";
      const parts: string[] = [];
      if (check.area) parts.push(`is in ${ospf} area ${check.area}`);
      if (check.cost) parts.push(`has ${ospf} cost ${check.cost}`);
      if (check.role)
        parts.push(
          check.role === "P2P"
            ? `is a point-to-point ${ospf} link`
            : check.role === "DROTHER"
              ? "is a DROTHER"
              : `is the ${check.role}`,
        );
      if (check.passive) parts.push(check.passive === "yes" ? "is passive" : "is not passive");
      if (check.network) parts.push(`is ${ospf} network type ${check.network}`);
      return `${check.interface} on ${name} ${parts.join(", ")}`;
    }
    case "ospf_router": {
      const parts: string[] = [];
      if (check.router_id) parts.push(`has ${check.ipv6 ? "OSPFv3" : "OSPF"} router ID ${check.router_id}`);
      if (check.abr) parts.push(check.abr === "yes" ? "is an area border router" : "is not an ABR");
      if (check.asbr) parts.push(check.asbr === "yes" ? "is an AS boundary router" : "is not an ASBR");
      return `${name} ${parts.join(", ")}`;
    }
    case "acl":
      return (
        `${check.interface} on ${name} ${check.expect === "deny" ? "denies" : "permits"} ${aclFlowText(check)} ` +
        (check.direction === "out" ? "outbound" : "inbound")
      );
    case "nat":
      return check.expect === "untranslated"
        ? `${name} doesn't translate ${aclFlowText(check)}`
        : `${name} translates ${aclFlowText(check)}${check.global_ip ? ` to ${check.global_ip}` : ""}`;
    case "ipv6_address": {
      const where = check.interface ? `${check.interface} on ${name}` : name;
      const what = check.eui64 ? `an EUI-64 address in ${check.address}` : `IPv6 address ${check.address}`;
      return `${where} ${check.expect === "absent" ? "does not have" : "has"} ${what}`;
    }
    case "ra_guard":
      return check.expect === "allows"
        ? `${check.interface} on ${name} lets router advertisements through`
        : `${check.interface} on ${name} blocks router advertisements (RA guard)`;
    case "fhrp":
      return `${name} is ${fhrpRoleText(check)} for ${fhrpName(check)} group ${check.fhrp_group} on ${check.interface}` +
        (check.virtual_ip ? ` (${check.virtual_ip})` : "");
    case "remote_access": {
      const proto = check.protocol === "telnet" ? "Telnet" : "SSH";
      const who = check.username ? ` as ${check.username}` : "";
      if (check.expect === "refused") return `${name} can't log in to ${check.target} with ${proto}${who}`;
      const level = check.privileged === "yes" ? " at privileged EXEC (#)"
        : check.privileged === "no" ? " at user EXEC (>)" : "";
      const via = check.via === "tacacs" ? ", authenticated by TACACS+"
        : check.via === "radius" ? ", authenticated by RADIUS"
        : check.via === "local" ? ", authenticated by the local user database" : "";
      return `${name} can log in to ${check.target} with ${proto}${who}${level}${via}`;
    }
    case "file":
      return check.expect === "absent"
        ? `${name} has no file “${check.name}”`
        : `${name} has the file “${check.name}”${check.line ? ` containing ${quoteLines(check.line)}` : ""}`;
    case "snmp": {
      if (check.expect === "trap") {
        return `${name} receives ${check.trap ? `a ${check.trap} trap` : "a trap or inform"} from ${check.target}`;
      }
      const how = check.version === "3"
        ? `SNMPv3 as ${check.username} (${SNMP_LEVEL_NAMES[check.level ?? "noauth"]})`
        : `SNMPv${check.version ?? "2c"}`;
      if (check.expect === "refused") return `${name} gets no SNMP answer from ${check.target} with ${how}`;
      return `${name} gets an SNMP answer from ${check.target} with ${how}` +
        (check.object ? `: ${check.object}${check.value ? ` “${check.value}”` : ""}` : "");
    }
    case "ntp":
      return check.expect === "unsynced"
        ? `${name}'s clock is not synchronised by NTP`
        : `${name}'s clock is synchronised by NTP${check.server ? ` to ${check.server}` : ""}`;
    case "stp_root":
      return `${name} ${check.expect === "not_root" ? "isn't" : "is"} the spanning-tree root for VLAN ${check.vlan}`;
    case "dhcp":
      return (
        `${name} gets an address by DHCP` +
        (check.subnet ? ` in ${check.subnet}` : "") +
        (check.gateway ? ` with gateway ${check.gateway}` : "")
      );
    default:
      return check.label;
  }
}

/** The label students see: the instructor's, or the description. */
export function checkLabel(check: AssignmentCheck, devices: StarterDevice[]): string {
  return check.label || describeCheck(check, devices);
}

export interface Submission {
  /** null for a student who hasn't started (in the instructor's list). */
  id: string | null;
  student: CoursePerson;
  status: SubmissionStatus | "not_started";
  state: SubmissionState;
  lab_id: string | null;
  lab_name: string | null;
  /** Turned in: the lab can't change until it's unsubmitted or returned. */
  locked: boolean;
  late: boolean;
  started_at: string | null;
  submitted_at: string | null;
  /** Students only see these once the work has been returned. */
  grade: number | null;
  feedback: string;
  returned_at: string | null;
  /**
   * The last run of the automatic checks on the saved lab.  Students see
   * these when the instructor lets them check their work, or once returned.
   */
  check_results: CheckResult[];
  check_score: number | null;
  check_total: number | null;
  /** Set when the lab couldn't be started for the checks. */
  check_error: string;
  checked_at: string | null;
  /** Managers only: the checks' score scaled to the assignment's points. */
  suggested_grade: number | null;
  /** This student's due date: an extension's if they have one. */
  due_at: string | null;
  /** Set when an extension moved this student's due date. */
  extension_due_at: string | null;
  /** How often it was turned in, and how many more times it can be (null: no limit). */
  turn_ins: number;
  turn_ins_left: number | null;
}

export interface AssignmentCounts {
  students: number;
  started: number;
  turned_in: number;
  returned: number;
}

export interface Assignment {
  id: string;
  course_id: string;
  course_name: string;
  title: string;
  instructions: string;
  starter_lab: { id: string; name: string } | null;
  starter_device_count: number;
  due_at: string | null;
  /** Off: it closes at the due date, so nothing is started or turned in after it. */
  accept_late: boolean;
  /** Turn-ins allowed after the first one; null: no limit, 0: none. */
  max_resubmits: number | null;
  points: number;
  checks: AssignmentCheck[];
  /** Students may run the checks before turning in ("Check my work"). */
  checks_visible: boolean;
  /** The starting lab's devices, which checks name (managers only). */
  starter_devices: StarterDevice[];
  status: AssignmentStatus;
  published_at: string | null;
  /** The course's managers only. */
  counts: AssignmentCounts | null;
  /** Students only: their own work, or null before they start. */
  my_submission: Submission | null;
  /** Students only: their own due date (an extension's, if they have one). */
  my_due_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AssignmentInput {
  title: string;
  instructions?: string;
  /** null: students start from an empty canvas. */
  starter_lab_id?: string | null;
  due_at?: string | null;
  accept_late?: boolean;
  max_resubmits?: number | null;
  points?: number;
  checks?: Omit<AssignmentCheck, "id">[] | AssignmentCheck[];
  checks_visible?: boolean;
  status?: AssignmentStatus;
}

export function listAssignments(courseId: string): Promise<Assignment[]> {
  return apiFetch<Assignment[]>(`/courses/${courseId}/assignments/`);
}

export function getAssignment(id: string): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/assignments/${id}/`);
}

export function createAssignment(courseId: string, data: AssignmentInput): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/${courseId}/assignments/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateAssignment(id: string, changes: Partial<AssignmentInput>): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/assignments/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(changes),
  });
}

export function deleteAssignment(id: string): Promise<void> {
  return apiFetch<void>(`/courses/assignments/${id}/`, { method: "DELETE" });
}

/** Get (or create) the student's own lab for the assignment. */
export function startAssignment(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/start/`, { method: "POST" });
}

export function submitAssignment(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/submit/`, { method: "POST" });
}

export function unsubmitAssignment(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/unsubmit/`, { method: "POST" });
}

/** Run the checks on the student's saved lab ("Check my work"). */
export function checkMyWork(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/check/`, { method: "POST" });
}

/** A router or switch whose configuration "write memory" hasn't saved. */
export interface UnsavedDevice {
  id: string;
  hostname: string;
  /** never_saved: configured but never saved; changed: changed since the last save. */
  reason: "never_saved" | "changed";
}

/** Live checks on the running lab: nothing is kept, the grade comes from the saved lab. */
export type LiveChecks =
  | { ready: false; starts_in: number; lab_time: number }
  | {
      ready: true; results: CheckResult[]; score: number; total: number; error: string;
      unsaved: UnsavedDevice[]; lab_time: number; checked_at: string;
    };

/** The assignment's checks on the student's running lab (once it has run a minute). */
export function liveChecks(sessionId: string, assignmentId: string): Promise<LiveChecks> {
  return apiFetch<LiveChecks>(
    `/labs/simulations/${sessionId}/assignment-checks/?assignment=${encodeURIComponent(assignmentId)}`);
}

/** A student swaps their lab for a fresh copy of the starting lab (the old one is kept). */
export function resetMyLab(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/reset/`, { method: "POST" });
}

/** A teacher or administrator resets a student's lab to the starting lab. */
export function resetStudentLab(id: string, studentId: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/submissions/${studentId}/reset/`, { method: "POST" });
}

/** The instructor runs the checks again on a student's saved lab. */
export function rerunChecks(id: string, studentId: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/submissions/${studentId}/check/`, {
    method: "POST",
  });
}

export interface CheckSuggestion {
  /** A check ready to add (no id yet). */
  check: Omit<AssignmentCheck, "id">;
  description: string;
  /** Addressing, Interfaces, VLANs, Spanning tree, Routing, Configuration or Connectivity. */
  category: string;
}

export interface CheckSuggestions {
  suggestions: CheckSuggestion[];
  /** Hostnames in the solution lab with no matching device in the starting lab. */
  unmatched: string[];
}

/**
 * Checks for what a solution lab adds to the starting lab, leaving out
 * checks the assignment already has.  Takes a while: both labs are started.
 */
export function suggestChecks(id: string, labId: string): Promise<CheckSuggestions> {
  return apiFetch<CheckSuggestions>(`/courses/assignments/${id}/checks/suggest/`, {
    method: "POST",
    body: JSON.stringify({ lab_id: labId }),
  });
}

export function listSubmissions(id: string): Promise<Submission[]> {
  return apiFetch<Submission[]>(`/courses/assignments/${id}/submissions/`);
}

export function returnSubmission(
  id: string,
  studentId: string,
  /** allow_resubmit: one more turn-in for a student who has none left. */
  data: { grade: number | null; feedback: string; allow_resubmit?: boolean },
): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/submissions/${studentId}/return/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** Give every student whose work is missing, and has no grade yet, a 0. */
export function gradeMissing(id: string): Promise<{ graded: number }> {
  return apiFetch<{ graded: number }>(`/courses/assignments/${id}/grade-missing/`, { method: "POST" });
}

/** Copy an assignment, as a draft, to this course or another one the caller teaches. */
export function duplicateAssignment(
  id: string,
  data: { course_id?: string; title?: string } = {},
): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/assignments/${id}/duplicate/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** What an extension change returns: the student's row, or its due-date part before they start. */
export type ExtensionResult = Pick<Submission, "state" | "due_at" | "extension_due_at"> & Partial<Submission>;

export function setExtension(id: string, studentId: string, dueAt: string): Promise<ExtensionResult> {
  return apiFetch<ExtensionResult>(`/courses/assignments/${id}/submissions/${studentId}/extension/`, {
    method: "PUT",
    body: JSON.stringify({ due_at: dueAt }),
  });
}

export function removeExtension(id: string, studentId: string): Promise<ExtensionResult> {
  return apiFetch<ExtensionResult>(`/courses/assignments/${id}/submissions/${studentId}/extension/`, {
    method: "DELETE",
  });
}

/** When the signed-in user's work is due: their extension's date for a student. */
export function dueFor(assignment: Assignment): string | null {
  return assignment.my_due_at ?? assignment.due_at;
}

/** Past ``due`` (the assignment's, or one student's) with late work refused. */
export function isClosed(assignment: Assignment, due = dueFor(assignment), now = Date.now()): boolean {
  return Boolean(!assignment.accept_late && due && new Date(due).getTime() < now);
}

/** Why the student can't turn their work in, or take it back, now. */
export function turnInBlock(assignment: Assignment): "closed" | "limit" | null {
  if (isClosed(assignment)) return "closed";
  return assignment.my_submission?.turn_ins_left === 0 ? "limit" : null;
}

/** "No resubmissions", "2 resubmissions", "Unlimited resubmissions". */
export function resubmitLabel(max: number | null): string {
  if (max === null) return "Unlimited resubmissions";
  return max === 0 ? "No resubmissions" : `${max} resubmission${max === 1 ? "" : "s"}`;
}

export function workspaceHref(labId: string): string {
  return `/labs/workspace?lab=${labId}`;
}

export function assignmentHref(courseId: string, assignmentId: string): string {
  return `/courses/${courseId}/assignments/${assignmentId}`;
}

/** "Due Fri, Dec 12, 5:00 PM" style, or "No due date". */
export function formatDue(iso: string | null): string {
  if (!iso) return "No due date";
  return new Date(iso).toLocaleString(undefined, {
    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}

export function formatWhen(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}

/** "in 3 days", "2 hours ago": how far the due date is from now. */
export function dueRelative(iso: string | null, now = Date.now()): string | null {
  if (!iso) return null;
  const diff = new Date(iso).getTime() - now;
  const abs = Math.abs(diff);
  const units: [number, Intl.RelativeTimeFormatUnit][] = [
    [86_400_000, "day"], [3_600_000, "hour"], [60_000, "minute"],
  ];
  const fmt = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  for (const [ms, unit] of units) {
    if (abs >= ms || unit === "minute") return fmt.format(Math.round(diff / ms), unit);
  }
  return null;
}

/** ISO → value for <input type="datetime-local"> in local time. */
export function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** <input type="datetime-local"> value → ISO (or null when empty). */
export function fromLocalInput(value: string): string | null {
  return value ? new Date(value).toISOString() : null;
}

export const STATE_LABEL: Record<SubmissionState, string> = {
  not_started: "Not started",
  in_progress: "In progress",
  submitted: "Turned in",
  returned: "Returned",
  missing: "Missing",
};

/** Tailwind classes for a state chip. */
export const STATE_TONE: Record<SubmissionState, string> = {
  not_started: "border-line bg-overlay text-fg-muted",
  in_progress: "border-accent/25 bg-accent-subtle text-accent",
  submitted: "border-ok/25 bg-ok/10 text-ok",
  returned: "border-violet-200 bg-violet-50 text-violet-700",
  missing: "border-danger/25 bg-danger/10 text-danger",
};

/**
 * The student's state for an assignment, worked out in the browser so it
 * stays right as time passes (e.g. turns "missing" after the due date).
 */
export function submissionStateOf(assignment: Assignment, now = Date.now()): SubmissionState {
  const sub = assignment.my_submission;
  if (sub && sub.status !== "in_progress") return sub.status as SubmissionState;
  const due = dueFor(assignment);
  if (due && new Date(due).getTime() < now) return "missing";
  // With no lab, a graded row only holds the grade for missing work.
  return sub && (sub.lab_id || !sub.returned_at) ? "in_progress" : "not_started";
}
