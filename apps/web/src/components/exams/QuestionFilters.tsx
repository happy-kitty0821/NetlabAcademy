"use client";

/** Search and filters for the question bank, also used when adding questions to an exam. */

import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { DIFFICULTY_LABEL, KIND_LABEL, type Blueprint, type QuestionFilters as Filters } from "@/lib/exams-api";

const SELECT =
  "min-w-0 rounded-md border border-line bg-panel px-2 py-1.5 text-xs text-fg outline-none focus:border-accent";

export function QuestionFilters({ filters, onChange, blueprints, topics, withStatus }: {
  filters: Filters;
  onChange: (filters: Filters) => void;
  blueprints: Blueprint[];
  topics: string[];
  withStatus?: boolean;
}) {
  const [search, setSearch] = useState(filters.search ?? "");

  // Search once typing pauses.
  useEffect(() => {
    if (search === (filters.search ?? "")) return;
    const timer = setTimeout(() => onChange({ ...filters, search, page: 1 }), 300);
    return () => clearTimeout(timer);
  }, [search, filters, onChange]);

  const set = (changes: Filters) => onChange({ ...filters, ...changes, page: 1 });
  const domains = blueprints.find((b) => b.id === filters.track)?.domains ?? [];

  return (
    <div className="flex flex-col gap-2">
      <label className="relative">
        <span className="sr-only">Search questions</span>
        <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
        <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search questions, exhibits and topics"
          className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-[13px] text-fg outline-none focus:border-accent" />
      </label>
      <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
        <select aria-label="Certification" className={SELECT} value={filters.track ?? ""}
          onChange={(e) => set({ track: e.target.value, domain: "" })}>
          <option value="">Any certification</option>
          {blueprints.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
        {domains.length > 0 && (
          <select aria-label="Domain" className={SELECT + " sm:max-w-56"} value={filters.domain ?? ""}
            onChange={(e) => set({ domain: e.target.value })}>
            <option value="">Any domain</option>
            {domains.map((d) => <option key={d.id} value={d.id}>{d.id}. {d.name}</option>)}
          </select>
        )}
        <select aria-label="Topic" className={SELECT + " sm:max-w-44"} value={filters.topic ?? ""}
          onChange={(e) => set({ topic: e.target.value })}>
          <option value="">Any topic</option>
          {topics.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <select aria-label="Type" className={SELECT} value={filters.kind ?? ""} onChange={(e) => set({ kind: e.target.value })}>
          <option value="">Any type</option>
          {Object.entries(KIND_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <select aria-label="Difficulty" className={SELECT} value={filters.difficulty ?? ""}
          onChange={(e) => set({ difficulty: e.target.value })}>
          <option value="">Any difficulty</option>
          {Object.entries(DIFFICULTY_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        {withStatus && (
          <select aria-label="Status" className={SELECT} value={filters.status ?? ""} onChange={(e) => set({ status: e.target.value })}>
            <option value="">Any status</option>
            <option value="draft">Drafts</option>
            <option value="review">In review</option>
            <option value="published">Published</option>
            <option value="archived">Archived</option>
          </select>
        )}
        <select aria-label="Whose questions" className={SELECT} value={filters.owner ?? ""}
          onChange={(e) => set({ owner: e.target.value })}>
          <option value="">Everyone&apos;s</option>
          <option value="mine">Written by me</option>
          <option value="shared">Shared by others</option>
          {withStatus && <option value="review">Waiting for my review</option>}
        </select>
      </div>
    </div>
  );
}
