/**
 * Send an action once. When the answer gets lost, look up whether the server
 * already did it. The action itself is never sent a second time from here.
 */

export const NOT_SAVED_MESSAGE =
  "Het antwoord van HAMSTER viel weg. Na controle blijkt dat deze stap niet is opgeslagen. Je kunt het veilig opnieuw proberen.";
export const UNKNOWN_MESSAGE =
  "HAMSTER is nog niet bereikbaar, dus het is niet zeker of deze stap is opgeslagen. Wacht even en herlaad de pagina voordat je het opnieuw probeert.";

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * @param {() => Promise<any>} send the action
 * @param {() => Promise<any>} check returns the stored result, or a falsy value when it is not there
 * @param {{ waitMs?: number, settleMs?: number, pauseMs?: number, sleep?: Function, now?: Function }} options
 *   waitMs: how long to wait for an unreachable server.
 *   settleMs: how long a reachable server may still be busy with the action.
 */
export async function runVerified(send, check, options = {}) {
  const { waitMs = 60000, settleMs = 8000, pauseMs = 1500, sleep = wait, now = Date.now } = options;
  try {
    return { result: await send(), recovered: false };
  } catch (exc) {
    if (!exc?.uncertain) throw exc;
  }
  const started = now();
  let reachableSince = null;
  while (now() - started < waitMs) {
    let found = null;
    let reachable = true;
    try {
      found = await check();
    } catch (exc) {
      if (!exc?.uncertain) throw exc;
      reachable = false;
    }
    if (found) return { result: found, recovered: true };
    if (!reachable) {
      // Unreachable again (restart): the settle time starts over.
      reachableSince = null;
    } else {
      if (reachableSince === null) reachableSince = now();
      if (now() - reachableSince >= settleMs) {
        const error = new Error(NOT_SAVED_MESSAGE);
        error.outcome = "not_saved";
        throw error;
      }
    }
    await sleep(pauseMs);
  }
  const error = new Error(UNKNOWN_MESSAGE);
  error.outcome = "unknown";
  throw error;
}
