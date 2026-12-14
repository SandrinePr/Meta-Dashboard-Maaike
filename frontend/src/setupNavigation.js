export function setupStepAfterClick({
  current,
  requested,
  nameOk,
  websiteOk,
  saveSucceeded,
}) {
  const step = Number(current);
  const next = Number(requested);
  if (!Number.isFinite(step) || !Number.isFinite(next) || next === step) {
    return { step, error: "" };
  }
  if (next < step) {
    return { step: next, error: "" };
  }
  if (step === 1 && (!nameOk || !websiteOk)) {
    return {
      step,
      error: "Vul een klantnaam en een geldig webadres in, bijvoorbeeld www.voorbeeld.nl.",
    };
  }
  if (!saveSucceeded) {
    return { step, error: "" };
  }
  return { step: next, error: "" };
}
