import assert from "node:assert/strict";
import { apiFailureMessage } from "../frontend/src/apiErrors.js";
import { setupStepAfterClick } from "../frontend/src/setupNavigation.js";

const unavailable = apiFailureMessage(503, "<html>no available server</html>");
assert.match(unavailable, /tijdelijk onbereikbaar/);
assert.equal(apiFailureMessage(400, "Vul een klantnaam in."), "Vul een klantnaam in.");
assert.match(apiFailureMessage(500, ""), /internetverbinding/);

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

console.log("setup navigation ok");
