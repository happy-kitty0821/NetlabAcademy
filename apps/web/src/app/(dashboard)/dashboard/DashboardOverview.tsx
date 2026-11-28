"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { BookOpen, Cable, FlaskConical, Plus, Server, Shapes } from "lucide-react";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { listLabs, type LabSummary } from "@/lib/lab-api";

function formatUpdated(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  });
}

/** Dashboard body: real numbers from the user's saved labs. */
export function DashboardOverview() {
  const [labs, setLabs] = useState<LabSummary[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    listLabs()
      .then((list) => setLabs([...list].sort((a, b) => b.updated_at.localeCompare(a.updated_at))))
      .catch(() => setError(true));
  }, []);

  const stats = [
    { label: "Saved labs", value: labs?.length, icon: FlaskConical, color: "text-accent" },
    { label: "Devices in your labs", value: labs?.reduce((n, l) => n + l.device_count, 0), icon: Server, color: "text-ok" },
    { label: "Cables in your labs", value: labs?.reduce((n, l) => n + l.link_count, 0), icon: Cable, color: "text-warn" },
  ];

  return (
    <>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {stats.map(({ label, value, icon: Icon, color }) => (
          <Card key={label}>
            <CardBody className="flex items-center gap-3 py-4">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-overlay" aria-hidden="true">
                <Icon size={16} className={color} />
              </div>
              <div className="min-w-0">
                <p className="text-xl font-semibold leading-none text-fg">
                  {value ?? <span className="inline-block h-5 w-8 animate-pulse rounded bg-overlay align-middle" />}
                </p>
                <p className="mt-0.5 truncate text-xs text-fg-muted">{label}</p>
              </div>
            </CardBody>
          </Card>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card>
            <CardHeader>
              <h2 className="text-sm font-semibold text-fg">Recently edited labs</h2>
            </CardHeader>
            <CardBody>
              {error ? (
                <p className="py-8 text-center text-sm text-danger">Could not load your labs.</p>
              ) : labs === null ? (
                <ul className="space-y-3" aria-busy="true">
                  {[0, 1, 2].map((i) => <li key={i} className="h-5 animate-pulse rounded bg-overlay" />)}
                </ul>
              ) : labs.length === 0 ? (
                <div className="flex flex-col items-center gap-2 py-8 text-center">
                  <Shapes size={20} className="text-fg-subtle" aria-hidden="true" />
                  <p className="max-w-xs text-sm text-fg-muted">
                    No saved labs yet. Build a topology in the workspace and save it.
                  </p>
                </div>
              ) : (
                <ul role="list" className="divide-y divide-line">
                  {labs.slice(0, 5).map((lab) => (
                    <li key={lab.id} className="flex items-center justify-between gap-3 py-2.5 text-sm">
                      <Link href={`/labs/workspace?lab=${lab.id}`} className="truncate font-medium text-fg hover:text-accent">
                        {lab.name}
                      </Link>
                      <span className="shrink-0 text-xs text-fg-subtle">
                        {lab.device_count} devices · {formatUpdated(lab.updated_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </CardBody>
          </Card>
        </div>

        <div>
          <Card>
            <CardHeader>
              <h2 className="text-sm font-semibold text-fg">Jump to</h2>
            </CardHeader>
            <CardBody className="flex flex-col gap-1">
              <QuickLink href="/labs/workspace?new=1" icon={Plus} label="New lab" />
              <QuickLink href="/labs" icon={FlaskConical} label="All labs" />
              <QuickLink href="/courses" icon={BookOpen} label="Courses" />
            </CardBody>
          </Card>
        </div>
      </div>
    </>
  );
}

function QuickLink({ href, icon: Icon, label }: { href: string; icon: React.ElementType; label: string }) {
  return (
    <Link href={href}
      className="flex items-center gap-2.5 rounded-md px-3 py-2.5 text-sm text-fg-muted transition-colors hover:bg-overlay hover:text-fg">
      <Icon size={14} className="text-accent" aria-hidden="true" />
      {label}
    </Link>
  );
}
