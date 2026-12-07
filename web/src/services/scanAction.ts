// What a failed scan offers next. Kept apart from the strip so it needs no page.

export const NO_STAFF = "No staff found on this picture.";

interface Failure {
  status: string;
  error?: string;
  /** A printed reading found no staff. */
  noStaff?: boolean;
  /** The scan was read as handwriting. */
  handwritten?: boolean;
}

export type ErrorAction = "retry" | "handwriting" | null;

export function errorAction(job: Failure): ErrorAction {
  // A handwritten reading that finds no staff has nothing left to try; the server marks only printed ones.
  // The server wraps the text ("ROG GPU OMR could not read this scan: ... HTTP 422: No staff found ..."), so match inside it.
  if (job.error?.includes("No staff found") && (job.handwritten || !job.noStaff)) return null;
  if (job.noStaff && !job.handwritten) return "handwriting";
  return "retry";
}
