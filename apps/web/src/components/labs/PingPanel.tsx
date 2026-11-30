"use client";

/**
 * PingPanel — form for issuing a ping from the host whose console it sits
 * on, and displaying the result.
 */

import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { PingResultData, runPing } from "@/lib/simulation-api";
import { Badge } from "@/components/ui/Badge";
import { CheckCircle2, XCircle, Activity } from "lucide-react";

interface PingPanelProps {
  sessionId: string | null;
  deviceId: string;          // the host that sends the pings
  hostname: string;
  /** The ping ran: the packet trace reads its events. */
  onTraceUpdate: () => void;
}

export function PingPanel({ sessionId, deviceId, hostname, onTraceUpdate }: PingPanelProps) {
  const [targetIp, setTargetIp] = useState("");
  const [count, setCount] = useState(4);
  const [result, setResult] = useState<PingResultData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handlePing(e: React.FormEvent) {
    e.preventDefault();
    if (!sessionId || !targetIp.trim()) return;
    setError(null);
    setLoading(true);

    try {
      const response = await runPing(sessionId, deviceId, targetIp.trim(), count);
      setResult(response.ping);
      onTraceUpdate();
    } catch (err) {
      const apiErr = err as { error?: { message?: string } };
      setError(apiErr?.error?.message ?? "Ping failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-3">
      <form onSubmit={handlePing} className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <div className="flex flex-col gap-1">
            <span className="text-xs font-medium text-fg-muted uppercase tracking-wide">
              Source device
            </span>
            <span className="px-3 py-2 text-sm rounded-md bg-overlay text-fg border border-line truncate">
              {hostname}
            </span>
          </div>
          <Input
            label="Target IP"
            type="text"
            value={targetIp}
            onChange={(e) => setTargetIp(e.target.value)}
            placeholder="e.g. 192.168.1.1"
            disabled={loading || !sessionId}
          />
        </div>
        <div className="flex items-end gap-3">
          <div className="w-24">
            <Input
              label="Count"
              type="number"
              value={count}
              onChange={(e) => setCount(parseInt(e.target.value) || 1)}
              min={1}
              max={100}
              disabled={loading || !sessionId}
            />
          </div>
          <Button type="submit" loading={loading} disabled={!sessionId || !targetIp.trim()}>
            <Activity size={13} aria-hidden="true" />
            Run ping
          </Button>
        </div>
      </form>

      {/* Error */}
      {error && (
        <div
          role="alert"
          className="rounded-md px-3 py-2 text-sm bg-danger/10 border border-danger/25 text-danger"
        >
          {error}
        </div>
      )}

      {/* Result */}
      {result && (
        <div className="rounded-md border border-line bg-overlay p-3">
          <div className="flex items-center gap-2 mb-2">
            <span className="text-xs font-medium text-fg-muted">
              Ping {result.target_ip}
            </span>
            <Badge variant={result.received > 0 ? "success" : "error"}>
              {result.received}/{result.sent} received
            </Badge>
          </div>
          <ul className="space-y-0.5">
            {result.results.map((r) => (
              <li
                key={r.sequence}
                className="flex items-center gap-2 text-xs font-mono"
              >
                {r.success ? (
                  <CheckCircle2
                    size={12}
                    className="text-ok"
                    aria-hidden="true"
                  />
                ) : (
                  <XCircle
                    size={12}
                    className="text-danger"
                    aria-hidden="true"
                  />
                )}
                <span className="text-fg-muted">
                  seq={r.sequence}
                </span>
                {r.success && r.rtt_ticks !== null && (
                  <span className="text-fg-subtle">
                    rtt={r.rtt_ticks} ticks
                  </span>
                )}
                {r.drop_reason && (
                  <span className="text-danger">
                    {r.drop_reason}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
