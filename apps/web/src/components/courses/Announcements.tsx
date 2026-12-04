"use client";

/**
 * Announcements on a course page.
 *
 * The course's instructor (and administrators) post, edit and delete them;
 * posting notifies every student.  Students read them, newest first; the
 * section stays out of their way while there are none.
 */

import { useCallback, useEffect, useState } from "react";
import { Megaphone, Pencil, Plus, Trash2 } from "lucide-react";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { FIELD, LABEL } from "@/components/courses/CourseDialogs";
import {
  deleteAnnouncement, listAnnouncements, postAnnouncement, updateAnnouncement,
  type Announcement,
} from "@/lib/announcements-api";
import type { Course } from "@/lib/courses-api";
import { timeAgo } from "@/lib/notifications-api";
import { errorText, fieldErrors } from "@/lib/users-api";

const SHOWN = 3;

export function Announcements({ course }: { course: Course }) {
  const confirm = useConfirm();
  const [items, setItems] = useState<Announcement[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [composing, setComposing] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const [fresh, setFresh] = useState<string | null>(null);
  const manager = course.can_manage;
  const archived = course.status === "archived";

  const load = useCallback(async () => {
    setError(null);
    try {
      setItems(await listAnnouncements(course.id));
    } catch (err) {
      setError(errorText(err));
    }
  }, [course.id]);

  useEffect(() => { void load(); }, [load]);

  // Opened from a notification (".../courses/<id>#announcements"): bring it into view.
  useEffect(() => {
    if (items && window.location.hash === "#announcements") {
      document.getElementById("announcements")?.scrollIntoView({ block: "start" });
    }
  }, [items]);

  async function remove(a: Announcement) {
    const ok = await confirm({
      title: `Delete “${a.title}”?`,
      message: "Students won't see it on the course page any more. Notifications already sent stay in their inbox.",
      confirmLabel: "Delete announcement",
      tone: "danger",
      from: { label: a.title, icon: Megaphone },
      to: { label: "Deleted", icon: Trash2 },
    });
    if (!ok) return;
    try {
      await deleteAnnouncement(a.id);
      setItems((list) => (list ?? []).filter((x) => x.id !== a.id));
    } catch (err) {
      setError(errorText(err));
    }
  }

  // Students don't need an empty box.
  if (!manager && (items === null || items.length === 0) && !error) return null;

  const shown = all ? items ?? [] : (items ?? []).slice(0, SHOWN);
  return (
    <section id="announcements" className="scroll-mt-4 space-y-3 rounded-xl border border-line bg-panel p-4"
      aria-labelledby="announcements-title">
      <div className="flex items-center gap-2">
        <Megaphone size={14} className="text-accent" aria-hidden="true" />
        <h2 id="announcements-title" className="flex-1 text-sm font-semibold text-fg">
          Announcements
          {items && items.length > 0 && <span className="ml-1.5 font-normal text-fg-muted">{items.length}</span>}
        </h2>
        {manager && !archived && !composing && (
          <button type="button" data-ripple onClick={() => { setComposing(true); setEditing(null); }}
            className="inline-flex items-center gap-1.5 rounded border border-line px-3 py-1.5 text-xs font-medium text-fg transition-colors hover:border-accent hover:bg-overlay">
            <Plus size={13} aria-hidden="true" /> New
          </button>
        )}
      </div>

      {composing && (
        <Composer submitLabel="Post" busyLabel="Posting…"
          note={`Every student in ${course.code || "the course"} gets a notification.`}
          onCancel={() => setComposing(false)}
          onSave={async (data) => {
            const created = await postAnnouncement(course.id, data);
            setItems((list) => [created, ...(list ?? [])]);
            setFresh(created.id);
            setComposing(false);
          }} />
      )}

      {error ? (
        <p role="alert" className="py-4 text-center text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      ) : items === null ? (
        <div className="h-16 animate-pulse rounded-lg bg-overlay" aria-busy="true" />
      ) : items.length === 0 ? (
        !composing && (
          <p className="rounded-lg border border-dashed border-line px-4 py-6 text-center text-xs text-fg-muted">
            Nothing posted yet. Use announcements for room changes, reminders and lab tips. Students get each one as a notification.
          </p>
        )
      ) : (
        <ul className="divide-y divide-line">
          {shown.map((a) => (
            <li key={a.id} className={"py-3 first:pt-1 " + (a.id === fresh ? "settle-in" : "")}>
              {editing === a.id ? (
                <Composer initial={a} submitLabel="Save" busyLabel="Saving…"
                  note="Editing doesn't send a new notification."
                  onCancel={() => setEditing(null)}
                  onSave={async (data) => {
                    const updated = await updateAnnouncement(a.id, data);
                    setItems((list) => (list ?? []).map((x) => (x.id === a.id ? updated : x)));
                    setEditing(null);
                  }} />
              ) : (
                <article className="flex gap-3">
                  <div className="min-w-0 flex-1">
                    <h3 className="break-words text-sm font-semibold text-fg">{a.title}</h3>
                    {a.body && <p className="mt-1 whitespace-pre-line break-words text-sm text-fg-muted">{a.body}</p>}
                    <p className="mt-1.5 text-[11px] text-fg-subtle">
                      {a.author ? (a.author.full_name || a.author.email) : "Instructor"} ·{" "}
                      <time dateTime={a.created_at} title={new Date(a.created_at).toLocaleString()}>{timeAgo(a.created_at)}</time>
                      {a.edited && " · edited"}
                    </p>
                  </div>
                  {manager && !archived && (
                    <div className="flex shrink-0 items-start gap-0.5">
                      <button type="button" data-ripple onClick={() => { setEditing(a.id); setComposing(false); }}
                        aria-label={`Edit ${a.title}`} title="Edit"
                        className="rounded-md p-1.5 text-fg-muted hover:bg-overlay hover:text-fg">
                        <Pencil size={13} />
                      </button>
                      <button type="button" data-ripple onClick={() => void remove(a)}
                        aria-label={`Delete ${a.title}`} title="Delete"
                        className="rounded-md p-1.5 text-fg-muted hover:bg-danger/10 hover:text-danger">
                        <Trash2 size={13} />
                      </button>
                    </div>
                  )}
                </article>
              )}
            </li>
          ))}
        </ul>
      )}

      {items && items.length > SHOWN && (
        <button type="button" onClick={() => setAll((v) => !v)} className="text-xs font-medium text-accent hover:underline">
          {all ? "Show fewer" : `Show all ${items.length}`}
        </button>
      )}
    </section>
  );
}

function Composer({ initial, submitLabel, busyLabel, note, onCancel, onSave }: {
  initial?: Announcement;
  submitLabel: string;
  busyLabel: string;
  note: string;
  onCancel: () => void;
  onSave: (data: { title: string; body: string }) => Promise<void>;
}) {
  const [title, setTitle] = useState(initial?.title ?? "");
  const [body, setBody] = useState(initial?.body ?? "");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) return setErrors({ title: "Give the announcement a title." });
    setBusy(true);
    setErrors({});
    try {
      await onSave({ title: title.trim(), body: body.trim() });
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="settle-in space-y-2 rounded-lg border border-line bg-overlay/60 p-3"
      onKeyDown={(e) => { if (e.key === "Escape") onCancel(); }}>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Title</span>
        <input value={title} maxLength={200} autoFocus placeholder="e.g. Lab 3 moved to Thursday"
          onChange={(e) => { setTitle(e.target.value); setErrors({}); }}
          className={FIELD} aria-invalid={errors.title ? true : undefined} />
        {errors.title && <span role="alert" className="text-[11px] text-danger">{errors.title}</span>}
      </label>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Message <span className="font-normal normal-case">(optional)</span></span>
        <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={4} maxLength={5000}
          className={FIELD + " resize-y"} aria-invalid={errors.body ? true : undefined} />
        {errors.body && <span role="alert" className="text-[11px] text-danger">{errors.body}</span>}
      </label>
      {errors.form && <p role="alert" className="text-xs text-danger">{errors.form}</p>}
      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
        <p className="flex-1 text-[11px] text-fg-muted">{note}</p>
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onCancel}
            className="rounded-md border border-line bg-surface px-3 py-1.5 text-xs text-fg hover:bg-overlay">
            Cancel
          </button>
          <button type="submit" data-ripple disabled={busy}
            className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
            {busy ? busyLabel : submitLabel}
          </button>
        </div>
      </div>
    </form>
  );
}
