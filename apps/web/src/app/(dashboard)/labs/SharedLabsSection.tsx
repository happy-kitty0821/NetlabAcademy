"use client";

/**
 * Labs other users have shared.  Anyone signed in can open one (to look
 * around and run it) or make a copy of it: the copy is a new private lab of
 * their own, opened straight away, and changing it never touches the
 * original.  Filter by text or by who shared it (instructors or students);
 * 20 labs load at a time.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CopyPlus, Eye, Search } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { copyLab, labErrorText, listSharedLabs, type LabSummary } from "@/lib/lab-api";
import type { Role } from "@/types/api";
import { CopiedFrom, copiesText, formatUpdated } from "./MyLabsSection";

const ROLE_LABEL: Record<Role, string> = { admin: "Admin", instructor: "Instructor", student: "Student" };

export function SharedLabsSection() {
  const router = useRouter();
  const [labs, setLabs] = useState<LabSummary[]>([]);
  const [count, setCount] = useState(0);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");      // debounced query
  const [role, setRole] = useState<Role | "">("");
  const [copyingId, setCopyingId] = useState<string | null>(null);
  // Only the latest request may update the list (filters can change mid-load).
  const requestNo = useRef(0);

  useEffect(() => {
    const t = setTimeout(() => setSearch(query), 300);
    return () => clearTimeout(t);
  }, [query]);

  const load = useCallback(async (pageNo: number) => {
    const mine = ++requestNo.current;
    setLoading(true);
    setError(null);
    try {
      const res = await listSharedLabs({ q: search, role, excludeMine: true, page: pageNo });
      if (mine !== requestNo.current) return;
      setLabs((prev) => (pageNo === 1 ? res.results : [...prev, ...res.results]));
      setCount(res.count);
      setHasMore(!!res.next);
      setPage(pageNo);
    } catch (err) {
      if (mine === requestNo.current) setError(labErrorText(err));
    } finally {
      if (mine === requestNo.current) setLoading(false);
    }
  }, [search, role]);

  useEffect(() => { void load(1); }, [load]);

  async function makeCopy(lab: LabSummary) {
    setCopyingId(lab.id);
    setError(null);
    try {
      const copy = await copyLab(lab.id);
      router.push(`/labs/workspace?lab=${copy.id}`);
    } catch (err) {
      setError(`Could not copy "${lab.name}": ${labErrorText(err)}`);
      setCopyingId(null);
    }
  }

  const filtered = !!search.trim() || !!role;

  return (
    <section aria-labelledby="shared-labs-heading" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="mr-2">
          <h2 id="shared-labs-heading" className="text-sm font-semibold text-fg">
            Shared labs
            {!loading && <span className="ml-1.5 font-normal text-fg-subtle">{count}</span>}
          </h2>
          <p className="text-xs text-fg-muted">
            Shared by instructors and students. Make a copy to work on your own version.
          </p>
        </div>
        <div className="relative min-w-[12rem] flex-1 sm:max-w-xs">
          <Search size={13} aria-hidden="true"
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" />
          <input
            type="search" value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder="Search shared labs" aria-label="Search shared labs by name, description or owner"
            className="h-8 w-full rounded-md border border-line bg-panel pl-8 pr-2 text-xs text-fg placeholder:text-fg-subtle focus:border-accent focus:outline-none"
          />
        </div>
        <select value={role} onChange={(e) => setRole(e.target.value as Role | "")}
          aria-label="Shared by"
          className="h-8 rounded-md border border-line bg-panel px-2 text-xs text-fg focus:border-accent focus:outline-none">
          <option value="">Shared by anyone</option>
          <option value="instructor">Instructors</option>
          <option value="student">Students</option>
          <option value="admin">Admins</option>
        </select>
      </div>

      {error && (
        <p role="alert" className="text-xs text-danger">
          {error}{" "}
          <button className="underline" onClick={() => void load(1)}>Retry</button>
        </p>
      )}

      {loading && labs.length === 0 ? (
        <div className="h-24 animate-pulse rounded-md border border-line bg-overlay" aria-busy="true" />
      ) : labs.length === 0 && !error ? (
        <div className="rounded-md border border-dashed border-line px-6 py-8 text-center">
          <p className="text-sm text-fg">{filtered ? "No shared labs match" : "Nothing shared yet"}</p>
          <p className="mt-1 text-xs text-fg-muted">
            {filtered
              ? "Try another search or clear the filter."
              : "When someone shares a lab, it appears here for everyone to open and copy."}
          </p>
        </div>
      ) : labs.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-line bg-panel">
          <table className="w-full min-w-[44rem] text-left text-xs">
            <thead className="bg-overlay text-[10px] uppercase tracking-wide text-fg-subtle">
              <tr>
                <th className="px-4 py-2 font-semibold">Lab</th>
                <th className="px-3 py-2 font-semibold">Shared by</th>
                <th className="px-3 py-2 text-right font-semibold">Nodes</th>
                <th className="px-3 py-2 text-right font-semibold">Copies</th>
                <th className="px-3 py-2 font-semibold">Updated</th>
                <th className="px-4 py-2"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {labs.map((lab) => (
                <tr key={lab.id} className="border-t border-line align-top hover:bg-overlay">
                  <td className="max-w-[22rem] px-4 py-2.5">
                    <Link href={`/labs/workspace?lab=${lab.id}`}
                      className="block truncate font-medium text-fg hover:text-accent hover:underline">
                      {lab.name}
                    </Link>
                    <p className="mt-0.5 line-clamp-2 text-fg-muted">
                      {lab.description || <span className="text-fg-subtle">No description</span>}
                    </p>
                    <CopiedFrom lab={lab} />
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5">
                    <span className="text-fg">{lab.owner_name}</span>{" "}
                    <Badge variant={lab.owner_role}>{ROLE_LABEL[lab.owner_role] ?? lab.owner_role}</Badge>
                  </td>
                  <td className="px-3 py-2.5 text-right font-mono">{lab.device_count}</td>
                  <td className="px-3 py-2.5 text-right font-mono" title={copiesText(lab.copy_count)}>
                    {lab.copy_count}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-fg-subtle">{formatUpdated(lab.updated_at)}</td>
                  <td className="whitespace-nowrap px-4 py-2 text-right">
                    <Link href={`/labs/workspace?lab=${lab.id}`}>
                      <Button size="sm" variant="ghost" aria-label={`Open ${lab.name}`}
                        title="Open to look around and run it (changes can only be saved as a copy)">
                        <Eye size={12} aria-hidden="true" /> Open
                      </Button>
                    </Link>
                    <Button size="sm" variant="secondary" onClick={() => void makeCopy(lab)}
                      disabled={copyingId !== null} aria-label={`Make a copy of ${lab.name}`}>
                      <CopyPlus size={12} aria-hidden="true" />
                      {copyingId === lab.id ? "Copying…" : "Make a copy"}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {hasMore && (
            <div className="border-t border-line px-4 py-2 text-center">
              <Button size="sm" variant="ghost" onClick={() => void load(page + 1)} disabled={loading}>
                {loading ? "Loading…" : `Show more (${labs.length} of ${count})`}
              </Button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
