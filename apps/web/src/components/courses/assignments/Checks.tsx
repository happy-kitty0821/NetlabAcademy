"use client";

/**
 * Automatic checks on a lab assignment.
 *
 * ChecksEditor — the instructor's list on the assignment page: add, edit and
 *   remove checks (each saved straight away), add checks suggested from a
 *   solution lab, and choose whether students may run them before turning in.
 * CheckList — that list by itself, which an exam's lab question uses too.
 * CheckResults — pass / fail for each check from the last run on a
 *   student's saved lab, with the points earned and, on a failed check, its
 *   hint.
 *
 * Checks with the same group are listed together; in an all-or-nothing
 * group every check must pass to earn any of the group's points.
 */

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity, CheckCircle2, CircleSlash, Clock, EthernetPort, KeyRound, FileCode2, Gauge, GitFork, Hash, Layers, Lightbulb, ListChecks, ListFilter, Network, ShieldBan, Shuffle,
  HardDrive, Pencil, Plus, Radar, Route, Router, Share2, Signpost, Split, Terminal, Trash2, Waypoints, Workflow, XCircle,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import {
  checkLabel, describeCheck, formatWhen, suggestChecks, updateAssignment,
  type Assignment, type AssignmentCheck, type CheckKind, type CheckResult, type CheckSuggestion, type CheckSuggestions,
  type FhrpProtocol, type RemoteProtocol, type StarterDevice, type Submission,
} from "@/lib/assignments-api";
import { listLabs, type LabSummary } from "@/lib/lab-api";
import { errorText, fieldErrors } from "@/lib/users-api";

/** The most checks an assignment may have (as the server allows). */
const MAX_CHECKS = 50;

type Model = StarterDevice["model"];

const KINDS: { value: CheckKind; label: string; icon: LucideIcon; hint: string; models?: Model[] }[] = [
  { value: "ping", label: "Ping", icon: Radar, hint: "A device can (or can't) reach an address or name." },
  { value: "address", label: "Address", icon: Network, models: ["host"],
    hint: "A PC or server has a static IPv4 or IPv6 address (and default gateway)." },
  { value: "ipv6_address", label: "IPv6 address", icon: Hash, models: ["router", "switch", "host"],
    hint: "A router port, a multilayer switch's SVI or routed port, or a PC has an IPv6 address: a given one, a link-local one, or an EUI-64 one in a /64 prefix (SLAAC on a PC)." },
  { value: "dhcp", label: "DHCP", icon: Waypoints, models: ["host"],
    hint: "A PC or server got its address from a DHCP server (in a subnet, with a gateway)." },
  { value: "interface", label: "Interface", icon: EthernetPort, models: ["router", "switch"],
    hint: "A port is up, down or shut down; an access, trunk or routed port; in a VLAN; or has an address." },
  { value: "vlan", label: "VLAN", icon: Layers, models: ["switch"],
    hint: "A switch has (or doesn't have) a VLAN, with a name and access ports." },
  { value: "route", label: "Route", icon: Route, models: ["router", "switch"],
    hint: "A route to a network is (or isn't) in the routing table: connected, static or OSPF, via a next hop." },
  { value: "ospf_neighbor", label: "OSPF peer", icon: Workflow, models: ["router", "switch"],
    hint: "Two routers (or multilayer switches) have an OSPF adjacency: FULL, 2WAY, or either, on a port." },
  { value: "ospf_interface", label: "OSPF port", icon: Signpost, models: ["router", "switch"],
    hint: "A port runs OSPF in an area, with a cost, a DR/BDR role, passive, or a network type." },
  { value: "ospf_router", label: "OSPF router", icon: Router, models: ["router", "switch"],
    hint: "A device's OSPF router ID, and whether it is an area border router or AS boundary router." },
  { value: "acl", label: "Access list", icon: ListFilter, models: ["router", "switch"],
    hint: "The access list applied to a port, in or out, permits or denies a packet: a ping, IP, or a TCP / UDP port. Any list that gives the same answer passes." },
  { value: "nat", label: "NAT", icon: Shuffle, models: ["router"],
    hint: "A router translates (or doesn't translate) an inside host on its way to an outside address: static, pool or PAT." },
  { value: "ra_guard", label: "RA guard", icon: ShieldBan, models: ["switch"],
    hint: "A switch port drops (or lets through) IPv6 router advertisements: an RA guard policy with device-role host is attached to it." },
  { value: "fhrp", label: "Redundancy", icon: Split, models: ["router", "switch"],
    hint: "A router (or multilayer switch) has a role in an HSRP, VRRP or GLBP group on a port: active, standby, master, backup or a GLBP forwarder, with a virtual address." },
  { value: "remote_access", label: "Remote login", icon: KeyRound, models: ["router", "switch", "host"],
    hint: "From a device, log in to an address with SSH or Telnet (and land at user or privileged EXEC, authenticated locally or by TACACS+ / RADIUS), or be refused: keys, vty lines, transport input, access-class, AAA." },
  { value: "ntp", label: "NTP", icon: Clock, models: ["router", "switch"],
    hint: "A router's or switch's clock is (or isn't) synchronised by NTP, optionally to a given server. The check waits up to five minutes of lab time." },
  { value: "file", label: "Backup file", icon: HardDrive, models: ["host"],
    hint: "A Server holds a file, such as a configuration backup copied with copy running-config tftp: or ftp:, optionally containing some lines." },
  { value: "snmp", label: "SNMP", icon: Activity, models: ["host"],
    hint: "A Server's SNMP Get to a router or switch is answered (optionally with a sysName, sysLocation or sysContact) or refused, by community or SNMPv3 user and level; or the Server received a trap from it." },
  { value: "neighbor", label: "CDP", icon: Share2, models: ["router", "switch"],
    hint: "A device sees another one by CDP (on a port), so they're cabled and up." },
  { value: "stp_root", label: "STP root", icon: GitFork, models: ["switch"],
    hint: "A switch is (or isn't) the spanning-tree root bridge for a VLAN." },
  { value: "config", label: "Config", icon: FileCode2, models: ["router", "switch"],
    hint: "A router's or switch's running-config has (or lacks) lines, anywhere or under a section." },
  { value: "show", label: "Show", icon: Terminal, models: ["router", "switch"],
    hint: "A show command on a router or switch prints (or doesn't print) some lines." },
];

const EXPECT: Record<CheckKind, { value: string; label: string }[]> = {
  ping: [{ value: "reach", label: "gets replies" }, { value: "fail", label: "gets no reply" }],
  show: [{ value: "contains", label: "contains every line" }, { value: "absent", label: "contains none of them" }],
  config: [{ value: "present", label: "are all in the config" }, { value: "absent", label: "are none in the config" }],
  address: [{ value: "set", label: "is set" }],
  interface: [{ value: "match", label: "matches" }],
  vlan: [{ value: "exists", label: "exists" }, { value: "absent", label: "doesn't exist" }],
  route: [{ value: "present", label: "is in the table" }, { value: "absent", label: "isn't in the table" }],
  neighbor: [{ value: "present", label: "is seen" }, { value: "absent", label: "isn't seen" }],
  stp_root: [{ value: "root", label: "is the root" }, { value: "not_root", label: "isn't the root" }],
  dhcp: [{ value: "leased", label: "has a lease" }],
  ospf_neighbor: [{ value: "present", label: "is adjacent" }, { value: "absent", label: "isn't adjacent" }],
  ospf_interface: [{ value: "match", label: "matches" }],
  ospf_router: [{ value: "match", label: "matches" }],
  acl: [{ value: "deny", label: "is denied" }, { value: "permit", label: "is permitted" }],
  nat: [{ value: "translated", label: "translates the host" }, { value: "untranslated", label: "leaves it untranslated" }],
  ipv6_address: [{ value: "present", label: "has the address" }, { value: "absent", label: "doesn't have it" }],
  ra_guard: [{ value: "blocks", label: "blocks router advertisements" }, { value: "allows", label: "lets them through" }],
  fhrp: [],
  remote_access: [{ value: "login", label: "logs in" }, { value: "refused", label: "is refused" }],
  ntp: [{ value: "synced", label: "is synchronised" }, { value: "unsynced", label: "isn't synchronised" }],
  file: [{ value: "present", label: "has the file" }, { value: "absent", label: "doesn't have it" }],
  snmp: [{ value: "answers", label: "is answered" }, { value: "refused", label: "gets no answer" },
    { value: "trap", label: "received a trap" }],
};

/** The roles a device can have in a group of each protocol (the first is the default). */
const FHRP_EXPECT: Record<FhrpProtocol, { value: string; label: string }[]> = {
  hsrp: [{ value: "active", label: "is the active router" }, { value: "standby", label: "is the standby router" },
    { value: "listen", label: "is listening" }],
  vrrp: [{ value: "master", label: "is the master" }, { value: "backup", label: "is a backup" }],
  glbp: [{ value: "active", label: "is the AVG" }, { value: "standby", label: "is the standby AVG" },
    { value: "avf", label: "forwards traffic (AVF)" }, { value: "listen", label: "is listening" }],
};

const FHRP_GROUPS: Record<FhrpProtocol, [number, number]> = { hsrp: [0, 4095], vrrp: [1, 255], glbp: [0, 1023] };

function kindIcon(kind?: CheckKind): LucideIcon {
  return KINDS.find((k) => k.value === kind)?.icon ?? Gauge;
}

function devicesFor(kind: CheckKind, devices: StarterDevice[]) {
  const models = KINDS.find((k) => k.value === kind)?.models;
  return models ? devices.filter((d) => models.includes(d.model)) : devices;
}

/** Items in groups, in the order each group first appears; ungrouped ones first. */
function grouped<T>(items: T[], groupOf: (item: T) => string | undefined) {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const key = groupOf(item) ?? "";
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  return [...groups.entries()].sort(([a], [b]) => Number(a !== "") - Number(b !== ""));
}

function pts(n: number) {
  return `${n} pt${n === 1 ? "" : "s"}`;
}

function GroupHeading({ name, all, children }: { name: string; all?: boolean; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-2 bg-overlay px-3 py-1.5 text-xs">
      <span className="font-semibold text-fg">{name}</span>
      {all && <span className="rounded bg-warn/10 px-1.5 py-0.5 text-[10px] font-semibold text-warn">All or nothing</span>}
      {children}
    </div>
  );
}

// ── Instructor: the list ─────────────────────────────────────────────────────

export function ChecksEditor({ assignment, onSaved }: {
  assignment: Assignment;
  onSaved: (a: Assignment) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function showToStudents(visible: boolean) {
    setBusy(true);
    setError(null);
    try {
      onSaved(await updateAssignment(assignment.id, { checks: assignment.checks, checks_visible: visible }));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <CheckList checks={assignment.checks} devices={assignment.starter_devices} noun="assignment"
      className="rounded-xl border border-line bg-panel p-5"
      about={<>
        Run on each student&apos;s saved lab when they turn it in, after a minute of lab time (for spanning
        tree, DHCP and CDP). Routers and switches count what{" "}
        <code className="rounded bg-overlay px-1">write memory</code> saved. The points suggest a grade; you
        still return the work.
      </>}
      noDevices="Choose a starting lab with devices (Edit) to add checks: each check names a device in it."
      scaledTo={assignment.points}
      onSave={async (checks) =>
        onSaved(await updateAssignment(assignment.id, { checks, checks_visible: assignment.checks_visible }))}
      suggest={(labId) => suggestChecks(assignment.id, labId)}>
      {assignment.checks.length > 0 && (
        <label className="mt-3 flex items-start gap-2 text-xs text-fg">
          <input type="checkbox" className="mt-0.5" checked={assignment.checks_visible} disabled={busy}
            onChange={(e) => void showToStudents(e.target.checked)} />
          <span>
            Students can run the checks before turning in (&ldquo;Check my work&rdquo;)
            <span className="block text-fg-muted">
              They see each check&apos;s label, group and hint and whether it passes, not what it looks for. Give a
              check a label to hide its details.
            </span>
          </span>
        </label>
      )}
      {error && <p role="alert" className="mt-2 text-xs text-danger">{error}</p>}
    </CheckList>
  );
}

/** The checks of an assignment or a lab question: add, edit, remove and suggest them. */
export function CheckList({
  checks, devices, noun, about, noDevices, scaledTo, className, nested, onSave, suggest, onDialog, children,
}: {
  checks: AssignmentCheck[];
  /** The starting lab's devices. */
  devices: StarterDevice[];
  /** What has the checks. */
  noun: "assignment" | "question";
  /** When they run and what they count for. */
  about: React.ReactNode;
  /** Shown while there is no device to check. */
  noDevices: React.ReactNode;
  /** The points the checks' total is scaled to. */
  scaledTo?: number;
  className?: string;
  /** The list is inside a form, which the dialogs' own forms mustn't be. */
  nested?: boolean;
  /** Throws (for the dialog to show) when refused. */
  onSave: (checks: AssignmentCheck[]) => Promise<void>;
  suggest: (solutionLabId: string) => Promise<CheckSuggestions>;
  /** A dialog of the list opened or closed. */
  onDialog?: (open: boolean) => void;
  children?: React.ReactNode;
}) {
  const confirm = useConfirm();
  const [editing, setEditing] = useState<AssignmentCheck | "new" | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const total = checks.reduce((sum, c) => sum + c.points, 0);
  const full = checks.length >= MAX_CHECKS;
  const groupNames = [...new Set(checks.map((c) => c.group).filter((g): g is string => !!g))];

  const dialogOpen = Boolean(editing) || suggesting;
  useEffect(() => { onDialog?.(dialogOpen); }, [dialogOpen, onDialog]);

  async function save(next: AssignmentCheck[]) {
    setBusy(true);
    setError(null);
    try {
      await onSave(next);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  /** Save one check; "all or nothing" belongs to its group, so it applies to the group's other checks too. */
  function saveOne(check: AssignmentCheck) {
    const next = editing === "new" || editing === null
      ? [...checks, check]
      : checks.map((c) => (c.id === editing.id ? { ...check, id: c.id } : c));
    return onSave(next.map((c) =>
      check.group && c.group === check.group ? { ...c, group_all: !!check.group_all } : c));
  }

  async function remove(check: AssignmentCheck) {
    onDialog?.(true);
    const ok = await confirm({
      title: "Remove this check?",
      message: noun === "assignment" ? "Students' results for it disappear the next time the checks run."
        : "The question is worth the points of the checks that are left.",
      confirmLabel: "Remove check",
      tone: "danger",
      from: { label: checkLabel(check, devices), icon: kindIcon(check.kind) },
      to: { label: "Removed", icon: Trash2 },
      details: [{ label: "Points", value: check.points }],
    });
    onDialog?.(false);
    if (ok) await save(checks.filter((c) => c.id !== check.id));
  }

  return (
    <section className={className} aria-labelledby="checks-title">
      <div className="flex flex-wrap items-center gap-3">
        {/* A real basis, so the buttons wrap below before the text is squeezed. */}
        <div className="min-w-0 flex-1 basis-80">
          <h2 id="checks-title" className="flex items-center gap-1.5 text-sm font-semibold text-fg">
            <Gauge size={14} className="text-accent" aria-hidden="true" /> Automatic checks
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">{about}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" variant="secondary" disabled={busy || devices.length === 0 || full}
            onClick={() => setSuggesting(true)}>
            <ListChecks size={13} aria-hidden="true" /> Suggest from a solution
          </Button>
          <Button type="button" size="sm" variant="secondary" disabled={busy || devices.length === 0 || full}
            onClick={() => setEditing("new")}>
            <Plus size={13} aria-hidden="true" /> Add check
          </Button>
        </div>
      </div>

      {devices.length === 0 ? (
        <p className="mt-3 rounded-md bg-overlay px-3 py-2 text-xs text-fg-muted">
          {noDevices}
        </p>
      ) : checks.length === 0 ? (
        <p className="mt-3 rounded-md bg-overlay px-3 py-2 text-xs text-fg-muted">
          No checks yet. Add one, e.g. &ldquo;PC1 can ping 192.168.2.10&rdquo; or &ldquo;Gi0/1 on SW1 is a trunk
          port&rdquo;, or build the finished lab and let the checks be suggested from it.
        </p>
      ) : (
        <div className="mt-3 overflow-hidden rounded-lg border border-line">
          {grouped(checks, (c) => c.group).map(([group, items]) => (
            <div key={group || "-"} className="border-b border-line last:border-b-0">
              {group && (
                <GroupHeading name={group} all={items.some((c) => c.group_all)}>
                  <span className="ml-auto tabular-nums text-fg-muted">{pts(items.reduce((s, c) => s + c.points, 0))}</span>
                </GroupHeading>
              )}
              <ul className="divide-y divide-line">
                {items.map((c) => {
                  const Icon = kindIcon(c.kind);
                  return (
                    <li key={c.id} className="flex items-center gap-3 px-3 py-2">
                      <Icon size={14} className="shrink-0 text-fg-muted" aria-hidden="true" />
                      <div className="min-w-0 flex-1">
                        <div className="break-words text-sm text-fg sm:truncate">{checkLabel(c, devices)}</div>
                        {c.label && <div className="truncate text-[11px] text-fg-muted">{describeCheck(c, devices)}</div>}
                        {c.hint && (
                          <div className="flex items-center gap-1 truncate text-[11px] text-fg-muted">
                            <Lightbulb size={11} className="shrink-0" aria-label="Hint" /> {c.hint}
                          </div>
                        )}
                      </div>
                      <span className="shrink-0 text-xs tabular-nums text-fg-muted">{pts(c.points)}</span>
                      <button type="button" disabled={busy} onClick={() => setEditing(c)}
                        aria-label={`Edit check: ${checkLabel(c, devices)}`}
                        className="rounded p-1 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-50">
                        <Pencil size={13} aria-hidden="true" />
                      </button>
                      <button type="button" disabled={busy} onClick={() => void remove(c)}
                        aria-label={`Remove check: ${checkLabel(c, devices)}`}
                        className="rounded p-1 text-fg-muted hover:bg-danger/10 hover:text-danger disabled:opacity-50">
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
          <div className="flex flex-wrap justify-end gap-x-3 border-t border-line px-3 py-1.5 text-xs text-fg-muted">
            <span className="tabular-nums">{checks.length}/{MAX_CHECKS} checks</span>
            <span>
              Total <span className="font-semibold tabular-nums text-fg">{total} pts</span>
              {scaledTo !== undefined && <> → scaled to {scaledTo}</>}
            </span>
          </div>
        </div>
      )}

      {children}
      {error && <p role="alert" className="mt-2 text-xs text-danger">{error}</p>}

      <Dialogs outside={nested}>
      {editing && (
        <CheckDialog check={editing === "new" ? null : editing} devices={devices} groups={groupNames}
          groupAll={(g) => checks.some((c) => c.group === g && c.group_all)}
          onClose={() => setEditing(null)} onSave={saveOne} />
      )}
      {suggesting && (
        <SuggestDialog noun={noun} suggest={suggest} room={MAX_CHECKS - checks.length}
          onClose={() => setSuggesting(false)}
          onAdd={(picked) => onSave([...checks, ...(picked as AssignmentCheck[])])} />
      )}
      </Dialogs>
    </section>
  );
}

/** The list's dialogs, moved out of the form the list is in (``outside``). */
function Dialogs({ outside, children }: { outside?: boolean; children: React.ReactNode }) {
  if (!outside) return <>{children}</>;
  // React still passes their submits up to the form around the list: stop them here.
  return createPortal(<div onSubmit={(e) => e.stopPropagation()}>{children}</div>, document.body);
}

// ── Instructor: one check ────────────────────────────────────────────────────

const OPTIONAL = <span className="font-normal normal-case">(optional)</span>;

function Field({ label, optional, wide, children, note }: {
  label: string; optional?: boolean; wide?: boolean; children: React.ReactNode; note?: React.ReactNode;
}) {
  return (
    <label className={"flex flex-col gap-1" + (wide ? " sm:col-span-2" : "")}>
      <span className={LABEL}>{label} {optional && OPTIONAL}</span>
      {children}
      {note && <span className="text-[11px] text-fg-muted">{note}</span>}
    </label>
  );
}

function CheckDialog({ check, devices, groups, groupAll, onClose, onSave }: {
  check: AssignmentCheck | null;
  devices: StarterDevice[];
  /** Groups the assignment's checks already use. */
  groups: string[];
  /** Whether a group is all or nothing. */
  groupAll: (group: string) => boolean;
  onClose: () => void;
  onSave: (check: AssignmentCheck) => Promise<void>;
}) {
  const [kind, setKind] = useState<CheckKind>(check?.kind ?? "ping");
  const [form, setForm] = useState({
    device: check?.device ?? "",
    expect: check?.expect ?? "",
    target: check?.target ?? "",
    command: check?.command ?? "",
    text: check?.text ?? "",
    line: check?.line ?? "",
    section: check?.section ?? "",
    address: check?.address ?? "",
    gateway: check?.gateway ?? "",
    subnet: check?.subnet ?? "",
    interface: check?.interface ?? "",
    status: check?.status ?? "",
    mode: check?.mode ?? "",
    access_vlan: check?.access_vlan ? String(check.access_vlan) : "",
    ip: check?.ip ?? "",
    vlan: check?.vlan ? String(check.vlan) : "",
    name: check?.name ?? "",
    ports: (check?.ports ?? []).join(", "),
    prefix: check?.prefix ?? "",
    source: check?.source ?? "any",
    next_hop: check?.next_hop ?? "",
    neighbor: check?.neighbor ?? "",
    state: check?.state ?? "full",
    area: check?.area ?? "",
    cost: check?.cost ? String(check.cost) : "",
    role: check?.role ?? "",
    passive: check?.passive ?? "",
    network: check?.network ?? "",
    router_id: check?.router_id ?? "",
    abr: check?.abr ?? "",
    asbr: check?.asbr ?? "",
    direction: check?.direction ?? "in",
    protocol: check?.protocol ?? "icmp",
    src: check?.src ?? "",
    dst: check?.dst ?? "",
    port: check?.port ? String(check.port) : "",
    global_ip: check?.global_ip ?? "",
    eui64: check?.eui64 ? "yes" : "",
    fhrp_protocol: (check?.kind === "fhrp" ? check.protocol : "hsrp") as FhrpProtocol,
    fhrp_group: check?.fhrp_group != null ? String(check.fhrp_group) : "1",
    virtual_ip: check?.virtual_ip ?? "",
    remote_protocol: (check?.kind === "remote_access" ? check.protocol : "ssh") as RemoteProtocol,
    username: check?.username ?? "",
    password: check?.password ?? "",
    privileged: check?.privileged ?? "",
    via: check?.via ?? "",
    server: check?.server ?? "",
    snmp_version: check?.version ?? "2c",
    community: check?.community ?? "",
    level: check?.level ?? "priv",
    auth: check?.auth ?? "sha",
    auth_password: check?.auth_password ?? "",
    priv: check?.priv ?? "aes128",
    priv_password: check?.priv_password ?? "",
    object: check?.object ?? "",
    value: check?.value ?? "",
    trap: check?.trap ?? "",
    ospf6: check?.ipv6 ? "yes" : "",
    label: check?.label ?? "",
    hint: check?.hint ?? "",
    group: check?.group ?? "",
    points: String(check?.points ?? 1),
  });
  const [regex, setRegex] = useState(check?.match === "regex");
  const [all, setAll] = useState(!!check?.group_all);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const choices = devicesFor(kind, devices);
  const device = choices.some((d) => d.id === form.device) ? form.device : (choices[0]?.id ?? "");
  const glbpOk = devices.find((d) => d.id === device)?.model === "router";
  const fhrpProtocol: FhrpProtocol = form.fhrp_protocol === "glbp" && !glbpOk ? "hsrp" : form.fhrp_protocol;
  const expects = kind === "fhrp" ? FHRP_EXPECT[fhrpProtocol] : EXPECT[kind];
  const expect = expects.some((e) => e.value === form.expect) ? form.expect : expects[0].value;
  const hostDevice = devices.find((d) => d.id === device);
  const neighbors = devices.filter((d) => d.id !== device && d.model !== "host");
  const neighbor = neighbors.some((d) => d.id === form.neighbor) ? form.neighbor : (neighbors[0]?.id ?? "");
  const set = (key: keyof typeof form) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => {
      setForm((f) => ({ ...f, [key]: e.target.value }));
      setError(null);
    };
  const t = (key: keyof typeof form) => form[key].trim();
  const num = (key: keyof typeof form) => (t(key) ? Number(t(key)) : undefined);
  const lines = (key: "text" | "line") =>
    form[key].split("\n").map((l) => l.trim()).filter(Boolean).join("\n");
  const absent = expect === "absent";

  const byKind: Record<CheckKind, Partial<AssignmentCheck>> = {
    ping: { target: t("target") },
    show: { command: t("command"), text: lines("text"), match: regex ? "regex" : "text" },
    config: { line: lines("line"), section: t("section"), match: regex ? "regex" : "text" },
    address: { address: t("address"), gateway: t("gateway") },
    dhcp: { subnet: t("subnet"), gateway: t("gateway") },
    interface: {
      interface: t("interface"),
      status: form.status as AssignmentCheck["status"],
      mode: (hostDevice?.model === "router" ? "" : form.mode) as AssignmentCheck["mode"],
      access_vlan: form.mode === "access" ? (num("access_vlan") ?? null) : null,
      ip: t("ip"),
    },
    vlan: {
      vlan: num("vlan"),
      ...(absent ? {} : { name: t("name"), ports: form.ports.split(/[,\s]+/).filter(Boolean) }),
    },
    route: { prefix: t("prefix"), source: form.source as AssignmentCheck["source"], next_hop: t("next_hop") },
    neighbor: { neighbor, interface: t("interface") },
    stp_root: { vlan: num("vlan") },
    ospf_neighbor: {
      neighbor,
      interface: t("interface"),
      state: form.state as AssignmentCheck["state"],
      ipv6: form.ospf6 === "yes",
    },
    ospf_interface: {
      interface: t("interface"),
      area: t("area"),
      cost: num("cost") ?? null,
      role: form.role as AssignmentCheck["role"],
      passive: form.passive as AssignmentCheck["passive"],
      network: form.network as AssignmentCheck["network"],
      ipv6: form.ospf6 === "yes",
    },
    ospf_router: {
      router_id: t("router_id"),
      abr: form.abr as AssignmentCheck["abr"],
      asbr: form.asbr as AssignmentCheck["asbr"],
      ipv6: form.ospf6 === "yes",
    },
    acl: {
      interface: t("interface"),
      direction: form.direction as AssignmentCheck["direction"],
      protocol: form.protocol as AssignmentCheck["protocol"],
      src: t("src"),
      dst: t("dst"),
      port: form.protocol === "tcp" || form.protocol === "udp" ? (num("port") ?? null) : null,
    },
    nat: {
      protocol: form.protocol as AssignmentCheck["protocol"],
      src: t("src"),
      dst: t("dst"),
      port: form.protocol === "tcp" || form.protocol === "udp" ? (num("port") ?? null) : null,
      global_ip: expect === "untranslated" ? "" : t("global_ip"),
    },
    ipv6_address: { interface: t("interface"), address: t("address"), eui64: form.eui64 === "yes" },
    ra_guard: { interface: t("interface") },
    fhrp: {
      interface: t("interface"),
      protocol: fhrpProtocol,
      fhrp_group: num("fhrp_group") ?? FHRP_GROUPS[fhrpProtocol][0],
      ipv6: fhrpProtocol !== "glbp" && form.ospf6 === "yes",
      virtual_ip: t("virtual_ip"),
    },
    remote_access: {
      protocol: form.remote_protocol,
      target: t("target"),
      username: t("username"),
      password: form.password,
      privileged: (expect === "login" ? form.privileged : "") as AssignmentCheck["privileged"],
      via: (expect === "login" ? form.via : "") as AssignmentCheck["via"],
    },
    ntp: { server: expect === "synced" ? t("server") : "" },
    snmp: expect === "trap" ? { target: t("target"), trap: form.trap } : {
      target: t("target"),
      version: form.snmp_version as AssignmentCheck["version"],
      ...(form.snmp_version === "3" ? {
        username: t("username"),
        level: form.level as AssignmentCheck["level"],
        ...(form.level !== "noauth" ? { auth: form.auth as AssignmentCheck["auth"], auth_password: form.auth_password } : {}),
        ...(form.level === "priv" ? { priv: form.priv as AssignmentCheck["priv"], priv_password: form.priv_password } : {}),
      } : { community: form.community }),
      object: (expect === "answers" ? form.object : "") as AssignmentCheck["object"],
      value: expect === "answers" && form.object ? t("value") : "",
    },
    file: {
      name: t("name"),
      line: expect === "present" ? lines("line") : "",
      match: expect === "present" && regex && lines("line") ? "regex" : "text",
    },
  };
  const group = form.group.split(/\s+/).filter(Boolean).join(" ");
  const draft: AssignmentCheck = {
    id: check?.id ?? "", kind, device, expect, points: Number(form.points) || 0, label: t("label"),
    ...(t("hint") ? { hint: t("hint") } : {}),
    ...(group ? { group, group_all: all } : {}),
    ...byKind[kind],
  };

  function chooseGroup(e: React.ChangeEvent<HTMLInputElement>) {
    set("group")(e);
    const name = e.target.value.trim();
    if (groups.includes(name)) setAll(groupAll(name));
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!device) {
      setError("The starting lab has no device this kind of check can use.");
      return;
    }
    setBusy(true);
    try {
      const { id, ...rest } = draft;
      await onSave((id ? draft : rest) as AssignmentCheck);
      onClose();
    } catch (err) {
      // "Check 3: …" — the message is about the check being saved.
      const message = Object.values(fieldErrors(err))[0] ?? errorText(err);
      setError(message.replace(/^Check \d+: /, ""));
      setBusy(false);
    }
  }

  const mono = FIELD + " font-mono";
  const multi = FIELD + " min-h-[4.5rem] font-mono";

  return (
    <DialogFrame title={check ? "Edit check" : "Add a check"} icon={Gauge} onClose={onClose} onSubmit={submit} wide
      submit={
        <button type="submit" disabled={busy}
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Saving…" : check ? "Save check" : "Add check"}
        </button>
      }>
      <div className="-mr-2 flex max-h-[65vh] flex-col gap-3 overflow-y-auto pr-2">
        <fieldset>
          <legend className={LABEL}>Kind</legend>
          <div className="mt-1 grid grid-cols-2 gap-2 sm:grid-cols-5">
            {KINDS.map((k) => (
              <button key={k.value} type="button" onClick={() => { setKind(k.value); setError(null); }}
                aria-pressed={kind === k.value}
                className={"flex items-center gap-1.5 rounded-md border px-2 py-2 text-xs font-medium " +
                  (kind === k.value ? "border-accent bg-accent-subtle text-accent" : "border-line text-fg hover:bg-overlay")}>
                <k.icon size={13} className="shrink-0" aria-hidden="true" /> <span className="truncate">{k.label}</span>
              </button>
            ))}
          </div>
          <p className="mt-1 text-[11px] text-fg-muted">{KINDS.find((k) => k.value === kind)!.hint}</p>
        </fieldset>

        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Device">
            <select value={device} onChange={set("device")} className={FIELD}>
              {choices.length === 0 && <option value="">No suitable device</option>}
              {choices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
            </select>
          </Field>
          {expects.length > 1 && (
            <Field label={kind === "show" || kind === "config" ? "Passes when the lines" : "Passes when it"}>
              <select value={expect} onChange={set("expect")} className={FIELD}>
                {expects.map((x) => <option key={x.value} value={x.value}>{x.label}</option>)}
              </select>
            </Field>
          )}
        </div>

        {kind === "ping" && (
          <Field label="Ping this address or name">
            <input value={form.target} onChange={set("target")} placeholder="192.168.2.10, 2001:DB8:2::10 or www.lab.local"
              className={mono} required />
          </Field>
        )}

        {(kind === "show" || kind === "config") && (
          <div className="grid gap-3 sm:grid-cols-2">
            {kind === "show" ? (
              <Field label="Command" wide>
                <input value={form.command} onChange={set("command")} placeholder="show ip route" className={mono} required />
              </Field>
            ) : (
              <Field label="Under the section" optional wide
                note="A line such as interface Gi0/1 or router ospf 1; the lines must be indented under it.">
                <input value={form.section} onChange={set("section")} placeholder="interface GigabitEthernet0/1"
                  className={mono} />
              </Field>
            )}
            <Field label={kind === "show" ? "Lines to look for" : "Configuration lines"} wide
              note={regex
                ? "One pattern per line (Python regular expressions, ignoring case); each must match a line."
                : kind === "show"
                  ? "One per line, up to 10; each must appear in the output (ignoring case and extra spaces)."
                  : "One per line, up to 10; each is matched as a whole line (ignoring case and extra spaces)."}>
              <textarea value={kind === "show" ? form.text : form.line} onChange={set(kind === "show" ? "text" : "line")}
                rows={3} className={multi} required
                placeholder={kind === "show" ? "10.0.2.0/24\nis directly connected" : "switchport mode trunk\nswitchport trunk native vlan 99"} />
            </Field>
            <label className="flex items-center gap-2 text-xs text-fg sm:col-span-2">
              <input type="checkbox" checked={regex} onChange={(e) => setRegex(e.target.checked)} />
              Match patterns (regular expressions), e.g. <code className="rounded bg-overlay px-1">^enable secret\b</code>
            </label>
          </div>
        )}

        {(kind === "address" || kind === "dhcp") && (
          <div className="grid gap-3 sm:grid-cols-2">
            {kind === "address" ? (
              <Field label="Address / prefix">
                <input value={form.address} onChange={set("address")} placeholder="192.168.1.10/24 or 2001:DB8:1::10/64"
                  className={mono} required />
              </Field>
            ) : (
              <Field label="In the subnet" optional>
                <input value={form.subnet} onChange={set("subnet")} placeholder="192.168.1.0/24" className={mono} />
              </Field>
            )}
            <Field label="Default gateway" optional>
              <input value={form.gateway} onChange={set("gateway")} placeholder="192.168.1.1" className={mono} />
            </Field>
          </div>
        )}

        {kind === "interface" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Interface" wide note="Short or long names: Gi0/1, Fa0/24, Vlan10, GigabitEthernet0/0.">
              <input value={form.interface} onChange={set("interface")} placeholder="Gi0/1" className={mono} required />
            </Field>
            <Field label="Status" optional>
              <select value={form.status} onChange={set("status")} className={FIELD}>
                <option value="">Any</option>
                <option value="up">Up</option>
                <option value="down">Down (not shut down)</option>
                <option value="admin-down">Shut down</option>
              </select>
            </Field>
            {hostDevice?.model !== "router" && (
              <Field label="Mode" optional>
                <select value={form.mode} onChange={set("mode")} className={FIELD}>
                  <option value="">Any</option>
                  <option value="access">Access</option>
                  <option value="trunk">Trunk</option>
                  <option value="routed">Routed (no switchport)</option>
                </select>
              </Field>
            )}
            {form.mode === "access" && hostDevice?.model !== "router" && (
              <Field label="Access VLAN" optional>
                <input type="number" min={1} max={4094} value={form.access_vlan} onChange={set("access_vlan")}
                  placeholder="10" className={FIELD + " tabular-nums"} />
              </Field>
            )}
            <Field label="IP address / prefix" optional>
              <input value={form.ip} onChange={set("ip")} placeholder="10.0.10.1/24" className={mono} />
            </Field>
          </div>
        )}

        {(kind === "vlan" || kind === "stp_root") && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="VLAN">
              <input type="number" min={1} max={4094} value={form.vlan} onChange={set("vlan")} placeholder="10"
                className={FIELD + " tabular-nums"} required />
            </Field>
            {kind === "vlan" && !absent && (
              <>
                <Field label="Name" optional>
                  <input value={form.name} onChange={set("name")} placeholder="STAFF" className={mono} />
                </Field>
                <Field label="Access ports" optional wide note="Each must be an access port in this VLAN.">
                  <input value={form.ports} onChange={set("ports")} placeholder="Fa0/1, Fa0/2" className={mono} />
                </Field>
              </>
            )}
          </div>
        )}

        {kind === "route" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Network / prefix">
              <input value={form.prefix} onChange={set("prefix")} placeholder="192.168.2.0/24, 0.0.0.0/0 or 2001:DB8:3::/64"
                className={mono} required />
            </Field>
            <Field label="Kind of route">
              <select value={form.source} onChange={set("source")} className={FIELD}>
                <option value="any">Any</option>
                <option value="connected">Connected</option>
                <option value="static">Static</option>
                <option value="ospf">OSPF (any type)</option>
                <option value="ospf_intra">OSPF intra-area (O)</option>
                <option value="ospf_inter">OSPF inter-area (O IA, IPv6 OI)</option>
                <option value="ospf_external">OSPF external (O E1/E2, IPv6 OE1/OE2)</option>
                <option value="ospf_nssa">OSPF NSSA external (O N1/N2, ON1/ON2)</option>
              </select>
            </Field>
            {!absent && (
              <Field label="Next hop" optional>
                <input value={form.next_hop} onChange={set("next_hop")} placeholder="10.0.0.2 or 2001:DB8:12::2" className={mono} />
              </Field>
            )}
          </div>
        )}

        {kind === "neighbor" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Neighbor">
              <select value={neighbor} onChange={set("neighbor")} className={FIELD}>
                {neighbors.length === 0 && <option value="">No other router or switch</option>}
                {neighbors.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
              </select>
            </Field>
            <Field label="On the port" optional>
              <input value={form.interface} onChange={set("interface")} placeholder="Gi0/1" className={mono} />
            </Field>
          </div>
        )}

        {kind.startsWith("ospf_") && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="OSPF version">
              <select value={form.ospf6} onChange={set("ospf6")} className={FIELD}>
                <option value="">OSPFv2 (IPv4)</option>
                <option value="yes">OSPFv3 (IPv6)</option>
              </select>
            </Field>
          </div>
        )}

        {kind === "ospf_neighbor" && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Neighbor">
              <select value={neighbor} onChange={set("neighbor")} className={FIELD}>
                {neighbors.length === 0 && <option value="">No other router or switch</option>}
                {neighbors.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
              </select>
            </Field>
            {!absent && (
              <Field label="State">
                <select value={form.state} onChange={set("state")} className={FIELD}>
                  <option value="full">FULL</option>
                  <option value="2way">2WAY (DROTHER pair)</option>
                  <option value="any">FULL or 2WAY</option>
                  <option value="exstart">Stuck in EXSTART/EXCHANGE (MTU mismatch)</option>
                </select>
              </Field>
            )}
            <Field label="On the port" optional>
              <input value={form.interface} onChange={set("interface")} placeholder="Gi0/0" className={mono} />
            </Field>
          </div>
        )}

        {kind === "ospf_interface" && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Port">
              <input value={form.interface} onChange={set("interface")} placeholder="Gi0/0 or Vlan10" className={mono}
                required />
            </Field>
            <Field label="Area" optional>
              <input value={form.area} onChange={set("area")} placeholder="0 or 0.0.0.1" className={mono} />
            </Field>
            <Field label="Cost" optional>
              <input type="number" min={1} max={65535} value={form.cost} onChange={set("cost")}
                className={FIELD + " tabular-nums"} />
            </Field>
            <Field label="Role" optional>
              <select value={form.role} onChange={set("role")} className={FIELD}>
                <option value="">Don&apos;t check</option>
                <option value="DR">DR</option>
                <option value="BDR">BDR</option>
                <option value="DROTHER">DROTHER</option>
                <option value="P2P">Point-to-point</option>
              </select>
            </Field>
            <Field label="Passive" optional>
              <select value={form.passive} onChange={set("passive")} className={FIELD}>
                <option value="">Don&apos;t check</option>
                <option value="yes">Passive</option>
                <option value="no">Not passive</option>
              </select>
            </Field>
            <Field label="Network type" optional>
              <select value={form.network} onChange={set("network")} className={FIELD}>
                <option value="">Don&apos;t check</option>
                <option value="broadcast">Broadcast</option>
                <option value="point-to-point">Point-to-point</option>
              </select>
            </Field>
          </div>
        )}

        {kind === "ospf_router" && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Router ID" optional>
              <input value={form.router_id} onChange={set("router_id")} placeholder="1.1.1.1" className={mono} />
            </Field>
            <Field label="Area border router" optional>
              <select value={form.abr} onChange={set("abr")} className={FIELD}>
                <option value="">Don&apos;t check</option>
                <option value="yes">Is an ABR</option>
                <option value="no">Isn&apos;t an ABR</option>
              </select>
            </Field>
            <Field label="AS boundary router" optional>
              <select value={form.asbr} onChange={set("asbr")} className={FIELD}>
                <option value="">Don&apos;t check</option>
                <option value="yes">Is an ASBR</option>
                <option value="no">Isn&apos;t an ASBR</option>
              </select>
            </Field>
          </div>
        )}

        {kind === "acl" && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Applied on the port" note="Router port, subinterface, SVI or routed port.">
              <input value={form.interface} onChange={set("interface")} placeholder="Gi0/1 or Vlan10" className={mono}
                required />
            </Field>
            <Field label="Direction">
              <select value={form.direction} onChange={set("direction")} className={FIELD}>
                <option value="in">In (arriving on the port)</option>
                <option value="out">Out (routed out of the port)</option>
              </select>
            </Field>
            <Field label="Packet">
              <select value={form.protocol} onChange={set("protocol")} className={FIELD}>
                <option value="icmp">Ping (ICMP echo)</option>
                <option value="tcp">TCP connection</option>
                <option value="udp">UDP</option>
                <option value="ip">Any IP</option>
              </select>
            </Field>
            <Field label="From">
              <input value={form.src} onChange={set("src")} placeholder="192.168.1.10" className={mono} required />
            </Field>
            <Field label="To">
              <input value={form.dst} onChange={set("dst")} placeholder="192.168.2.20" className={mono} required />
            </Field>
            {(form.protocol === "tcp" || form.protocol === "udp") && (
              <Field label="Destination port" optional note="80 web, 443 HTTPS, 22 SSH, 23 Telnet, 53 DNS.">
                <input type="number" min={1} max={65535} value={form.port} onChange={set("port")} placeholder="80"
                  className={FIELD + " tabular-nums"} />
              </Field>
            )}
          </div>
        )}

        {kind === "ipv6_address" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Interface" optional={hostDevice?.model === "host"}
              note={hostDevice?.model === "host" ? "Empty: the PC's network port." : "Short or long names: Gi0/1, Gi0/0.10, Vlan10."}>
              <input value={form.interface} onChange={set("interface")} placeholder="Gi0/0" className={mono}
                required={hostDevice?.model !== "host"} />
            </Field>
            <Field label="Kind of address">
              <select value={form.eui64} onChange={set("eui64")} className={FIELD}>
                <option value="">This address</option>
                <option value="yes">EUI-64 in a /64 prefix</option>
              </select>
            </Field>
            <Field label={form.eui64 === "yes" ? "Prefix" : "Address / prefix"} wide
              note={form.eui64 === "yes"
                ? "The interface ID comes from the port's MAC address (ipv6 address ... eui-64, or SLAAC)."
                : "A link-local address needs no prefix length: FE80::1."}>
              <input value={form.address} onChange={set("address")}
                placeholder={form.eui64 === "yes" ? "2001:DB8:1::/64" : "2001:DB8:1::1/64"} className={mono} required />
            </Field>
          </div>
        )}

        {kind === "ra_guard" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Switch port" note="Where the hosts (or a rogue router) are cabled: Fa0/2, Gi1/0/5.">
              <input value={form.interface} onChange={set("interface")} placeholder="Fa0/2" className={mono} required />
            </Field>
          </div>
        )}

        {kind === "fhrp" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Protocol">
              <select value={fhrpProtocol} onChange={set("fhrp_protocol")} className={FIELD}>
                <option value="hsrp">HSRP</option>
                <option value="vrrp">VRRP</option>
                {glbpOk && <option value="glbp">GLBP</option>}
              </select>
            </Field>
            <Field label="Group" note={`${FHRP_GROUPS[fhrpProtocol][0]} to ${FHRP_GROUPS[fhrpProtocol][1]}.`}>
              <input type="number" min={FHRP_GROUPS[fhrpProtocol][0]} max={FHRP_GROUPS[fhrpProtocol][1]}
                value={form.fhrp_group} onChange={set("fhrp_group")} className={mono} required />
            </Field>
            <Field label="Port" note="Where the group is configured: Gi0/0, Gi0/0.10, Vlan10.">
              <input value={form.interface} onChange={set("interface")} placeholder="Gi0/0" className={mono} required />
            </Field>
            {fhrpProtocol !== "glbp" && (
              <Field label="Address family">
                <select value={form.ospf6} onChange={set("ospf6")} className={FIELD}>
                  <option value="">IPv4</option>
                  <option value="yes">IPv6</option>
                </select>
              </Field>
            )}
            <Field label="Virtual address" optional wide
              note={form.ospf6 === "yes" && fhrpProtocol !== "glbp"
                ? "The virtual link-local address (FE80::1) or a global one."
                : "The group's virtual gateway address."}>
              <input value={form.virtual_ip} onChange={set("virtual_ip")}
                placeholder={form.ospf6 === "yes" && fhrpProtocol !== "glbp" ? "FE80::1" : "192.168.1.254"} className={mono} />
            </Field>
          </div>
        )}

        {kind === "remote_access" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Protocol">
              <select value={form.remote_protocol} onChange={set("remote_protocol")} className={FIELD}>
                <option value="ssh">SSH</option>
                <option value="telnet">Telnet</option>
              </select>
            </Field>
            <Field label="Address" note="The router's or switch's address to connect to.">
              <input value={form.target} onChange={set("target")} placeholder="192.168.1.1" className={mono} required />
            </Field>
            <Field label="Username" optional={form.remote_protocol === "telnet"}
              note={form.remote_protocol === "ssh" ? "ssh -l <username>." : "For vty lines with login local."}>
              <input value={form.username} onChange={set("username")} placeholder="admin" className={mono}
                autoComplete="off" required={form.remote_protocol === "ssh"} />
            </Field>
            <Field label="Password" optional note="The lab password the student sets up. It isn't shown in results.">
              <input value={form.password} onChange={set("password")} className={mono} autoComplete="off" />
            </Field>
            {expect === "login" && (
              <Field label="Lands at" optional>
                <select value={form.privileged} onChange={set("privileged")} className={FIELD}>
                  <option value="">Any level</option>
                  <option value="yes">Privileged EXEC (#)</option>
                  <option value="no">User EXEC (&gt;)</option>
                </select>
              </Field>
            )}
            {expect === "login" && (
              <Field label="Authenticated by" optional note="How the login must be checked: the device's own usernames, or an AAA server (aaa new-model).">
                <select value={form.via} onChange={set("via")} className={FIELD}>
                  <option value="">Any method</option>
                  <option value="local">Local user database</option>
                  <option value="tacacs">TACACS+ server</option>
                  <option value="radius">RADIUS server</option>
                </select>
              </Field>
            )}
          </div>
        )}

        {kind === "file" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="File name" note="As the device sends it, e.g. the default r1-confg.">
              <input value={form.name} onChange={set("name")} placeholder="r1-confg" className={mono} required />
            </Field>
            {expect === "present" && (
              <>
                <Field label="Containing the lines" optional wide
                  note={regex
                    ? "One pattern per line (Python regular expressions, ignoring case); each must match a line."
                    : "One per line, up to 10; each is matched as a whole line (ignoring case and extra spaces)."}>
                  <textarea value={form.line} onChange={set("line")} rows={3} className={multi}
                    placeholder={"hostname R1\nip domain-name lab.local"} />
                </Field>
                <label className="flex items-center gap-2 text-xs text-fg sm:col-span-2">
                  <input type="checkbox" checked={regex} onChange={(e) => setRegex(e.target.checked)} />
                  Match patterns (regular expressions)
                </label>
              </>
            )}
          </div>
        )}

        {kind === "snmp" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Agent address" note="The router's or switch's address the Server polls, or the trap comes from.">
              <input value={form.target} onChange={set("target")} placeholder="192.168.1.1" className={mono} required />
            </Field>
            {expect === "trap" ? (
              <Field label="Trap" optional>
                <select value={form.trap} onChange={set("trap")} className={FIELD}>
                  <option value="">Any trap or inform</option>
                  <option value="coldStart">coldStart</option>
                  <option value="linkDown">linkDown</option>
                  <option value="linkUp">linkUp</option>
                  <option value="authenticationFailure">authenticationFailure</option>
                  <option value="ciscoConfigManEvent">Config change (ciscoConfigManEvent)</option>
                </select>
              </Field>
            ) : (
              <>
                <Field label="Version">
                  <select value={form.snmp_version} onChange={set("snmp_version")} className={FIELD}>
                    <option value="2c">SNMPv2c</option>
                    <option value="1">SNMPv1</option>
                    <option value="3">SNMPv3</option>
                  </select>
                </Field>
                {form.snmp_version !== "3" ? (
                  <Field label="Community" note="The lab community the student sets up. It isn't shown in results.">
                    <input value={form.community} onChange={set("community")} className={mono} autoComplete="off" required />
                  </Field>
                ) : (
                  <>
                    <Field label="User">
                      <input value={form.username} onChange={set("username")} placeholder="nms" className={mono}
                        autoComplete="off" required />
                    </Field>
                    <Field label="Security level">
                      <select value={form.level} onChange={set("level")} className={FIELD}>
                        <option value="priv">authPriv</option>
                        <option value="auth">authNoPriv</option>
                        <option value="noauth">noAuthNoPriv</option>
                      </select>
                    </Field>
                    {form.level !== "noauth" && (
                      <Field label="Authentication" note="The lab password isn't shown in results.">
                        <div className="flex gap-2">
                          <select value={form.auth} onChange={set("auth")} className={FIELD + " w-24"} aria-label="Authentication protocol">
                            <option value="sha">SHA</option>
                            <option value="md5">MD5</option>
                          </select>
                          <input value={form.auth_password} onChange={set("auth_password")} className={mono}
                            aria-label="Authentication password" autoComplete="off" required />
                        </div>
                      </Field>
                    )}
                    {form.level === "priv" && (
                      <Field label="Privacy">
                        <div className="flex gap-2">
                          <select value={form.priv} onChange={set("priv")} className={FIELD + " w-28"} aria-label="Privacy protocol">
                            <option value="aes128">AES 128</option>
                            <option value="aes192">AES 192</option>
                            <option value="aes256">AES 256</option>
                            <option value="3des">3DES</option>
                            <option value="des">DES</option>
                          </select>
                          <input value={form.priv_password} onChange={set("priv_password")} className={mono}
                            aria-label="Privacy password" autoComplete="off" required />
                        </div>
                      </Field>
                    )}
                  </>
                )}
                {expect === "answers" && (
                  <>
                    <Field label="Object" optional note="Empty: any answer from the agent (sysName is asked).">
                      <select value={form.object} onChange={set("object")} className={FIELD}>
                        <option value="">Any answer</option>
                        <option value="sysName">sysName</option>
                        <option value="sysLocation">sysLocation</option>
                        <option value="sysContact">sysContact</option>
                      </select>
                    </Field>
                    {form.object && (
                      <Field label="Value" optional note="Ignoring case and extra spaces; empty: any value.">
                        <input value={form.value} onChange={set("value")} className={mono} />
                      </Field>
                    )}
                  </>
                )}
              </>
            )}
          </div>
        )}

        {kind === "ntp" && expect === "synced" && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Server" optional note="The address the clock must follow; empty: any server, or its own (ntp master).">
              <input value={form.server} onChange={set("server")} placeholder="192.168.1.1" className={mono} />
            </Field>
          </div>
        )}

        {kind === "nat" && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Inside host" note="Its private (inside local) address.">
              <input value={form.src} onChange={set("src")} placeholder="192.168.1.10" className={mono} required />
            </Field>
            <Field label="Going to" note="An address out past the outside port.">
              <input value={form.dst} onChange={set("dst")} placeholder="8.8.8.8" className={mono} required />
            </Field>
            <Field label="Packet">
              <select value={form.protocol} onChange={set("protocol")} className={FIELD}>
                <option value="icmp">Ping (ICMP echo)</option>
                <option value="tcp">TCP connection</option>
                <option value="udp">UDP</option>
                <option value="ip">Any IP</option>
              </select>
            </Field>
            {(form.protocol === "tcp" || form.protocol === "udp") && (
              <Field label="Destination port" optional>
                <input type="number" min={1} max={65535} value={form.port} onChange={set("port")} placeholder="443"
                  className={FIELD + " tabular-nums"} />
              </Field>
            )}
            {expect !== "untranslated" && (
              <Field label="Translated to" optional
                note="The inside global address; any address of a pool passes. Empty: any translation.">
                <input value={form.global_ip} onChange={set("global_ip")} placeholder="203.0.113.1" className={mono} />
              </Field>
            )}
          </div>
        )}

        <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
          <Field label="Label students see" optional>
            <input value={form.label} onChange={set("label")} maxLength={200}
              placeholder={describeCheck(draft, devices)} className={FIELD} />
          </Field>
          <Field label="Points">
            <input type="number" min={1} max={100} value={form.points} onChange={set("points")}
              className={FIELD + " tabular-nums"} required />
          </Field>
        </div>
        <Field label="Hint when it fails" optional>
          <input value={form.hint} onChange={set("hint")} maxLength={300}
            placeholder="e.g. Check the trunk between the switches allows VLAN 10." className={FIELD} />
        </Field>
        <div className="grid items-end gap-3 sm:grid-cols-2">
          <Field label="Group" optional>
            <input value={form.group} onChange={chooseGroup} maxLength={60} list="check-groups"
              placeholder="e.g. Part 1: VLANs" className={FIELD} />
            <datalist id="check-groups">
              {groups.map((g) => <option key={g} value={g} />)}
            </datalist>
          </Field>
          {group && (
            <label className="flex items-start gap-2 pb-1 text-xs text-fg">
              <input type="checkbox" className="mt-0.5" checked={all} onChange={(e) => setAll(e.target.checked)} />
              <span>
                All or nothing
                <span className="block text-fg-muted">The group&apos;s points only when every check in it passes.</span>
              </span>
            </label>
          )}
        </div>
      </div>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}

// ── Instructor: checks suggested from a solution lab ─────────────────────────

function SuggestDialog({ noun, suggest, room, onClose, onAdd }: {
  noun: "assignment" | "question";
  suggest: (solutionLabId: string) => Promise<CheckSuggestions>;
  /** How many more checks it can have. */
  room: number;
  onClose: () => void;
  onAdd: (checks: CheckSuggestion["check"][]) => Promise<void>;
}) {
  const [labs, setLabs] = useState<LabSummary[] | null>(null);
  const [labId, setLabId] = useState("");
  const [result, setResult] = useState<{ suggestions: CheckSuggestion[]; unmatched: string[] } | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listLabs()
      .then((all) => {
        // Students' assignment work isn't a solution.
        const mine = all.filter((l) => !l.assignment && l.device_count > 0);
        setLabs(mine);
        setLabId((id) => id || mine[0]?.id || "");
      })
      .catch(() => setLabs([]));
  }, []);

  async function compare() {
    if (!labId) return;
    setBusy(true);
    setError(null);
    try {
      const res = await suggest(labId);
      setResult(res);
      setPicked(new Set(res.suggestions.slice(0, room).map((_, i) => i)));
    } catch (err) {
      setError(Object.values(fieldErrors(err))[0] ?? errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function add() {
    const checks = result!.suggestions.filter((_, i) => picked.has(i)).map((s) => s.check);
    if (checks.length === 0 || checks.length > room) return;
    setBusy(true);
    setError(null);
    try {
      await onAdd(checks);
      onClose();
    } catch (err) {
      setError(Object.values(fieldErrors(err))[0] ?? errorText(err));
      setBusy(false);
    }
  }

  function toggle(indexes: number[], on: boolean) {
    setPicked((p) => {
      const next = new Set(p);
      indexes.forEach((i) => (on ? next.add(i) : next.delete(i)));
      return next;
    });
  }

  const indexed = (result?.suggestions ?? []).map((s, i) => ({ ...s, i }));
  const over = picked.size > room;
  const submitLabel = busy
    ? (result ? "Adding…" : "Starting both labs…")
    : result ? `Add ${picked.size} check${picked.size === 1 ? "" : "s"}` : "Compare";

  return (
    <DialogFrame title="Suggest checks from a solution" icon={ListChecks} onClose={onClose} wide
      onSubmit={(e) => { e.preventDefault(); void (result ? add() : compare()); }}
      submit={
        <button type="submit" disabled={busy || (result ? picked.size === 0 || over : !labId)}
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {submitLabel}
        </button>
      }>
      {!result ? (
        <>
          <p className="text-xs text-fg-muted">
            Build the finished lab from the starting lab (same hostnames), save it, and pick it here. Both labs are
            started and compared: you get a check for each thing the solution has and the starting lab doesn&apos;t,
            to choose from. Passwords become patterns, so any password passes.
          </p>
          <Field label="Solution lab">
            <select value={labId} onChange={(e) => { setLabId(e.target.value); setError(null); }} className={FIELD}
              disabled={busy || !labs}>
              {labs === null && <option value="">Loading your labs…</option>}
              {labs?.length === 0 && <option value="">You have no labs with devices</option>}
              {labs?.map((l) => (
                <option key={l.id} value={l.id}>{l.name} ({l.device_count} device{l.device_count === 1 ? "" : "s"})</option>
              ))}
            </select>
          </Field>
          {busy && <p className="text-xs text-fg-muted" aria-live="polite">This takes a few seconds per lab.</p>}
        </>
      ) : indexed.length === 0 ? (
        <p className="rounded-md bg-overlay px-3 py-2 text-xs text-fg-muted">
          Nothing to suggest: the solution has nothing the checks can see that the starting lab doesn&apos;t, or the{" "}
          {noun} already checks it.
        </p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs text-fg-muted">
            <span>
              {indexed.length} suggestion{indexed.length === 1 ? "" : "s"}. Room for {room} more check{room === 1 ? "" : "s"}.
            </span>
            <button type="button" className="ml-auto text-accent hover:underline"
              onClick={() => toggle(indexed.map((s) => s.i), picked.size < indexed.length)}>
              {picked.size < indexed.length ? "Select all" : "Clear"}
            </button>
          </div>
          <div className="max-h-[50vh] overflow-y-auto rounded-lg border border-line">
            {grouped(indexed, (s) => s.category).map(([category, items]) => {
              const on = items.every((s) => picked.has(s.i));
              return (
                <div key={category} className="border-b border-line last:border-b-0">
                  <label className="flex items-center gap-2 bg-overlay px-3 py-1.5 text-xs font-semibold text-fg">
                    <input type="checkbox" checked={on} onChange={() => toggle(items.map((s) => s.i), !on)} />
                    {category}
                    <span className="ml-auto font-normal tabular-nums text-fg-muted">{items.length}</span>
                  </label>
                  <ul className="divide-y divide-line">
                    {items.map((s) => {
                      const Icon = kindIcon(s.check.kind);
                      return (
                        <li key={s.i}>
                          <label className="flex items-start gap-2 px-3 py-1.5 text-xs text-fg">
                            <input type="checkbox" className="mt-0.5" checked={picked.has(s.i)}
                              onChange={(e) => toggle([s.i], e.target.checked)} />
                            <Icon size={13} className="mt-0.5 shrink-0 text-fg-muted" aria-hidden="true" />
                            <span className="min-w-0 flex-1 break-words">{s.description}</span>
                            <span className="shrink-0 tabular-nums text-fg-muted">{pts(s.check.points)}</span>
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              );
            })}
          </div>
          {result.unmatched.length > 0 && (
            <p className="text-[11px] text-fg-muted">
              Not in the starting lab, so not checked: {result.unmatched.join(", ")}.
            </p>
          )}
          {over && <p className="text-xs text-warn">Pick at most {room}: {noun === "assignment" ? "an" : "a"} {noun} has up to {MAX_CHECKS} checks.</p>}
          <p className="text-[11px] text-fg-muted">You can edit each one afterwards (points, label, hint, group).</p>
        </>
      )}
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}

// ── Results ──────────────────────────────────────────────────────────────────

export function CheckResults({ assignment, submission, devices = [], caption }: {
  assignment: Assignment;
  submission: Submission;
  devices?: StarterDevice[];
  /** Replaces "Checked <when>" in the header (live checks say so). */
  caption?: React.ReactNode;
}) {
  if (!submission.checked_at) return null;
  const byId = new Map<string, CheckResult>(submission.check_results.map((r) => [r.id, r]));
  const all = submission.check_score === submission.check_total;
  return (
    <div className="overflow-hidden rounded-lg border border-line">
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-overlay px-3 py-2 text-xs">
        <span className={"inline-flex items-center gap-1 font-semibold " + (all ? "text-ok" : "text-fg")}>
          <Gauge size={13} aria-hidden="true" />
          {submission.check_score ?? 0}/{submission.check_total ?? 0} points from checks
        </span>
        <span className="ml-auto text-fg-muted">{caption ?? <>Checked {formatWhen(submission.checked_at)}</>}</span>
      </div>
      {submission.check_error && (
        <p role="alert" className="border-b border-line px-3 py-2 text-xs text-danger">
          Your saved lab couldn&apos;t be started: {submission.check_error}
        </p>
      )}
      {grouped(assignment.checks, (c) => c.group).map(([group, items]) => {
        const results = items.map((c) => byId.get(c.id));
        const groupAll = items.some((c) => c.group_all);
        const incomplete = groupAll && results.some((r) => r?.group_failed);
        return (
          <div key={group || "-"} className="border-b border-line last:border-b-0">
            {group && (
              <GroupHeading name={group} all={groupAll}>
                <span className="ml-auto tabular-nums text-fg-muted">
                  {results.reduce((s, r) => s + (r?.earned ?? 0), 0)}/{items.reduce((s, c) => s + c.points, 0)}
                </span>
              </GroupHeading>
            )}
            {incomplete && (
              <p className="border-b border-line bg-warn/10 px-3 py-1.5 text-[11px] text-warn">
                Not every check in this group passes, so none of its points count yet.
              </p>
            )}
            <ul className="divide-y divide-line">
              {items.map((c) => {
                const r = byId.get(c.id);
                return (
                  <li key={c.id} className="flex items-start gap-2 px-3 py-2 text-sm">
                    {!r ? <CircleSlash size={15} className="mt-0.5 shrink-0 text-fg-subtle" aria-label="Not run" />
                      : r.passed ? <CheckCircle2 size={15} className="mt-0.5 shrink-0 text-ok" aria-label="Passed" />
                      : <XCircle size={15} className="mt-0.5 shrink-0 text-danger" aria-label="Failed" />}
                    <div className="min-w-0 flex-1">
                      <div className="text-fg">{checkLabel(c, devices)}</div>
                      <div className="text-[11px] text-fg-muted">
                        {r ? r.detail : "Added after this run. Run the checks again."}
                      </div>
                      {r && !r.passed && c.hint && (
                        <div className="mt-1 flex items-start gap-1 text-[11px] text-fg">
                          <Lightbulb size={12} className="mt-px shrink-0 text-warn" aria-label="Hint" /> {c.hint}
                        </div>
                      )}
                    </div>
                    <span className="shrink-0 text-xs tabular-nums text-fg-muted">
                      {r ? r.earned : 0}/{c.points}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </div>
  );
}
