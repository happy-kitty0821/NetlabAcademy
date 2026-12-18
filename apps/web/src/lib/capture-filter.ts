/**
 * Display filters for the packet capture view, in Wireshark's syntax.
 *
 * A packet's `fields` (from the API) maps Wireshark field names to their
 * values ("ip.src" → ["10.0.0.1"]); a protocol in the packet is a key with
 * no values ("icmp" → []).  Supported:
 *
 *   icmp                         a protocol or field is present
 *   ip.addr == 10.0.0.1          ==  !=  >  <  >=  <=  (and eq ne gt lt ge le)
 *   ip.src == 10.0.0.0/24        a subnet matches any address inside it
 *   dns.qry.name contains "lab"  a substring
 *   tcp.port in {22 23}          one of a set
 *   not arp and (udp || icmp)    and or not && || ! and parentheses
 *
 * As in Wireshark, "a == b" is true when any value of a equals b, and
 * "a != b" when a is present and none of its values equals b.
 */

export type FieldValue = string | number;
export type PacketFields = Record<string, FieldValue[]>;

type Node =
  | { kind: "and" | "or"; left: Node; right: Node }
  | { kind: "not"; inner: Node }
  | { kind: "has"; field: string }
  | { kind: "cmp"; field: string; op: Op; value: string }
  | { kind: "in"; field: string; values: string[] };

type Op = "==" | "!=" | ">" | "<" | ">=" | "<=" | "contains";

export type Filter = (fields: PacketFields) => boolean;

export class FilterError extends Error {}

const WORD_OPS: Record<string, Op> = {
  eq: "==", ne: "!=", gt: ">", lt: "<", ge: ">=", le: "<=", contains: "contains",
};
const SYMBOL_OPS = ["==", "!=", ">=", "<=", ">", "<"] as const;
const FIELD = /^[A-Za-z][\w-]*(\.[\w-]+)*$/;
const KEYWORDS = new Set(["and", "or", "not", "in", ...Object.keys(WORD_OPS)]);

interface Token { text: string; quoted?: boolean; at: number }

function tokenize(src: string): Token[] {
  const tokens: Token[] = [];
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    if (/\s/.test(c)) { i++; continue; }
    if (c === '"') {
      let j = i + 1, text = "";
      while (j < src.length && src[j] !== '"') {
        if (src[j] === "\\" && j + 1 < src.length) j++;
        text += src[j++];
      }
      if (j >= src.length) throw new FilterError("A quoted string is not closed.");
      tokens.push({ text, quoted: true, at: i });
      i = j + 1;
      continue;
    }
    const two = src.slice(i, i + 2);
    if (two === "&&" || two === "||" || (SYMBOL_OPS as readonly string[]).includes(two)) {
      tokens.push({ text: two, at: i }); i += 2; continue;
    }
    if ("()!<>{},".includes(c)) { tokens.push({ text: c, at: i }); i++; continue; }
    if (c === "=") throw new FilterError('Use "==" to compare.');
    if (c === "&" || c === "|") throw new FilterError(`Use "${c}${c}" (or "${c === "&" ? "and" : "or"}").`);
    let j = i;
    while (j < src.length && !/[\s"()!<>{}=&|,]/.test(src[j])) j++;
    tokens.push({ text: src.slice(i, j), at: i });
    i = j;
  }
  return tokens;
}

class Parser {
  private i = 0;
  constructor(private tokens: Token[]) {}

  private peek(): Token | undefined { return this.tokens[this.i]; }
  private word(): string | undefined {
    const t = this.peek();
    return t && !t.quoted ? t.text.toLowerCase() : undefined;
  }

  parse(): Node {
    const node = this.or();
    const rest = this.peek();
    if (rest) throw new FilterError(`Unexpected "${rest.text}".`);
    return node;
  }

  private or(): Node {
    let left = this.and();
    while (this.word() === "or" || this.word() === "||") {
      this.i++;
      left = { kind: "or", left, right: this.and() };
    }
    return left;
  }

  private and(): Node {
    let left = this.not();
    while (this.word() === "and" || this.word() === "&&") {
      this.i++;
      left = { kind: "and", left, right: this.not() };
    }
    return left;
  }

  private not(): Node {
    if (this.word() === "not" || this.word() === "!") {
      this.i++;
      return { kind: "not", inner: this.not() };
    }
    return this.primary();
  }

  private primary(): Node {
    const t = this.peek();
    if (!t) throw new FilterError("The filter ends too soon.");
    if (!t.quoted && t.text === "(") {
      this.i++;
      const inner = this.or();
      if (this.peek()?.text !== ")") throw new FilterError('A "(" is not closed.');
      this.i++;
      return inner;
    }
    if (t.quoted || !FIELD.test(t.text) || KEYWORDS.has(t.text.toLowerCase())) {
      throw new FilterError(`"${t.text}" is not a protocol or field name.`);
    }
    const field = t.text.toLowerCase();
    this.i++;
    const opTok = this.peek();
    const op = opTok && !opTok.quoted
      ? (SYMBOL_OPS as readonly string[]).includes(opTok.text) ? opTok.text as Op : WORD_OPS[opTok.text.toLowerCase()]
      : undefined;
    if (opTok && !opTok.quoted && opTok.text.toLowerCase() === "in") {
      this.i++;
      return { kind: "in", field, values: this.set() };
    }
    if (!op) return { kind: "has", field };
    this.i++;
    const v = this.peek();
    if (!v || (!v.quoted && "(){}!<>,".includes(v.text)) || (!v.quoted && ["and", "or", "not", "&&", "||"].includes(v.text.toLowerCase()))) {
      throw new FilterError(`"${field} ${opTok!.text}" needs a value.`);
    }
    this.i++;
    return { kind: "cmp", field, op, value: v.text };
  }

  private set(): string[] {
    if (this.peek()?.text !== "{") throw new FilterError('"in" needs a set: {22 23}.');
    this.i++;
    const values: string[] = [];
    for (;;) {
      const t = this.peek();
      if (!t) throw new FilterError('A "{" is not closed.');
      this.i++;
      if (!t.quoted && t.text === "}") break;
      if (!t.quoted && t.text === ",") continue;
      values.push(t.text);
    }
    if (values.length === 0) throw new FilterError("The set is empty.");
    return values;
  }
}

// ── Values ──────────────────────────────────────────────────────────────────

function asNumber(v: FieldValue | string): number | null {
  if (typeof v === "number") return v;
  const s = v.trim().toLowerCase();
  if (s === "true") return 1;
  if (s === "false") return 0;
  if (/^-?\d+(\.\d+)?$/.test(s)) return Number(s);
  if (/^0x[0-9a-f]+$/.test(s)) return parseInt(s, 16);
  return null;
}

function ipv4(s: string): number | null {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(s);
  if (!m) return null;
  const parts = m.slice(1).map(Number);
  if (parts.some((p) => p > 255)) return null;
  return ((parts[0] << 24) >>> 0) + (parts[1] << 16) + (parts[2] << 8) + parts[3];
}

/** "00-11-22-33-44-55" and "0011.2233.4455" read as "00:11:22:33:44:55". */
function mac(s: string): string | null {
  const hex = s.toLowerCase().replace(/[:.-]/g, "");
  return /^[0-9a-f]{12}$/.test(hex) && /^[0-9a-f:.-]+$/i.test(s) && s.length >= 12
    ? hex.match(/../g)!.join(":") : null;
}

function equal(actual: FieldValue, wanted: string): boolean {
  const a = asNumber(actual), w = asNumber(wanted);
  if (a !== null && w !== null) return a === w;
  const text = String(actual);
  const slash = wanted.indexOf("/");
  if (slash > 0) {
    const net = ipv4(wanted.slice(0, slash)), bits = Number(wanted.slice(slash + 1)), addr = ipv4(text);
    if (net !== null && addr !== null && Number.isInteger(bits) && bits >= 0 && bits <= 32) {
      const mask = bits === 0 ? 0 : (~0 << (32 - bits)) >>> 0;
      return ((addr & mask) >>> 0) === ((net & mask) >>> 0);
    }
  }
  const ma = mac(text), mw = mac(wanted);
  if (ma && mw) return ma === mw;
  if (text.includes(":") && wanted.includes(":")) return text.toLowerCase() === wanted.toLowerCase();
  return text === wanted;
}

function compare(actual: FieldValue, op: Op, wanted: string): boolean {
  switch (op) {
    case "==": return equal(actual, wanted);
    case "!=": return !equal(actual, wanted);
    case "contains": return String(actual).includes(wanted);
    default: {
      let a = asNumber(actual), w = asNumber(wanted);
      if (a === null || w === null) { a = ipv4(String(actual)); w = ipv4(wanted); }
      if (a === null || w === null) return false;
      return op === ">" ? a > w : op === "<" ? a < w : op === ">=" ? a >= w : a <= w;
    }
  }
}

function evaluate(node: Node, fields: PacketFields): boolean {
  switch (node.kind) {
    case "and": return evaluate(node.left, fields) && evaluate(node.right, fields);
    case "or": return evaluate(node.left, fields) || evaluate(node.right, fields);
    case "not": return !evaluate(node.inner, fields);
    case "has": return node.field in fields;
    case "in": return (fields[node.field] ?? []).some((v) => node.values.some((w) => equal(v, w)));
    case "cmp": {
      const values = fields[node.field];
      if (!values || values.length === 0) return false;
      return node.op === "!="
        ? values.every((v) => compare(v, "!=", node.value))
        : values.some((v) => compare(v, node.op, node.value));
    }
  }
}

/** Compile a display filter; throws FilterError with a short reason when it is not valid. */
export function compileFilter(text: string): Filter {
  const tokens = tokenize(text);
  if (tokens.length === 0) return () => true;
  const tree = new Parser(tokens).parse();
  return (fields) => evaluate(tree, fields);
}

/** The filter "field == value" for one decoded field (Apply as filter). */
export function filterFor(field: string, value: string): string {
  const bare = /^[\w.:/-]+$/.test(value) && !/^(and|or|not|in|eq|ne|gt|lt|ge|le|contains)$/i.test(value);
  return `${field} == ${bare ? value : `"${value.replace(/["\\]/g, "\\$&")}"`}`;
}
