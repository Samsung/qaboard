// Where the person is in the app: pages, back and forward. Each result of the chat starts over (App.jsx mounts <Nav> again).
//
// A route says what a page shows, by what the tools need to answer it:
//   { page: "home", search? }
//   { page: "project", project, tab: commits | history | runs | inputs | milestones, branch?, search?, ... }
//   { page: "batch", project, commit, label, reference?, reference_label?, tab: overview | runs | outputs | failures | tuning }
//   { page: "run", run_id, reference_run_id?, siblings?, tab: outputs | metrics | log | details | history, path? }
//   { page: "result" }: what the tool answered, as it is
// `given`: the answers we already have for it ({ [their view]: data }): shown without asking for them again.
import { createContext, useContext, useState } from "react";

import { finite, isRunId, strings, text } from "./format";

// Without pages to come back to, nothing is remembered
const nowhere = { route: { page: "result" }, can: () => false, memory: { has: () => false, get: () => undefined, set: () => {} } };
export const NavContext = createContext(nowhere);
export const useNav = () => useContext(NavContext);

export const reduce = ({ stack, at }, action) => {
  switch (action.type) {
    // what comes after where we are is forgotten, like in browsers
    case "go": return { stack: [...stack.slice(0, at + 1), action.route], at: at + 1 };
    // the same page, shown otherwise (its tab, its filters): back leaves the page
    case "patch": return { stack: stack.map((route, i) => i === at ? { ...route, ...action.patch } : route), at };
    case "back": return { stack, at: Math.max(0, at - 1) };
    case "forward": return { stack, at: Math.min(stack.length - 1, at + 1) };
    default: return { stack, at };
  }
};

const id = value => typeof value === "string" && value ? value : undefined;
// (integers from older servers, public ids)
const run = value => finite(value) || isRunId(value) ? value : undefined;

// The page that a tool's answer is about, or null: it's shown as it is
export function routeOf(data) {
  const project = id(data?.project);
  const given = { [data?.view]: data };
  // of a comparison: `reference_asked` is a name (main, a milestone), without it both pick the project's
  const of_commit = (commit, label, tab) => {
    const reference = id(data.reference_asked) ?? undefined;
    const reference_label = id(data.reference?.batch);
    return project && id(commit) ? { page: "batch", project, commit, label: id(label) ?? "default", tab, given, reference, ...(reference_label && reference_label !== label ? { reference_label } : {}) } : null;
  };
  switch (data?.view) {
    case "home": case "projects": case "my_work": return { page: "home", given };
    case "project": return project ? { page: "project", project, tab: "commits", branch: id(data.branch), search: id(data.search), given } : null;
    case "commits": return project ? { page: "project", project, tab: "commits", branch: id(data.branch), search: id(data.search), given } : null;
    case "history": return project ? { page: "project", project, tab: "history", given } : null;
    case "runs": return project ? { page: "project", project, tab: "runs", given } : null;
    case "inputs": return project ? { page: "project", project, tab: "inputs", given } : null;
    case "compare": return of_commit(data.commit?.id, data.commit?.batch, "overview");
    case "failures": return of_commit(data.commit, data.label, "failures");
    case "tuning": return of_commit(data.commit?.id, data.commit?.batch, "tuning");
    // runs_table has rows of cells: the page asks for its own
    case "batch": return of_commit(data.commit?.id, data.commit?.batch, "runs");
    case "run": return run(data.run_id) ? { page: "run", run_id: data.run_id, reference_run_id: run(data.reference_run_id), project, commit: id(data.commit), label: id(data.batch), given } : null;
    default: return null;
  }
}

// What the server can answer is in each answer (`can`, qaboard/evidence/browse.py): an older `qa` can't browse
export const canBrowse = (capabilities, data) => !!capabilities.serverTools && strings(data?.can).includes("browse");

// The arguments of a route's batch, for the tools about a commit
export const batchArgs = ({ project, commit, label, reference, reference_label }) => ({
  project, commit, label: label ?? "default", ...(reference ? { reference } : {}), ...(reference_label ? { reference_label } : {}),
});

// State that comes back with the page: a table's sort and filter, the folders opened. `name` says whose in the page
export function useMemory(name, initial) {
  const { memory, key } = useNav();
  const where = `${key ?? ""} ${name}`;
  const [value, setValue] = useState(() => memory.has(where) ? memory.get(where) : initial);
  return [value, next => {
    const chosen = typeof next === "function" ? next(memory.has(where) ? memory.get(where) : value) : next;
    memory.set(where, chosen);
    setValue(chosen);
  }];
}

// The page a route shows, without how: two visits of a page share their memory
export const pageKey = ({ page, project, commit, label, run_id }) => [page, project, commit, label, run_id].map(text).join("|");
