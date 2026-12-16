// A brief outage (a service restart, a gateway 502, a dropped connection) must not replace the whole app with the
// "not reachable" screen and wipe what is on it. Only a failure that keeps happening is shown.

/** A failure that may pass by itself: no connection (no status) or a server error. 401, 403, 404 are answers, not outages. */
export const isTransient = error => {
  const status = Number(error?.status);
  return !status || status >= 500;
};

/**
 * Counts failures in a row. `fail(error)` is true when the error should be shown: at once for an answer such as
 * 401 or 403, and for an outage only after `limit` failures in a row. `ok()` resets the count.
 */
export function createFailureGate(limit = 3) {
  let count = 0;
  return {
    ok() { count = 0; },
    fail(error) {
      if (!isTransient(error)) { count = 0; return true; }
      count += 1;
      return count >= limit;
    },
  };
}

/** Runs `load`, trying again after a short wait when the failure is an outage. Other errors are thrown at once. */
export async function loadWithRetry(load, { retries = 2, waitMs = 1500, sleep = ms => new Promise(r => setTimeout(r, ms)) } = {}) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await load();
    } catch (error) {
      if (!isTransient(error) || attempt >= retries) throw error;
      await sleep(waitMs);
    }
  }
}
