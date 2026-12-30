// The app's side of MCP Apps: JSON-RPC over postMessage with the host (the spec of 2026-01-26), without an SDK.
// The messages follow the spec's JSON schema (e.g. `appInfo` in ui/initialize, `content` as a list in ui/message),
// which hosts validate: tests/mcp_app/ checks them against the official host bridge.
import { useEffect, useId, useSyncExternalStore } from "react";

const pending = new Map();
let next_id = 1;

// What the host told us: its context (theme, display mode...), what it can do, and the tool result to show
// received: how many results came, the key of the page that shows one
// refreshed: how many times the person asked for what's new: what we remember is asked again
let state = { context: {}, capabilities: {}, result: null, received: 0, refreshed: 0, cancelled: false };
const listeners = new Set();
const set = patch => {
  state = { ...state, ...patch };
  listeners.forEach(listener => listener());
};
const subscribe = listener => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};
export const useHost = () => useSyncExternalStore(subscribe, () => state);

const send = message => window.parent.postMessage({ jsonrpc: "2.0", ...message }, "*");
const notify = (method, params) => send({ method, params });
function request(method, params) {
  const id = next_id++;
  send({ id, method, params });
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}

function receive(event) {
  // only the host talks to us
  if (event.source !== window.parent) return;
  const message = event.data;
  if (!message || message.jsonrpc !== "2.0") return;
  if (message.id !== undefined && !message.method) {  // an answer to one of our requests
    const waiting = pending.get(message.id);
    if (!waiting) return;
    pending.delete(message.id);
    if (message.error) waiting.reject(new Error(message.error.message || "error")); else waiting.resolve(message.result);
    return;
  }
  const params = message.params || {};
  switch (message.method) {
    case "ui/notifications/tool-result": set({ result: params, received: state.received + 1, cancelled: false }); break;
    case "ui/notifications/tool-cancelled": set({ cancelled: true }); break;
    case "ui/notifications/host-context-changed": set({ context: { ...state.context, ...params } }); break;
    case "ui/notifications/tool-input": case "ui/notifications/tool-input-partial": break;
    case "ui/resource-teardown": case "ping":
      if (message.id !== undefined) send({ id: message.id, result: {} });
      break;
    default:
      if (message.id !== undefined) send({ id: message.id, error: { code: -32601, message: `Unknown method ${message.method}` } });
  }
}

export async function start() {
  window.addEventListener("message", receive);
  try {
    const result = await request("ui/initialize", {
      protocolVersion: "2026-01-26",
      appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] },
      appInfo: { name: "qaboard-results", title: "QA-Board results", version: "3.0.0" },
    });
    set({ context: result?.hostContext || {}, capabilities: result?.hostCapabilities || {} });
    notify("ui/notifications/initialized", {});
  } catch (e) {
    console.warn("QA-Board: the host didn't answer ui/initialize", e);
  }
  // inline, hosts size the frame to what we show (the body: the document is never shorter than its frame, it
  // wouldn't shrink); fullscreen, they give us theirs
  let last = "";
  new ResizeObserver(() => {
    if (state.context.displayMode === "fullscreen") return void (last = "");
    const size = { width: Math.ceil(document.documentElement.scrollWidth), height: Math.ceil(document.body.offsetHeight) };
    const key = `${size.width}x${size.height}`;
    if (key !== last) { last = key; notify("ui/notifications/size-changed", size); }
  }).observe(document.body);
}

// Links come with results: only web pages
export function openLink(url) {
  if (typeof url !== "string" || !/^https?:\/\//i.test(url)) return;
  request("ui/open-link", { url }).catch(() => window.open(url, "_blank", "noopener"));
}

// A question in the chat, as the person
export function ask(text) {
  request("ui/message", { role: "user", content: [{ type: "text", text }] }).catch(e => console.warn("QA-Board: can't post to the chat", e));
}

// The server's tools. Answers are remembered: opening a file again, or going back to a page, is instant. Not all of
// them: a file is up to a few MB
const MAX_CALLS = 150;
const calls = new Map();
const answered = result => {
  if (result?.isError) throw new Error(result.content?.[0]?.text || "error");
  return result;
};
// keep: false for what the caller remembers itself (parts of files)
export function callTool(name, args, { fresh = false, keep = true } = {}) {
  const key = `${name} ${JSON.stringify(args)}`;
  if (!keep) return request("tools/call", { name, arguments: args }).then(answered);
  // fresh: what expires is asked again
  if (fresh) calls.delete(key);
  if (calls.size >= MAX_CALLS && !calls.has(key)) calls.delete(calls.keys().next().value);
  if (!calls.has(key)) {
    const call = request("tools/call", { name, arguments: args }).then(answered);
    calls.set(key, call);
    call.catch(() => calls.delete(key));
  }
  return calls.get(key);
}

// Everything on the page, asked again
export function refresh() {
  calls.clear();
  set({ refreshed: state.refreshed + 1 });
}

// Frames of hosts often have no clipboard permission: the older way works in them. True when it was copied
export async function copy(content) {
  try {
    await navigator.clipboard.writeText(content);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = content;
    area.style.cssText = "position:fixed;opacity:0";
    document.body.append(area);
    area.select();
    const copied = document.execCommand?.("copy") ?? false;
    area.remove();
    return copied;
  }
}

// The host's theme, else the system's
export const isDark = context => context.theme ? context.theme === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;

// Fullscreen, for the viewers that need room, when the host has it
export const canFullscreen = context => (context.availableDisplayModes || []).includes("fullscreen");
export async function setDisplayMode(mode) {
  try {
    const result = await request("ui/request-display-mode", { mode });
    // hosts also say it with host-context-changed; some only answer
    if (result?.mode) set({ context: { ...state.context, displayMode: result.mode } });
  } catch (e) {
    console.warn("QA-Board: the host refused the display mode", e);
  }
}

// What the person is looking at, for the model's next turn (ui/update-model-context: each update replaces the last).
// Views say their part with useLooking, from the page (level 0) down to a detail of it; we send them together, once
// the person stops moving.
const looking = new Map();
let looking_sent = "";
let looking_timer;
function sendLooking() {
  const parts = [...looking.values()].filter(part => part.text).sort((a, b) => a.level - b.level).map(part => part.text);
  const text = parts.length ? `In QA-Board's app, the person is now looking at ${parts.join("; ")}.` : "";
  if (text === looking_sent || !state.capabilities.updateModelContext) return;
  looking_sent = text;
  request("ui/update-model-context", { content: text ? [{ type: "text", text }] : [] }).catch(() => {});
}
export function useLooking(level, text) {
  const id = useId();
  useEffect(() => {
    const changed = () => {
      clearTimeout(looking_timer);
      looking_timer = setTimeout(sendLooking, 400);
    };
    looking.set(id, { level, text });
    changed();
    return () => {
      looking.delete(id);
      changed();
    };
  }, [id, level, text]);
}
