"use client";

/**
 * Markdown for assignment instructions and feedback.
 *
 * Markdown — renders GitHub-flavoured Markdown (headings, lists, task
 *   lists, tables, code blocks, links).  Raw HTML is not rendered and link
 *   targets are made safe by react-markdown, so students' and instructors'
 *   text can't inject markup.  Code blocks look like a device console, which
 *   suits IOS configuration snippets.
 * MarkdownField — a textarea with Write / Preview tabs and a small toolbar
 *   (bold, italic, heading, list, code, link).
 */

import { useId, useRef, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Bold, Code2, Eye, Heading2, Italic, Link2, List, ListOrdered, PencilLine, SquareTerminal } from "lucide-react";

const components: Components = {
  h1: ({ children }) => <h3 className="mt-5 mb-2 text-base font-semibold text-fg first:mt-0">{children}</h3>,
  h2: ({ children }) => <h4 className="mt-5 mb-2 text-[15px] font-semibold text-fg first:mt-0">{children}</h4>,
  h3: ({ children }) => <h5 className="mt-4 mb-1.5 text-sm font-semibold text-fg first:mt-0">{children}</h5>,
  h4: ({ children }) => <h6 className="mt-4 mb-1 text-sm font-semibold text-fg-muted first:mt-0">{children}</h6>,
  p: ({ children }) => <p className="my-2 first:mt-0 last:mb-0">{children}</p>,
  a: ({ children, href }) => (
    <a href={href} target="_blank" rel="noopener noreferrer nofollow"
      className="font-medium text-accent underline decoration-accent/30 underline-offset-2 hover:decoration-accent">
      {children}
    </a>
  ),
  ul: ({ children, className }) => (
    <ul className={"my-2 space-y-1 pl-5 " + (className?.includes("contains-task-list") ? "list-none pl-1" : "list-disc marker:text-fg-subtle")}>
      {children}
    </ul>
  ),
  ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-5 marker:text-fg-subtle">{children}</ol>,
  li: ({ children }) => <li className="pl-0.5 [&>input]:mr-2 [&>input]:align-middle">{children}</li>,
  blockquote: ({ children }) => (
    <blockquote className="my-3 border-l-[3px] border-accent/40 bg-accent-subtle/40 py-1.5 pl-3 pr-2 text-fg-muted">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-4 border-line" />,
  table: ({ children }) => (
    <div className="my-3 overflow-x-auto rounded-lg border border-line">
      <table className="w-full border-collapse text-[13px]">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-overlay text-left text-xs text-fg-muted">{children}</thead>,
  th: ({ children }) => <th className="border-b border-line px-3 py-1.5 font-semibold">{children}</th>,
  td: ({ children }) => <td className="border-b border-line px-3 py-1.5 align-top">{children}</td>,
  pre: ({ children }) => (
    <pre className="my-3 overflow-x-auto rounded-lg border border-line bg-terminal px-3.5 py-3 font-mono text-[12.5px] leading-relaxed text-[#e6edf3]">
      {children}
    </pre>
  ),
  code: ({ children, className }) =>
    className?.startsWith("language-") || String(children).includes("\n")
      ? <code className={className}>{children}</code>
      : <code className="rounded border border-line bg-overlay px-1 py-px font-mono text-[0.85em] text-fg">{children}</code>,
  img: ({ src, alt }) => (
    // Pictures by URL: shown as a link, so a page can't load images from anywhere.
    <a href={typeof src === "string" ? src : undefined} target="_blank" rel="noopener noreferrer nofollow"
      className="text-accent underline">{alt || "image"}</a>
  ),
};

export function Markdown({ children, className = "" }: { children: string; className?: string }) {
  return (
    <div className={"min-w-0 break-words text-sm leading-relaxed text-fg " + className}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components} skipHtml>
        {children}
      </ReactMarkdown>
    </div>
  );
}

type Edit = { label: string; icon: React.ElementType; apply: (selected: string) => [string, string, string] };

/** [before, selected text, after] for each toolbar button. */
const EDITS: Edit[] = [
  { label: "Bold", icon: Bold, apply: (s) => ["**", s || "bold text", "**"] },
  { label: "Italic", icon: Italic, apply: (s) => ["_", s || "italic text", "_"] },
  { label: "Heading", icon: Heading2, apply: (s) => ["\n## ", s || "Heading", "\n"] },
  { label: "Bulleted list", icon: List, apply: (s) => ["\n- ", s || "item", "\n"] },
  { label: "Numbered list", icon: ListOrdered, apply: (s) => ["\n1. ", s || "step", "\n"] },
  { label: "Inline code", icon: Code2, apply: (s) => ["`", s || "show ip route", "`"] },
  { label: "Configuration block", icon: SquareTerminal,
    apply: (s) => ["\n```\n", s || "interface GigabitEthernet0/0\n ip address 10.0.12.1 255.255.255.0", "\n```\n"] },
  { label: "Link", icon: Link2, apply: (s) => ["[", s || "link text", "](https://)"] },
];

export function MarkdownField({ label, value, onChange, placeholder, rows = 8, maxLength, hint, invalid }: {
  label: React.ReactNode;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  rows?: number;
  maxLength?: number;
  hint?: React.ReactNode;
  invalid?: boolean;
}) {
  const [tab, setTab] = useState<"write" | "preview">("write");
  const area = useRef<HTMLTextAreaElement>(null);
  const id = useId();

  function apply(edit: Edit) {
    const el = area.current;
    if (!el) return;
    const { selectionStart: a, selectionEnd: b } = el;
    const [before, text, after] = edit.apply(value.slice(a, b));
    const next = value.slice(0, a) + before + text + after + value.slice(b);
    if (maxLength && next.length > maxLength) return;
    onChange(next);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(a + before.length, a + before.length + text.length);
    });
  }

  const tabClass = (active: boolean) =>
    "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors " +
    (active ? "bg-panel text-fg shadow-sm" : "text-fg-muted hover:text-fg");

  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">{label}</label>
      <div className={"overflow-hidden rounded-lg border bg-panel focus-within:border-accent " +
        (invalid ? "border-danger" : "border-line")}>
        <div className="flex flex-wrap items-center gap-1 border-b border-line bg-overlay/60 px-1.5 py-1">
          <div role="tablist" aria-label="Write or preview" className="inline-flex rounded-md bg-overlay p-0.5">
            <button type="button" role="tab" aria-selected={tab === "write"} onClick={() => setTab("write")}
              className={tabClass(tab === "write")}>
              <PencilLine size={12} aria-hidden="true" /> Write
            </button>
            <button type="button" role="tab" aria-selected={tab === "preview"} onClick={() => setTab("preview")}
              className={tabClass(tab === "preview")}>
              <Eye size={12} aria-hidden="true" /> Preview
            </button>
          </div>
          {tab === "write" && (
            <div className="ml-auto flex flex-wrap items-center" role="toolbar" aria-label="Formatting">
              {EDITS.map((e) => (
                <button key={e.label} type="button" onClick={() => apply(e)} title={e.label} aria-label={e.label}
                  className="rounded p-1.5 text-fg-muted hover:bg-panel hover:text-fg">
                  <e.icon size={13} aria-hidden="true" />
                </button>
              ))}
            </div>
          )}
        </div>
        {tab === "write" ? (
          <textarea id={id} ref={area} value={value} onChange={(e) => onChange(e.target.value)} rows={rows}
            maxLength={maxLength} placeholder={placeholder} aria-invalid={invalid ? true : undefined}
            className="block w-full resize-y bg-panel px-3 py-2 font-mono text-[12.5px] leading-relaxed text-fg outline-none placeholder:font-sans placeholder:text-fg-subtle" />
        ) : (
          <div className="max-h-80 min-h-32 overflow-y-auto px-3.5 py-3">
            {value.trim() ? <Markdown>{value}</Markdown> : <p className="text-xs italic text-fg-subtle">Nothing to preview.</p>}
          </div>
        )}
      </div>
      <p className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-fg-subtle">
        <span>{hint ?? <>Markdown: **bold**, _italic_, lists, `code`, ``` blocks, tables, links.</>}</span>
        {maxLength && <span className="tabular-nums">{value.length.toLocaleString()} / {maxLength.toLocaleString()}</span>}
      </p>
    </div>
  );
}
