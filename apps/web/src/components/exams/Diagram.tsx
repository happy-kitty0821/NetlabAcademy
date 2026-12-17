"use client";

/**
 * A network diagram shown with a question, and the part of the question form
 * that takes one from a lab.
 *
 * It is drawn like the lab canvas, but it is only a picture: nothing to open
 * or move.  The same devices and cables are listed as text underneath, for
 * screen readers and small screens.
 */

import { useEffect, useRef, useState } from "react";
import { ChevronRight, Trash2 } from "lucide-react";
import { FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { DeviceTile, NODE_TILE } from "@/components/labs/FlowNodes";
import { DEFAULT_DEVICE_CATALOG } from "@/lib/deviceTypes";
import { diagramFromLab, linkText, type Diagram, type DiagramLink, type DiagramNode } from "@/lib/diagram";
import { getLab, listLabs, type LabSummary } from "@/lib/lab-api";
import { errorText } from "@/lib/users-api";

const HALF = NODE_TILE / 2;
const PARALLEL_GAP = 14;

const iconOf = (type: string) => DEFAULT_DEVICE_CATALOG.find((d) => d.id === type)?.icon ?? "pc";

/** Where a cable runs, and where its labels go. */
function lineOf(diagram: Diagram, link: DiagramLink, nodes: Map<string, DiagramNode>) {
  const a = nodes.get(link.a);
  const b = nodes.get(link.b);
  if (!a || !b || a === b) return null;
  const same = diagram.links.filter((l) => (l.a === link.a && l.b === link.b) || (l.a === link.b && l.b === link.a));
  const len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
  const ux = (b.x - a.x) / len;
  const uy = (b.y - a.y) / len;
  const offset = (same.indexOf(link) - (same.length - 1) / 2) * PARALLEL_GAP * (link.a > link.b ? -1 : 1);
  const ox = -uy * offset;
  const oy = ux * offset;
  const edge = (HALF + 2) / Math.max(Math.abs(ux), Math.abs(uy));
  const room = len - 2 * edge;
  if (room <= 0) return null;
  // A cable leaving downwards passes the device's own name first.
  const gap = (node: DiagramNode, down: number) =>
    Math.min(room * 0.35, 26 + (down > 0.5 ? (node.note ? 30 : 16) : 0));
  const at = (distance: number) => ({ x: a.x + ox + ux * distance, y: a.y + oy + uy * distance });
  return {
    from: at(edge), to: at(len - edge), middle: at(len / 2),
    portA: at(edge + gap(a, uy)), portB: at(len - edge - gap(b, -uy)),
  };
}

export function DiagramView({ diagram, title = "Network diagram" }: { diagram: Diagram | null | undefined; title?: string }) {
  if (!diagram?.nodes.length) return null;
  const { nodes, links } = diagram;
  const byId = new Map(nodes.map((n) => [n.id, n]));
  // Room for the names, which can be wider than the icons.
  const wide = (n: DiagramNode) => Math.max(HALF, n.label.length * 4, n.note.length * 3.4) + 10;
  const left = Math.min(...nodes.map((n) => n.x - wide(n)));
  const right = Math.max(...nodes.map((n) => n.x + wide(n)));
  const top = Math.min(...nodes.map((n) => n.y)) - HALF - 10;
  const bottom = Math.max(...nodes.map((n) => n.y + (n.note ? 34 : 20))) + HALF + 4;
  const width = right - left;
  const height = bottom - top;
  const halo = { paintOrder: "stroke", strokeWidth: 5, strokeLinejoin: "round" } as const;

  return (
    <figure className="overflow-hidden rounded-lg border border-line">
      <figcaption className="border-b border-line bg-overlay px-3 py-1 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
        {title}
      </figcaption>
      <div className="overflow-x-auto bg-panel p-3" tabIndex={0} role="group" aria-label={title}>
        <svg viewBox={`${left} ${top} ${width} ${height}`} role="img"
          aria-label={`${nodes.length} devices and ${links.length} cables, listed as text below`}
          className="mx-auto block h-auto w-full" style={{ maxWidth: width, minWidth: Math.min(width, 440), maxHeight: 560 }}>
          {links.map((link, i) => {
            const line = lineOf(diagram, link, byId);
            if (!line) return null;
            return (
              <g key={i} textAnchor="middle">
                <line x1={line.from.x} y1={line.from.y} x2={line.to.x} y2={line.to.y} className="stroke-fg-muted" strokeWidth={2} />
                {diagram.ports && ([[line.portA, link.port_a], [line.portB, link.port_b]] as const).map(([at, text], end) => text && (
                  <text key={end} x={at.x} y={at.y + 3.5} style={halo} className="fill-fg stroke-panel font-mono text-[10px] font-semibold">{text}</text>
                ))}
                {link.note && (
                  <text x={line.middle.x} y={line.middle.y + 4} style={halo} className="fill-accent stroke-panel text-[11px] font-semibold">{link.note}</text>
                )}
              </g>
            );
          })}
          {nodes.map((n) => (
            <g key={n.id} transform={`translate(${n.x} ${n.y})`} textAnchor="middle">
              <g transform={`translate(${-HALF} ${-HALF})`}><DeviceTile kind={iconOf(n.type)} /></g>
              <text y={HALF + 15} style={halo} className="fill-fg stroke-panel text-[12px] font-semibold">{n.label}</text>
              {n.note && <text y={HALF + 29} style={halo} className="fill-fg-muted stroke-panel text-[11px]">{n.note}</text>}
            </g>
          ))}
        </svg>
      </div>
      <details className="group border-t border-line text-xs">
        <summary className="flex cursor-pointer list-none items-center gap-1 px-3 py-1.5 font-medium text-fg-muted hover:bg-overlay [&::-webkit-details-marker]:hidden">
          <ChevronRight size={12} className="transition-transform group-open:rotate-90" aria-hidden="true" /> Diagram as text
        </summary>
        <div className="grid grid-cols-1 gap-3 px-4 pb-3 pt-1 text-fg sm:grid-cols-2">
          <div>
            <p className="mb-1 font-semibold">Devices</p>
            <ul className="list-disc space-y-0.5 pl-4">
              {nodes.map((n) => <li key={n.id} className="break-words">{n.label || "Device"}{n.note && `: ${n.note}`}</li>)}
            </ul>
          </div>
          {links.length > 0 && (
            <div>
              <p className="mb-1 font-semibold">Cables</p>
              <ul className="list-disc space-y-0.5 pl-4">
                {links.map((l, i) => <li key={i} className="break-words">{linkText(diagram, l)}</li>)}
              </ul>
            </div>
          )}
        </div>
      </details>
    </figure>
  );
}

const KEEP = "keep";

/** In the question form: choose a lab to draw, then change what the diagram says. */
export function DiagramField({ diagram, error, onChange }: {
  diagram: Diagram | null;
  error?: string;
  onChange: (diagram: Diagram | null) => void;
}) {
  const [labs, setLabs] = useState<LabSummary[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const wanted = useRef("");

  useEffect(() => {
    listLabs()
      .then((all) => setLabs(all.filter((l) => !l.assignment && l.device_count > 0)))
      .catch(() => setLabs([]));
  }, []);

  async function choose(id: string) {
    wanted.current = id;
    setProblem(null);
    if (id === KEEP) return;
    if (!id) return onChange(null);
    setBusy(true);
    try {
      const lab = await getLab(id);
      if (wanted.current === id) onChange(diagramFromLab(lab.topology));
    } catch (err) {
      if (wanted.current === id) setProblem(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const node = (index: number, changes: Partial<DiagramNode>) =>
    diagram && onChange({ ...diagram, nodes: diagram.nodes.map((n, i) => (i === index ? { ...n, ...changes } : n)) });
  const link = (index: number, changes: Partial<DiagramLink>) =>
    diagram && onChange({ ...diagram, links: diagram.links.map((l, i) => (i === index ? { ...l, ...changes } : l)) });

  return (
    <div className="space-y-2">
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Network diagram <span className="font-normal normal-case">(optional)</span></span>
        <span className="flex items-center gap-2">
          <select value={diagram ? KEEP : ""} disabled={!labs || busy} className={FIELD} onChange={(e) => void choose(e.target.value)}>
            <option value="">{busy ? "Drawing the lab…" : "No diagram"}</option>
            {diagram && <option value={KEEP}>The diagram below</option>}
            {labs && labs.length > 0 && (
              <optgroup label="Draw one of your labs">
                {labs.map((l) => <option key={l.id} value={l.id}>{l.name} · {l.device_count} device{l.device_count === 1 ? "" : "s"}</option>)}
              </optgroup>
            )}
          </select>
        </span>
      </label>
      {(problem ?? error) && <p role="alert" className="text-[11px] text-danger">{problem ?? error}</p>}
      {diagram && (
        <>
          <DiagramView diagram={diagram} title="Diagram" />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex items-center gap-2 text-xs text-fg-muted">
              <input type="checkbox" checked={diagram.ports} onChange={(e) => onChange({ ...diagram, ports: e.target.checked })} />
              Show the port names
            </label>
            <button type="button" data-ripple onClick={() => { wanted.current = ""; onChange(null); }}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-danger hover:bg-danger/10">
              <Trash2 size={12} aria-hidden="true" /> Remove the diagram
            </button>
          </div>
          <details className="group rounded-lg border border-line text-xs">
            <summary className="flex cursor-pointer list-none items-center gap-1 rounded-lg px-3 py-2 font-medium text-fg-muted hover:bg-overlay [&::-webkit-details-marker]:hidden">
              <ChevronRight size={12} className="transition-transform group-open:rotate-90" aria-hidden="true" /> Change the names and notes
            </summary>
            <div className="space-y-3 border-t border-line p-3">
              <div className="space-y-1.5">
                <p className="text-fg-muted">Devices: the name, and a note such as an address.</p>
                {diagram.nodes.map((n, i) => (
                  <div key={n.id} className="grid grid-cols-2 gap-2">
                    <input value={n.label} maxLength={40} aria-label={`Name of device ${i + 1}`} className={FIELD}
                      onChange={(e) => node(i, { label: e.target.value })} />
                    <input value={n.note} maxLength={60} aria-label={`Note under ${n.label || `device ${i + 1}`}`} placeholder="Note" className={FIELD}
                      onChange={(e) => node(i, { note: e.target.value })} />
                  </div>
                ))}
              </div>
              {diagram.links.length > 0 && (
                <div className="space-y-1.5">
                  <p className="text-fg-muted">Cables: a note in the middle, such as a subnet or a cost.</p>
                  {diagram.links.map((l, i) => (
                    <label key={i} className="grid grid-cols-2 items-center gap-2">
                      <span className="min-w-0 break-words text-fg">{linkText(diagram, { ...l, note: "" })}</span>
                      <input value={l.note} maxLength={60} placeholder="Note" className={FIELD} onChange={(e) => link(i, { note: e.target.value })} />
                    </label>
                  ))}
                </div>
              )}
            </div>
          </details>
          <p className="text-[11px] text-fg-muted">
            Only this drawing is saved with the question. The lab&apos;s configurations stay in the lab, and later changes to the
            lab don&apos;t reach the diagram.
          </p>
        </>
      )}
    </div>
  );
}
