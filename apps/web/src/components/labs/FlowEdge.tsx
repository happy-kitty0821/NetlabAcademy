"use client";

/**
 * FlowEdge — CML-style link between two devices.
 *
 * Links are straight lines between the centres of the two device tiles
 * (not between fixed ports), drawn from tile edge to tile edge.  Several
 * cables between the same two devices are spread apart so each stays
 * visible and clickable.  The interface at each end is labelled just
 * outside the device it belongs to.
 *
 * Colour follows the lab: grey while stopped, blue when selected; while
 * it runs, the link's live state (the worse of its two ends): green up,
 * amber dashed when spanning tree blocks it, red down or err-disabled, grey
 * dashed shut down.  Each port label takes the colour of its own end, so
 * the blocked or shut-down end is the one that stands out.
 */

import { useContext } from "react";
import {
  BaseEdge,
  EdgeLabelRenderer,
  useInternalNode,
  useStore,
  type Edge,
  type EdgeProps,
  type InternalNode,
} from "@xyflow/react";
import { LabRunningContext, NODE_TILE, useLiveLink } from "./FlowNodes";
import type { PortLiveState } from "@/lib/simulation-api";

/** Line colour and dash for each live state, also used by the canvas legend. */
export const LINK_STYLE: Record<PortLiveState, { color: string; dash?: string; label: string }> = {
  "up":           { color: "var(--status-success)", label: "up" },
  "learning":     { color: "var(--status-warning)", dash: "6 4", label: "STP learning" },
  "monitoring":   { color: "var(--status-info)", dash: "2 3", label: "SPAN monitoring" },
  "blocking":     { color: "var(--status-warning)", dash: "6 4", label: "STP blocking" },
  "down":         { color: "var(--status-error)", label: "down" },
  "err-disabled": { color: "var(--status-error)", dash: "2 4", label: "err-disabled" },
  "admin-down":   { color: "var(--text-muted)", dash: "6 4", label: "shut down" },
};

export interface EdgeData extends Record<string, unknown> {
  labelA?: string;
  labelB?: string;
  active?: boolean;
}

export type LabEdgeType = Edge<EdgeData>;

const PARALLEL_GAP = 12;   // px between cables joining the same two devices
const LABEL_GAP = 16;      // px from the tile edge to the interface label

/** Centre of a node's icon tile (the tile sits at the top, centred). */
function tileCentre(node: InternalNode): { x: number; y: number } {
  const { x, y } = node.internals.positionAbsolute;
  return { x: x + (node.measured.width ?? NODE_TILE) / 2, y: y + NODE_TILE / 2 };
}

/** Index of this edge among the cables joining the same pair, and how many. */
function useParallel(id: string, source: string, target: string): [number, number] {
  return useStore((s) => {
    const same = s.edges.filter((e) =>
      (e.source === source && e.target === target) || (e.source === target && e.target === source));
    return [Math.max(0, same.findIndex((e) => e.id === id)), same.length] as [number, number];
  }, (a, b) => a[0] === b[0] && a[1] === b[1]);
}

function PortLabel({ x, y, text, color }: { x: number; y: number; text: string; color: string }) {
  return (
    <div
      className="nodrag nopan"
      style={{
        position: "absolute",
        transform: `translate(-50%, -50%) translate(${x}px, ${y}px)`,
        pointerEvents: "none",
        fontSize: 10, lineHeight: "14px", fontWeight: 600,
        fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
        color, background: "rgba(255,255,255,0.92)",
        padding: "0 4px", borderRadius: 3, border: "1px solid var(--surface-border)",
        whiteSpace: "nowrap",
      }}
    >
      {text}
    </div>
  );
}

export function LabEdge({ id, source, target, data, selected }: EdgeProps<LabEdgeType>) {
  const running = useContext(LabRunningContext);
  const live = useLiveLink(id);
  const sourceNode = useInternalNode(source);
  const targetNode = useInternalNode(target);
  const [index, count] = useParallel(id, source, target);
  if (!sourceNode || !targetNode) return null;

  // Keep the parallel offset stable whichever way round the cable was drawn.
  const flip = source > target ? -1 : 1;
  const a = tileCentre(sourceNode);
  const b = tileCentre(targetNode);
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const ux = dx / len;
  const uy = dy / len;
  const offset = (index - (count - 1) / 2) * PARALLEL_GAP * flip;
  const ox = -uy * offset;
  const oy = ux * offset;

  // Distance from a tile centre to its edge along this direction (square tile).
  const toEdge = (NODE_TILE / 2 + 2) / Math.max(Math.abs(ux), Math.abs(uy), 1e-6);
  const room = len - 2 * toEdge;
  if (room <= 0) return null;   // tiles overlap: nothing to draw

  const sx = a.x + ox + ux * toEdge;
  const sy = a.y + oy + uy * toEdge;
  const tx = b.x + ox - ux * toEdge;
  const ty = b.y + oy - uy * toEdge;
  const path = `M ${sx},${sy} L ${tx},${ty}`;

  // Labels sit just outside each tile; on a short link, at 25% / 75%.
  const along = room > 2 * (LABEL_GAP + 34) ? LABEL_GAP + 14 : room * 0.25;
  const labelA = data?.labelA ?? "";
  const labelB = data?.labelB ?? "";

  const style = running && live ? LINK_STYLE[live.state] : undefined;
  const color = selected ? "var(--accent-primary)"
    : style ? style.color : running ? "var(--status-success)" : "var(--text-secondary)";
  // Each label shows its own end: the blocked / down / shut end stands out.
  const endColor = (end?: PortLiveState) =>
    selected ? "var(--accent-primary)"
      : running && end && end !== "up" ? LINK_STYLE[end].color : "var(--text-primary)";
  const colorA = endColor(live?.a);
  const colorB = endColor(live?.b);

  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        interactionWidth={16}
        style={{
          stroke: color,
          strokeWidth: selected ? 3 : 2,
          strokeDasharray: style?.dash,
          strokeLinecap: "round",
          transition: "stroke 0.2s",
        }}
      />
      <EdgeLabelRenderer>
        {labelA && <PortLabel x={sx + ux * along} y={sy + uy * along} text={labelA} color={colorA} />}
        {labelB && <PortLabel x={tx - ux * along} y={ty - uy * along} text={labelB} color={colorB} />}
      </EdgeLabelRenderer>
    </>
  );
}

export const edgeTypes = {
  lab: LabEdge,
} as const;
