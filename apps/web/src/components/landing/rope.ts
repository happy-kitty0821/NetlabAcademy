/**
 * A patch cable as a rope: points joined by fixed lengths (Verlet
 * integration). It hangs, swings when touched, and falls in two when cut.
 */

export interface Point { x: number; y: number; px: number; py: number }

const SEGMENTS = 15;                         // odd, so the cut is in the middle
const MIDDLE = (SEGMENTS - 1) / 2;           // the cut joins points MIDDLE and MIDDLE + 1
const GRAVITY = 0.42;
const DRAG = 0.982;
const PASSES = 14;

export class Rope {
  readonly points: Point[];
  cut = false;
  private readonly rest: number;
  /** Length of the middle joint: shrinks back to *rest* after a repair. */
  private joint: number;

  constructor(readonly a: { x: number; y: number }, readonly b: { x: number; y: number },
              slack: number, private readonly floor: number) {
    this.points = Array.from({ length: SEGMENTS + 1 }, (_, i) => {
      const t = i / SEGMENTS;
      const x = a.x + (b.x - a.x) * t;
      const y = a.y + (b.y - a.y) * t;
      return { x, y, px: x, py: y };
    });
    this.rest = (Math.hypot(b.x - a.x, b.y - a.y) * slack) / SEGMENTS;
    this.joint = this.rest;
  }

  setCut(cut: boolean) {
    if (cut === this.cut) return;
    this.cut = cut;
    const p = this.points[MIDDLE], q = this.points[MIDDLE + 1];
    if (cut) {                               // the ends spring apart
      const dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy) || 1;
      p.px += (dx / d) * 9; p.py += (dy / d) * 9 + 4;
      q.px -= (dx / d) * 9; q.py -= (dy / d) * 9 - 4;
    } else {
      this.joint = Math.hypot(q.x - p.x, q.y - p.y);
    }
  }

  /** Pushes the points near (x, y) along with the pointer. */
  brush(x: number, y: number, dx: number, dy: number) {
    for (const p of this.points) {
      const d = Math.hypot(p.x - x, p.y - y);
      if (d < 46) {
        const pull = (1 - d / 46) * 0.22;
        p.px -= Math.max(-30, Math.min(30, dx)) * pull;
        p.py -= Math.max(-30, Math.min(30, dy)) * pull;
      }
    }
  }

  step() {
    const { points, floor } = this;
    if (!this.cut && this.joint > this.rest) this.joint = Math.max(this.rest, this.joint * 0.86 - 0.5);
    for (let i = 1; i < points.length - 1; i++) {
      const p = points[i];
      const vx = (p.x - p.px) * DRAG, vy = (p.y - p.py) * DRAG;
      p.px = p.x; p.py = p.y;
      p.x += vx; p.y += vy + GRAVITY;
      if (p.y > floor) { p.y = floor; p.px = p.x - vx * 0.4; }
    }
    for (let pass = 0; pass < PASSES; pass++) {
      for (let i = 0; i < points.length - 1; i++) {
        const middle = i === MIDDLE;
        if (middle && this.cut) continue;
        const p = points[i], q = points[i + 1];
        const dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy) || 1e-6;
        const off = ((d - (middle ? this.joint : this.rest)) / d) / 2;
        const pinnedP = i === 0, pinnedQ = i + 1 === points.length - 1;
        if (!pinnedP) { const k = pinnedQ ? 2 : 1; p.x += dx * off * k; p.y += dy * off * k; }
        if (!pinnedQ) { const k = pinnedP ? 2 : 1; q.x -= dx * off * k; q.y -= dy * off * k; }
      }
    }
  }

  settle(steps = 400) { for (let i = 0; i < steps; i++) this.step(); }

  /** The point at *t* (0 at a, 1 at b). */
  at(t: number) {
    const f = Math.min(0.9999, Math.max(0, t)) * SEGMENTS;
    const i = Math.floor(f), p = this.points[i], q = this.points[i + 1];
    return { x: p.x + (q.x - p.x) * (f - i), y: p.y + (q.y - p.y) * (f - i) };
  }

  /** SVG path data: one curve, or two once it is cut. */
  path(): string {
    return this.cut
      ? curve(this.points.slice(0, MIDDLE + 1)) + curve(this.points.slice(MIDDLE + 1))
      : curve(this.points);
  }

  /** The two loose ends of a cut cable, and which way each one points (degrees). */
  ends() {
    const angle = (p: Point, from: Point) => (Math.atan2(p.y - from.y, p.x - from.x) * 180) / Math.PI;
    const p = this.points;
    return [
      { x: p[MIDDLE].x, y: p[MIDDLE].y, angle: angle(p[MIDDLE], p[MIDDLE - 1]) },
      { x: p[MIDDLE + 1].x, y: p[MIDDLE + 1].y, angle: angle(p[MIDDLE + 1], p[MIDDLE + 2]) },
    ];
  }
}

function curve(points: Point[]): string {
  const f = (n: number) => n.toFixed(1);
  let d = `M${f(points[0].x)} ${f(points[0].y)}`;
  for (let i = 1; i < points.length - 1; i++) {
    const p = points[i], q = points[i + 1];
    d += `Q${f(p.x)} ${f(p.y)} ${f((p.x + q.x) / 2)} ${f((p.y + q.y) / 2)}`;
  }
  const last = points[points.length - 1];
  return `${d}L${f(last.x)} ${f(last.y)}`;
}
