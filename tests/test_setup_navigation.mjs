import assert from "node:assert/strict";
import { apiFailureMessage } from "../frontend/src/apiErrors.js";
import { firstOpenSetupStep, setupStepAfterClick } from "../frontend/src/setupNavigation.js";

const unavailable = apiFailureMessage(503, "<html>no available server</html>");
assert.match(unavailable, /tijdelijk onbereikbaar/);
assert.equal(apiFailureMessage(400, "Vul een klantnaam in."), "Vul een klantnaam in.");
assert.doesNotMatch(apiFailureMessage(500, ""), /internetverbinding/);
assert.match(apiFailureMessage(502, ""), /herstart/);
assert.match(apiFailureMessage(0, ""), /Controleer je internetverbinding/);

const stay = setupStepAfterClick({
  current: 1,
  requested: 2,
  nameOk: true,
  websiteOk: true,
  saveSucceeded: false,
});
assert.equal(stay.step, 1);

const incomplete = setupStepAfterClick({
  current: 1,
  requested: 2,
  nameOk: false,
  websiteOk: true,
  saveSucceeded: true,
});
assert.equal(incomplete.step, 1);
assert.match(incomplete.error, /webadres/);

const forward = setupStepAfterClick({
  current: 1,
  requested: 2,
  nameOk: true,
  websiteOk: true,
  saveSucceeded: true,
});
assert.equal(forward.step, 2);

const back = setupStepAfterClick({
  current: 3,
  requested: 2,
  nameOk: false,
  websiteOk: false,
  saveSucceeded: false,
});
assert.equal(back.step, 2);
assert.equal(back.error, "");

const complete = {
  nameOk: true,
  websiteOk: true,
  metaConnected: true,
  pdfAvailable: true,
  reviewReady: true,
};
const resume = (changes) => firstOpenSetupStep({ ...complete, ...changes });
assert.equal(resume({ websiteOk: false, pdfAvailable: false }), 1);
assert.equal(resume({ metaConnected: false }), 1);
// CMI: confirmed data, but the file is gone.
assert.equal(resume({ pdfAvailable: false }), 2);
assert.equal(resume({ reviewReady: false }), 3);
assert.equal(resume({}), 4);
assert.equal(resume({ reviewReady: false, finished: true }), 4);

console.log("setup navigation ok");
