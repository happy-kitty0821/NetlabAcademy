"use client";

/**
 * Keeping the lab of an exam question saved while the student works in it.
 *
 * The server grades what was last saved, so it is saved by itself: soon
 * after the canvas changes, every SAVE_EVERY_MS while the lab runs, and when
 * the student leaves.  A running lab's routers and switches are saved as if
 * "write memory" had just been typed on each (nothing in the lab notices).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type { Edge } from "@xyflow/react";
import type { DeviceNode } from "@/lib/convertFlowToTopology";
import { reportLeft, saveExamLab, type ExamLab } from "@/lib/exams-api";
import { canvasForSaving } from "@/lib/lab-api";
import { withKeptState } from "@/lib/savedConfigs";
import { getRunningConfigs, simulationGone, type DeviceKeptState } from "@/lib/simulation-api";
import { errorText } from "@/lib/users-api";

const SAVE_EVERY_MS = 20_000;
const AFTER_CHANGE_MS = 2_000;
const RETRY_MS = 4_000;

/** The server said no (the exam is over, the question left), as opposed to not answering. */
function refused(err: unknown): boolean {
  const code = (err as { error?: { code?: string } })?.error?.code;
  return code === "validation_error" || code === "not_found" || code === "permission_denied";
}

const merged = (nodes: DeviceNode[], devices: Record<string, DeviceKeptState>) =>
  nodes.map((n) => (devices[n.id] ? { ...n, data: withKeptState(n.data, devices[n.id]) } : n));

export interface ExamSaving {
  state: "saved" | "saving" | "offline";
  savedAt: string | null;
  /** Why nothing more can be saved, once the server has refused. */
  closed: string | null;
  /** Save now; true when the server has everything. */
  save: () => Promise<boolean>;
}

export function useExamLab({ exam, nodes, edges, sessionId, setNodes }: {
  exam: ExamLab | null;
  nodes: DeviceNode[];
  edges: Edge[];
  /** The lab while it runs. */
  sessionId: string | null;
  setNodes: (update: (nodes: DeviceNode[]) => DeviceNode[]) => void;
}): ExamSaving {
  const [state, setState] = useState<ExamSaving["state"]>("saved");
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [closed, setClosed] = useState<string | null>(null);

  const now = useRef({ exam, nodes, edges, sessionId });
  useEffect(() => { now.current = { exam, nodes, edges, sessionId }; });
  // What the server has, and what the running devices kept when last asked.
  const sent = useRef<string | null>(null);
  const kept = useRef("");
  const over = useRef(false);
  const running = useRef<Promise<boolean> | null>(null);

  useEffect(() => {
    if (!exam) return;
    sent.current = JSON.stringify(canvasForSaving(exam.topology.nodes, exam.topology.edges));
    setSavedAt(exam.saved_at);
  }, [exam]);

  useEffect(() => { kept.current = ""; }, [sessionId]);

  const saveOnce = useCallback(async (): Promise<boolean> => {
    const { exam: lab, sessionId: session } = now.current;
    if (!lab?.editable || over.current || sent.current === null) return true;
    let devices: Record<string, DeviceKeptState> = {};
    try {
      if (session) {
        try {
          ({ devices } = await getRunningConfigs(session));
        } catch (err) {
          // Stopped on the server: the devices have what was last saved.
          if (!simulationGone(err)) throw err;
        }
        const text = JSON.stringify(devices);
        if (text !== kept.current && now.current.sessionId === session) {
          kept.current = text;
          setNodes((all) => merged(all, devices));
        }
      }
      const topology = canvasForSaving(merged(now.current.nodes, devices), now.current.edges);
      const text = JSON.stringify(topology);
      if (text !== sent.current) {
        setState((s) => (s === "offline" ? s : "saving"));
        const res = await saveExamLab(lab.attempt_id, lab.position, topology);
        sent.current = text;
        setSavedAt(res.saved_at);
      }
      setState("saved");
      return true;
    } catch (err) {
      if (refused(err)) {
        over.current = true;
        setState("saved");
        setClosed(errorText(err));
      } else {
        setState("offline");
      }
      return false;
    }
  }, [setNodes]);

  /** One save at a time; a call during one saves again after it. */
  const save = useCallback((): Promise<boolean> => {
    const next = (running.current ?? Promise.resolve(true)).then(saveOnce);
    running.current = next;
    void next.finally(() => { if (running.current === next) running.current = null; });
    return next;
  }, [saveOnce]);

  const editable = Boolean(exam?.editable) && !closed;

  useEffect(() => {
    if (!editable) return;
    const timer = setTimeout(() => void save(), AFTER_CHANGE_MS);
    return () => clearTimeout(timer);
  }, [editable, nodes, edges, save]);

  useEffect(() => {
    if (!editable || (!sessionId && state !== "offline")) return;
    const timer = setInterval(() => { if (!running.current) void save(); },
      state === "offline" ? RETRY_MS : SAVE_EVERY_MS);
    return () => clearInterval(timer);
  }, [editable, sessionId, state, save]);

  // Leaving by the browser's Back button or a link still saves.
  useEffect(() => () => { void save(); }, [save]);

  const attemptId = exam?.attempt_id;
  useEffect(() => {
    if (!editable || !attemptId) return;
    const left = () => { if (document.visibilityState === "hidden") reportLeft(attemptId).catch(() => undefined); };
    const warn = (e: BeforeUnloadEvent) => { if (state !== "saved") e.preventDefault(); };
    document.addEventListener("visibilitychange", left);
    window.addEventListener("beforeunload", warn);
    return () => {
      document.removeEventListener("visibilitychange", left);
      window.removeEventListener("beforeunload", warn);
    };
  }, [editable, attemptId, state]);

  return { state, savedAt, closed, save };
}
