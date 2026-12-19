"use client";

import { useCallback, useMemo, useRef, useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import {
  ReactFlow,
  Background,
  Controls,
  BackgroundVariant,
  useNodesState,
  useEdgesState,
  SelectionMode,
  ConnectionMode,
  ConnectionLineType,
  type Connection,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";

import { nodeTypes }         from "@/components/labs/FlowNodes";
import { edgeTypes, LINK_STYLE } from "@/components/labs/FlowEdge";
import { normalizeEdges, portOn } from "@/lib/edgeLabels";
import { convertFlowToTopology, TopologyValidationError } from "@/lib/convertFlowToTopology";
import type { DeviceNode }   from "@/lib/convertFlowToTopology";
import type { DeviceNodeData } from "@/lib/deviceTypes";
import { DEFAULT_DEVICE_CATALOG } from "@/lib/deviceTypes";
import { MAJOR_EVERY, snapPoint, useWorkspacePrefs } from "@/lib/workspacePrefs";
import { NODE_TILE } from "@/components/labs/FlowNodes";
import {
  addSimulationLink, createSimulation, deleteSimulation, getLabConfigs, getLabUpdates, getRunningConfigs, getSimulation,
  examRunningKey, loadRunningSession, RUNNING_KEY, storeRunningSession,
  readLabStream, simulationGone,
  removeSimulationLink, updateLiveDevice, addSimulationDevice, removeSimulationDevice,
} from "@/lib/simulation-api";
import { withKeptState, withoutKeptState } from "@/lib/savedConfigs";
import {
  canvasForSaving, createLab, getLab, isLabId, labErrorText, listFolders, updateLab,
  type LabAssignment, type LabFolder,
} from "@/lib/lab-api";
import { assignmentHref, submitAssignment } from "@/lib/assignments-api";
import { attemptHref, getExamLab, type ExamLab, type ExamLocks } from "@/lib/exams-api";
import type {
  LabUpdates, LiveState, PortLiveState, SyslogEntry, TopologyDocument, TraceEvent,
} from "@/lib/simulation-api";

import { WorkspaceToolbar } from "@/components/labs/workspace/WorkspaceToolbar";
import { DevicePalette }    from "@/components/labs/workspace/DevicePalette";
import { NodeConfigPopup }  from "@/components/labs/workspace/NodeConfigPopup";
import { InspectorPanel, type Selection } from "@/components/labs/workspace/InspectorPanel";
import { BottomPanel, type BottomTab } from "@/components/labs/workspace/BottomPanel";
import { LinkDialog }       from "@/components/labs/workspace/LinkDialog";
import { LabRunningContext, LiveStateContext } from "@/components/labs/FlowNodes";
import { SaveLabDialog }    from "@/components/labs/workspace/SaveLabDialog";
import { AssignmentPanel }  from "@/components/labs/workspace/AssignmentPanel";
import { ExamPanel }        from "@/components/labs/workspace/ExamPanel";
import { useExamLab }       from "@/components/labs/workspace/useExamLab";
import { Countdown }        from "@/components/exams/Countdown";
import { hasLocks, LockChip, WarningDialog } from "@/components/exams/ExamLockNotice";
import { useExamLock }      from "@/components/exams/useExamLock";
import { useConfirm, type ConfirmOptions } from "@/components/ui/ConfirmDialog";
import { FilePlus2, LayoutGrid, Network, Send, Trash2 } from "lucide-react";

export type SimState = "stopped" | "starting" | "running" | "stopping";

// ── Storage ───────────────────────────────────────────────────────────────────
// Use v4 key so stale data from old sessions doesn't load
const STORAGE_KEY = "netlab_canvas_v4";

// Fitting a lab to the canvas never zooms in past 100% (as in CML): a
// small lab stays at its real size instead of filling the screen with
// giant devices, while a large one still zooms out to fit.
const FIT_VIEW = { padding: 0.25, maxZoom: 1 };

// Clear any old storage keys from previous versions
const OLD_KEYS = ["netlab_canvas_v3", "netlab_canvas_v2", "netlab_topo_v2"];

function clearOldStorage() {
  if (typeof window === "undefined") return;
  OLD_KEYS.forEach((k) => {
    try { sessionStorage.removeItem(k); } catch { /* ignore */ }
  });
}

function loadCanvas(): { nodes: DeviceNode[]; edges: Edge[] } | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch { return null; }
}

function saveCanvas(nodes: DeviceNode[], edges: Edge[]) {
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ nodes, edges })); }
  catch { /* quota */ }
}

// The saved lab this tab is editing, so a page refresh keeps the association.
const CURRENT_LAB_KEY = "netlab_current_lab";

interface CurrentLab {
  id: string; name: string; description: string; savedSnapshot: string;
  /** Someone else's lab, or the user's own turned-in assignment lab: changes can only be saved as a copy. */
  readOnly?: boolean;
  /** The signed-in user owns it (a turned-in assignment lab is read-only but still theirs). */
  isOwner?: boolean;
  ownerName?: string;
  /** The assignment this lab is a student's work for. */
  assignment?: LabAssignment | null;
  /** The owner's folder for it (where "Save as" puts the new lab by default). */
  folder?: string | null;
}

// The folder a new lab is saved into by default ("New lab here" on the Labs page).
const NEW_LAB_FOLDER_KEY = "netlab_new_lab_folder";

function loadNewLabFolder(): string | null {
  try { return sessionStorage.getItem(NEW_LAB_FOLDER_KEY); } catch { return null; }
}

function storeNewLabFolder(folder: string | null) {
  try {
    if (folder) sessionStorage.setItem(NEW_LAB_FOLDER_KEY, folder);
    else sessionStorage.removeItem(NEW_LAB_FOLDER_KEY);
  } catch { /* storage unavailable */ }
}

function loadCurrentLab(): CurrentLab | null {
  try {
    const raw = sessionStorage.getItem(CURRENT_LAB_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch { return null; }
}

function storeCurrentLab(lab: CurrentLab | null) {
  try {
    if (lab) sessionStorage.setItem(CURRENT_LAB_KEY, JSON.stringify(lab));
    else sessionStorage.removeItem(CURRENT_LAB_KEY);
  } catch { /* quota */ }
}

/**
 * The exam question the workspace was opened for (?exam=<attempt>&question=<n>).
 * Its lab is the server's: it never becomes this tab's canvas, and what the
 * tab had open before stays as it was.
 */
function examFromUrl(): { attempt: string; question: number } | null {
  const params = new URLSearchParams(window.location.search);
  const attempt = params.get("exam");
  const question = Number(params.get("question"));
  return isLabId(attempt) && Number.isInteger(question) && question > 0 ? { attempt, question } : null;
}

const NO_LOCKS: ExamLocks = { lock_copy: false, lock_tabs: false, lock_limit: null };

const snapshot = (nodes: DeviceNode[], edges: Edge[]) =>
  JSON.stringify(canvasForSaving(nodes, edges));

const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/**
 * The question asked before unsaved work on the canvas is thrown away:
 * by starting a new lab, or by leaving for the lab list.
 */
function discardQuestion(
  kind: "new" | "leave", devices: number, links: number, labName: string | null,
): ConfirmOptions {
  return {
    tone: "warning",
    title: kind === "new" ? "Start a new lab?" : "Leave without saving?",
    message: kind === "new"
      ? "The canvas has changes that aren't saved. Starting a new lab clears them."
      : "The canvas has changes that aren't saved. Leaving now discards them.",
    confirmLabel: kind === "new" ? "Discard and start new" : "Discard and leave",
    cancelLabel: "Keep editing",
    from: { label: "Canvas", icon: Network },
    to: kind === "new"
      ? { label: "New lab", icon: FilePlus2 }
      : { label: "My labs", icon: LayoutGrid },
    details: [
      { label: "Lab", value: labName ?? "Untitled (never saved)" },
      { label: "On canvas", value: `${count(devices, "device")}, ${count(links, "link")}` },
    ],
    log: "%LAB-4-UNSAVED: Canvas changes not saved, will be discarded",
  };
}

// ── ID counter ────────────────────────────────────────────────────────────────
let _counter = 100;
function bumpCounter(nodes: DeviceNode[]) {
  for (const n of nodes) {
    const m = n.id.match(/^n-(\d+)$/);
    if (m) { const v = parseInt(m[1]); if (v >= _counter) _counter = v + 1; }
  }
}
function nextId() { return `n-${++_counter}`; }

// ── Page component ────────────────────────────────────────────────────────────

export default function WorkspacePage() {
  // Clear stale storage from old sessions on first render
  useEffect(() => { clearOldStorage(); }, []);

  const router = useRouter();
  const confirm = useConfirm();
  const prefs = useWorkspacePrefs();
  const [nodes, setNodes, onNodesChange] = useNodesState<DeviceNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  // ── Saved-lab state ─────────────────────────────────────────────────────
  const [currentLab, setCurrentLab] = useState<CurrentLab | null>(null);
  // "copy": save someone else's shared lab as the user's own copy.
  const [saveDialog, setSaveDialog] = useState<null | "save" | "saveAs" | "copy">(null);
  const [saving,     setSaving]     = useState(false);
  const [labError,   setLabError]   = useState<string | null>(null);
  const [labNotice,  setLabNotice]  = useState<string | null>(null);

  const rememberLab = useCallback((lab: CurrentLab | null) => {
    setCurrentLab(lab);
    storeCurrentLab(lab);
  }, []);

  // Whether the lab this tab had running is picked up again once the canvas
  // is loaded: only when the canvas shown is this tab's own (a reload).
  const [resume, setResume] = useState<"pending" | "reattach" | "forget">("pending");

  // Load after mount (avoid SSR mismatch): ?lab=<uuid> opens a saved lab;
  // otherwise restore this tab's canvas (and its saved-lab association).
  // Once only: the canvas is stored again on every change (empty at first),
  // so a second run (React runs effects twice in development) would read an
  // empty canvas and replace the tab's with the saved lab.
  const loadedRef = useRef(false);
  // The lab of an exam question (see examFromUrl), and where its running lab is remembered.
  const [exam, setExam] = useState<ExamLab | null>(null);
  const [examMode, setExamMode] = useState(false);
  const runningKeyRef = useRef(RUNNING_KEY);
  useEffect(() => {
    if (loadedRef.current) return;
    loadedRef.current = true;
    const examLab = examFromUrl();
    if (examLab) {
      setExamMode(true);
      runningKeyRef.current = examRunningKey(examLab.attempt, examLab.question);
      getExamLab(examLab.attempt, examLab.question)
        .then((lab) => {
          const shown = canvasForSaving(lab.topology.nodes, lab.topology.edges);
          bumpCounter(shown.nodes);
          setNodes(shown.nodes);
          setEdges(shown.edges);
          setExam(lab);
          setResume("reattach");
        })
        .catch((err) => {
          setLabError(`Could not open the exam's lab: ${labErrorText(err)}`);
          setResume("forget");
        });
      return;
    }
    const saved = loadCanvas();
    const storedLab = loadCurrentLab();
    const requested = new URLSearchParams(window.location.search).get("lab");
    if (isLabId(requested)) {
      getLab(requested)
        .then((lab) => {
          const loaded = canvasForSaving(lab.topology?.nodes ?? [], lab.topology?.edges ?? []);
          // Reloading the lab this tab has open keeps the tab's canvas, with
          // its changes not saved yet, and the lab it has running.
          const keepTab = storedLab?.id === lab.id && !!saved?.nodes?.length;
          const shown = keepTab ? { nodes: saved!.nodes, edges: saved!.edges ?? [] } : loaded;
          bumpCounter(shown.nodes);
          setNodes(shown.nodes);
          setEdges(shown.edges);
          rememberLab({ id: lab.id, name: lab.name, description: lab.description,
                        savedSnapshot: JSON.stringify(loaded),
                        readOnly: !lab.is_owner || Boolean(lab.assignment?.locked),
                        isOwner: lab.is_owner, ownerName: lab.owner_name, folder: lab.folder,
                        assignment: lab.assignment });
          setLabError(null);
          setResume(keepTab ? "reattach" : "forget");
        })
        .catch((err) => {
          setLabError(`Could not open lab: ${labErrorText(err)}`);
          setResume("forget");
        });
      return;
    }
    if (new URLSearchParams(window.location.search).get("new") === "1") {
      // "Create New Lab": start empty, unless this tab holds unsaved work
      // the user wants to keep.  ?folder=<id> is where it will be saved.
      storeNewLabFolder(new URLSearchParams(window.location.search).get("folder"));
      window.history.replaceState(null, "", "/labs/workspace");
      const hasNodes = !!saved?.nodes?.length;
      const unsaved = hasNodes && (!storedLab ||
        snapshot(saved!.nodes, saved!.edges ?? []) !== storedLab.savedSnapshot);
      if (!unsaved) {
        sessionStorage.removeItem(STORAGE_KEY);
        storeCurrentLab(null);
        setResume("forget");
        return;
      }
      // Show the unsaved canvas behind the question; clear it on "discard".
      restoreTab();
      void confirm(discardQuestion("new", saved!.nodes.length, saved!.edges?.length ?? 0,
                                   storedLab?.name ?? null))
        .then((discard) => {
          setResume(discard ? "forget" : "reattach");
          if (!discard) return;
          setNodes([]);
          setEdges([]);
          sessionStorage.removeItem(STORAGE_KEY);
          rememberLab(null);
        });
      return;
    }
    restoreTab();
    setResume("reattach");

    function restoreTab() {
      if (saved?.nodes?.length) {
        bumpCounter(saved.nodes);
        setNodes(saved.nodes);
        setEdges(saved.edges ?? []);
      }
      setCurrentLab(storedLab);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const dirty = useMemo(() => {
    if (examMode) return false;       // saved by itself (useExamLab)
    if (!currentLab) return nodes.length > 0;
    return snapshot(nodes, edges) !== currentLab.savedSnapshot;
  }, [examMode, nodes, edges, currentLab]);

  // Clear the "Saved" notice after a moment.
  useEffect(() => {
    if (!labNotice) return;
    const t = setTimeout(() => setLabNotice(null), 2500);
    return () => clearTimeout(t);
  }, [labNotice]);

  // Reads what the running devices keep before saving (defined below,
  // once the simulation state is declared).
  const keepStateRef = useRef<() => Promise<DeviceNode[]>>(async () => []);

  // The user's folders, for the Save dialog (read when it opens).
  const [folders, setFolders] = useState<LabFolder[] | null>(null);
  useEffect(() => {
    if (!saveDialog) return;
    let live = true;
    listFolders().then((list) => { if (live) setFolders(list); })
      .catch(() => { if (live) setFolders([]); });
    return () => { live = false; };
  }, [saveDialog]);

  const persistLab = useCallback(async (
    mode: "update" | "create", name: string, description: string, folder: string | null = null,
  ): Promise<boolean> => {
    setSaving(true);
    setLabError(null);
    const current = await keepStateRef.current();
    const topology = canvasForSaving(current, edges);
    try {
      // A lab of someone else's is never updated: saving makes a copy that
      // records where it came from.
      const updating = mode === "update" && currentLab && !currentLab.readOnly;
      const lab = updating
        ? await updateLab(currentLab.id, { name, description, topology })
        : await createLab({ name, description, topology, folder,
                            parent_id: currentLab?.readOnly ? currentLab.id : undefined });
      rememberLab({ id: lab.id, name: lab.name, description: lab.description,
                    savedSnapshot: JSON.stringify(topology), folder: lab.folder, isOwner: true,
                    assignment: lab.assignment });
      if (mode === "create") storeNewLabFolder(null);
      window.history.replaceState(null, "", `/labs/workspace?lab=${lab.id}`);
      setSaveDialog(null);
      setLabNotice(mode === "update" ? "Saved" : `Saved as "${lab.name}"`);
      return true;
    } catch (err) {
      setLabError(`Save failed: ${labErrorText(err)}`);
      return false;
    } finally {
      setSaving(false);
    }
  }, [edges, currentLab, rememberLab]);

  const saveExamRef = useRef<() => void>(() => {});
  const handleSave = useCallback(() => {
    if (examMode) saveExamRef.current();
    else if (currentLab?.readOnly) setSaveDialog("copy");
    else if (currentLab) void persistLab("update", currentLab.name, currentLab.description);
    else setSaveDialog("save");
  }, [examMode, currentLab, persistLab]);

  // Turn in the assignment this lab is for (saving unsaved changes first).
  const handleTurnIn = useCallback(async () => {
    const assignment = currentLab?.assignment;
    if (!currentLab || !assignment || currentLab.readOnly) return;
    const ok = await confirm({
      title: `Turn in ${assignment.title}?`,
      message: (dirty
        ? "Your changes are saved first. Then your instructor sees the lab as it is, and it's locked until "
        : "Your instructor sees the lab as it is now. It's locked until ") +
        (assignment.turn_ins_left === 1
          ? "it's returned. This is your last turn-in, so you can't unsubmit it."
          : "you unsubmit it or it's returned."),
      confirmLabel: dirty ? "Save and turn in" : "Turn in",
      tone: assignment.turn_ins_left === 1 ? "warning" : "accent",
      from: { label: currentLab.name, icon: Network },
      to: { label: assignment.course_name, icon: Send },
      log: `%ASSIGN-5-TURNED_IN: ${assignment.title}`,
    });
    if (!ok) return;
    if (dirty && !(await persistLab("update", currentLab.name, currentLab.description))) return;
    try {
      const sub = await submitAssignment(assignment.id);
      const updated = { ...assignment, status: sub.status as LabAssignment["status"], locked: sub.locked };
      setCurrentLab((lab) => {
        const next = lab ? { ...lab, readOnly: true, assignment: updated } : lab;
        storeCurrentLab(next);
        return next;
      });
      setLabNotice(sub.late ? "Turned in (late)" : "Turned in");
    } catch (err) {
      setLabError(`Could not turn in: ${labErrorText(err)}`);
    }
  }, [currentLab, dirty, confirm, persistLab]);

  const confirmDiscard = useCallback(
    async (kind: "new" | "leave") => !dirty ||
      confirm(discardQuestion(kind, nodes.length, edges.length, currentLab?.name ?? null)),
    [dirty, confirm, nodes.length, edges.length, currentLab],
  );

  const handleOpenLabs = useCallback(async () => {
    if (await confirmDiscard("leave")) router.push("/labs");
  }, [confirmDiscard, router]);

  // Ctrl/Cmd+S saves
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (!saving && nodes.length > 0 && !saveDialog) handleSave();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [handleSave, saving, nodes.length, saveDialog]);

  // Persist on every change, once the canvas is loaded (until then the empty
  // canvas would replace the tab's, lost if the page is reloaded again).
  useEffect(() => {
    if (resume !== "pending" && !examMode) saveCanvas(nodes, edges);
  }, [nodes, edges, resume, examMode]);

  // Every cable must name a real, free port at each end (older saved labs
  // are migrated here); normalizeEdges returns the same array if unchanged.
  useEffect(() => {
    if (nodes.length === 0) return;
    setEdges((eds) => normalizeEdges(nodes, eds));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes.length, edges.length]);

  // ── Sim state ──────────────────────────────────────────────────────────────
  const [simState,  setSimState]  = useState<SimState>("stopped");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [,          setTopology]  = useState<TopologyDocument | null>(null);
  const [simError,  setSimError]  = useState<string | null>(null);
  const [trace,     setTrace]     = useState<TraceEvent[]>([]);

  // ── Selection, consoles, logs ──────────────────────────────────────────────
  const [selection,   setSelection]   = useState<Selection>({ kind: "lab" });
  // An assignment lab's right-hand panel: the assignment, or the inspector.
  // (For an exam's lab: the question, or the inspector.)
  const [sideTab, setSideTab] = useState<"assignment" | "inspector">("assignment");
  // Picking a device or a cable shows it in the inspector.
  useEffect(() => { if (selection.kind !== "lab") setSideTab("inspector"); }, [selection]);
  const [configNode,  setConfigNode]  = useState<DeviceNode | null>(null);
  const [consoles,    setConsoles]    = useState<string[]>([]);
  const [bottomTab,   setBottomTab]   = useState<BottomTab>("log");
  const [bottomOpen,  setBottomOpen]  = useState(false);
  // The link the packet capture is on ("" for every interface).
  const [captureOn,   setCaptureOn]   = useState("");
  const [syslog,      setSyslog]      = useState<SyslogEntry[]>([]);
  const syslogSeqRef = useRef(0);

  // Cable being created: the link dialog picks a port at each end.
  const [pendingLink, setPendingLink] = useState<{ source: string; target: string } | null>(null);
  const [linkBusy,  setLinkBusy]  = useState(false);
  const [linkError, setLinkError] = useState<string | null>(null);

  const running = simState === "running" && !!sessionId;

  // What every running device keeps (startup-configs, VLANs, server
  // services, PC addressing), stored in the nodes: on Stop, and on Save so
  // the saved lab has it.  Returns the updated nodes.
  const keepDeviceState = useCallback(async (): Promise<DeviceNode[]> => {
    if (!sessionId || simState !== "running") return nodes;
    try {
      // An exam's lab keeps its running configurations: it is graded on what was done, saved or not.
      const { devices } = await (examMode ? getRunningConfigs : getLabConfigs)(sessionId);
      const updated = nodes.map((n) => devices[n.id] ? { ...n, data: withKeptState(n.data, devices[n.id]) } : n);
      setNodes(updated);
      return updated;
    } catch {
      return nodes;      // the lab is gone: keep what the nodes had
    }
  }, [sessionId, simState, nodes, setNodes, examMode]);

  keepStateRef.current = keepDeviceState;

  const examSaving = useExamLab({ exam, nodes, edges, sessionId: running ? sessionId : null, setNodes });
  saveExamRef.current = () => void examSaving.save();


  const openConsole = useCallback((deviceId: string) => {
    setConsoles((list) => (list.includes(deviceId) ? list : [...list, deviceId]));
    setBottomTab(`console:${deviceId}`);
    setBottomOpen(true);
  }, []);

  const closeConsole = useCallback((deviceId: string) => {
    setConsoles((list) => list.filter((id) => id !== deviceId));
    setBottomTab((t) => (t === `console:${deviceId}` ? "log" : t));
  }, []);

  // While the lab runs, the server pushes everything the workspace shows
  // (server-sent events): the live state for the canvas and inspector
  // (hostnames, host addresses, devices booting, link states), new lab log
  // entries, and new packet-trace events (console pings, DHCP, DNS, syslog,
  // ARP ...), within a second of a change.  liveTick changes when the live
  // state does, so the inspector refreshes its port list too.  If the
  // stream can't be used, the workspace asks every POLL_MS instead, and a
  // console command asks at once.
  const [live, setLive] = useState<LiveState | null>(null);
  const [liveTick, setLiveTick] = useState(0);
  const liveKeyRef = useRef("");
  const traceCursorRef = useRef(0);
  const pollNowRef = useRef<() => void>(() => {});
  useEffect(() => {
    if (!running) { setLive(null); liveKeyRef.current = ""; return; }
    let stopped = false;
    let busy = false;
    let pollTimer: number | null = null;
    const abort = new AbortController();

    const apply = (res: LabUpdates) => {
      const key = JSON.stringify(res.live);
      if (key !== liveKeyRef.current) {
        liveKeyRef.current = key;
        setLive(res.live);
        setLiveTick((n) => n + 1);
      }
      syslogSeqRef.current = res.syslog.last_seq;
      if (res.syslog.entries.length) setSyslog((list) => [...list, ...res.syslog.entries].slice(-1000));
      traceCursorRef.current = res.trace.next;
      if (res.trace.trace.length) setTrace((list) => [...list, ...res.trace.trace].slice(-MAX_TRACE_ROWS));
    };
    // Ended on the server (idle, by an administrator, ...): stop here too.
    const ended = (message: string) => {
      if (stopped) return;
      stopped = true;
      storeRunningSession(runningKeyRef.current, null);
      setSimState("stopped"); setSessionId(null); setTopology(null);
      setSimError(message);
    };

    const poll = async () => {
      if (busy || stopped) return;
      busy = true;
      try {
        const res = await getLabUpdates(sessionId!, syslogSeqRef.current, traceCursorRef.current);
        if (!stopped) apply(res);
      } catch (err) {
        const gone = simulationGone(err);
        if (gone) ended(gone);
        /* otherwise retried next tick */
      } finally { busy = false; }
    };
    const startPolling = () => {
      if (stopped || pollTimer !== null) return;
      void poll();
      pollTimer = window.setInterval(() => { void poll(); }, POLL_MS);
    };
    // With the stream open, new events arrive within a second anyway (and a
    // request of its own would read past the stream's place in the trace).
    pollNowRef.current = () => { if (pollTimer !== null) void poll(); };

    void (async () => {
      let failures = 0;
      while (!stopped) {
        try {
          await readLabStream(sessionId!, syslogSeqRef.current, traceCursorRef.current, abort.signal, (event) => {
            if (stopped) return;
            if (event.kind === "update") { failures = 0; apply(event.data); }
            else ended(event.message);
          });
          // The server closed the stream (it does every few minutes): reopen
          // it from where the workspace got to.
        } catch (err) {
          if (stopped) return;
          const gone = simulationGone(err);
          if (gone) { ended(gone); return; }
          // Can't stream (a proxy in the way, a network blip): try again a
          // couple of times, then ask every POLL_MS instead.
          if (++failures >= 3) { startPolling(); return; }
          await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
        }
      }
    })();

    return () => {
      stopped = true;
      abort.abort();
      if (pollTimer !== null) window.clearInterval(pollTimer);
      pollNowRef.current = () => {};
    };
  }, [running, sessionId]);
  const refreshTrace = useCallback(() => pollNowRef.current(), []);

  // When the server stops an assignment lab (it may have been reset to the
  // starting lab, making this copy a plain "(before reset)" lab), read its
  // assignment again so Turn in doesn't act for a lab this no longer is.
  const assignmentLabId = currentLab?.assignment ? currentLab.id : null;
  useEffect(() => {
    if (!simError || !assignmentLabId) return;
    let current = true;
    getLab(assignmentLabId)
      .then((lab) => {
        if (!current) return;
        setCurrentLab((c) => (c && c.id === lab.id ? { ...c, name: lab.name, assignment: lab.assignment } : c));
      })
      .catch(() => { /* keep what the workspace has */ });
    return () => { current = false; };
  }, [simError, assignmentLabId]);

  // After a reload, carry on with the lab this tab had running: the server
  // kept it going, so the workspace shows it running again (its lab log and
  // trace are read again from the start) instead of stopped.
  useEffect(() => {
    if (resume === "pending") return;
    const key = runningKeyRef.current;
    const id = loadRunningSession(key);
    if (!id) return;
    if (resume === "forget") { storeRunningSession(key, null); return; }
    let current = true;
    setSimState("starting");
    getSimulation(id)
      .then(() => {
        if (!current) return;
        setSessionId(id);
        setSimState("running");
      })
      .catch((err) => {
        if (!current) return;
        storeRunningSession(key, null);
        setSimState("stopped");
        setSimError(simulationGone(err)
          ?? "Could not reconnect to the running lab. Start it again to carry on.");
      });
    return () => { current = false; };
  }, [resume]);

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const rfInstanceRef = useRef<any>(null);
  const canvasRef     = useRef<HTMLDivElement>(null);

  // ── Connect wire ──────────────────────────────────────────────────────────
  const onConnect = useCallback((conn: Connection) => {
    if (!conn.source || !conn.target || conn.source === conn.target) return;
    setLinkError(null);
    // Links attach to device centres, so the handles used are not kept.
    setPendingLink({ source: conn.source, target: conn.target });
  }, []);

  const confirmLink = useCallback(async (ifaceA: string, ifaceB: string) => {
    if (!pendingLink) return;
    const id = `e-${Date.now()}`;
    if (running) {
      setLinkBusy(true);
      try {
        await addSimulationLink(sessionId!, {
          id, device_a: pendingLink.source, interface_a: ifaceA,
          device_b: pendingLink.target, interface_b: ifaceB,
        });
      } catch (err) {
        setLinkError((err as { error?: { message?: string } })?.error?.message
          ?? "The running lab did not accept this link.");
        setLinkBusy(false);
        return;
      }
      setLinkBusy(false);
    }
    // Appended directly: addEdge() would drop a second cable between the
    // same two devices as a "duplicate", but each cable is its own link.
    setEdges((eds) => [...eds, {
      id, source: pendingLink.source, target: pendingLink.target,
      sourceHandle: null, targetHandle: null,
      type: "lab", data: { ifaceA, ifaceB, labelA: ifaceA, labelB: ifaceB, active: true },
    }]);
    setPendingLink(null);
  }, [pendingLink, running, sessionId, setEdges]);

  const deleteEdge = useCallback(async (edgeId: string) => {
    if (running) {
      try { await removeSimulationLink(sessionId!, edgeId); }
      catch { /* not in the running lab (added while stopped): just remove it */ }
    }
    setEdges((eds) => eds.filter((e) => e.id !== edgeId));
    setSelection({ kind: "lab" });
  }, [running, sessionId, setEdges]);

  // Keyboard deletion works while the lab runs too: cables are unplugged,
  // and a deleted device leaves the running lab (its cables first, so its
  // neighbours see the links go down) and its console closes.
  const onEdgesDelete = useCallback((deleted: Edge[]) => {
    if (!running) return;
    // A cable deleted with its device may already be gone: ignore that.
    for (const e of deleted) void removeSimulationLink(sessionId!, e.id).catch(() => {});
  }, [running, sessionId]);

  // In a student's assignment lab, deleting a device from the starting lab
  // asks first: the automatic checks find devices by the starting lab's ids,
  // so its checks fail unless a new device with the same name replaces it.
  const onBeforeDelete = useCallback(async ({ nodes: gone, edges: cut }: { nodes: DeviceNode[]; edges: Edge[] }) => {
    const starter = exam ? exam.starter_devices : currentLab?.isOwner ? currentLab.assignment?.starter_devices ?? [] : [];
    const names = new Map(starter.map((d) => [d.id, d.hostname]));
    const hit = gone.filter((n) => names.has(n.id))
      .map((n) => n.data.hostname || names.get(n.id) || n.id);
    if (!hit.length) return { nodes: gone, edges: cut };
    const list = hit.length === 1 ? hit[0] : `${hit.slice(0, -1).join(", ")} and ${hit[hit.length - 1]}`;
    const ok = await confirm({
      title: `Delete ${list}?`,
      message: `${hit.length === 1 ? "It came" : "They came"} with the ${exam ? "question" : "assignment"}'s starting lab, and the automatic `
        + `checks may use ${hit.length === 1 ? "it" : "them"}. Checks on a deleted device fail, unless you add a new `
        + `device of the same kind with the same name. To start over, `
        + (exam ? "go back to the exam." : "reset the lab on the assignment page."),
      confirmLabel: hit.length === 1 ? "Delete device" : "Delete devices",
      tone: "warning",
      from: { label: hit.length === 1 ? hit[0] : `${hit.length} devices`, icon: Network },
      to: { label: "Deleted", icon: Trash2 },
      log: `%ASSIGN-4-STARTER_DELETE: ${list}`,
    });
    return ok ? { nodes: gone, edges: cut } : false;
  }, [exam, currentLab, confirm]);

  const onNodesDelete = useCallback((deleted: Node[]) => {
    for (const n of deleted) closeConsole(n.id);
    if (!running) return;
    for (const n of deleted) {
      void removeSimulationDevice(sessionId!, n.id).catch(() => {});
    }
  }, [running, sessionId, closeConsole]);

  // ── Drag-drop from palette ────────────────────────────────────────────────
  const onDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  }, []);

  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    const catalogId = e.dataTransfer.getData("application/netlab-device");
    if (!catalogId || !rfInstanceRef.current || !canvasRef.current) return;

    const entry = DEFAULT_DEVICE_CATALOG.find((d) => d.id === catalogId);
    if (!entry) return;

    // screenToFlowPosition takes the pointer's screen position as it is
    // (it allows for where the canvas sits itself); the device's tile is
    // then centred on the pointer, and on the grid when snapping is on.
    const at = rfInstanceRef.current.screenToFlowPosition({ x: e.clientX, y: e.clientY });
    const corner = { x: at.x - NODE_TILE / 2, y: at.y - NODE_TILE / 2 };
    const position = prefs.snap ? snapPoint(corner, prefs.grid_size) : corner;

    const id    = nextId();
    // The first free name of the device's kind: every router model shares
    // R1, R2, ... and every multilayer switch MLS1, MLS2, ...
    const naming: (n: number) => string =
      entry.icon === "pc"       ? (n) => `PC-${String.fromCharCode(65 + n)}`
      : entry.icon === "laptop" ? (n) => `Laptop-${n + 1}`
      : entry.icon === "server" ? (n) => `Server-${n + 1}`
      : entry.icon === "cucm"   ? (n) => `CUCM-${n + 1}`
      : entry.icon === "phone"  ? (n) => `Phone-${n + 1}`
      : entry.icon === "cloud"  ? (n) => (n === 0 ? "Internet" : `Internet-${n + 1}`)
      : entry.icon === "router" ? (n) => `R${n + 1}`
      : entry.icon === "switch-l3" ? (n) => `MLS${n + 1}`
      : entry.icon === "hub"    ? (n) => `Hub${n + 1}`
      : (n) => `SW${n + 1}`;
    const taken = new Set(nodes.map((n) => n.data.hostname));
    let free = 0;
    while (taken.has(naming(free))) free++;
    const hostname = naming(free);

    const newNode: DeviceNode = {
      id, type: entry.id, position,
      data: entry.icon === "phone"
        // An IP phone always takes its address by DHCP.
        ? { hostname, model: entry.model, catalogId: entry.id, dhcp: true }
        : { hostname, model: entry.model, catalogId: entry.id,
            ip: entry.model === "host" && entry.icon !== "cloud" && entry.icon !== "hub" ? "" : undefined },
    };

    setNodes((nds) => [...nds, newNode]);
    setConfigNode(newNode);
    // A running lab powers the new device up at once (factory settings, no
    // cables yet); if it cannot, the device is taken off the canvas again.
    if (running && sessionId) {
      const { topology: doc } = convertFlowToTopology([newNode], []);
      addSimulationDevice(sessionId, doc.nodes[0]).catch((err) => {
        setNodes((nds) => nds.filter((n) => n.id !== id));
        setConfigNode(null);
        setSimError((err as { error?: { message?: string } })?.error?.message
          ?? `Could not add ${hostname} to the running lab.`);
      });
    }
  }, [nodes, setNodes, running, sessionId, prefs.snap, prefs.grid_size]);

  // ── Node interactions ─────────────────────────────────────────────────────
  const onNodeClick = useCallback((_: React.MouseEvent, node: Node) => {
    setSelection({ kind: "node", id: node.id });
  }, []);

  // Double-click: console while running (CML), otherwise edit the device.
  const onNodeDoubleClick = useCallback((_: React.MouseEvent, node: Node) => {
    setSelection({ kind: "node", id: node.id });
    if (running) openConsole(node.id);
    else setConfigNode(node as DeviceNode);
  }, [running, openConsole]);

  const onEdgeClick = useCallback((_: React.MouseEvent, edge: Edge) => {
    setSelection({ kind: "edge", id: edge.id });
  }, []);

  const onPaneClick = useCallback(() => setSelection({ kind: "lab" }), []);

  // Save the Edit dialog: the canvas (what the next Start uses), and while
  // the lab runs the running device too (hostname; a PC's addressing:
  // static, or DHCP, which asks for a lease at once).
  const saveConfig = useCallback(async (id: string, patch: Partial<DeviceNodeData>) => {
    setNodes((nds) => nds.map((n) => n.id === id ? { ...n, data: { ...n.data, ...patch } } : n));
    setConfigNode(null);
    if (!running || !sessionId) return;
    const node = nodes.find((n) => n.id === id);
    // An IP phone's address comes from DHCP and the Internet cloud has its
    // own panel: only their hostname is edited.
    const isHost = node?.data.model === "host" && node.data.catalogId !== "ip-phone"
      && node.data.catalogId !== "internet-cloud" && node.data.catalogId !== "generic-hub";
    try {
      const res = await updateLiveDevice(sessionId, id, {
        hostname: patch.hostname,
        ...(isHost ? {
          addressing: patch.dhcp
            ? { mode: "dhcp" as const }
            : { mode: "static" as const, ip: patch.ip, gateway: patch.gateway, dns: patch.dns },
        } : {}),
        // A PC's IPv6 (the dialog sends config only for PCs that take it).
        ...(isHost && "config" in patch ? { ipv6: patch.config?.ipv6 ?? {} } : {}),
      });
      if (isHost && patch.dhcp && res.dhcp_bound === false) {
        setSimError(`${patch.hostname}: no DHCP server answered` +
          (res.autoconfigured ? ", so it gave itself a 169.254 address. " : ". ") +
          "Check the DHCP pool (and \"ip helper-address\" across a router); a switch port that just " +
          "came up forwards only after about 30 s of spanning tree. The PC keeps asking; " +
          "ipconfig /renew asks now.");
      }
    } catch (err) {
      setSimError((err as { error?: { message?: string } })?.error?.message
        ?? "Could not apply the change to the running device.");
    }
  }, [setNodes, running, sessionId, nodes]);

  // ── Simulation handlers ───────────────────────────────────────────────────
  const handleStart = useCallback(async () => {
    setSimError(null);
    setSimState("starting");
    setTrace([]);
    traceCursorRef.current = 0;
    setSyslog([]);
    syslogSeqRef.current = 0;
    try {
      const { topology: topo } = convertFlowToTopology(nodes, edges);
      const session = await createSimulation(topo, 42, currentLab?.id);
      setTopology(topo);
      setSessionId(session.id);
      setSimState("running");
      storeRunningSession(runningKeyRef.current, session.id);
      const failed = Object.entries(session.config_errors ?? {});
      if (failed.length) {
        const name = (id: string) => String(nodes.find((n) => n.id === id)?.data.hostname ?? id);
        setSimError(`Some saved configuration lines did not load: ${failed
          .map(([id, lines]) => `${name(id)}: ${lines.slice(0, 2).join("; ")}`).join(" | ")}`);
      }
    } catch (err) {
      setSimError(err instanceof TopologyValidationError
        ? err.message
        : ((err as { error?: { message?: string } })?.error?.message ?? "Failed to start."));
      setSimState("stopped");
    }
  }, [nodes, edges, currentLab?.id]);

  // Stopping ends the session on the server too; otherwise every Start would
  // leave a simulation running in the API's memory.
  const endSession = useCallback(async () => {
    storeRunningSession(runningKeyRef.current, null);
    if (sessionId) { try { await deleteSimulation(sessionId); } catch { /* already gone */ } }
  }, [sessionId]);

  // Stop: the devices keep their saved configuration for the next Start
  // (like powering them off: unsaved changes are lost).
  const handleStop = useCallback(async () => {
    await keepDeviceState();
    setSimState("stopping");
    await endSession();
    setSimState("stopped"); setSessionId(null); setTopology(null);
  }, [endSession, keepDeviceState]);

  // Back to the exam, with everything saved (unless the server takes no more).
  const [leaving, setLeaving] = useState(false);
  const { save: saveExam } = examSaving;
  const examClosed = examSaving.closed !== null;
  const allowLeavingRef = useRef<(allowed?: boolean) => void>(() => {});
  const backToExam = useCallback(async (timeUp = false) => {
    if (!exam) return;
    setLeaving(true);
    const saved = saveExam();
    // With no time left, what the server has will do: don't wait for a slow connection.
    const done = await (timeUp ? Promise.race([saved, new Promise((r) => setTimeout(r, 3000))]) : saved);
    if (!done && !timeUp && !examClosed && exam.editable) {
      setLeaving(false);      // the panel says it isn't saved, and goes on trying
      return;
    }
    await endSession();
    allowLeavingRef.current();
    router.push(`${attemptHref(exam.course_id, exam.exam_id, exam.attempt_id)}?question=${exam.position}`);
  }, [exam, saveExam, examClosed, endSession, router]);

  const examLock = useExamLock({
    attemptId: exam?.attempt_id, locks: exam ?? NO_LOCKS, warnings: exam?.warnings ?? 0,
    active: Boolean(exam?.running && exam.is_mine) && !examClosed,
    save: saveExam, onSubmitted: () => void backToExam(true),
  });
  useEffect(() => { allowLeavingRef.current = examLock.allowLeaving; }, [examLock.allowLeaving]);

  // Wipe: stop, reset every device to factory settings (no saved
  // configuration), and clear the lab log and packet trace.
  const handleWipe = useCallback(async () => {
    await endSession();
    setNodes((nds) => withoutKeptState(nds));
    setTrace([]); setSimState("stopped"); setSessionId(null);
    setTopology(null); setSimError(null);
    setSyslog([]); syslogSeqRef.current = 0;
  }, [endSession, setNodes]);
  const hasKeptState = nodes.some((n) => n.data.config !== undefined || n.data.dhcp !== undefined);

  const handleClearCanvas = useCallback(() => {
    setNodes([]); setEdges([]);
    setSelection({ kind: "lab" }); setConfigNode(null); setConsoles([]);
    sessionStorage.removeItem(STORAGE_KEY);
    handleWipe();
  }, [setNodes, setEdges, handleWipe]);

  // New: empty canvas, no longer linked to a saved lab.
  const handleNewLab = useCallback(async () => {
    if (!(await confirmDiscard("new"))) return;
    handleClearCanvas();
    rememberLab(null);
    storeNewLabFolder(null);
    setLabError(null);
    window.history.replaceState(null, "", "/labs/workspace");
  }, [confirmDiscard, handleClearCanvas, rememberLab]);

  const pendingSource = pendingLink ? nodes.find((n) => n.id === pendingLink.source) : undefined;
  const pendingTarget = pendingLink ? nodes.find((n) => n.id === pendingLink.target) : undefined;

  const inspector = (bare: boolean) => (
    <InspectorPanel
      bare={bare}
      selection={selection}
      nodes={nodes}
      edges={edges}
      labName={currentLab?.name ?? null}
      simState={simState}
      sessionId={sessionId}
      refreshKey={syslog.length + liveTick}
      live={running ? live : null}
      onSelect={setSelection}
      onOpenConsole={openConsole}
      onEditNode={(n) => setConfigNode(n)}
      onDeleteEdge={(id) => void deleteEdge(id)}
      onCaptureLink={(id) => { setCaptureOn(id); setBottomTab("trace"); setBottomOpen(true); }}
    />
  );

  return (
    <div className="flex flex-col h-full bg-white overflow-hidden">
      <WorkspaceToolbar
        simState={simState} sessionId={sessionId} nodeCount={nodes.length}
        onStart={handleStart} onStop={handleStop} onWipe={handleWipe} canWipe={hasKeptState}
        onClear={handleClearCanvas} error={simError ?? labError}
        labName={exam ? `Question ${exam.position}` : currentLab?.name ?? null} dirty={dirty} saving={saving} notice={labNotice}
        exam={examMode}
        labOwner={currentLab?.readOnly && !currentLab.isOwner ? currentLab.ownerName ?? "another user" : null}
        saveAsCopy={Boolean(currentLab?.readOnly)}
        assignment={currentLab?.assignment ? {
          title: currentLab.assignment.title,
          href: assignmentHref(currentLab.assignment.course_id, currentLab.assignment.id),
          locked: currentLab.assignment.locked,
          returned: currentLab.assignment.status === "returned",
          canTurnIn: Boolean(currentLab.isOwner && !currentLab.assignment.locked && !currentLab.assignment.turn_in_block),
        } : null}
        onTurnIn={() => void handleTurnIn()}
        onSave={handleSave} onSaveAs={() => setSaveDialog("saveAs")}
        onOpen={() => void handleOpenLabs()} onNew={() => void handleNewLab()}
      />

      {/* Middle: palette + canvas + right panel */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        <DevicePalette />

        {/* Canvas */}
        <div
          ref={canvasRef}
          className="flex-1 min-w-0 relative"
          onDragOver={onDragOver}
          onDrop={onDrop}
        >
          <LabRunningContext.Provider value={running}>
          <LiveStateContext.Provider value={running ? live : null}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onEdgesDelete={onEdgesDelete}
            onNodesDelete={onNodesDelete}
            onBeforeDelete={onBeforeDelete}
            onNodeClick={onNodeClick}
            onNodeDoubleClick={onNodeDoubleClick}
            onEdgeClick={onEdgeClick}
            onPaneClick={onPaneClick}
            onInit={(inst) => { rfInstanceRef.current = inst; }}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            deleteKeyCode={["Delete", "Backspace"]}
            nodesDraggable={true}
            nodesConnectable={true}
            connectionMode={ConnectionMode.Loose}
            connectionRadius={40}
            connectionLineType={ConnectionLineType.Straight}
            connectionLineStyle={{ stroke: "var(--accent-primary)", strokeWidth: 2, strokeDasharray: "6 4" }}
            elementsSelectable={true}
            selectNodesOnDrag={false}
            selectionOnDrag={false}
            panOnDrag={true}
            selectionMode={SelectionMode.Partial}
            fitView={nodes.length > 0}
            fitViewOptions={FIT_VIEW}
            minZoom={0.2}
            maxZoom={2}
            snapToGrid={prefs.snap}
            snapGrid={[prefs.grid_size, prefs.grid_size]}
            defaultEdgeOptions={{ type: "lab", data: { active: true } }}
            proOptions={{ hideAttribution: true }}
            style={{ background: "var(--canvas-bg)" }}
          >
            {prefs.grid === "lines" && (
              <>
                <Background id="minor" variant={BackgroundVariant.Lines} gap={prefs.grid_size}
                  lineWidth={1} color="var(--canvas-grid)" />
                <Background id="major" variant={BackgroundVariant.Lines} gap={prefs.grid_size * MAJOR_EVERY}
                  lineWidth={1} color="var(--canvas-grid-major)" />
              </>
            )}
            {prefs.grid === "dots" && (
              <Background variant={BackgroundVariant.Dots} gap={prefs.grid_size} size={1.5}
                color="var(--canvas-grid-major)" />
            )}
            <Controls fitViewOptions={FIT_VIEW} />
          </ReactFlow>
          </LiveStateContext.Provider>
          </LabRunningContext.Provider>
          {running && edges.length > 0 && <LinkLegend />}

          {nodes.length === 0 && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 pointer-events-none select-none">
              <svg width="56" height="56" viewBox="0 0 56 56" fill="none" aria-hidden="true">
                <rect x="4" y="16" width="48" height="28" rx="5" stroke="var(--surface-border)" strokeWidth="2" strokeDasharray="4 3" />
                <circle cx="16" cy="30" r="4" fill="var(--surface-border)" />
                <circle cx="28" cy="30" r="4" fill="var(--surface-border)" />
                <circle cx="40" cy="30" r="4" fill="var(--surface-border)" />
              </svg>
              <p className="text-sm text-fg-subtle">Drag devices from the left panel onto the canvas</p>
            </div>
          )}
        </div>

        {currentLab?.assignment || exam ? (
          <aside className="flex w-80 shrink-0 flex-col border-l border-line bg-white text-fg">
            {exam?.editable && exam.seconds_left !== null && !examClosed && (
              <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line px-4 py-2 text-xs text-fg-muted">
                Time left <Countdown seconds={exam.seconds_left} onEnd={() => void backToExam(true)} />
              </div>
            )}
            {exam?.running && hasLocks(exam) && (
              <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line px-4 py-2 text-xs text-fg-muted">
                Exam lock <LockChip locks={exam} count={examLock.count} />
              </div>
            )}
            {exam && examLock.warning && (
              <WarningDialog what={examLock.warning} count={examLock.count} limit={exam.lock_limit} onClose={examLock.dismiss} />
            )}
            <div role="tablist" aria-label="Side panel" className="flex shrink-0 border-b border-line text-xs font-medium">
              {(["assignment", "inspector"] as const).map((t) => (
                <button key={t} role="tab" aria-selected={sideTab === t} onClick={() => setSideTab(t)} data-ripple
                  className={"flex-1 border-b-2 px-3 py-2 " +
                    (sideTab === t ? "border-accent text-accent" : "border-transparent text-fg-muted hover:text-fg")}>
                  {t === "inspector" ? "Lab" : exam ? "Question" : "Assignment"}
                </button>
              ))}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {sideTab === "inspector" ? inspector(true) : exam ? (
                <ExamPanel exam={exam} saving={examSaving} leaving={leaving} onBack={() => void backToExam()} />
              ) : currentLab?.assignment && (
                <AssignmentPanel assignmentId={currentLab.assignment.id} labId={currentLab.id}
                  isOwner={Boolean(currentLab.isOwner)} dirty={dirty}
                  sessionId={running ? sessionId : null}
                  refreshKey={`${currentLab.assignment.status}:${currentLab.assignment.locked}`} />
              )}
            </div>
          </aside>
        ) : inspector(false)}
      </div>

      {/* Bottom pane — device consoles, lab log, packet capture (CML style) */}
      <BottomPanel
        nodes={nodes}
        consoles={consoles}
        tab={bottomTab}
        open={bottomOpen}
        onOpenChange={setBottomOpen}
        onTabChange={setBottomTab}
        onCloseConsole={closeConsole}
        sessionId={sessionId}
        simState={simState}
        syslog={syslog}
        trace={trace}
        live={running ? live : null}
        onTraceUpdate={refreshTrace}
        onClearTrace={() => setTrace([])}
        edges={edges}
        labName={exam ? `Question ${exam.position}` : currentLab?.name ?? null}
        captureOn={captureOn}
        onCaptureOnChange={setCaptureOn}
      />

      {pendingLink && pendingSource && pendingTarget && (
        <LinkDialog
          source={pendingSource}
          target={pendingTarget}
          nodes={nodes}
          edges={edges}
          busy={linkBusy}
          error={linkError}
          onConnect={(a, b) => void confirmLink(a, b)}
          onCancel={() => { setPendingLink(null); setLinkError(null); }}
        />
      )}

      {configNode && (
        <NodeConfigPopup
          node={configNode}
          live={running ? live?.devices[configNode.id] : undefined}
          running={running}
          minPorts={configNode.data.catalogId === "generic-hub" ? Math.max(0, ...edges.flatMap((e) => {
            const port = portOn(e, configNode.id);
            return port ? [Number(port.replace("ethernet", ""))] : [];
          })) : 0}
          onSave={(id, patch) => void saveConfig(id, patch)}
          onClose={() => setConfigNode(null)}
        />
      )}

      {saveDialog && (
        <SaveLabDialog
          title={saveDialog === "copy" ? "Save your own copy"
            : saveDialog === "saveAs" ? "Save as new lab" : "Save lab"}
          note={currentLab?.readOnly
            ? `This lab belongs to ${currentLab.ownerName ?? "another user"}. Your changes are saved as a new lab of yours; the original stays as it is.`
            : undefined}
          initialName={saveDialog !== "save" && currentLab ? `${currentLab.name} (copy)` : currentLab?.name ?? ""}
          initialDescription={currentLab?.description ?? ""}
          folders={folders}
          initialFolder={saveDialog === "saveAs" && !currentLab?.readOnly
            ? currentLab?.folder ?? null
            : loadNewLabFolder()}
          saving={saving}
          error={labError}
          onSubmit={(name, description, folder) => void persistLab("create", name, description, folder)}
          onClose={() => { setSaveDialog(null); setLabError(null); }}
        />
      )}
    </div>
  );
}

/** How often the workspace reads the running lab (live state, lab log, trace). */
const POLL_MS = 1500;

/** How many packet trace rows the workspace keeps. */
const MAX_TRACE_ROWS = 3000;

const LEGEND: PortLiveState[] = ["up", "blocking", "down", "admin-down"];

/** What the link colours mean (shown while the lab runs). */
function LinkLegend() {
  return (
    <div className="pointer-events-none absolute bottom-3 right-3 flex flex-col gap-1 rounded-md border border-line bg-panel/90 px-2.5 py-2 text-[11px] text-fg-muted shadow-sm"
      aria-label="Link colours">
      {LEGEND.map((state) => {
        const { color, dash, label } = LINK_STYLE[state];
        return (
          <span key={state} className="flex items-center gap-2">
            <svg width="22" height="6" aria-hidden="true">
              <line x1="1" y1="3" x2="21" y2="3" stroke={color} strokeWidth="2.5"
                strokeDasharray={dash} strokeLinecap="round" />
            </svg>
            {label}
          </span>
        );
      })}
    </div>
  );
}
