/**
 * Question bank and exams client for /api/v1/exams/.
 *
 * Instructors write questions in the bank and set exams from them; students
 * take the exams.  The server decides everything that matters: the deadline,
 * the score, and when correct answers are shown.
 */

import { apiFetch, apiPostBlob } from "./api";
import type { AssignmentCheck, CheckSuggestions, StarterDevice } from "./assignments-api";
import type { CoursePerson } from "./courses-api";
import type { Diagram } from "./diagram";
import type { LabTopology } from "./lab-api";
import type { CaptureLayer } from "./simulation-api";
import type { PaginatedResponse } from "@/types/api";

// ── Question bank ────────────────────────────────────────────────────────────

export type QuestionKind = "single" | "multiple" | "true_false" | "match" | "order" | "blank" | "subnet" | "lab" | "ai_answer";
export type QuestionStatus = "draft" | "review" | "published" | "archived";
export type Difficulty = "easy" | "medium" | "hard";

export const KIND_LABEL: Record<QuestionKind, string> = {
  single: "Single answer",
  multiple: "Multiple select",
  true_false: "True or false",
  match: "Drag and drop",
  order: "Put in order",
  blank: "Fill in the blank",
  subnet: "Subnetting problem",
  lab: "Lab",
  ai_answer: "Judge an AI answer",
};
export const DIFFICULTY_LABEL: Record<Difficulty, string> = { easy: "Easy", medium: "Medium", hard: "Hard" };

export interface Blueprint {
  id: string;
  name: string;
  domains: { id: string; name: string; weight: number | null }[];
}

/** An option to tick, an item to drag or a field to fill in. */
export interface AnswerOption {
  id?: string;
  text: string;
  correct?: boolean;
  /** Drag and drop: the index of its target; null for an item that belongs nowhere. */
  target?: number | null;
  /** Fill in the blank. */
  accept?: string[];
  type?: AnswerField["type"];
  tolerance?: number;
  unit?: string;
  /** A part of an AI assistant's answer: what it is, and why. */
  verdict?: Verdict | "";
  note?: string;
}

export type Verdict = "correct" | "risky" | "wrong";
export const VERDICTS: { id: Verdict; text: string }[] = [
  { id: "correct", text: "Correct" }, { id: "risky", text: "Risky" }, { id: "wrong", text: "Wrong" },
];

/** A field a student types in. */
export interface AnswerField { type: "text" | "number" | "ip"; unit: string }

export type SubnetAsk = "network" | "broadcast" | "first" | "last" | "hosts" | "mask" | "wildcard";
export const SUBNET_LABEL: Record<SubnetAsk, string> = {
  network: "Network address",
  broadcast: "Broadcast address",
  first: "First usable host address",
  last: "Last usable host address",
  hosts: "Number of usable host addresses",
  mask: "Subnet mask",
  wildcard: "Wildcard mask",
};

export interface QuestionLab { id: string; name: string; devices: StarterDevice[] }

/** A saved packet capture: instructors only, as its name may give the answer away. */
export interface CaptureInfo { id: string; name: string; packets: number }

/** One packet of a saved capture, decoded. */
export interface KeptPacket {
  no: number;
  /** Seconds since the first one. */
  time: number;
  /** Device and port it was captured at. */
  where: string;
  src: string;
  dst: string;
  protocol: string;
  length: number;
  info: string;
  /** Why it was dropped, for a drop. */
  dropped?: string;
  /** Wireshark field names and their values, for display filters. */
  fields: Record<string, (string | number)[]>;
  layers: CaptureLayer[];
}

/** What a question asks, with its answers: instructors only. */
export interface QuestionContent {
  kind: QuestionKind;
  prompt: string;
  /** Console output or a configuration shown with the question. */
  exhibit: string;
  /** A network diagram shown with the question. */
  diagram: Diagram | null;
  /** Packets shown with the question. */
  capture: CaptureInfo | null;
  options: AnswerOption[];
  /** Drag and drop: where the items go. */
  targets: { id?: string; text: string }[];
  /** Subnetting problems: what to work out, for prefixes from min to max. */
  subnet: { ask: SubnetAsk[]; min: number; max: number } | null;
  /** AI answers: what the assistant was asked.  The parts of its answer are the options. */
  ai_request: string;
  /** Lab questions: the lab they start from (the question has its own copy) ... */
  lab: QuestionLab | null;
  /** ... and the automatic checks that grade the student's. */
  checks: AssignmentCheck[];
  explanation: string;
  /** False keeps the options in the order they were written. */
  shuffle: boolean;
}

export interface QuestionTags {
  track: string;
  domain: string;
  topic: string;
  difficulty: Difficulty;
}

/** A subnetting problem with example numbers. */
export interface SubnetSample { prompt: string; correct: string[] }

/** One step of a question's review. */
export interface ReviewStep {
  action: "requested" | "withdrawn" | "approved" | "returned";
  version: number;
  comment: string;
  by: CoursePerson | null;
  /** Who was asked. */
  reviewer: CoursePerson | null;
  created_at: string;
}

export interface Question extends QuestionContent, QuestionTags {
  sample: SubnetSample | null;
  id: string;
  version: number;
  author: CoursePerson | null;
  status: QuestionStatus;
  /** Other instructors can see, use and copy it. */
  shared: boolean;
  can_edit: boolean;
  /** The signed-in user was asked to review it (or is an administrator). */
  can_review: boolean;
  /** Who it is waiting for, while it is in review. */
  reviewer: CoursePerson | null;
  /** Who approved it as it is now. */
  reviewed_by: CoursePerson | null;
  /** Oldest first; only for the author and the reviewer. */
  reviews: ReviewStep[];
  exam_count: number;
  created_at: string;
  updated_at: string;
}

export type QuestionInput = QuestionContent & QuestionTags & {
  status: QuestionStatus;
  shared: boolean;
  /** Lab questions: take this lab, as it is now, as the starting lab. */
  lab_id?: string | null;
  /** Show this saved capture with it; null for none. */
  capture_id?: string | null;
};

export interface QuestionFilters {
  search?: string;
  status?: string;
  kind?: string;
  difficulty?: string;
  track?: string;
  domain?: string;
  topic?: string;
  owner?: string;
  /** "1": only published questions, the ones an exam can use. */
  usable?: string;
  page?: number;
  page_size?: number;
}

let blueprints: Promise<Blueprint[]> | null = null;

/** The certifications and their domains (they only change with a release). */
export function getBlueprints(): Promise<Blueprint[]> {
  blueprints ??= apiFetch<Blueprint[]>("/exams/blueprints/").catch((err) => {
    blueprints = null;
    throw err;
  });
  return blueprints;
}

/** The filters in use, as a query string. */
export function questionQuery(filters: QuestionFilters): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, String(value));
  return params.toString();
}

export function listQuestions(filters: QuestionFilters = {}): Promise<PaginatedResponse<Question>> {
  return apiFetch(`/exams/questions/?${questionQuery(filters)}`);
}

export type QuestionCounts = Record<"all" | QuestionStatus, number>;

/** How many questions of each status match, whatever status the filters name. */
export function countQuestions(filters: QuestionFilters): Promise<QuestionCounts> {
  return apiFetch(`/exams/questions/counts/?${questionQuery(filters)}`);
}

export function listTopics(): Promise<{ topic: string; questions: number }[]> {
  return apiFetch("/exams/questions/topics/");
}

export function createQuestion(data: QuestionInput): Promise<Question> {
  return apiFetch("/exams/questions/", { method: "POST", body: JSON.stringify(data) });
}

export function updateQuestion(id: string, data: Partial<QuestionInput>): Promise<Question> {
  return apiFetch(`/exams/questions/${id}/`, { method: "PATCH", body: JSON.stringify(data) });
}

export function getQuestion(id: string): Promise<Question> {
  return apiFetch(`/exams/questions/${id}/`);
}

/** Instructors to ask for a review: earlier reviewers, and the ones you teach with. */
export function listReviewers(): Promise<CoursePerson[]> {
  return apiFetch("/exams/questions/reviewers/");
}

/** Ask for a review, take that back, approve the question or send it back with a comment. */
export function reviewQuestion(id: string, data: {
  action: "request" | "withdraw" | "approve" | "return";
  /** An instructor's email address, when asking. */
  reviewer?: string;
  comment?: string;
  /** The version the reviewer read. */
  version?: number;
}): Promise<Question> {
  return apiFetch(`/exams/questions/${id}/review/`, { method: "POST", body: JSON.stringify(data) });
}

export function duplicateQuestion(id: string): Promise<Question> {
  return apiFetch(`/exams/questions/${id}/duplicate/`, { method: "POST" });
}

/** A lab a question could start from, and the devices its checks can name. */
export function getQuestionLab(labId: string): Promise<QuestionLab> {
  return apiFetch(`/exams/questions/lab-devices/${labId}/`);
}

/** The starting lab of a question being written: one just chosen, or the saved question's. */
export type StartingLab = { lab_id: string } | { question_id: string };

/** Looks the checks over (and gives new ones an id) without saving them. */
export function cleanChecks(start: StartingLab, checks: AssignmentCheck[]): Promise<{ checks: AssignmentCheck[] }> {
  return apiFetch("/exams/questions/clean-checks/", { method: "POST", body: JSON.stringify({ ...start, checks }) });
}

/** Checks a finished lab passes and the starting lab doesn't.  Takes a few seconds: both are started. */
export function suggestQuestionChecks(start: StartingLab, checks: AssignmentCheck[], solutionId: string): Promise<CheckSuggestions> {
  return apiFetch("/exams/questions/suggest-checks/", {
    method: "POST", body: JSON.stringify({ ...start, checks, solution_id: solutionId }),
  });
}

// ── Packet captures shown with questions ────────────────────────────────────

/** The most packets a saved capture holds. */
export const MAX_KEPT_PACKETS = 200;

/** Keep packets of a running lab.  ``missing`` of them had already left its buffer. */
export function saveCapture(sessionId: string, name: string, seqs: number[]): Promise<CaptureInfo & { missing: number }> {
  return apiFetch(`/labs/simulations/${sessionId}/capture/save/`, { method: "POST", body: JSON.stringify({ name, seqs }) });
}

export function listCaptures(): Promise<CaptureInfo[]> {
  return apiFetch("/exams/captures/");
}

export function deleteCapture(id: string): Promise<void> {
  return apiFetch(captureHref(id), { method: "DELETE" });
}

/** Where a capture's packets are: for instructors, and for the student taking the exam. */
export const captureHref = (id: string) => `/exams/captures/${id}/`;
export const attemptCaptureHref = (attemptId: string, item: { position: number; capture: boolean }) =>
  item.capture ? `/exams/attempts/${attemptId}/items/${item.position}/capture/` : null;

export function getCapture(href: string): Promise<{ packets: KeptPacket[] }> {
  return apiFetch(href);
}

export type BulkAction = "publish" | "draft" | "archive" | "share" | "unshare" | "delete";

export function bulkQuestions(ids: string[], action: BulkAction): Promise<{ updated: number; skipped: number }> {
  return apiFetch("/exams/questions/bulk/", { method: "POST", body: JSON.stringify({ ids, action }) });
}

export type DownloadFormat = "pdf" | "xlsx";

/** The chosen questions, or all that match the filters, as a file. */
export function downloadQuestions(filters: QuestionFilters, ids: string[], format: DownloadFormat, answers: boolean): Promise<Blob> {
  return apiPostBlob(`/exams/questions/download/?${questionQuery(filters)}`, { format, answers, ids });
}

export function downloadExamQuestions(examId: string, format: DownloadFormat, answers: boolean): Promise<Blob> {
  return apiPostBlob(`/exams/${examId}/questions/download/`, { format, answers });
}

export interface QuestionImportResult {
  committed: boolean;
  counts: { add: number; skip: number; error: number };
  rows: { row: number; prompt: string; kind: QuestionKind | null; action: "add" | "skip" | "error"; error: string }[];
}

export function importQuestions(
  file: File,
  options: { commit: boolean; publish: boolean; shared: boolean },
): Promise<QuestionImportResult> {
  const body = new FormData();
  body.append("file", file);
  for (const [key, value] of Object.entries(options)) body.append(key, String(value));
  return apiFetch("/exams/questions/import/", { method: "POST", body });
}

// ── Exams ────────────────────────────────────────────────────────────────────

export type Feedback = "each" | "submit" | "close" | "score";
export type ScorePolicy = "best" | "latest";

export const FEEDBACK_LABEL: Record<Feedback, string> = {
  each: "After each question",
  submit: "When they submit",
  close: "When the exam closes",
  score: "Never (score and topics only)",
};

/** What the pages an exam is taken on refuse or mind (useExamLock). */
export interface ExamLocks {
  /** No copying the questions, no pasting text from elsewhere. */
  lock_copy: boolean;
  /** Leaving for another tab, window or page is a warning. */
  lock_tabs: boolean;
  /** The warning that hands the attempt in; null only warns. */
  lock_limit: number | null;
}

/** What a warning is for. */
export type Violation = "left" | "copy" | "paste";

export interface AttemptSummary {
  id: string;
  number: number;
  status: "in_progress" | "submitted";
  started_at: string;
  deadline: string | null;
  submitted_at: string | null;
  /** The server closed it when the time ran out. */
  timed_out: boolean;
  /** Handed in by the exam's locks, at their last warning. */
  locked_out: boolean;
  warnings: number;
  /** Handed in, but the checks on a lab in it haven't finished: no score yet. */
  grading: boolean;
  earned: number | null;
  possible: number | null;
  percent: number | null;
  /** null when the exam has no pass mark. */
  passed: boolean | null;
}

/** An exam's rules for the signed-in student, and how they did. */
export interface MyExam {
  state: "upcoming" | "open" | "closed";
  closes_at: string | null;
  time_limit: number | null;
  max_attempts: number | null;
  attempts_left: number | null;
  can_start: boolean;
  open_attempt_id: string | null;
  attempts: AttemptSummary[];
  /** The attempt the result comes from. */
  counting_id: string | null;
  percent: number | null;
  grade: number | null;
  passed: boolean | null;
}

export interface ExamSettings extends ExamLocks {
  title: string;
  instructions: string;
  opens_at: string | null;
  closes_at: string | null;
  /** Minutes. */
  time_limit: number | null;
  max_attempts: number | null;
  score_policy: ScorePolicy;
  /** Ask each student this many, drawn at random; null asks all. */
  draw_count: number | null;
  /** Draw by this certification's domain weights; "" keeps the exam's own mix. */
  blueprint: string;
  /** One question at a time, without going back. */
  one_way: boolean;
  shuffle_questions: boolean;
  shuffle_options: boolean;
  partial_credit: boolean;
  feedback: Feedback;
  graded: boolean;
  points: number;
  pass_percent: number | null;
}

export interface Exam extends ExamSettings {
  id: string;
  course_id: string;
  course_name: string;
  status: "draft" | "published";
  published_at: string | null;
  can_manage: boolean;
  /** How many questions each student gets. */
  question_count: number;
  /** Managers: how many the exam has to draw from. */
  bank_count: number | null;
  counts: { students: number; submitted: number; in_progress: number; average: number | null } | null;
  /** Students only. */
  mine: MyExam | null;
}

export interface ExamQuestion extends QuestionContent, QuestionTags {
  sample: SubnetSample | null;
  id: number;
  question_id: string;
  version: number;
  position: number;
  points: number;
  /** Doesn't count any more. */
  excluded: boolean;
  /** The bank has a newer version. */
  outdated: boolean;
}

export function listExams(courseId: string): Promise<Exam[]> {
  return apiFetch(`/exams/courses/${courseId}/`);
}

export function getExam(id: string): Promise<Exam> {
  return apiFetch(`/exams/${id}/`);
}

export function createExam(courseId: string, data: Partial<ExamSettings>): Promise<Exam> {
  return apiFetch(`/exams/courses/${courseId}/`, { method: "POST", body: JSON.stringify(data) });
}

export function updateExam(id: string, data: Partial<ExamSettings & { status: Exam["status"] }>): Promise<Exam> {
  return apiFetch(`/exams/${id}/`, { method: "PATCH", body: JSON.stringify(data) });
}

export function deleteExam(id: string): Promise<void> {
  return apiFetch(`/exams/${id}/`, { method: "DELETE" });
}

export function duplicateExam(id: string): Promise<Exam> {
  return apiFetch(`/exams/${id}/duplicate/`, { method: "POST", body: "{}" });
}

export function getExamQuestions(id: string): Promise<ExamQuestion[]> {
  return apiFetch(`/exams/${id}/questions/`);
}

export function setExamQuestions(
  id: string,
  questions: { question_id: string; points: number; latest?: boolean }[],
): Promise<ExamQuestion[]> {
  return apiFetch(`/exams/${id}/questions/`, { method: "PUT", body: JSON.stringify({ questions }) });
}

/** Stop (or start again) counting a question; every attempt is scored again. */
export function excludeQuestion(examId: string, itemId: number, excluded: boolean): Promise<{ rescored: number }> {
  return apiFetch(`/exams/${examId}/questions/${itemId}/exclude/`, {
    method: "POST",
    body: JSON.stringify({ excluded }),
  });
}

// ── Results (managers) ───────────────────────────────────────────────────────

export interface Allowance { extra_minutes: number; extra_attempts: number; closes_at: string | null }

export interface TopicResult { topic: string; earned: number; possible: number; questions: number; percent: number }

export interface StudentResult {
  student: CoursePerson;
  state: "not_started" | "in_progress" | "submitted" | "missing";
  attempts: (AttemptSummary & {
    times_opened: number;
    times_left: number;
    /** An instructor changed points in it. */
    changed: boolean;
  })[];
  counting_id: string | null;
  percent: number | null;
  grade: number | null;
  passed: boolean | null;
  allowance: Allowance | null;
}

export interface QuestionResult extends ExamQuestion {
  asked: number;
  skipped: number;
  right: number;
  percent: number | null;
  /** How many students chose each option, by its id. */
  picks: Record<string, number>;
  /** Drag and drop and typed answers instead: each item or field. */
  parts: {
    text: string;
    /** "" when it differs per student; null for an item that belongs nowhere. */
    correct: string | null;
    right: number;
    mistakes: { text: string; count: number }[];
  }[];
}

export interface ExamResults {
  summary: {
    students: number;
    submitted: number;
    average: number | null;
    median: number | null;
    highest: number | null;
    lowest: number | null;
    passed: number | null;
    /** Students scoring 0–9 %, 10–19 % … 90–100 %. */
    buckets: number[];
  };
  students: StudentResult[];
  questions: QuestionResult[];
  topics: TopicResult[];
  /** The certification's domains in order, when the exam follows its weights. */
  domains: TopicResult[];
}

export function getResults(id: string): Promise<ExamResults> {
  return apiFetch(`/exams/${id}/results/`);
}

export function setAllowance(examId: string, studentId: string, data: Allowance): Promise<Allowance> {
  return apiFetch(`/exams/${examId}/allowances/${studentId}/`, { method: "PUT", body: JSON.stringify(data) });
}

export function removeAllowance(examId: string, studentId: string): Promise<void> {
  return apiFetch(`/exams/${examId}/allowances/${studentId}/`, { method: "DELETE" });
}

// ── Taking an exam ───────────────────────────────────────────────────────────

export interface LabCheckResult {
  id: string;
  label: string;
  points: number;
  hint?: string;
  group?: string;
  /** Every check of the group must pass for any of its points. */
  group_all?: boolean;
  passed: boolean;
  earned: number;
  detail: string;
  /** Another check of its all-or-nothing group failed. */
  group_failed: boolean;
}

/** Points an instructor changed by hand. */
export interface GradeChange {
  /** The question, as numbered in the attempt. */
  position: number;
  old_points: number;
  new_points: number;
  possible: number;
  /** The attempt's score before and after. */
  old_percent: number;
  new_percent: number;
  /** Back to the points of the automatic grading. */
  automatic: boolean;
  reason: string;
  by: CoursePerson | null;
  created_at: string;
}

export interface AttemptItem {
  position: number;
  kind: QuestionKind;
  prompt: string;
  exhibit: string;
  diagram: Diagram | null;
  /** It shows packets, at ``attemptCaptureHref``. */
  capture: boolean;
  /** AI answers: what the assistant was asked. */
  ai_request: string;
  options: { id: string; text: string }[];
  /** How many options to choose, items to place or fields to fill in. */
  choose: number;
  /** Drag and drop: the places, and whether one takes several items. */
  targets: { id: string; text: string }[];
  many: boolean;
  fields: Record<string, AnswerField>;
  /** Lab questions only. */
  lab: { opened: boolean; saved_at: string | null } | null;
  points: number;
  /** Option ids, or "item>target" and "field>typed text". */
  answer: string[];
  flagged: boolean;
  checked: boolean;
  /** Only once the exam's feedback setting allows it. */
  result: {
    correct: string[];
    /** The items or fields answered correctly (not for options to tick). */
    right: string[];
    /** 0 to 1. */
    credit: number | null;
    explanation: string;
    topic: string;
    domain: string;
    excluded: boolean;
    /** Lab questions: how each check went, and why the lab didn't start, if it didn't. */
    checks: LabCheckResult[];
    lab_error: string;
    /** AI answers: why each part is correct, risky or wrong, by its id. */
    notes: Record<string, string>;
    /** The automatic credit, when an instructor changed the points; then also who, and why. */
    auto_credit: number | null;
    change: GradeChange | null;
  } | null;
}

export interface Attempt extends AttemptSummary {
  exam: ExamLocks & {
    id: string;
    title: string;
    course_id: string;
    course_name: string;
    feedback: Feedback;
    closes_at: string | null;
    pass_percent: number | null;
    partial_credit: boolean;
    one_way: boolean;
    blueprint: string;
  };
  student: CoursePerson;
  is_mine: boolean;
  seconds_left: number | null;
  released: boolean;
  question_count: number;
  /** Where a one-way exam is; ``items`` then holds only that question. */
  position: number;
  items: AttemptItem[];
  topics: TopicResult[];
  domains: TopicResult[];
  /** Instructors: they may change points, and every change so far. */
  can_grade: boolean;
  changes: GradeChange[];
  /** Instructors: when each warning was given, and what for. */
  warning_log: { what: Violation; at: string }[];
}

export function startExam(id: string): Promise<{ id: string }> {
  return apiFetch(`/exams/${id}/start/`, { method: "POST" });
}

/** ``fromLab``: coming back from a question's lab, which doesn't count as opening the exam again. */
export function getAttempt(id: string, fromLab = false): Promise<Attempt> {
  return apiFetch(`/exams/attempts/${id}/${fromLab ? "?from=lab" : ""}`);
}

/** The student's lab for a lab question, as the workspace needs it. */
export interface ExamLab extends ExamLocks {
  /** Warnings so far. */
  warnings: number;
  /** The attempt hasn't been handed in. */
  running: boolean;
  attempt_id: string;
  position: number;
  exam_id: string;
  exam_title: string;
  course_id: string;
  question_count: number;
  one_way: boolean;
  student: CoursePerson;
  is_mine: boolean;
  /** False once the question is checked or the exam submitted: it can be run, not saved. */
  editable: boolean;
  seconds_left: number | null;
  prompt: string;
  exhibit: string;
  diagram: Diagram | null;
  capture: boolean;
  saved_at: string | null;
  topology: LabTopology;
  starter_devices: StarterDevice[];
}

const examLabPath = (attemptId: string, position: number) => `/exams/attempts/${attemptId}/items/${position}/lab/`;

/** Open a lab question's lab for the first time, or put the starting lab back. */
export function openExamLab(attemptId: string, position: number, startOver = false): Promise<ExamLab> {
  return apiFetch(examLabPath(attemptId, position), { method: "POST", body: JSON.stringify({ start_over: startOver }) });
}

export function getExamLab(attemptId: string, position: number): Promise<ExamLab> {
  return apiFetch(examLabPath(attemptId, position));
}

export function saveExamLab(attemptId: string, position: number, topology: LabTopology): Promise<{ saved_at: string }> {
  return apiFetch(examLabPath(attemptId, position), { method: "PUT", body: JSON.stringify({ topology }) });
}

export function saveItem(
  attemptId: string,
  position: number,
  data: { answer?: string[]; flagged?: boolean },
): Promise<{ position: number; answer: string[]; flagged: boolean }> {
  return apiFetch(`/exams/attempts/${attemptId}/items/${position}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
    // Finishes even if the student closes the tab right after answering.
    keepalive: true,
  });
}

export function checkItem(attemptId: string, position: number): Promise<AttemptItem> {
  return apiFetch(`/exams/attempts/${attemptId}/items/${position}/check/`, { method: "POST" });
}

/** One-way exams: leave the question for good.  After the last one the attempt is submitted. */
export function nextItem(attemptId: string, position: number, answer: string[]): Promise<Attempt> {
  return apiFetch(`/exams/attempts/${attemptId}/next/`, { method: "POST", body: JSON.stringify({ position, answer }) });
}

export function submitAttempt(id: string): Promise<Attempt> {
  return apiFetch(`/exams/attempts/${id}/submit/`, { method: "POST" });
}

/** Instructors: give a question these points, or null for the automatic ones. */
export function changePoints(attemptId: string, position: number, points: number | null, reason: string): Promise<Attempt> {
  return apiFetch(`/exams/attempts/${attemptId}/items/${position}/points/`, {
    method: "PUT", body: JSON.stringify({ points, reason }),
  });
}

/**
 * The student left the page, or tried to copy or paste.  ``key`` is new for
 * each time: sent again after a lost reply, it counts once.  Nothing comes
 * back when the exam has no locks.
 */
export function reportLeft(id: string, what: Violation, key: string): Promise<{
  warnings: number;
  limit: number | null;
  submitted: boolean;
} | undefined> {
  return apiFetch(`/exams/attempts/${id}/left/`, {
    method: "POST", body: JSON.stringify({ what, key }), keepalive: true,
  });
}

// ── Words and links ──────────────────────────────────────────────────────────

export const examHref = (courseId: string, examId: string) => `/courses/${courseId}/exams/${examId}`;
export const attemptHref = (courseId: string, examId: string, attemptId: string) =>
  `${examHref(courseId, examId)}/attempts/${attemptId}`;
export const examLabHref = (attemptId: string, position: number) =>
  `/labs/workspace?exam=${attemptId}&question=${position}`;

/** What a student would get of a question, with the right answer, for previews. */
export function asStudent(q: Pick<QuestionContent, "kind" | "prompt" | "options" | "targets" | "subnet" | "ai_request"> & { sample?: SubnetSample | null }) {
  const options = q.kind === "subnet"
    ? (q.subnet?.ask ?? []).map((id) => ({ id: id as string, text: SUBNET_LABEL[id] }))
    : q.options.map((o, i) => ({ id: o.id || `o${i}`, text: o.text }));
  const targets = q.kind === "order"
    ? options.map((_, i) => ({ id: String(i + 1), text: String(i + 1) }))
    : q.kind === "ai_answer" ? VERDICTS
    : q.targets.map((t, i) => ({ id: t.id || `t${i}`, text: t.text }));
  const correct = options.flatMap((o, i) => {
    const row = q.options[i];
    switch (q.kind) {
      case "subnet": return [];
      case "order": return [`${o.id}>${i + 1}`];
      case "match": return row.target == null || !targets[row.target] ? [] : [`${o.id}>${targets[row.target].id}`];
      case "ai_answer": return row.verdict ? [`${o.id}>${row.verdict}`] : [];
      case "blank": return row.accept?.[0] ? [`${o.id}>${row.accept[0]}`] : [];
      default: return row.correct ? [o.id] : [];
    }
  });
  const fields: Record<string, AnswerField> = Object.fromEntries(options.map((o, i) => [o.id, q.kind === "subnet"
    ? { type: o.id === "hosts" ? "number" : "ip", unit: "" }
    : { type: q.options[i].type ?? "text", unit: q.options[i].unit ?? "" }]));
  const notes = Object.fromEntries(options.flatMap((o, i) => (q.options[i]?.note ? [[o.id, q.options[i].note]] : [])));
  const places = q.options.map((o) => o.target).filter((t) => t != null);
  return {
    kind: q.kind, prompt: q.sample?.prompt ?? q.prompt, options, targets, fields,
    many: q.kind === "match" && new Set(places).size < places.length,
    correct: q.sample?.correct ?? correct,
    aiRequest: q.ai_request, notes,
    choose: q.kind === "lab" ? 1 : q.kind === "subnet" || q.kind === "blank" || q.kind === "ai_answer" ? options.length : correct.length,
  };
}

/** A Markdown question as one plain line, for lists. */
export const plainText = (markdown: string) =>
  markdown.replace(/^\s*(#{1,6}|>|```.*)\s*/gm, "").replace(/\*\*|`/g, "").trim();

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** 90 → "1 h 30 min". */
export function minutesText(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return [h ? `${h} h` : "", m ? `${m} min` : ""].filter(Boolean).join(" ");
}

/** How long an attempt took. */
export function tookText(a: AttemptSummary): string {
  if (!a.submitted_at) return "";
  const seconds = Math.max(0, Math.round((Date.parse(a.submitted_at) - Date.parse(a.started_at)) / 1000));
  return seconds < 60 ? `${seconds} s` : minutesText(Math.round(seconds / 60));
}

/** 3725 → "1:02:05", 65 → "1:05". */
export function clockText(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = String(seconds % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

/** Green from 80 %, amber from 50 %, red below (as in the gradebook). */
export function scoreTone(percent: number | null): { text: string; bg: string; bar: string } {
  if (percent === null) return { text: "text-fg-subtle", bg: "bg-overlay", bar: "bg-line" };
  if (percent >= 80) return { text: "text-ok", bg: "bg-ok/10", bar: "bg-ok" };
  if (percent >= 50) return { text: "text-warn", bg: "bg-warn/10", bar: "bg-warn" };
  return { text: "text-danger", bg: "bg-danger/10", bar: "bg-danger" };
}
