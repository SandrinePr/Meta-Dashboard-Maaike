/** Decide what the screen should show after a PDF or confirm request may have been lost. */

export function reconcilePdfStatus(strategy) {
  const job = strategy?.strategy_fields?.pdf_import_job;
  const pending = strategy?.pending_proposal;
  const hasPending = Boolean(
    pending &&
      typeof pending === "object" &&
      (Object.keys(pending.start_answers || {}).length ||
        Object.keys(pending.strategy_fields || {}).length),
  );
  if (job?.status === "processing") return { kind: "processing" };
  if (job?.status === "failed" && !hasPending) {
    return {
      kind: "failed",
      message: String(job.error || "").trim() || "De PDF kon niet worden verwerkt.",
    };
  }
  if (hasPending) {
    return { kind: "ready", proposal: pending, preview: job?.preview || null };
  }
  if (job?.status === "ready" && job.preview) {
    return { kind: "ready", proposal: null, preview: job.preview };
  }
  return { kind: "absent" };
}

export function reconcileConfirmStatus(strategy) {
  const pending = strategy?.pending_proposal;
  const hasPending = Boolean(
    pending &&
      typeof pending === "object" &&
      (Object.keys(pending.start_answers || {}).length ||
        Object.keys(pending.strategy_fields || {}).length),
  );
  if (strategy?.strategy_fields?.proposal_confirmed_at && !hasPending) return { kind: "saved" };
  if (hasPending) return { kind: "retry" };
  return { kind: "unknown" };
}
