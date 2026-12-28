// The last errors of the page, for the feedback people send (./context.js): uncaught ones, those our error boundaries
// caught (telemetry/analytics.js captureException), and requests the server failed (api/http.js). Few imports: everything calls it.
import { scrubUrl } from "./errors";
import { resetAfterEachTest } from "../testState";

const MAX_ERRORS = 5;
let recent_errors = [];
resetAfterEachTest(() => { recent_errors = []; });

const now_time = () => new Date().toISOString();
export const rememberError = message => {
  const text = scrubUrl(String(message ?? '').trim()).slice(0, 500);
  if (!text) return;
  // the same error, again and again (a render loop, polling): once, with its latest time
  recent_errors = [...recent_errors.filter(e => e.message !== text), { message: text, at: now_time() }].slice(-MAX_ERRORS);
};
export const recentErrors = () => recent_errors;

let listening = false;
export const listenToErrors = () => {
  if (listening || typeof window === 'undefined') return;
  listening = true;
  window.addEventListener('error', event => rememberError(event.error ? `${event.error.name ?? 'Error'}: ${event.error.message}` : event.message));
  window.addEventListener('unhandledrejection', event => {
    const reason = event.reason;
    // cancelled requests aren't errors
    if (reason?.name === 'AbortError') return;
    rememberError(reason instanceof Error ? `${reason.name}: ${reason.message}` : `Unhandled rejection: ${String(reason)}`);
  });
};

