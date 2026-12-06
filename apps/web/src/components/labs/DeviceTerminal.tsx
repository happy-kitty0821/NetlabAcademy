"use client";

/**
 * xterm.js console for one simulated device, talking to the CLI API: Tab
 * completion, ? help, history (Up/Down), IOS line editing (arrows, Home /
 * End, Ctrl+A/E/B/F/D/K/U), Ctrl+C / Ctrl+Z, password prompts without
 * echo.  The line is always drawn from the text Enter sends.  Device messages (%LINK-3-UPDOWN, ...) are printed as they
 * happen and the line being typed is redrawn ("logging synchronous").
 * The terminal fills its parent and refits whenever the parent resizes.
 *
 * Switches and routers get a Power cycle button and a Break button (the
 * Mode button on a switch; Ctrl+Break or Pause/Break on the keyboard), for
 * password recovery: Break during the boot stops in ROMMON / switch:.  The
 * boot continues by itself when the boot window passes.
 */

import { useEffect, useRef, useCallback } from "react";
import { Power, Zap } from "lucide-react";
import type { TopologyNode } from "@/lib/simulation-api";
import {
  sendCLICommand,
  sendCLISignal,
  completeCLICommand,
  getCLIHelp,
  type CLIResponse,
  type CLISignal,
} from "@/lib/cli-api";
import { getConsoleMessages } from "@/lib/simulation-api";

/** How often an open console checks for new device messages. */
const CONSOLE_POLL_MS = 1500;

/** How long a booting device waits for Break before IOS loads. */
const BOOT_WINDOW_MS = 8000;

// ── ANSI colours ────────────────────────────────────────────────────────────────

const C = {
  reset:   "\x1b[0m",
  cyan:    "\x1b[36m",
  green:   "\x1b[32m",
  red:     "\x1b[31m",
  yellow:  "\x1b[33m",
  bold:    "\x1b[1m",
  gray:    "\x1b[90m",
  dim:     "\x1b[2m",
};

function colorSyslog(message: string) {
  // %FACILITY-SEVERITY-MNEMONIC: severities 0-4 highlighted, others plain
  const sev = Number(/^%[A-Z0-9_]+-(\d)-/.exec(message)?.[1] ?? 6);
  return sev <= 4 ? `${C.yellow}${message}${C.reset}` : message;
}

function colorPrompt(prompt: string) {
  return `${C.bold}${C.cyan}${prompt}${C.reset} `;
}

function colorOutput(text: string): string {
  if (!text) return text;
  const lines = text.split("\n").map((line) => {
    // The device aligns its "^" error marker to "R1#cmd"; the prompt is
    // drawn here as "R1# " (colorPrompt), one column wider.
    if (/^ *\^$/.test(line)) return ` ${line}`;
    if (line.trim().startsWith("% Ambiguous")) return `${C.yellow}${line}${C.reset}`;
    if (line.trim().startsWith("% Invalid")) return `${C.red}${line}${C.reset}`;
    if (line.trim().startsWith("% ")) return `${C.red}${line}${C.reset}`;
    if (line.includes("Success rate is 100")) return `${C.green}${line}${C.reset}`;
    if (line.includes("Success rate is 0")) return `${C.red}${line}${C.reset}`;
    if (line.match(/^[!.]+$/)) {
      return line
        .split("")
        .map((ch) => (ch === "!" ? `${C.green}!${C.reset}` : `${C.red}.${C.reset}`))
        .join("");
    }
    return line;
  });
  return lines.join("\n");
}

// ── Component ─────────────────────────────────────────────────────────────────

interface DeviceTerminalProps {
  sessionId: string;
  device: TopologyNode;
  /** A command ran (e.g. a ping): the packet trace can read its events now. */
  onCommand?: () => void;
}

export function DeviceTerminal({ sessionId, device, onCommand }: DeviceTerminalProps) {
  const onCommandRef = useRef(onCommand);
  useEffect(() => { onCommandRef.current = onCommand; }, [onCommand]);
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<import("@xterm/xterm").Terminal | null>(null);

  // Mutable state stored in refs so the key handler closure can access them
  const promptRef = useRef(`${device.hostname ?? device.id}>`);
  // Set from the last CLI response: the device is reading the next line
  // itself (so an empty Enter must still be sent) and/or it is a password.
  const awaitingRef = useRef(false);
  const hiddenRef = useRef(false);
  // The line being typed and the cursor position in it.  The screen is
  // always drawn from these (render()), so what is shown is exactly what
  // Enter sends.
  const inputRef = useRef<string>("");
  const cursorRef = useRef<number>(0);
  // Terminal row of the cursor, counted from the prompt's row (long lines wrap).
  const rowRef = useRef<number>(0);
  const historyRef = useRef<string[]>([]);
  const histIdxRef = useRef<number>(-1);
  // The line being typed when Up first recalled history (Down past the
  // newest entry brings it back).
  const draftRef = useRef<string>("");
  // Device messages fetched while a command was running (printed after it).
  const heldMessagesRef = useRef<string[]>([]);
  const loadingRef = useRef<boolean>(false);
  // Pending "let the boot continue" while the device is in its boot window.
  const bootTimerRef = useRef<number | undefined>(undefined);
  const canReboot = device.model === "switch" || device.model === "router";


  // ── Write helpers ─────────────────────────────────────────────────────────

  // xterm.js requires \r\n for line breaks; \n alone causes a staircase effect
  const writeLine = useCallback((text: string) => {
    termRef.current?.write(text.replace(/\n/g, "\r\n") + "\r\n");
  }, []);

  // ── Line editor ───────────────────────────────────────────────────────────
  // render() redraws the prompt and the whole input line (it may wrap over
  // several rows) and puts the cursor at cursorRef; every edit goes through
  // it.  The prompt is drawn as "SW1# " (colorPrompt adds the space).

  /** Back to the prompt's row, column 0, and clear everything below. */
  const clearLine = useCallback(() => {
    const term = termRef.current;
    if (!term) return;
    term.write("\r" + (rowRef.current > 0 ? `\x1b[${rowRef.current}A` : "") + "\x1b[J");
    rowRef.current = 0;
  }, []);

  const render = useCallback(() => {
    const term = termRef.current;
    if (!term) return;
    const cols = Math.max(1, term.cols || 80);
    const shown = hiddenRef.current ? "" : inputRef.current;
    const cursor = hiddenRef.current ? 0 : Math.min(cursorRef.current, shown.length);
    let out = "\r" + (rowRef.current > 0 ? `\x1b[${rowRef.current}A` : "") + "\x1b[J";
    out += colorPrompt(promptRef.current) + shown;
    const promptWidth = promptRef.current.length + 1;
    const end = promptWidth + shown.length;
    // A line that exactly fills its last row leaves the cursor on that row
    // (the wrap happens with the next character).
    const endRow = end > 0 && end % cols === 0 ? end / cols - 1 : Math.floor(end / cols);
    let row = endRow;
    const target = promptWidth + cursor;
    if (target < end) {
      const targetRow = Math.floor(target / cols);
      const targetCol = target % cols;
      if (endRow > targetRow) out += `\x1b[${endRow - targetRow}A`;
      out += "\r" + (targetCol ? `\x1b[${targetCol}C` : "");
      row = targetRow;
    }
    rowRef.current = row;
    term.write(out);
  }, []);

  /** Replace the line (history, Tab completion) with the cursor at its end. */
  const setLine = useCallback((text: string) => {
    inputRef.current = text;
    cursorRef.current = text.length;
    render();
  }, [render]);

  /** Leave the line as typed and move to the start of the next row. */
  const endLine = useCallback((suffix = "") => {
    cursorRef.current = inputRef.current.length;
    render();
    termRef.current?.write(suffix + "\r\n");
    rowRef.current = 0;
  }, [render]);

  /** Insert typed or pasted text at the cursor. */
  const insertText = useCallback((text: string) => {
    if (!text) return;
    const line = inputRef.current;
    const at = Math.min(cursorRef.current, line.length);
    inputRef.current = line.slice(0, at) + text + line.slice(at);
    cursorRef.current = at + text.length;
    if (!hiddenRef.current) render();
  }, [render]);

  const clearBootTimer = useCallback(() => {
    window.clearTimeout(bootTimerRef.current);
    bootTimerRef.current = undefined;
  }, []);

  // Print a CLI response and take over its prompt state.  While the device
  // is in its boot window, an empty line is sent once the window passes
  // (through submitRef: submitCommand is defined below).
  const submitRef = useRef<(cmd: string, echo?: string) => Promise<void>>(async () => {});
  const applyResponse = useCallback(
    (res: CLIResponse) => {
      if (res.output) {
        writeLine(colorOutput(res.output));
      }
      const messages = [...heldMessagesRef.current, ...(res.console ?? [])];
      heldMessagesRef.current = [];
      for (const message of messages) {
        writeLine(colorSyslog(message));
      }
      awaitingRef.current = Boolean(res.awaiting_input);
      hiddenRef.current = Boolean(res.input_hidden);
      promptRef.current = res.prompt;
      rowRef.current = 0;
      render();
      if (res.boot_window) {
        bootTimerRef.current = window.setTimeout(() => {
          bootTimerRef.current = undefined;
          void submitRef.current("");
        }, BOOT_WINDOW_MS);
      }
    },
    [render, writeLine],
  );

  // ── Submit command ────────────────────────────────────────────────────────

  const submitCommand = useCallback(
    async (cmd: string, echo = "") => {
      if (loadingRef.current) return;
      clearBootTimer();
      const trimmed = cmd.trim();

      endLine(echo);

      // Never keep passwords in the command history; a command repeated
      // straight away is kept once (Up then shows the previous one).
      if (trimmed && !hiddenRef.current && historyRef.current[0] !== trimmed) {
        historyRef.current.unshift(trimmed);
        if (historyRef.current.length > 50) historyRef.current.pop();
      }
      histIdxRef.current = -1;
      draftRef.current = "";
      inputRef.current = "";
      cursorRef.current = 0;

      if (!trimmed && !awaitingRef.current) {
        render();
        return;
      }

      loadingRef.current = true;
      try {
        const res = await sendCLICommand(sessionId, device.id, trimmed);
        applyResponse(res);
        onCommandRef.current?.();
      } catch {
        writeLine(`${C.red}% Connection error — is the simulation server running?${C.reset}`);
        render();
      } finally {
        loadingRef.current = false;
      }
    },
    [applyResponse, clearBootTimer, device.id, endLine, render, sessionId, writeLine],
  );
  submitRef.current = submitCommand;

  // ── Break / Mode button and power cycle ───────────────────────────────────

  const sendSignal = useCallback(
    async (action: CLISignal) => {
      if (loadingRef.current || !termRef.current) return;
      const booting = bootTimerRef.current !== undefined;
      clearBootTimer();
      const label = action === "power_cycle" ? "[power cycle]"
        : device.model === "switch" ? "[Mode button]" : "^Break";
      endLine(`${C.gray}${label}${C.reset}`);
      inputRef.current = "";
      cursorRef.current = 0;
      loadingRef.current = true;
      try {
        const res = await sendCLISignal(sessionId, device.id, action);
        // Already in the boot loader (rommon / switch:): Break does nothing.
        const inLoader = /^(rommon \d+ >|switch:)/.test(res.prompt);
        if (action === "break" && !booting && !inLoader && !res.output) {
          writeLine(`${C.gray}(Break only has an effect while the device boots: ` +
            `power cycle it, then send Break before IOS loads.)${C.reset}`);
        }
        applyResponse(res);
      } catch {
        writeLine(`${C.red}% Connection error — is the simulation server running?${C.reset}`);
        render();
      } finally {
        loadingRef.current = false;
        termRef.current?.focus();
      }
    },
    [applyResponse, clearBootTimer, device.id, device.model, endLine, render, sessionId, writeLine],
  );

  useEffect(() => clearBootTimer, [clearBootTimer]);

  // ── Pasted text ──────────────────────────────────────────────────────────────
  // Text that arrives without a keystroke (clipboard paste, IME): every
  // complete line is run in order, like pasting config into a real console;
  // whatever follows the last newline is inserted at the cursor.

  const pasteText = useCallback(
    async (text: string) => {
      const lines = text.replace(/\r\n?/g, "\n").replace(/\t/g, " ").split("\n");
      for (let i = 0; i < lines.length; i++) {
        insertText(lines[i].replace(/[\x00-\x1f\x7f]/g, ""));
        if (i < lines.length - 1) await submitCommand(inputRef.current);
      }
    },
    [insertText, submitCommand],
  );

  // ── Tab completion ──────────────────────────────────────────────────────────

  // Completes the line when the cursor is at its end.  The answer is used
  // only if the line has not changed while it was on its way.
  const doTabComplete = useCallback(async () => {
    if (loadingRef.current) return;
    const partial = inputRef.current;
    if (!partial.trim() || cursorRef.current !== partial.length) return;

    loadingRef.current = true;
    try {
      const res = await completeCLICommand(sessionId, device.id, partial);
      if (res.completed && res.completed !== partial.trimEnd() && inputRef.current === partial) {
        setLine(res.completed + (res.word_done === false ? "" : " "));
      }
    } catch {
      // Silent — tab on error does nothing (IOS behaviour)
    } finally {
      loadingRef.current = false;
    }
  }, [sessionId, device.id, setLine]);

  // ── ? help ─────────────────────────────────────────────────────────────────

  // As in IOS: "?" is echoed, help for the text before the cursor is
  // printed, and the line is shown again as it was (without the "?").
  const doHelp = useCallback(async () => {
    if (loadingRef.current) return;
    const cursor = cursorRef.current;
    const partial = inputRef.current.slice(0, cursor) + "?";
    endLine("?");

    loadingRef.current = true;
    try {
      const res = await getCLIHelp(sessionId, device.id, partial);
      if (res.help) writeLine(colorOutput(res.help));
    } catch {
      // No help available: just show the line again.
    } finally {
      loadingRef.current = false;
      cursorRef.current = cursor;
      rowRef.current = 0;
      render();
    }
  }, [sessionId, device.id, endLine, render, writeLine]);

  // ── Asynchronous console messages ─────────────────────────────────────────
  // Messages caused elsewhere (a cable plugged in, the peer port shut down)
  // are fetched periodically and printed above the current line.
  useEffect(() => {
    let stopped = false;
    const tick = async () => {
      if (stopped || loadingRef.current || !termRef.current) return;
      try {
        const res = await getConsoleMessages(sessionId, device.id);
        if (stopped || !termRef.current) return;
        if (!res.console.length && !heldMessagesRef.current.length) return;
        // A command sent meanwhile: these are printed after its output (or
        // by the next check, after ? help or Tab).
        if (loadingRef.current) {
          heldMessagesRef.current.push(...res.console);
          return;
        }
        const messages = [...heldMessagesRef.current, ...res.console];
        heldMessagesRef.current = [];
        const term = termRef.current;
        clearLine();
        for (const message of messages) {
          term.write(colorSyslog(message) + "\r\n");
        }
        render();
      } catch {
        // Session gone or network hiccup: the next tick retries.
      }
    };
    const id = window.setInterval(() => { void tick(); }, CONSOLE_POLL_MS);
    return () => { stopped = true; window.clearInterval(id); };
  }, [sessionId, device.id, clearLine, render]);

  // ── Initialise xterm.js ───────────────────────────────────────────────────

  useEffect(() => {
    if (!containerRef.current) return;

    let term: import("@xterm/xterm").Terminal | undefined;
    let ro: ResizeObserver | undefined;
    // Set by cleanup.  The terminal is created after async imports, so a
    // cleanup can run first (React StrictMode mounts effects twice in
    // development); without this guard two terminals would share the box.
    let disposed = false;

    (async () => {
      const { Terminal } = await import("@xterm/xterm");
      const { FitAddon } = await import("@xterm/addon-fit");
      if (disposed || !containerRef.current) return;

      const live = new Terminal({
        fontFamily: "'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace",
        fontSize: 13,
        lineHeight: 1.4,
        cursorBlink: true,
        cursorStyle: "block",
        theme: {
          background: "#010409",
          foreground: "#e6edf3",
          cursor: "#58a6ff",
          selectionBackground: "#1d3558",
          black: "#010409",
          brightBlack: "#484f58",
          cyan: "#39c5cf",
          brightCyan: "#58a6ff",
          green: "#3fb950",
          brightGreen: "#26a641",
          red: "#f85149",
          brightRed: "#da3633",
          white: "#e6edf3",
          brightWhite: "#ffffff",
          yellow: "#d29922",
        },
        scrollback: 1000,
      });
      term = live;

      const fit = new FitAddon();
      live.loadAddon(fit);
      live.open(containerRef.current!);
      if (containerRef.current!.clientWidth > 0 && containerRef.current!.clientHeight > 0) fit.fit();

      termRef.current = term;

      // Welcome banner
      writeLine(`${C.bold}${C.cyan}NetLab Academy — Educational Network Simulator${C.reset}`);
      const kind = device.catalogId === "ip-phone" ? "IP phone" : device.model;
      writeLine(`${C.gray}Connected to: ${device.hostname ?? device.id} (${kind})${C.reset}`);
      writeLine(`${C.gray}Type ? for available commands. Tab to complete.${C.reset}`);
      writeLine("");
      render();

      // ── Key handler ─────────────────────────────────────────────────────────

      // Ctrl/Cmd+V pastes and Ctrl/Cmd+C copies a selection, as in any
      // terminal app; xterm would otherwise send them as ^V / ^C.
      live.attachCustomKeyEventHandler((ev) => {
        // Ctrl+Break (reported as "Cancel") or Pause/Break sends Break.
        if (canReboot && (ev.key === "Pause" || ev.key === "Cancel")) {
          if (ev.type === "keydown") void sendSignal("break");
          return false;
        }
        if (ev.type !== "keydown" || !(ev.ctrlKey || ev.metaKey)) return true;
        const k = ev.key.toLowerCase();
        if (k === "v") return false;
        if (k === "c" && live.hasSelection()) return false;
        return true;
      });

      // xterm reports a keystroke through onKey and then again through
      // onData; only data without a keystroke (paste, IME) goes to pasteText.
      let fromKey = false;
      live.onData((data) => {
        if (fromKey) { fromKey = false; return; }
        void pasteText(data);
      });

      live.onKey(({ key, domEvent }) => {
        fromKey = true;
        queueMicrotask(() => { fromKey = false; });
        const ev = domEvent;

        const ctrl = ev.ctrlKey && !ev.altKey && !ev.metaKey;
        const ctrlKey = ctrl ? ev.key.toLowerCase() : "";

        // Enter — run the line exactly as shown
        if (ev.key === "Enter") {
          void submitCommand(inputRef.current);
          return;
        }

        // Password prompt: characters are collected without echo; only
        // Backspace edits.  No Tab, ? or history.
        if (hiddenRef.current) {
          if (ev.key === "Backspace") {
            inputRef.current = inputRef.current.slice(0, -1);
          } else if (key && key.length === 1 && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
            inputRef.current += key;
          }
          cursorRef.current = inputRef.current.length;
          if (ev.key === "Tab") ev.preventDefault();
          return;
        }

        const line = inputRef.current;
        const at = Math.min(cursorRef.current, line.length);
        const edit = (text: string, cursor: number) => {
          inputRef.current = text;
          cursorRef.current = cursor;
          render();
        };

        // IOS line editing: Backspace, Delete / Ctrl+D, Ctrl+K (to the end),
        // Ctrl+U / Ctrl+X (to the start of the line)
        if (ev.key === "Backspace") {
          if (at > 0) edit(line.slice(0, at - 1) + line.slice(at), at - 1);
          return;
        }
        if (ev.key === "Delete" || ctrlKey === "d") {
          if (at < line.length) edit(line.slice(0, at) + line.slice(at + 1), at);
          return;
        }
        if (ctrlKey === "k") {
          edit(line.slice(0, at), at);
          return;
        }
        if (ctrlKey === "u" || ctrlKey === "x") {
          edit(line.slice(at), 0);
          return;
        }

        // Cursor movement: arrows, Ctrl+B / Ctrl+F, Home / Ctrl+A, End / Ctrl+E
        if (ev.key === "ArrowLeft" || ctrlKey === "b") {
          if (at > 0) edit(line, at - 1);
          return;
        }
        if (ev.key === "ArrowRight" || ctrlKey === "f") {
          if (at < line.length) edit(line, at + 1);
          return;
        }
        if (ev.key === "Home" || ctrlKey === "a") {
          edit(line, 0);
          return;
        }
        if (ev.key === "End" || ctrlKey === "e") {
          edit(line, line.length);
          return;
        }

        // Tab — completion
        if (ev.key === "Tab") {
          ev.preventDefault();
          void doTabComplete();
          return;
        }

        // ? — help for the text before the cursor ("?" is not kept)
        if (key === "?" && !ev.ctrlKey && !ev.altKey) {
          void doHelp();
          return;
        }

        // History: Up / Ctrl+P older, Down / Ctrl+N newer.  The line being
        // typed is kept and comes back after the newest entry.
        if (ev.key === "ArrowUp" || ctrlKey === "p") {
          const hist = historyRef.current;
          if (histIdxRef.current < hist.length - 1) {
            if (histIdxRef.current === -1) draftRef.current = line;
            histIdxRef.current++;
            setLine(hist[histIdxRef.current]);
          }
          return;
        }
        if (ev.key === "ArrowDown" || ctrlKey === "n") {
          if (histIdxRef.current > 0) {
            histIdxRef.current--;
            setLine(historyRef.current[histIdxRef.current]);
          } else if (histIdxRef.current === 0) {
            histIdxRef.current = -1;
            setLine(draftRef.current);
          }
          return;
        }

        // Ctrl+C — abandon the line
        if (ctrlKey === "c") {
          endLine("^C");
          inputRef.current = "";
          cursorRef.current = 0;
          histIdxRef.current = -1;
          render();
          return;
        }

        // Ctrl+Z — same as 'end'
        if (ctrlKey === "z") {
          void submitCommand("end", "^Z");
          return;
        }

        // Printable characters are inserted at the cursor
        if (key && key.length === 1 && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
          insertText(key);
        }
      });

      // Follow the size of the panel: refit rows/columns whenever the
      // container changes (panel dragged, window resized, tab shown again).
      // A hidden console has no size; fitting it then would squash the
      // terminal to one column, so it waits until it is visible.
      let frame = 0;
      ro = new ResizeObserver(() => {
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(() => {
          const el = containerRef.current;
          if (disposed || !el || el.clientWidth === 0 || el.clientHeight === 0) return;
          fit.fit();
          live.scrollToBottom();
        });
      });
      ro.observe(containerRef.current!);
    })();

    return () => {
      disposed = true;
      ro?.disconnect();
      term?.dispose();
      if (termRef.current === term) termRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Fills its parent; the parent (the console pane) sets the height.
  const buttonClass = "flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-[#8b949e] " +
    "hover:bg-white/5 hover:text-[#e6edf3] focus-visible:outline focus-visible:outline-1 " +
    "focus-visible:outline-[#58a6ff]";
  return (
    <div className="flex h-full min-h-0 flex-col bg-[#010409]">
      {canReboot && (
        <div className="flex shrink-0 items-center justify-end gap-1 border-b border-white/10 px-2 py-0.5">
          <button type="button" className={buttonClass} onClick={() => void sendSignal("break")}
            title={device.model === "switch"
              ? "Press the Mode button: during the boot, stops in the boot loader (switch:)"
              : "Send Break (Ctrl+Break): during the boot, stops in ROM monitor (rommon)"}>
            <Zap size={12} aria-hidden="true" />
            {device.model === "switch" ? "Mode button" : "Send Break"}
          </button>
          <button type="button" className={buttonClass} onClick={() => void sendSignal("power_cycle")}
            title="Turn the device off and on again. Unsaved changes are lost.">
            <Power size={12} aria-hidden="true" /> Power cycle
          </button>
        </div>
      )}
      <div className="min-h-0 flex-1 px-1.5 py-1" onClick={() => termRef.current?.focus()}>
        <div ref={containerRef} className="h-full w-full" />
      </div>
    </div>
  );
}
