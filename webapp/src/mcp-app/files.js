// A run's files as people look for them: by folder, those that changed, by name
import { is_audio, is_video } from "../viewers/fileTypes";
import { text } from "./format";

const collator = new Intl.Collator("en", { numeric: true });
export const folderOf = path => path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
export const nameOf = path => path.slice(path.lastIndexOf("/") + 1);

// What a file is, for its icon and the filter: the type the server found, else its name
export const kindOf = file => file.type && !["binary", "other", "text"].includes(file.type) ? file.type
  : is_audio(file.path) ? "audio" : is_video(file.path) ? "video" : /\.(csv|tsv|xvg)$/i.test(file.path) ? "table" : file.type === "text" ? "text" : "";

export const differs = file => file.change === "changed" || file.change === "only in this run";
export const isGone = file => file.change === "only in the reference";

// [{ folder, files }]: the run's own first, then its folders. What the project shows on its pages (declared) comes first in each.
export function byFolder(files) {
  const folders = new Map();
  for (const file of files) {
    const folder = folderOf(file.path);
    if (!folders.has(folder)) folders.set(folder, []);
    folders.get(folder).push(file);
  }
  return [...folders].sort(([a], [b]) => collator.compare(a, b)).map(([folder, of]) => ({
    folder, files: of.sort((a, b) => !!b.declared - !!a.declared || collator.compare(a.path, b.path)),
  }));
}

export function matching(files, { query = "", only }) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return files.filter(file => (only !== "changed" || differs(file) || isGone(file))
    && words.every(word => file.path.toLowerCase().includes(word) || text(kindOf(file)) === word));
}

// What opens before anyone chose: what says most of a run at a glance. Of the files that changed if some did
const FIRST = ["image", "plotly", "series", "media", "benchmarks", "junit", "events", "video", "audio", "table", "flame", "trajectory"];
export function firstFile(files) {
  const rank = file => { const at = FIRST.indexOf(kindOf(file)); return at < 0 ? FIRST.length : at; };
  const score = file => (file.declared ? 0 : 100) + rank(file) * 2 + (differs(file) ? 0 : 1);
  const candidates = files.filter(file => !isGone(file) && (rank(file) < FIRST.length || file.declared));
  return candidates.length ? candidates.reduce((best, file) => score(file) < score(best) ? file : best) : null;
}
