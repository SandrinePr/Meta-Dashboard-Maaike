/**
 * Run: node --test frontend/src/onboardingReconcile.test.mjs
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { reconcileConfirmStatus, reconcilePdfStatus } from "./onboardingReconcile.js";

describe("reconcilePdfStatus", () => {
  it("keeps waiting while the same PDF is still processing", () => {
    const state = reconcilePdfStatus({
      strategy_fields: { pdf_import_job: { status: "processing" } },
    });
    assert.equal(state.kind, "processing");
  });

  it("shows the concept when the server already stored it", () => {
    const state = reconcilePdfStatus({
      pending_proposal: { start_answers: { tone_of_voice: "Warm" }, strategy_fields: {} },
      strategy_fields: { pdf_import_job: { status: "ready", preview: { excerpt: "Warm" } } },
    });
    assert.equal(state.kind, "ready");
    assert.equal(state.proposal.start_answers.tone_of_voice, "Warm");
  });

  it("surfaces a real failure only when nothing was stored", () => {
    const state = reconcilePdfStatus({
      strategy_fields: { pdf_import_job: { status: "failed", error: "Geen tekst" } },
    });
    assert.equal(state.kind, "failed");
    assert.equal(state.message, "Geen tekst");
  });

  it("does not treat an older saved PDF as the result of a new upload", () => {
    const state = reconcilePdfStatus(
      {
        strategy_fields: {
          pdf_import_job: { status: "ready", sha256: "old", preview: { excerpt: "oud" } },
        },
      },
      { sha256: "new" },
    );
    assert.equal(state.kind, "other");
  });

  it("accepts a ready job only when it is the file that was just sent", () => {
    const state = reconcilePdfStatus(
      {
        strategy_fields: {
          pdf_import_job: { status: "ready", sha256: "abc", preview: { excerpt: "nieuw" } },
        },
      },
      { sha256: "abc" },
    );
    assert.equal(state.kind, "ready");
  });
});

describe("reconcileConfirmStatus", () => {
  it("treats a stored confirmation as saved", () => {
    assert.equal(
      reconcileConfirmStatus({
        strategy_fields: { proposal_confirmed_at: "2026-12-17T00:00:00+00:00" },
      }).kind,
      "saved",
    );
  });

  it("allows one safe retry while the proposal is still pending", () => {
    assert.equal(
      reconcileConfirmStatus({
        pending_proposal: { start_answers: { tone_of_voice: "Warm" }, strategy_fields: {} },
        strategy_fields: {},
      }).kind,
      "retry",
    );
  });
});
