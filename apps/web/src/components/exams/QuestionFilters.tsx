"use client";

/**
 * Search and filters for the question bank, also used when adding questions
 * to an exam.  The filters in use are listed under them, each with a button
 * to take it off.  On a phone the filters are folded away behind a button.
 */

import { useEffect, useId, useState } from "react";
import { Search, SlidersHorizontal, X } from "lucide-react";
import { DIFFICULTY_LABEL, KIND_LABEL, plural, type Blueprint, type QuestionFilters as Filters } from "@/lib/exams-api";

const OWNER_LABEL: Record<string, string> = {
  mine: "Written by me", shared: "Shared by others", review: "Waiting for my review",
};

export function QuestionFilters({ filters, onChange, blueprints, topics, withReview }: {
  filters: Filters;
  onChange: (filters: Filters) => void;
  blueprints: Blueprint[];
  topics: string[];
  /** In the bank: questions can also be waiting for the user's review. */
  withReview?: boolean;
}) {
  const asked = filters.search ?? "";
  const [search, setSearch] = useState(asked);
  const [open, setOpen] = useState(false);
  const panel = useId();
  // Changed from outside, such as by "Clear filters".
  const [last, setLast] = useState(asked);
  if (last !== asked) {
    setLast(asked);
    setSearch(asked);
  }

  // Search once typing pauses.
  useEffect(() => {
    if (search === asked) return;
    const timer = setTimeout(() => onChange({ ...filters, search, page: 1 }), 300);
    return () => clearTimeout(timer);
  }, [search, asked, filters, onChange]);

  const set = (changes: Filters) => onChange({ ...filters, ...changes, page: 1 });
  const blueprint = blueprints.find((b) => b.id === filters.track);
  const domains = blueprint?.domains ?? [];
  const labels = [
    ["track", filters.track && (blueprint?.name ?? filters.track)],
    ["domain", filters.domain && (domains.find((d) => d.id === filters.domain)?.name ?? `Domain ${filters.domain}`)],
    ["topic", filters.topic],
    ["kind", filters.kind && KIND_LABEL[filters.kind as keyof typeof KIND_LABEL]],
    ["difficulty", filters.difficulty && DIFFICULTY_LABEL[filters.difficulty as keyof typeof DIFFICULTY_LABEL]],
    ["owner", filters.owner && OWNER_LABEL[filters.owner]],
  ] as const;
  const active = labels.filter((l): l is [typeof l[0], string] => Boolean(l[1]));

  const select = (name: "track" | "domain" | "topic" | "kind" | "difficulty" | "owner") => ({
    value: filters[name] ?? "",
    className: "min-w-0 rounded-md border px-2 py-1.5 text-xs text-fg outline-none focus:border-accent " +
      (filters[name] ? "border-accent/50 bg-accent-subtle/50" : "border-line bg-panel"),
    onChange: (e: React.ChangeEvent<HTMLSelectElement>) =>
      set({ [name]: e.target.value, ...(name === "track" ? { domain: "" } : {}) }),
  });

  return (
    <div className="flex flex-col gap-2">
      <div className="flex gap-2">
        <label className="relative min-w-0 flex-1">
          <span className="sr-only">Search questions</span>
          <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search questions, exhibits and topics"
            className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-8 text-[13px] text-fg outline-none focus:border-accent" />
          {search && (
            <button type="button" aria-label="Clear the search" onClick={() => { setSearch(""); set({ search: "" }); }}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-1 text-fg-muted hover:bg-overlay hover:text-fg">
              <X size={12} aria-hidden="true" />
            </button>
          )}
        </label>
        <button type="button" data-ripple aria-expanded={open} aria-controls={panel} onClick={() => setOpen((o) => !o)}
          aria-label={active.length ? `Filters, ${active.length} in use` : "Filters"}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-line px-2.5 text-xs font-medium text-fg hover:bg-overlay sm:hidden">
          <SlidersHorizontal size={13} aria-hidden="true" /> Filters
          {active.length > 0 && <span className="rounded-full bg-accent px-1.5 text-[10px] font-semibold text-white">{active.length}</span>}
        </button>
      </div>
      <div id={panel} className={(open ? "grid" : "hidden") + " grid-cols-2 gap-2 sm:flex sm:flex-wrap"}>
        <select aria-label="Certification" {...select("track")}>
          <option value="">Any certification</option>
          {blueprints.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
        {domains.length > 0 && (
          <select aria-label="Domain" {...select("domain")}>
            <option value="">Any domain</option>
            {domains.map((d) => <option key={d.id} value={d.id}>{d.id}. {d.name}</option>)}
          </select>
        )}
        <select aria-label="Topic" {...select("topic")}>
          <option value="">Any topic</option>
          {topics.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <select aria-label="Type" {...select("kind")}>
          <option value="">Any type</option>
          {Object.entries(KIND_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <select aria-label="Difficulty" {...select("difficulty")}>
          <option value="">Any difficulty</option>
          {Object.entries(DIFFICULTY_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <select aria-label="Whose questions" {...select("owner")}>
          <option value="">Everyone&apos;s</option>
          <option value="mine">{OWNER_LABEL.mine}</option>
          <option value="shared">{OWNER_LABEL.shared}</option>
          {withReview && <option value="review">{OWNER_LABEL.review}</option>}
        </select>
      </div>
      {active.length > 0 && (
        <ul aria-label={`${plural(active.length, "filter")} in use`} className="flex flex-wrap items-center gap-1.5">
          {active.map(([name, label]) => (
            <li key={name} className="max-w-full">
              <button type="button" data-ripple aria-label={`Take off the filter ${label}`}
                onClick={() => set({ [name]: "", ...(name === "track" ? { domain: "" } : {}) })}
                className="inline-flex max-w-full items-center gap-1 rounded-full bg-accent-subtle py-0.5 pl-2.5 pr-1.5 text-[11px] font-medium text-accent hover:text-accent-strong">
                <span className="truncate">{label}</span> <X size={11} className="shrink-0" aria-hidden="true" />
              </button>
            </li>
          ))}
          <li>
            <button type="button" onClick={() => onChange({ status: filters.status, usable: filters.usable, page: 1 })}
              className="rounded px-1.5 py-0.5 text-[11px] font-medium text-fg-muted underline-offset-2 hover:text-fg hover:underline">
              Clear all
            </button>
          </li>
        </ul>
      )}
    </div>
  );
}
