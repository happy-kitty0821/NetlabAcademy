"use client";

/**
 * xterm.js console for one simulated device, talking to the CLI API: Tab
 * completion, ? help, history (Up/Down), Ctrl+C / Ctrl+Z, password prompts
 * without echo.  Device messages (%LINK-3-UPDOWN, ...) are printed as they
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
}

export function DeviceTerminal({ sessionId, device }: DeviceTerminalProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<import("@xterm/xterm").Terminal | null>(null);

  // Mutable state stored in refs so the key handler closure can access them
  const promptRef = useRef(`${device.hostname ?? device.id}>`);
  // Set from the last CLI response: the device is reading the next line
  // itself (so an empty Enter must still be sent) and/or it is a password.
  const awaitingRef = useRef(false);
  const hiddenRef = useRef(false);
  const inputRef = useRef<string>("");
  const historyRef = useRef<string[]>([]);
  const histIdxRef = useRef<number>(-1);
  const loadingRef = useRef<boolean>(false);
  // Pending "let the boot continue" while the device is in its boot window.
  const bootTimerRef = useRef<number | undefined>(undefined);
  const canReboot = device.model === "switch" || device.model === "router";


  // ── Write helpers ─────────────────────────────────────────────────────────

  const write = useCallback((text: string) => {
    // xterm.js requires \r\n for line breaks; \n alone causes a staircase effect
    termRef.current?.write(text.replace(/\n/g, "\r\n"));
  }, []);

  const writeLine = useCallback((text: string) => {
    termRef.current?.write(text.replace(/\n/g, "\r\n") + "\r\n");
  }, []);

  const redrawLine = useCallback(() => {
    const term = termRef.current;
    if (!term) return;
    term.write("\r\x1b[K");  // CR + clear line
    term.write(colorPrompt(promptRef.current));
    term.write(inputRef.current);
  }, []);

  const clearBootTimer = useCallback(() => {
    window.clearTimeout(bootTimerRef.current);
    bootTimerRef.current = undefined;
  }, []);

  // Print a CLI response and take over its prompt state.  While the device
  // is in its boot window, an empty line is sent once the window passes
  // (through submitRef: submitCommand is defined below).
  const submitRef = useRef<(cmd: string) => Promise<void>>(async () => {});
  const applyResponse = useCallback(
    (res: CLIResponse) => {
      if (res.output) {
        writeLine(colorOutput(res.output));
      }
      for (const message of res.console ?? []) {
        writeLine(colorSyslog(message));
      }
      awaitingRef.current = Boolean(res.awaiting_input);
      hiddenRef.current = Boolean(res.input_hidden);
      promptRef.current = res.prompt;
      write(colorPrompt(promptRef.current));
      if (res.boot_window) {
        bootTimerRef.current = window.setTimeout(() => {
          bootTimerRef.current = undefined;
          void submitRef.current("");
        }, BOOT_WINDOW_MS);
      }
    },
    [write, writeLine],
  );

  // ── Submit command ────────────────────────────────────────────────────────

  const submitCommand = useCallback(
    async (cmd: string) => {
      if (loadingRef.current) return;
      clearBootTimer();
      const trimmed = cmd.trim();

      write("\r\n");

      // Never keep passwords in the command history.
      if (trimmed && !hiddenRef.current) {
        historyRef.current.unshift(trimmed);
        if (historyRef.current.length > 50) historyRef.current.pop();
      }
      histIdxRef.current = -1;
      inputRef.current = "";

      if (!trimmed && !awaitingRef.current) {
        write(colorPrompt(promptRef.current));
        return;
      }

      loadingRef.current = true;
      try {
        const res = await sendCLICommand(sessionId, device.id, trimmed);
        applyResponse(res);
      } catch {
        writeLine(`${C.red}% Connection error — is the simulation server running?${C.reset}`);
        write(colorPrompt(promptRef.current));
      } finally {
        loadingRef.current = false;
      }
    },
    [applyResponse, clearBootTimer, device.id, sessionId, write, writeLine],
  );
  submitRef.current = submitCommand;

  // ── Break / Mode button and power cycle ───────────────────────────────────

  const sendSignal = useCallback(
    async (action: CLISignal) => {
      if (loadingRef.current || !termRef.current) return;
      const booting = bootTimerRef.current !== undefined;
      clearBootTimer();
      inputRef.current = "";
      const label = action === "power_cycle" ? "[power cycle]"
        : device.model === "switch" ? "[Mode button]" : "^Break";
      write(`${C.gray}${label}${C.reset}\r\n`);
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
        write(colorPrompt(promptRef.current));
      } finally {
        loadingRef.current = false;
        termRef.current?.focus();
      }
    },
    [applyResponse, clearBootTimer, device.id, device.model, sessionId, write, writeLine],
  );

  useEffect(() => clearBootTimer, [clearBootTimer]);

  // ── Pasted text ──────────────────────────────────────────────────────────────
  // Text that arrives without a keystroke (clipboard paste, IME): every
  // complete line is run in order, like pasting config into a real console;
  // whatever follows the last newline stays on the input line.

  const pasteText = useCallback(
    async (text: string) => {
      const lines = text.replace(/\r\n?/g, "\n").replace(/\t/g, " ").split("\n");
      for (let i = 0; i < lines.length; i++) {
        const chunk = lines[i].replace(/[\x00-\x1f\x7f]/g, "");
        inputRef.current += chunk;
        if (!hiddenRef.current) termRef.current?.write(chunk);
        if (i < lines.length - 1) await submitCommand(inputRef.current);
      }
    },
    [submitCommand],
  );

  // ── Tab completion ──────────────────────────────────────────────────────────

  const doTabComplete = useCallback(async () => {
    if (loadingRef.current) return;
    const partial = inputRef.current;
    if (!partial.trim()) return;

    loadingRef.current = true;
    try {
      const res = await completeCLICommand(sessionId, device.id, partial);
      if (res.completed && res.completed !== partial) {
        // Replace the current input with the completed version
        inputRef.current = res.completed + " ";
        redrawLine();
      }
    } catch {
      // Silent — tab on error does nothing (IOS behaviour)
    } finally {
      loadingRef.current = false;
    }
  }, [sessionId, device.id, redrawLine]);

  // ── ? help ─────────────────────────────────────────────────────────────────

  const doHelp = useCallback(async () => {
    if (loadingRef.current) return;
    const partial = inputRef.current;

    loadingRef.current = true;
    try {
      const res = await getCLIHelp(sessionId, device.id, partial);
      // Print the help text on a new line, then re-display the prompt + input
      write("\r\n");
      if (res.help) {
        writeLine(colorOutput(res.help));
      }
      write(colorPrompt(promptRef.current));
      write(inputRef.current);
    } catch {
      write("\r\n");
      write(colorPrompt(promptRef.current));
      write(inputRef.current);
    } finally {
      loadingRef.current = false;
    }
  }, [sessionId, device.id, write, writeLine]);

  // ── Asynchronous console messages ─────────────────────────────────────────
  // Messages caused elsewhere (a cable plugged in, the peer port shut down)
  // are fetched periodically and printed above the current line.
  useEffect(() => {
    let stopped = false;
    const tick = async () => {
      if (stopped || loadingRef.current || !termRef.current) return;
      try {
        const res = await getConsoleMessages(sessionId, device.id);
        if (stopped || !res.console.length || !termRef.current) return;
        const term = termRef.current;
        term.write("\r\x1b[K");
        for (const message of res.console) {
          term.write(colorSyslog(message) + "\r\n");
        }
        term.write(colorPrompt(promptRef.current));
        if (!hiddenRef.current) term.write(inputRef.current);
      } catch {
        // Session gone or network hiccup: the next tick retries.
      }
    };
    const id = window.setInterval(() => { void tick(); }, CONSOLE_POLL_MS);
    return () => { stopped = true; window.clearInterval(id); };
  }, [sessionId, device.id]);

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
      writeLine(`${C.gray}Connected to: ${device.hostname ?? device.id} (${device.model})${C.reset}`);
      writeLine(`${C.gray}Type ? for available commands. Tab to complete.${C.reset}`);
      writeLine("");
      write(colorPrompt(promptRef.current));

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

        // Enter — submit command
        if (ev.key === "Enter") {
          submitCommand(inputRef.current);
          return;
        }

        // Backspace (silent while typing a password)
        if (ev.key === "Backspace") {
          if (inputRef.current.length > 0) {
            inputRef.current = inputRef.current.slice(0, -1);
            if (!hiddenRef.current) live.write("\b \b");
          }
          return;
        }

        // Password prompt: collect characters without echo, no Tab / ? / history
        if (hiddenRef.current) {
          if (key && key.length === 1 && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
            inputRef.current += key;
          }
          if (ev.key === "Tab") ev.preventDefault();
          return;
        }

        // Tab — tab completion
        if (ev.key === "Tab") {
          ev.preventDefault();
          doTabComplete();
          return;
        }

        // ? — inline help (only when ? is the last character on the line)
        if (key === "?" && !ev.ctrlKey && !ev.altKey) {
          // Echo the ? then trigger help
          inputRef.current += "?";
          live.write("?");
          doHelp();
          return;
        }

        // Arrow Up — history previous
        if (ev.key === "ArrowUp") {
          const hist = historyRef.current;
          if (histIdxRef.current < hist.length - 1) {
            histIdxRef.current++;
            inputRef.current = hist[histIdxRef.current];
            redrawLine();
          }
          return;
        }

        // Arrow Down — history next
        if (ev.key === "ArrowDown") {
          if (histIdxRef.current > 0) {
            histIdxRef.current--;
            inputRef.current = historyRef.current[histIdxRef.current];
          } else {
            histIdxRef.current = -1;
            inputRef.current = "";
          }
          redrawLine();
          return;
        }

        // Ctrl+C — clear current line
        if (ev.ctrlKey && ev.key === "c") {
          inputRef.current = "";
          write("^C\r\n");
          write(colorPrompt(promptRef.current));
          return;
        }

        // Ctrl+Z — same as 'end'
        if (ev.ctrlKey && ev.key === "z") {
          inputRef.current = "";
          write("^Z\r\n");
          submitCommand("end");
          return;
        }

        // Printable characters
        if (key && key.length === 1 && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
          // Remove trailing ? if present (user might have triggered help then continues typing)
          inputRef.current = inputRef.current.replace(/\?$/, "");
          inputRef.current += key;
          live.write(key);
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
