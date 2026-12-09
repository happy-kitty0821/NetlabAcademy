"use client";

import type { CloudSummary } from "@/lib/simulation-api";

/**
 * What the Internet cloud offers the lab: its ISP addresses (one per port,
 * the customer router's default route), the hosts that answer and the DNS
 * resolvers.  The cloud has no console.
 */
export function CloudPanel({ cloud }: { cloud?: CloudSummary }) {
  if (!cloud) {
    return <p className="p-4 text-xs text-fg-muted">Start the lab to see the Internet cloud.</p>;
  }
  return (
    <div className="h-full overflow-y-auto p-4 text-xs text-fg">
      <p className="mb-3 max-w-2xl text-fg-muted">
        A simulated ISP: nothing leaves the lab. Give the router on a port an address of that
        port&apos;s subnet and a default route to the ISP address. Private sources (10/8, 172.16/12,
        192.168/16) are dropped, so translate them with NAT.
      </p>
      <div className="grid gap-4 md:grid-cols-2">
        <section>
          <h3 className="mb-1.5 text-[11px] font-bold uppercase tracking-wider text-fg-muted">ISP ports</h3>
          <table className="w-full font-mono">
            <tbody>
              {cloud.ports.map((p) => (
                <tr key={p.port} className="border-b border-line">
                  <td className="py-1 pr-3 text-fg-muted">{p.port}</td>
                  <td className="py-1">{p.address}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3 className="mb-1.5 mt-4 text-[11px] font-bold uppercase tracking-wider text-fg-muted">DNS resolvers</h3>
          <p className="font-mono">{cloud.resolvers.join(", ")}</p>
        </section>
        <section>
          <h3 className="mb-1.5 text-[11px] font-bold uppercase tracking-wider text-fg-muted">Hosts that answer</h3>
          <table className="w-full font-mono">
            <tbody>
              {cloud.hosts.map((h) => (
                <tr key={h.address} className="border-b border-line">
                  <td className="py-1 pr-3">{h.address}</td>
                  <td className="py-1 text-fg-muted">{h.name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>
    </div>
  );
}
