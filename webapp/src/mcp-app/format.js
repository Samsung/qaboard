// How the app writes numbers, changes and names from runs

export function number(value, suffix = "", scale = 1) {
  if (typeof value !== "number" || !isFinite(value)) return "–";
  const v = value * (scale || 1);
  const a = Math.abs(v);
  const text = a === 0 ? "0" : (a >= 1000 || a < 0.001) ? v.toPrecision(4) : a < 1 ? v.toPrecision(3) : v.toFixed(Math.max(0, 3 - Math.floor(Math.log10(a))));
  return `${text}${typeof suffix === "string" ? suffix : ""}`;
}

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
