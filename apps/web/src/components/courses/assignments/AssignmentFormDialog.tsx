"use client";

/**
 * Set an assignment, or change one: title, instructions, the lab students
 * start from, due date and points.  "Save draft" keeps it hidden from
 * students; "Publish" shows it to them.
 */

import { useEffect, useRef, useState } from "react";
import { ClipboardList, Pencil } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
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
    setBusy(status ?? "save");
    setErrors({});
    setFormError(null);
    const data: Partial<AssignmentInput> = {
      title: form.title,
      instructions: form.instructions,
      due_at: fromLocalInput(form.due),
      points,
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
      wide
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

      <label className="flex flex-col gap-1">
        <span className={LABEL}>Instructions <span className="font-normal normal-case">(optional)</span></span>
        <textarea value={form.instructions} onChange={set("instructions")} rows={5}
          placeholder={"What students should build or configure, and how you'll check it.\ne.g. Bring up OSPF area 0 on R1–R3 so PC1 can ping PC2."}
          className={FIELD + " resize-y"} />
      </label>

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

      {formError && <p role="alert" className="text-xs text-danger">{formError}</p>}
    </DialogFrame>
  );
}
