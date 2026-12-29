// How the app writes numbers, changes and names from runs

// whole: a count, shown without decimals (allWhole of the values next to it)
export function number(value, suffix = "", scale = 1, whole = false) {
  if (typeof value !== "number" || !isFinite(value)) return "–";
  const v = value * (scale || 1);
  const a = Math.abs(v);
  const text = a === 0 ? "0" : whole && Number.isInteger(v) || (a >= 1000 && a < 1e9) ? v.toLocaleString("en", { maximumFractionDigits: 0 }) : (a >= 1e9 || a < 0.001) ? v.toPrecision(4) : a < 1 ? v.toPrecision(3) : v.toFixed(Math.max(0, 3 - Math.floor(Math.log10(a))));
  return `${text}${typeof suffix === "string" ? suffix : ""}`;
}

export const allWhole = (...values) => values.every(v => typeof v !== "number" || Number.isInteger(v));

export function change(relative) {
  if (typeof relative !== "number" || !isFinite(relative)) return "–";
  return Math.abs(relative) < 10 ? `${relative >= 0 ? "+" : ""}${(relative * 100).toFixed(2)}%` : `${relative >= 0 ? "+" : ""}${relative.toFixed(1)}×`;
}

// A change in the metric's unit, for metrics whose changes are (`change: absolute`): "+4.7 dB", "+2 pts" for percentages
export function delta(value, { suffix = "", scale = 1 } = {}) {
  if (typeof value !== "number" || !isFinite(value)) return "–";
  const text = number(value, typeof suffix === "string" && suffix.trim() === "%" ? " pts" : suffix, scale);
  return value > 0 ? `+${text}` : text;
}

// Names from runs, in what we tell the chat or the model (a question as the user, what the person looks at): quoted,
// on one line, short. They are data written by whoever sent the results.
export const quoted = text => `"${String(text ?? "").replace(/["`\s]+/g, " ").trim().slice(0, 120)}"`;

// Anything from results, where text is expected: results are data of any shape
// A run's id in messages to the model: its public id (letters and digits) or, for older runs and servers, its
// integer id. Nothing else gets through, whatever an answer holds.
export const runId = value => String(value ?? "").replace(/[^0-9a-z]/gi, "").slice(0, 32);
export const isRunId = value => runId(value) !== "" && runId(value) === String(value);
export const text = value => value === null || value === undefined ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);

// How we call the two files of `compare_files`, a path or a URL each: the ends of their names, as long as it takes to
// tell them apart ("after.png" and "before.png", "v2/out.png" and "v1/out.png")
export function shortNames(names) {
  const [a, b] = [names?.new, names?.reference].map(name => text(name).split("/").filter(Boolean));
  let parts = 1;
  while (a.slice(-parts).join("/") === b.slice(-parts).join("/") && parts < Math.max(a.length, b.length)) parts++;
  return { new: a.slice(-parts).join("/"), reference: b.slice(-parts).join("/") };
}

export const verdictClass = verdict => verdict === "better" ? "qa-better" : verdict === "worse" ? "qa-worse" : "qa-muted";

// Images from tool results: only these types, only base64, as data: URLs
export function images(result) {
  const found = [];
  (result?.content || []).forEach((c, i, all) => {
    if (c?.type !== "image") return;
    const mime = c.mimeType || c.mime_type;
    if (!/^image\/(png|jpeg|gif|webp)$/.test(mime) || typeof c.data !== "string" || !/^[A-Za-z0-9+/=\s]*$/.test(c.data)) return;
    found.push({ src: `data:${mime};base64,${c.data.replace(/\s/g, "")}`, caption: all[i - 1]?.type === "text" ? String(all[i - 1].text) : "" });
  });
  return found;
}

export const texts = result => (result?.content || []).filter(c => c?.type === "text").map(c => String(c.text));

// Lists from results: only the objects in them, whatever they hold
export const list = value => Array.isArray(value) ? value.filter(item => item && typeof item === "object") : [];
export const strings = value => Array.isArray(value) ? value.filter(item => typeof item === "string") : [];
export const finite = value => typeof value === "number" && isFinite(value);
export const plural = (count, one, many = `${one}s`) => `${Number(count).toLocaleString("en")} ${count === 1 ? one : many}`;

// "0.4 s", "12 s", "15m 02s", "1h 05m"
export function duration(seconds) {
  if (!finite(seconds) || seconds < 0) return "";
  if (seconds < 10) return `${seconds.toFixed(1)} s`;
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}m`;
}

export function bytes(size) {
  if (!finite(size)) return "";
  if (size < 1000) return `${size} B`;
  const power = Math.min(3, Math.floor(Math.log10(size) / 3));
  return `${(size / 1000 ** power).toPrecision(3)} ${["", "kB", "MB", "GB"][power]}`;
}

// "5 min ago", "yesterday", "3 days ago", then the day. Servers' dates without a zone are in UTC
const as_date = date => {
  const string = text(date).replace(" ", "T");
  return new Date(/T/.test(string) && !/(Z|[+-]\d\d:?\d\d)$/.test(string) ? `${string}Z` : string);
};
export function ago(date, now = Date.now()) {
  const time = as_date(date).getTime();
  if (!Number.isFinite(time)) return "";
  const minutes = Math.round((now - time) / 60_000);
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 24 * 60) return `${Math.round(minutes / 60)} h ago`;
  const days = Math.round(minutes / 60 / 24);
  return days === 1 ? "yesterday" : days < 15 ? `${days} days ago` : new Date(time).toISOString().slice(0, 10);
}
export function moment(date) {
  const time = as_date(date);
  return Number.isFinite(time.getTime()) ? time.toLocaleString("en") : "";
}

// A metric's change from `ref` to `value`: { text, relative, verdict: better, worse, changed or same }. same: within the
// metric's tolerance, as the server says. metric: what evidence_runs.describe_metric gives
export function changeOf(metric, value, ref, same = false) {
  if (!finite(value) || !finite(ref)) return null;
  const relative = ref === 0 ? (value === 0 ? 0 : null) : (value - ref) / Math.abs(ref);
  const absolute = metric.change === "absolute" || relative === null;
  const verdict = same || value === ref ? "same" : metric.smaller_is_better === true ? (value < ref ? "better" : "worse")
    : metric.smaller_is_better === false ? (value > ref ? "better" : "worse") : "changed";
  return { text: value === ref ? "=" : absolute ? delta(value - ref, metric) : change(relative), relative: absolute ? value - ref : relative, verdict };
}
// How bad a change is, to sort by: above 0 is worse. By its size when we don't know which way is better
export const badness = (metric, { relative, verdict }) => verdict === "same" ? 0 : verdict === "worse" ? Math.abs(relative) : verdict === "better" ? -Math.abs(relative) : Math.abs(relative);
export const direction = metric => metric.smaller_is_better === true ? "↓" : metric.smaller_is_better === false ? "↑" : "";
export const directionHint = metric => metric.smaller_is_better === undefined || metric.smaller_is_better === null ? ""
  : `better when ${metric.smaller_is_better ? "lower" : "higher"}${metric.direction_guessed === true ? " (a guess from its name)" : ""}`;

// Runs of the SDK without git have a made up commit, "<local:alice>": nothing compares it
export const isCommit = commit => /^[0-9a-f]{7,64}$/i.test(text(commit));
export const sha = commit => isCommit(commit) ? text(commit).slice(0, 8) : text(commit).replace(/^<(.*)>$/, "$1");
// What git told us, or nothing: placeholders like "<NA>" say that it didn't
export const known = value => /^<.*>$/.test(text(value)) ? "" : text(value);
// "@alice| tuning" is Alice's own batch, from their computer: `batch_name` in ../utils.js
export const labelName = label => { const [, who, name] = text(label).match(/^@([^|]+)\| (.*)$/) ?? []; return who ? `${who} · ${name === "default" ? "local run" : name}` : text(label); };
// What a run is about, in a line: its input and what sets it apart
export const runName = run => [text(run.label || run.input), text(run.area), ...strings(run.configs)].filter(Boolean).join(" · ");
