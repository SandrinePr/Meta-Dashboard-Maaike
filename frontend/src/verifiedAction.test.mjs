/**
 * Run: node --test frontend/src/verifiedAction.test.mjs
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { NOT_SAVED_MESSAGE, UNKNOWN_MESSAGE, runVerified } from "./verifiedAction.js";

function clock() {
  let time = 0;
  return { now: () => time, sleep: async (ms) => void (time += ms) };
}
const lost = () => Object.assign(new Error("502"), { uncertain: true, status: 502 });

describe("runVerified", () => {
  it("sends once and returns the stored result after a lost answer", async () => {
    let sent = 0;
    let checks = 0;
    const outcome = await runVerified(
      async () => {
        sent += 1;
        throw lost();
      },
      async () => {
        checks += 1;
        if (checks < 4) throw lost(); // still restarting
        return { id: 7 };
      },
      clock(),
    );
    assert.deepEqual(outcome, { result: { id: 7 }, recovered: true });
    assert.equal(sent, 1);
  });

  it("waits while the server is still working on it", async () => {
    let checks = 0;
    const outcome = await runVerified(
      async () => {
        throw lost();
      },
      async () => (++checks >= 3 ? { ok: true } : null),
      clock(),
    );
    assert.equal(outcome.recovered, true);
  });

  it("says the action was not saved and never resends it", async () => {
    let sent = 0;
    await assert.rejects(
      runVerified(
        async () => {
          sent += 1;
          throw lost();
        },
        async () => null,
        clock(),
      ),
      { message: NOT_SAVED_MESSAGE, outcome: "not_saved" },
    );
    assert.equal(sent, 1);
  });

  it("does not claim a result while HAMSTER stays unreachable", async () => {
    await assert.rejects(
      runVerified(
        async () => {
          throw lost();
        },
        async () => {
          throw lost();
        },
        clock(),
      ),
      { message: UNKNOWN_MESSAGE, outcome: "unknown" },
    );
  });

  it("passes a real refusal on without checking", async () => {
    await assert.rejects(
      runVerified(
        async () => {
          throw Object.assign(new Error("Vul een naam in."), { uncertain: false, status: 400 });
        },
        async () => assert.fail("no check needed"),
      ),
      { message: "Vul een naam in." },
    );
  });
});
