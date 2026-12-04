"use client";

/**
 * Automatic checks on a lab assignment.
 *
 * ChecksEditor — the instructor's list on the assignment page: add, edit and
 *   remove checks (each saved straight away) and choose whether students may
 *   run them before turning in.
 * CheckResults — pass / fail for each check from the last run on a
 *   student's saved lab, with the points earned.
 */

import { useState } from "react";
import {
  CheckCircle2, CircleSlash, FileCode2, Gauge, Network, Pencil, Plus, Radar, Terminal, Trash2, XCircle,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import {
  checkLabel, describeCheck, formatWhen, updateAssignment,
  type Assignment, type AssignmentCheck, type CheckKind, type StarterDevice, type Submission,
} from "@/lib/assignments-api";
import { errorText, fieldErrors } from "@/lib/users-api";

const KINDS: { value: CheckKind; label: string; icon: LucideIcon; hint: string }[] = [
  { value: "ping", label: "Ping", icon: Radar, hint: "A device can (or can't) reach an address or name." },
  { value: "show", label: "Show output", icon: Terminal, hint: "A show command on a router or switch prints (or doesn't print) some text." },
  { value: "config", label: "Config line", icon: FileCode2, hint: "A router's or switch's running-config has (or lacks) a line." },
  { value: "address", label: "PC address", icon: Network, hint: "A PC or server has an address (and default gateway)." },
];

const EXPECT: Record<CheckKind, { value: string; label: string }[]> = {
  ping: [{ value: "reach", label: "gets replies" }, { value: "fail", label: "gets no reply" }],
  show: [{ value: "contains", label: "contains the text" }, { value: "absent", label: "doesn't contain it" }],
  config: [{ value: "present", label: "is in the config" }, { value: "absent", label: "isn't in the config" }],
  address: [{ value: "set", label: "is set" }],
};

function kindIcon(kind?: CheckKind): LucideIcon {
  return KINDS.find((k) => k.value === kind)?.icon ?? Gauge;
}

function devicesFor(kind: CheckKind, devices: StarterDevice[]) {
  if (kind === "show" || kind === "config") return devices.filter((d) => d.model !== "host");
  if (kind === "address") return devices.filter((d) => d.model === "host");
  return devices;
}

// ── Instructor: the list ─────────────────────────────────────────────────────

export function ChecksEditor({ assignment, onSaved }: {
  assignment: Assignment;
  onSaved: (a: Assignment) => void;
}) {
  const confirm = useConfirm();
  const [editing, setEditing] = useState<AssignmentCheck | "new" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const checks = assignment.checks;
  const devices = assignment.starter_devices;
  const total = checks.reduce((sum, c) => sum + c.points, 0);

  /** Save the checks; throws (for the dialog to show) when refused. */
  async function persist(next: AssignmentCheck[], visible = assignment.checks_visible) {
    onSaved(await updateAssignment(assignment.id, { checks: next, checks_visible: visible }));
  }

  async function save(next: AssignmentCheck[], visible = assignment.checks_visible) {
    setBusy(true);
    setError(null);
    try {
      await persist(next, visible);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove(check: AssignmentCheck) {
    const ok = await confirm({
      title: "Remove this check?",
      message: `Students' results for it disappear the next time the checks run.`,
      confirmLabel: "Remove check",
      tone: "danger",
      from: { label: checkLabel(check, devices), icon: kindIcon(check.kind) },
      to: { label: "Removed", icon: Trash2 },
      details: [{ label: "Points", value: check.points }],
    });
    if (ok) await save(checks.filter((c) => c.id !== check.id));
  }

  return (
    <section className="rounded-xl border border-line bg-panel p-5" aria-labelledby="checks-title">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <h2 id="checks-title" className="flex items-center gap-1.5 text-sm font-semibold text-fg">
            <Gauge size={14} className="text-accent" aria-hidden="true" /> Automatic checks
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">
            Run on each student&apos;s saved lab when they turn it in. Routers and switches count what
            {" "}<code className="rounded bg-overlay px-1">write memory</code> saved. The points suggest a grade; you still return the work.
          </p>
        </div>
        <Button size="sm" variant="secondary" disabled={busy || devices.length === 0} onClick={() => setEditing("new")}>
          <Plus size={13} aria-hidden="true" /> Add check
        </Button>
      </div>

      {devices.length === 0 ? (
        <p className="mt-3 rounded-md bg-overlay px-3 py-2 text-xs text-fg-muted">
          Choose a starting lab with devices (Edit) to add checks: each check names a device in it.
        </p>
      ) : checks.length === 0 ? (
        <p className="mt-3 rounded-md bg-overlay px-3 py-2 text-xs text-fg-muted">
          No checks yet. Add one, e.g. &ldquo;PC1 can ping 192.168.2.10&rdquo; or &ldquo;R1&apos;s configuration has
          {" "}<code>ip route 0.0.0.0 0.0.0.0 10.0.0.2</code>&rdquo;.
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-line rounded-lg border border-line">
          {checks.map((c) => {
            const Icon = kindIcon(c.kind);
            return (
              <li key={c.id} className="flex items-center gap-3 px-3 py-2">
                <Icon size={14} className="shrink-0 text-fg-muted" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm text-fg">{checkLabel(c, devices)}</div>
                  {c.label && <div className="truncate text-[11px] text-fg-muted">{describeCheck(c, devices)}</div>}
                </div>
                <span className="shrink-0 text-xs tabular-nums text-fg-muted">{c.points} pt{c.points === 1 ? "" : "s"}</span>
                <button type="button" disabled={busy} onClick={() => setEditing(c)} aria-label={`Edit check: ${checkLabel(c, devices)}`}
                  className="rounded p-1 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-50">
                  <Pencil size={13} aria-hidden="true" />
                </button>
                <button type="button" disabled={busy} onClick={() => void remove(c)} aria-label={`Remove check: ${checkLabel(c, devices)}`}
                  className="rounded p-1 text-fg-muted hover:bg-danger/10 hover:text-danger disabled:opacity-50">
                  <Trash2 size={13} aria-hidden="true" />
                </button>
              </li>
            );
          })}
          <li className="flex justify-end px-3 py-1.5 text-xs text-fg-muted">
            Total <span className="ml-1 font-semibold tabular-nums text-fg">{total} pts</span>
            <span className="ml-1">→ scaled to {assignment.points}</span>
          </li>
        </ul>
      )}

      {checks.length > 0 && (
        <label className="mt-3 flex items-start gap-2 text-xs text-fg">
          <input type="checkbox" className="mt-0.5" checked={assignment.checks_visible} disabled={busy}
            onChange={(e) => void save(checks, e.target.checked)} />
          <span>
            Students can run the checks before turning in (&ldquo;Check my work&rdquo;)
            <span className="block text-fg-muted">They see each check&apos;s label and whether it passes, not what it looks for. Give a check a label to hide its details.</span>
          </span>
        </label>
      )}
      {error && <p role="alert" className="mt-2 text-xs text-danger">{error}</p>}

      {editing && (
        <CheckDialog check={editing === "new" ? null : editing} devices={devices}
          onClose={() => setEditing(null)}
          onSave={(check) => persist(editing === "new"
            ? [...checks, check]
            : checks.map((c) => (c.id === editing.id ? { ...check, id: c.id } : c)))} />
      )}
    </section>
  );
}

// ── Instructor: one check ────────────────────────────────────────────────────

function CheckDialog({ check, devices, onClose, onSave }: {
  check: AssignmentCheck | null;
  devices: StarterDevice[];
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
    address: check?.address ?? "",
    gateway: check?.gateway ?? "",
    label: check?.label ?? "",
    points: String(check?.points ?? 1),
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const choices = devicesFor(kind, devices);
  const device = choices.some((d) => d.id === form.device) ? form.device : (choices[0]?.id ?? "");
  const expect = EXPECT[kind].some((e) => e.value === form.expect) ? form.expect : EXPECT[kind][0].value;
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    setForm((f) => ({ ...f, [key]: e.target.value }));
    setError(null);
  };

  const draft: AssignmentCheck = {
    id: check?.id ?? "", kind, device, expect, points: Number(form.points) || 0, label: form.label.trim(),
    ...(kind === "ping" ? { target: form.target.trim() } : {}),
    ...(kind === "show" ? { command: form.command.trim(), text: form.text.trim() } : {}),
    ...(kind === "config" ? { line: form.line.trim() } : {}),
    ...(kind === "address" ? { address: form.address.trim(), gateway: form.gateway.trim() } : {}),
  };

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

  return (
    <DialogFrame title={check ? "Edit check" : "Add a check"} icon={Gauge} onClose={onClose} onSubmit={submit} wide
      submit={
        <button type="submit" disabled={busy}
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Saving…" : check ? "Save check" : "Add check"}
        </button>
      }>
      <fieldset>
        <legend className={LABEL}>Kind</legend>
        <div className="mt-1 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {KINDS.map((k) => (
            <button key={k.value} type="button" onClick={() => { setKind(k.value); setError(null); }}
              aria-pressed={kind === k.value}
              className={"flex items-center gap-1.5 rounded-md border px-2.5 py-2 text-xs font-medium " +
                (kind === k.value ? "border-accent bg-accent-subtle text-accent" : "border-line text-fg hover:bg-overlay")}>
              <k.icon size={13} aria-hidden="true" /> {k.label}
            </button>
          ))}
        </div>
        <p className="mt-1 text-[11px] text-fg-muted">{KINDS.find((k) => k.value === kind)!.hint}</p>
      </fieldset>

      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Device</span>
          <select value={device} onChange={set("device")} className={FIELD}>
            {choices.length === 0 && <option value="">No suitable device</option>}
            {choices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
          </select>
        </label>
        {kind !== "address" && (
          <label className="flex flex-col gap-1">
            <span className={LABEL}>Passes when it</span>
            <select value={expect} onChange={set("expect")} className={FIELD}>
              {EXPECT[kind].map((x) => <option key={x.value} value={x.value}>{x.label}</option>)}
            </select>
          </label>
        )}
      </div>

      {kind === "ping" && (
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Ping this address or name</span>
          <input value={form.target} onChange={set("target")} placeholder="192.168.2.10 or www.lab.local"
            className={FIELD + " font-mono"} required />
        </label>
      )}
      {kind === "show" && (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className={LABEL}>Command</span>
            <input value={form.command} onChange={set("command")} placeholder="show ip route"
              className={FIELD + " font-mono"} required />
          </label>
          <label className="flex flex-col gap-1">
            <span className={LABEL}>Text to look for</span>
            <input value={form.text} onChange={set("text")} placeholder="10.0.2.0/24"
              className={FIELD + " font-mono"} required />
          </label>
        </div>
      )}
      {kind === "config" && (
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Configuration line</span>
          <input value={form.line} onChange={set("line")} placeholder="ip route 0.0.0.0 0.0.0.0 10.0.0.2"
            className={FIELD + " font-mono"} required />
          <span className="text-[11px] text-fg-muted">Matched as a whole line, ignoring case and extra spaces.</span>
        </label>
      )}
      {kind === "address" && (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="flex flex-col gap-1">
            <span className={LABEL}>Address / prefix</span>
            <input value={form.address} onChange={set("address")} placeholder="192.168.1.10/24"
              className={FIELD + " font-mono"} required />
          </label>
          <label className="flex flex-col gap-1">
            <span className={LABEL}>Default gateway <span className="font-normal normal-case">(optional)</span></span>
            <input value={form.gateway} onChange={set("gateway")} placeholder="192.168.1.1"
              className={FIELD + " font-mono"} />
          </label>
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Label students see <span className="font-normal normal-case">(optional)</span></span>
          <input value={form.label} onChange={set("label")} maxLength={200}
            placeholder={describeCheck(draft, devices)} className={FIELD} />
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Points</span>
          <input type="number" min={1} max={100} value={form.points} onChange={set("points")}
            className={FIELD + " tabular-nums"} required />
        </label>
      </div>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}

// ── Results ──────────────────────────────────────────────────────────────────

export function CheckResults({ assignment, submission, devices = [] }: {
  assignment: Assignment;
  submission: Submission;
  devices?: StarterDevice[];
}) {
  if (!submission.checked_at) return null;
  const byId = new Map(submission.check_results.map((r) => [r.id, r]));
  const all = submission.check_score === submission.check_total;
  return (
    <div className="rounded-lg border border-line">
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-overlay px-3 py-2 text-xs">
        <span className={"inline-flex items-center gap-1 font-semibold " + (all ? "text-ok" : "text-fg")}>
          <Gauge size={13} aria-hidden="true" />
          {submission.check_score ?? 0}/{submission.check_total ?? 0} points from checks
        </span>
        <span className="ml-auto text-fg-muted">Checked {formatWhen(submission.checked_at)}</span>
      </div>
      {submission.check_error && (
        <p role="alert" className="border-b border-line px-3 py-2 text-xs text-danger">
          Your saved lab couldn&apos;t be started: {submission.check_error}
        </p>
      )}
      <ul className="divide-y divide-line">
        {assignment.checks.map((c) => {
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
}
