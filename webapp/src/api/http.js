// @ts-check
// A small HTTP client on top of fetch.
//
// It replaces axios with the same call shapes, so existing code reads the same:
//   const { data } = await http.get('/api/v1/commits', { params: { project }, signal })
//   await http.post('/api/v1/batch/redo/', { id })
// - responses have { data, status, statusText, headers }
// - non-2xx responses throw an HttpError, with error.response = { status, statusText, data, headers }
// - cancel with an AbortController's signal, then check isAbort(error)

import { rememberError } from "../feedback/recentErrors";
import { noteAnswer, noteNetworkError, isOutageMessage } from "../serverStatus";

/** @import { RequestError } from "./types" */
/** @typedef {{ data: any, status: number, statusText: string, headers: Headers }} HttpResponse */
/** @typedef {'auto' | 'json' | 'text' | 'blob' | 'arraybuffer' | 'stream'} ResponseType */
/** @typedef {{ params?: Record<string, any>, data?: any, signal?: AbortSignal, headers?: Record<string, string>, responseType?: ResponseType, background?: boolean, keepalive?: boolean }} RequestOptions */
/** @typedef {(url: string, options?: Omit<RequestOptions, "data">) => Promise<HttpResponse>} Read */
/** @typedef {(url: string, data?: any, options?: Omit<RequestOptions, "data">) => Promise<HttpResponse>} Write */

export class HttpError extends Error {
  /** @param {HttpResponse} response */
  constructor(response) {
    super(`Request failed with status code ${response.status}`);
    this.name = 'HttpError';
    this.response = response;
  }
}

/** @type {(error: any) => boolean} */
export const isAbort = error => error?.name === 'AbortError';

// Like axios: skips null/undefined, `key[]=` for arrays, ISO strings for dates, JSON for objects
/** @type {(params?: Record<string, any> | null) => string} */
export const serializeParams = params => {
  const search = new URLSearchParams();
  /** @type {(value: any) => string} */
  const value_to_string = value => {
    if (value instanceof Date) return value.toISOString();
    if (typeof value === 'object') return JSON.stringify(value);
    return String(value);
  };
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) {
      for (const v of value)
        if (v !== undefined && v !== null) search.append(`${key}[]`, value_to_string(v));
    } else {
      search.append(key, value_to_string(value));
    }
  }
  return search.toString();
};

/** @type {(url: string, params?: Record<string, any> | null) => string} */
export const buildUrl = (url, params) => {
  const query = serializeParams(params);
  if (!query) return url;
  return `${url}${url.includes('?') ? '&' : '?'}${query}`;
};

// responseType: 'auto' (JSON when it parses, else text, like axios), 'json', 'text', 'blob', 'arraybuffer', 'stream' (the
// body as it comes, for files too big to download whole)
/** @type {(response: Response, responseType: ResponseType) => Promise<any>} */
const parseBody = async (response, responseType) => {
  if (response.status === 204 || response.status === 205) return null;
  if (responseType === 'stream' && response.ok) return response.body;
  if (responseType === 'blob') return response.blob();
  if (responseType === 'arraybuffer') return response.arrayBuffer();
  const text = await response.text();
  if (responseType === 'text') return text;
  if (responseType === 'json') return text ? JSON.parse(text) : null;
  if (!text) return text;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
};

// Told about 401 answers, e.g. to ask users to sign in (see components/authentication/login.jsx), with their body:
// {error: "<a sentence for people>", reason: "sign_in_required"...}.
// `background` requests are those users didn't ask for: status polling, pre-flight checks...
/** @typedef {(answer: { url: string, background: boolean, data: any }) => boolean} UnauthorizedHandler */
/** @type {UnauthorizedHandler | null} */
let unauthorized_handler = null;
/** @type {(handler: UnauthorizedHandler) => void} */
export const onUnauthorized = handler => { unauthorized_handler = handler; };

// When the handler said what 401 answers mean, the toasts of each action don't repeat the server's sentence
// (see toaster.js). We remember the last few.
/** @type {Set<string>} */
const handled_messages = new Set();
// So do the requests that failed while QA-Board is down: one banner says it (serverStatus.js)
/** @type {(message: unknown) => boolean} */
export const isHandledMessage = message => typeof message === 'string' && ([...handled_messages].some(handled => message.includes(handled)) || isOutageMessage(message));
/** @type {(data: any) => void} */
const rememberHandled = data => {
  // what errorMessage() will say
  const message = typeof data?.error === 'string' && data.error ? data.error : reason_messages[data?.reason];
  if (!message) return;
  handled_messages.delete(message);
  handled_messages.add(message);
  if (handled_messages.size > 10) handled_messages.delete(/** @type {string} */ (handled_messages.values().next().value));
};

// `keepalive`: the request outlives the page, e.g. to save what changed when users close the tab
/** @type {(method: string, url: string, options?: RequestOptions) => Promise<HttpResponse>} */
export async function request(method, url, { params, data, signal, headers, responseType = 'auto', background = false, keepalive } = {}) {
  /** @type {RequestInit & { headers: Record<string, string> }} */
  const init = { method, signal, headers: { ...headers }, credentials: 'same-origin' };
  if (keepalive) init.keepalive = true;
  if (data !== undefined) {
    if (data instanceof FormData || data instanceof Blob || typeof data === 'string') {
      init.body = data;
    } else {
      init.body = JSON.stringify(data);
      init.headers['Content-Type'] ??= 'application/json';
    }
  }
  let response;
  try {
    response = await fetch(buildUrl(url, params), init);
  } catch (/** @type {any} */ error) {
    // the feedback people send says what failed (feedback/recentErrors.js)
    if (!isAbort(error) && !background) rememberError(`${method} ${url} failed: ${error?.message ?? error}`);
    // the server, a proxy or the network is down: one banner says it, and retries (serverStatus.js)
    if (!isAbort(error)) noteNetworkError(error);
    throw error;
  }
  const result = {
    data: await parseBody(response, responseType).catch(error => {
      if (isAbort(error)) throw error;
      return null;
    }),
    status: response.status,
    statusText: response.statusText,
    headers: response.headers,
  };
  if (!response.ok) {
    if (response.status >= 500) rememberError(`${method} ${url}: ${response.status} ${response.statusText}`.trim());
    // the handler answers whether it told users about it
    if (response.status === 401 && unauthorized_handler?.({ url, background, data: result.data }))
      rememberHandled(result.data);
    const error = new HttpError(result);
    // QA-Board is down, in maintenance or read-only: one banner says it (serverStatus.js)
    noteAnswer(response.status, result.data, [errorMessage(error)]);
    throw error;
  }
  return result;
}

/** @type {Record<'get' | 'head' | 'delete', Read> & Record<'post' | 'put' | 'patch', Write>} */
export const http = {
  get: (url, options) => request('GET', url, options),
  head: (url, options) => request('HEAD', url, options),
  delete: (url, options) => request('DELETE', url, options),
  post: (url, data, options) => request('POST', url, { ...options, data }),
  put: (url, data, options) => request('PUT', url, { ...options, data }),
  patch: (url, data, options) => request('PATCH', url, { ...options, data }),
};

// Why the server refused, from 401 and 403 answers: {error: "<a sentence>", reason: "<code>"}.
// The server's sentence comes first, those are for servers that only give the code.
/** @type {Record<string, string>} */
export const reason_messages = {
  sign_in_required: "Sign in to do this.",
  token_invalid: "The access token is invalid: create a new one in Settings.",
  token_expired: "The access token expired: create a new one in Settings.",
  token_idle_expired: "The access token expired because it wasn't used for a long time: create a new one in Settings.",
  token_revoked: "The access token was revoked: create a new one in Settings.",
  token_in_url: "Access tokens can't be sent in links: send them in the Authorization header.",
  user_disabled: "Your account is disabled. Ask an admin if you need it.",
  user_pending: "Your account is waiting for an admin's approval.",
  missing_scope: "The access token doesn't allow this.",
  token_project: "The access token can't be used for this project.",
  limited_token: "Access tokens limited to some projects can't do this: use the web app, or a token without this limit.",
  forbidden_project: "You don't have access to this project.",
  missing_role: "You don't have the role this needs on the project. Ask an owner, or request access.",
  session_required: "Do this from the web app, signed in: access tokens can't.",
  not_admin: "Only admins can do this.",
  cross_site_write: "QA-Board refused a request sent from another site. Reload the page and try again.",
  // backend/backend/maintenance.py, and nginx in front of it
  read_only: "QA-Board is read-only for maintenance: changes aren't saved. Try again later.",
  unavailable: "Can't reach QA-Board right now: try again in a few moments.",
  maintenance: "QA-Board is in maintenance: try again later.",
  ingest_token_required: "This server only saves runs sent with an access token: run qa auth login.",
};
/** @type {(error: RequestError | null | undefined) => string | null} */
export const errorReason = error => error?.response?.data?.reason ?? null;
// Accounts that can't use the server: being signed out isn't the problem
/** @type {(reason: unknown) => boolean} */
export const is_account_reason = reason => reason === 'user_disabled' || reason === 'user_pending';
/** @type {(reason: unknown) => boolean} */
export const is_token_reason = reason => typeof reason === 'string' && reason.startsWith('token_');

// A readable message for toasts and error states
// Servers and proxies answer errors with HTML pages: we only keep their status, and keep other texts short
/** @type {(text: string) => boolean} */
const is_html = text => /<\/?[a-z][^>]*>/i.test(text);
const max_length = 300;
/** @type {(text: string) => string} */
const shorten = text => text.length > max_length ? `${text.slice(0, max_length)}…` : text;

// 403 {reason: "missing_role", required: "developer", project}: which role, where, and what to do. With
// `may_not_exist` (projects.hide_from_outsiders), the server's own sentence: the project may not exist
/** @type {(data: any) => string | null} */
const missingRoleMessage = data => data?.reason === 'missing_role' && !data.may_not_exist && typeof data.required === 'string' && typeof data.project === 'string'
  ? `You need the ${data.required} role on ${data.project}. Ask an owner, or request access.`
  : null;

/** @type {(error: any) => string} */
export const errorMessage = error => {
  if (!error) return '';
  const data = error.response?.data;
  const missing_role = missingRoleMessage(data);
  if (missing_role) return missing_role;
  if (data?.error) return String(data.error);
  if (data?.reason && reason_messages[data.reason]) return reason_messages[data.reason];
  if (Array.isArray(data?.errors) && data.errors.length > 0) return data.errors.join(' ');
  if (error.response) {
    const status = `${error.response.status} ${error.response.statusText || 'Server error'}`;
    return typeof data === 'string' && data && !is_html(data) ? shorten(`${status}: ${data}`) : status;
  }
  return error.message ?? String(error);
};

// The HTTP status of a failed request, or of the messages error states keep ("404 Sorry, we could not find..."). null
// when there is none, e.g. the network failed
/** @type {(error: RequestError | string | null | undefined) => number | null} */
export const errorStatus = error => {
  if (!error) return null;
  if (typeof error === 'string') {
    const match = error.match(/^([1-5]\d\d)\b/);
    return match ? Number(match[1]) : null;
  }
  return error.response?.status ?? null;
};

// Whether trying again may help: not for 4xx answers (a 403 or 404 stays one), except timeouts and rate limits
/** @type {(error: RequestError | string | null | undefined) => boolean} */
export const isRetryable = error => {
  const status = errorStatus(error);
  return status === null || status >= 500 || status === 408 || status === 429;
};

// The title of an error state about loading `what` ("the tokens", "your sessions")
/** @type {(error: RequestError | string | null | undefined, what: string) => string} */
export const errorTitle = (error, what) => {
  const status = errorStatus(error);
  if (status === 404) return `Could not find ${what}`;
  if (status === 403) return `You don't have access to ${what}`;
  if (status === 401) return `Sign in to see ${what}`;
  return `Could not load ${what}`;
};

// 409: the commit's artifacts are missing. QA-Board may have asked the CI to recreate them.
/** @type {(error: RequestError | null | undefined) => boolean} */
export const isArtifactsError = error => error?.response?.status === 409 && !!error?.response?.data?.artifacts;
