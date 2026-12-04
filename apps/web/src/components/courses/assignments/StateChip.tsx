import { STATE_LABEL, STATE_TONE, type SubmissionState } from "@/lib/assignments-api";

/** "Turned in", "Missing", … as a small coloured chip; "late" adds a note. */
export function StateChip({ state, late }: { state: SubmissionState; late?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1">
      <span className={"inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium " + STATE_TONE[state]}>
        {STATE_LABEL[state]}
      </span>
      {late && state !== "missing" && (
        <span className="text-[10px] font-semibold uppercase tracking-wide text-danger" title="Turned in after the due date">
          Late
        </span>
      )}
    </span>
  );
}
