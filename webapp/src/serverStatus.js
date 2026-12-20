// Whether QA-Board answers: one global state, shown by one banner (components/ServerStatusBanner.jsx), instead of an
// error per request. The HTTP layer (api/http.js) tells us what it gets:
// - `unavailable` / `maintenance` answers (backend/backend/maintenance.py when the database is down; nginx when the
//   backend is down or an admin put the server in maintenance), 502/503/504 that aren't the API's JSON, network errors:
//   we check /api/v1/health, with backoff, and the banner says we're retrying until it answers again. One failed request
//   alone isn't an outage: the banner shows once the health check fails too (at once for `maintenance`).
// - `read_only` answers: the server is in read-only mode, maybe since we fetched its config.
// Answers' contract: {error, reason, retry_after, message?} and Retry-After (qaboard/conventions.py Reason).
import { create } from "zustand";
import { resetAfterEachTest } from "./testState";

export const outage_reasons = ['unavailable', 'maintenance'];
const gateway_statuses = [502, 503, 504];

export const health_url = '/api/v1/health';
// How long we wait between health checks: doubles from the first, up to the last, or what the server asks
export const first_check_delay = 2000;
export const max_check_delay = 30000;

// outage: null, or {reason: "unavailable" | "maintenance" | "unreachable", message: the admins' or the server's, since}
// read_only: null, or {message, at}: when a change was refused because the server is read-only
export const useServerStatus = create(() => ({ outage: null, read_only: null, checking: false }));

// The messages of the requests that failed during an outage: their toasts don't repeat what the banner says
// (toaster.js, through isHandledMessage in api/http.js)
const outage_messages = new Set();
export const isOutageMessage = message => typeof message === 'string' && [...outage_messages].some(m => message.includes(m));

let timer = null;
let suspect = null;
let delay = first_check_delay;

const stopChecking = () => {
  if (timer !== null) clearTimeout(timer);
  timer = null;
};

resetAfterEachTest(() => {
  stopChecking();
  suspect = null;
  delay = first_check_delay;
  outage_messages.clear();
});

const is_object = data => data !== null && typeof data === 'object' && !Array.isArray(data);
const message_of = data => {
  if (!is_object(data)) return null;
  if (typeof data.message === 'string' && data.message) return data.message;
  return typeof data.error === 'string' && data.error ? data.error : null;
};

// What an answer says of the server: "outage" ({reason, message, retry_after}), "read_only" ({message}), or null
export const classifyAnswer = (status, data) => {
  const reason = is_object(data) ? data.reason : null;
  if (reason === 'read_only') return { kind: 'read_only', message: typeof data.message === 'string' ? data.message : null };
  if (outage_reasons.includes(reason))
    return { kind: 'outage', reason, message: message_of(data), retry_after: Number(data.retry_after) || null };
  // a proxy's page, nothing: not the API's JSON
  if (gateway_statuses.includes(status) && !(is_object(data) && typeof data.reason === 'string'))
    return { kind: 'outage', reason: 'unreachable', message: null, retry_after: null };
  return null;
};

const remember = messages => {
  for (const message of messages) if (typeof message === 'string' && message) outage_messages.add(message);
};

// Checks /api/v1/health now, then again with backoff, until it answers 200
export const checkNow = async () => {
  stopChecking();
  useServerStatus.setState({ checking: true });
  let healthy = false;
  let seen = null;
  try {
    const response = await fetch(health_url, { cache: 'no-store', credentials: 'same-origin' });
    healthy = response.ok;
    if (!healthy) {
      const data = await response.json().catch(() => null);
      seen = classifyAnswer(response.status, data) ?? { kind: 'outage', reason: 'unreachable', message: null };
      if (seen.kind !== 'outage') seen = { kind: 'outage', reason: 'unreachable', message: null };
    }
  } catch {
    seen = { kind: 'outage', reason: 'unreachable', message: null };
  }
  if (healthy) {
    recovered();
    return;
  }
  // the health check fails too: it's an outage
  const reason = seen.reason === 'unreachable' && suspect?.reason ? suspect.reason : seen.reason;
  const message = seen.message ?? suspect?.message ?? null;
  const current = useServerStatus.getState().outage;
  useServerStatus.setState({
    checking: false,
    outage: { reason, message, since: current?.since ?? Date.now() },
  });
  const asked = (seen.retry_after ?? suspect?.retry_after ?? 0) * 1000;
  timer = setTimeout(checkNow, Math.min(max_check_delay, Math.max(delay, asked)));
  delay = Math.min(max_check_delay, delay * 2);
};

const recovered = () => {
  stopChecking();
  suspect = null;
  delay = first_check_delay;
  outage_messages.clear();
  useServerStatus.setState({ outage: null, checking: false });
};

const suspectOutage = found => {
  suspect = found;
  const { outage } = useServerStatus.getState();
  // an admin's maintenance says so: no need to check first
  if (!outage && found.reason === 'maintenance')
    useServerStatus.setState({ outage: { reason: found.reason, message: found.message, since: Date.now() } });
  if (timer === null && !useServerStatus.getState().checking) checkNow();
};

// From the HTTP layer: an answer of the API. `messages`: what its error would say (errorMessage), for toasts
export const noteAnswer = (status, data, messages = []) => {
  if (status < 500 && !(is_object(data) && data.reason === 'read_only')) return;
  const found = classifyAnswer(status, data);
  if (!found) return;
  if (found.kind === 'read_only') {
    useServerStatus.setState({ read_only: { message: found.message, at: Date.now() } });
    return;
  }
  remember(messages);
  suspectOutage(found);
};

// From the HTTP layer: the request didn't get an answer (the server, a proxy or the network is down)
export const noteNetworkError = error => {
  remember([error?.message]);
  suspectOutage({ kind: 'outage', reason: 'unreachable', message: null, retry_after: null });
};
