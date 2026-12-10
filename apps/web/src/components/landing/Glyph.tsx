/** Device drawings for the landing page: a solid tile with an ink outline, on a 64 x 64 grid. */

export type GlyphKind = "router" | "switch" | "pc" | "server" | "phone" | "cloud" | "callserver";

const LINE = { fill: "none", stroke: "currentColor", strokeWidth: 3.2, strokeLinecap: "round", strokeLinejoin: "round" } as const;

function Lines({ kind }: { kind: GlyphKind }) {
  switch (kind) {
    case "router":
      return (
        <g {...LINE}>
          <circle cx="32" cy="32" r="19" />
          <path d="M35 29 L43 21 M37 21 H43 V27 M29 35 L21 43 M27 43 H21 V37" />
          <path d="M20 20 L28 28 M28 22 V28 H22 M44 44 L36 36 M36 42 V36 H42" />
        </g>
      );
    case "switch":
      return (
        <g {...LINE}>
          <path d="M14 22 H49 M43 16 L49 22 L43 28" />
          <path d="M50 42 H15 M21 36 L15 42 L21 48" />
        </g>
      );
    case "server":
      return (
        <g {...LINE}>
          <rect x="17" y="13" width="30" height="11" rx="2" />
          <rect x="17" y="27" width="30" height="11" rx="2" />
          <rect x="17" y="41" width="30" height="11" rx="2" />
          <path d="M23 18.5 h.1 M23 32.5 h.1 M23 46.5 h.1" />
        </g>
      );
    case "phone":
      return (
        <g {...LINE}>
          <path d="M13 24 Q32 8 51 24 L47 31 L39 28 V23 Q32 20 25 23 V28 L17 31 Z" />
          <rect x="18" y="34" width="28" height="18" rx="3" />
          <path d="M26 40 h.1 M32 40 h.1 M38 40 h.1 M26 46 h.1 M32 46 h.1 M38 46 h.1" />
        </g>
      );
    case "callserver":
      return (
        <g {...LINE}>
          <path d="M17 20 Q32 8 47 20 L44 25 L38 23 V20 Q32 18 26 20 V23 L20 25 Z" />
          <rect x="15" y="30" width="34" height="9" rx="2" />
          <rect x="15" y="43" width="34" height="9" rx="2" />
        </g>
      );
    case "cloud":
      return (
        <g {...LINE}>
          <path d="M20 46 Q10 46 10 37.5 Q10 29 19 29 Q20 17 31 17 Q41 17 44 26 Q54 26 54 36 Q54 46 45 46 Z" />
        </g>
      );
    default:
      return (
        <g {...LINE}>
          <rect x="13" y="14" width="38" height="26" rx="3" />
          <path d="M32 40 V49 M22 50 H42" />
        </g>
      );
  }
}

/** For use inside an SVG, centred on 0,0. *tile* and the lines are CSS colours. */
export function GlyphTile({ kind, size = 64, tile = "var(--text-inverse)", lines = "var(--rack-ink)" }: {
  kind: GlyphKind; size?: number; tile?: string; lines?: string;
}) {
  return (
    <g transform={`scale(${size / 64}) translate(-32 -32)`} style={{ color: lines }}>
      <rect x="1.5" y="1.5" width="61" height="61" rx="13" fill={tile} stroke="var(--rack-ink)" strokeWidth="3" />
      <Lines kind={kind} />
    </g>
  );
}

/** A glyph on its own, outside any drawing. */
export function Glyph({ kind, className }: { kind: GlyphKind; className?: string }) {
  return <svg viewBox="0 0 64 64" className={className} aria-hidden="true"><Lines kind={kind} /></svg>;
}
