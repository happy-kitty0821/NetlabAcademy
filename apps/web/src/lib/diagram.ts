/**
 * Network diagrams shown with exam questions.
 *
 * A diagram is taken from a lab but keeps only the drawing: the devices with
 * their names and a note each, and the cables with their port names.  Nothing
 * of the configurations goes with it.
 */

import type { LabTopology } from "./lab-api";

export interface DiagramNode {
  id: string;
  /** A device of the palette, e.g. "cisco-2911": decides the icon. */
  type: string;
  label: string;
  /** A line under the name, such as an address. */
  note: string;
  /** The middle of its icon. */
  x: number;
  y: number;
}

export interface DiagramLink { a: string; b: string; port_a: string; port_b: string; note: string }

export interface Diagram {
  nodes: DiagramNode[];
  links: DiagramLink[];
  /** Whether the port names are shown. */
  ports: boolean;
}

/** On the canvas a device's position is its corner, and its name decides how wide it is. */
const TILE = 52;
const nameWidth = (name: string) => Math.max(TILE, name.length * 7);

export function diagramFromLab({ nodes, edges }: LabTopology): Diagram {
  const ids = new Set(nodes.map((n) => n.id));
  return {
    nodes: nodes.map((n) => {
      const label = String(n.data.hostname ?? "").slice(0, 40);
      return {
        id: n.id,
        type: String(n.data.catalogId ?? n.type ?? "cisco-pc"),
        label,
        // A PC's address is what a question usually needs; a router's are in its configuration.
        note: n.data.model === "host" && n.data.ip ? String(n.data.ip).slice(0, 60) : "",
        x: Math.round(n.position.x + nameWidth(label) / 2),
        y: Math.round(n.position.y + TILE / 2),
      };
    }),
    links: edges.filter((e) => ids.has(e.source) && ids.has(e.target)).map((e) => {
      const data = (e.data ?? {}) as { ifaceA?: string; ifaceB?: string };
      return {
        a: e.source, b: e.target, note: "",
        port_a: (data.ifaceA ?? "").slice(0, 30), port_b: (data.ifaceB ?? "").slice(0, 30),
      };
    }),
    ports: true,
  };
}

/** "R1 Gi0/0 to SW1 Gi0/1 (trunk)" */
export function linkText(diagram: Diagram, link: DiagramLink): string {
  const end = (id: string, port: string) =>
    [diagram.nodes.find((n) => n.id === id)?.label || "a device", diagram.ports && port].filter(Boolean).join(" ");
  return `${end(link.a, link.port_a)} to ${end(link.b, link.port_b)}${link.note ? ` (${link.note})` : ""}`;
}
