"use client";

/**
 * Set an assignment, or change one: title, instructions, the lab students
 * start from, due date and points, and what happens after the due date and
 * after turning in (late work, resubmissions).  "Save draft" keeps it hidden from
 * students; "Publish" shows it to them.
 */

import { useEffect, useRef, useState } from "react";
import { ClipboardList, Pencil } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { MarkdownField } from "@/components/ui/Markdown";
import {
  createAssignment, fromLocalInput, toLocalInput, updateAssignment,
  type Assignment, type AssignmentInput, type AssignmentStatus,
} from "@/lib/assignments-api";
import { listLabs, type LabSummary } from "@/lib/lab-api";
import { errorText, fieldErrors } from "@/lib/users-api";

export function AssignmentFormDialog({ courseId, assignment, onSaved, onClose }: {
  courseId: string;
  assignment?: Assignment;
  onSaved: (assignment: Assignment) => void;
  onClose: () => void;
}) {
  const editing = Boolean(assignment);
  const [form, setForm] = useState({
    title: assignment?.title ?? "",
    instructions: assignment?.instructions ?? "",
    // "keep": leave the starter as it is (editing only); "": empty canvas.
    starter: editing ? "keep" : "",
    due: toLocalInput(assignment?.due_at ?? null),
    points: String(assignment?.points ?? 100),
    late: assignment && !assignment.accept_late ? "close" : "accept",
    resubmits: !assignment || assignment.max_resubmits === null ? "any" : assignment.max_resubmits === 0 ? "none" : "limit",
    limit: String(assignment?.max_resubmits || 1),
  });
  const [labs, setLabs] = useState<LabSummary[] | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState<AssignmentStatus | "save" | null>(null);
  const titleRef = useRef<HTMLInputElement>(null);

  useEffect(() => { titleRef.current?.focus(); }, []);
  useEffect(() => {
    listLabs().then(setLabs).catch(() => setLabs([]));
  }, []);

  const set = (field: keyof typeof form) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
      setForm((f) => ({ ...f, [field]: e.target.value }));

  // Labs students work in for assignments are theirs, not starters.
  const starters = (labs ?? []).filter((l) => !l.assignment);
  const started = (assignment?.counts?.started ?? 0) > 0;

  async function save(status?: AssignmentStatus) {
    if (!form.title.trim()) { setErrors({ title: "Give the assignment a title." }); return; }
    const points = Number(form.points);
    if (!Number.isInteger(points) || points < 1 || points > 1000) {
      setErrors({ points: "Points must be a whole number from 1 to 1000." });
      return;
    }
    const limit = Number(form.limit);
    if (form.resubmits === "limit" && (!Number.isInteger(limit) || limit < 1 || limit > 100)) {
      setErrors({ max_resubmits: "Enter a whole number from 1 to 100." });
      return;
    }
    setBusy(status ?? "save");
    setErrors({});
    setFormError(null);
    const data: Partial<AssignmentInput> = {
      title: form.title,
      instructions: form.instructions,
      due_at: fromLocalInput(form.due),
      points,
      accept_late: form.late === "accept",
      max_resubmits: form.resubmits === "any" ? null : form.resubmits === "none" ? 0 : limit,
    };
    if (form.starter !== "keep") data.starter_lab_id = form.starter || null;
    if (status) data.status = status;
    try {
      onSaved(assignment
        ? await updateAssignment(assignment.id, data)
        : await createAssignment(courseId, data as AssignmentInput));
    } catch (err) {
      const fields = fieldErrors(err);
      if (fields.starter_lab_id) fields.starter = fields.starter_lab_id;
      if (fields.due_at) fields.due = fields.due_at;
      setErrors(fields);
      if (!Object.keys(fields).length || fields.detail || fields.status) {
        setFormError(fields.detail ?? fields.status ?? errorText(err));
      }
      setBusy(null);
    }
  }

  const draft = !assignment || assignment.status === "draft";
  const button = "rounded-md border px-3 py-1.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60";

  return (
    <DialogFrame
      title={editing ? "Edit assignment" : "New assignment"}
      icon={editing ? Pencil : ClipboardList}
      onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); void save(editing ? undefined : "draft"); }}
      wide="xl"
      submit={
        <>
          {(editing && !draft) ? (
            <button type="submit" disabled={busy !== null} className={button + " border-accent bg-accent text-white"}>
              {busy ? "Saving…" : "Save changes"}
            </button>
          ) : (
            <>
              <button type="submit" disabled={busy !== null} className={button + " border-line bg-surface text-fg hover:bg-overlay"}>
                {busy === "draft" || busy === "save" ? "Saving…" : editing ? "Save draft" : "Save as draft"}
              </button>
              <button type="button" disabled={busy !== null} onClick={() => void save("published")}
                className={button + " border-accent bg-accent text-white"}>
                {busy === "published" ? "Publishing…" : "Publish"}
              </button>
            </>
          )}
        </>
      }>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Title</span>
        <input ref={titleRef} value={form.title} onChange={set("title")} maxLength={200}
          placeholder="e.g. Lab 3 — Single-area OSPF" className={FIELD}
          aria-invalid={errors.title ? true : undefined} />
        {errors.title && <span role="alert" className="text-[11px] text-danger">{errors.title}</span>}
      </label>

      <MarkdownField label={<>Instructions <span className="font-normal normal-case">(optional)</span></>}
        value={form.instructions} onChange={(instructions) => setForm((f) => ({ ...f, instructions }))} rows={8}
        placeholder={"What students should build or configure, and how you'll check it.\n\n## Tasks\n1. Bring up OSPF area 0 on R1–R3\n2. Make PC1 ping PC2"} />

      <label className="flex flex-col gap-1">
        <span className={LABEL}>Starting lab</span>
        <select value={form.starter} onChange={set("starter")} className={FIELD}
          aria-invalid={errors.starter ? true : undefined}>
          {editing && (
            <option value="keep">
              Keep: {assignment?.starter_lab?.name ?? (assignment?.starter_device_count ? "current starting lab" : "empty canvas")}
            </option>
          )}
          <option value="">Empty canvas — students build from scratch</option>
          {labs === null && <option disabled>Loading your labs…</option>}
          {starters.map((l) => (
            <option key={l.id} value={l.id}>
              {l.name} ({l.device_count} {l.device_count === 1 ? "device" : "devices"})
            </option>
          ))}
        </select>
        <span className="text-[11px] text-fg-muted">
          {editing && started
            ? "Students who already started keep their copy; a new starting lab applies to those who haven't."
            : "Each student gets their own copy to work in. Changes you make to your lab later don't reach them."}
        </span>
        {errors.starter && <span role="alert" className="text-[11px] text-danger">{errors.starter}</span>}
      </label>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_7rem]">
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Due <span className="font-normal normal-case">(optional)</span></span>
          <input type="datetime-local" value={form.due} onChange={set("due")} className={FIELD}
            aria-invalid={errors.due ? true : undefined} />
          {errors.due && <span role="alert" className="text-[11px] text-danger">{errors.due}</span>}
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Points</span>
          <input type="number" min={1} max={1000} value={form.points} onChange={set("points")}
            className={FIELD} aria-invalid={errors.points ? true : undefined} />
          {errors.points && <span role="alert" className="text-[11px] text-danger">{errors.points}</span>}
        </label>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className={LABEL}>After the due date</span>
          <select value={form.late} onChange={set("late")} className={FIELD}>
            <option value="accept">Accept late work, marked late</option>
            <option value="close">Close the assignment</option>
          </select>
          <span className="text-[11px] text-fg-muted">
            {!form.due ? "Applies once you set a due date."
              : form.late === "close" ? "Nothing can be started, turned in or unsubmitted after it. Extensions still work."
              : "Students can still start it and turn it in."}
          </span>
        </label>
        <div className="flex flex-col gap-1">
          <label htmlFor="resubmits" className={LABEL}>Resubmissions</label>
          <div className={form.resubmits === "limit" ? "grid grid-cols-[minmax(0,1fr)_5rem] gap-2" : ""}>
            <select id="resubmits" value={form.resubmits} onChange={set("resubmits")} className={FIELD}>
              <option value="any">As often as they like</option>
              <option value="limit">Up to a limit</option>
              <option value="none">Not allowed</option>
            </select>
            {form.resubmits === "limit" && (
              <input type="number" min={1} max={100} value={form.limit} onChange={set("limit")}
                aria-label="How many resubmissions" className={FIELD}
                aria-invalid={errors.max_resubmits ? true : undefined} />
            )}
          </div>
          <span className="text-[11px] text-fg-muted">
            {form.resubmits === "any" ? "Students can unsubmit, or turn it in again once it's returned."
              : form.resubmits === "none" ? "Students turn it in once and can't unsubmit it."
              : "Each turn-in after the first counts, after unsubmitting too."}
          </span>
          {errors.max_resubmits && <span role="alert" className="text-[11px] text-danger">{errors.max_resubmits}</span>}
        </div>
      </div>

      {formError && <p role="alert" className="text-xs text-danger">{formError}</p>}
    </DialogFrame>
  );
}
