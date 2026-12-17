/** Decide what the screen should show after a PDF or confirm request may have been lost. */

function hasProposal(pending) {
  return Boolean(
    pending &&
      typeof pending === "object" &&
      (Object.keys(pending.start_answers || {}).length ||
        Object.keys(pending.strategy_fields || {}).length),
  );
}

export function reconcilePdfStatus(strategy, options = {}) {
  const expected = String(options.sha256 || "").trim().toLowerCase();
  const job = strategy?.strategy_fields?.pdf_import_job;
  const jobSha = String(job?.sha256 || "").trim().toLowerCase();
  const pending = strategy?.pending_proposal;
  const proposalReady = hasProposal(pending);
  // A refresh talks about one file. An older saved PDF is not the result of that action.
  if (expected && jobSha && jobSha !== expected) {
    return { kind: "other", sha256: jobSha };
  }
  if ((!expected || jobSha === expected) && job?.status === "processing") {
    return { kind: "processing", sha256: jobSha };
  }
  if ((!expected || jobSha === expected) && job?.status === "failed" && !proposalReady) {
    return {
      kind: "failed",
      sha256: jobSha,
      message: String(job.error || "").trim() || "De PDF kon niet worden verwerkt.",
    };
  }
  if (proposalReady && (!expected || !jobSha || jobSha === expected)) {
    return { kind: "ready", sha256: jobSha, proposal: pending, preview: job?.preview || null };
  }
  if ((!expected || jobSha === expected) && job?.status === "ready" && job.preview) {
    return { kind: "ready", sha256: jobSha, proposal: null, preview: job.preview };
  }
  return { kind: "absent", sha256: jobSha };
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
