// @ts-check
// The names of the references people didn't name (names.js) and why they are there (provenance.js), with what they need:
// the milestones, and the latest commit of their branches.
// A name shows once we know it, never one that is replaced a moment later: until then it's `pending`, the header keeps its
// place. Then it stays, even if someone pushes to the branch: "main" is main's latest when people opened the page.
import { useMemo, useState } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";

import { branchHeadQuery, commitQuery } from "../api/queries";
import { milestones_of, milestone_name } from "../milestones/api";
import { is_default_name } from "./references";
import { branches_asked, name_references } from "./names";
import { provenance } from "./provenance";

/** @import { UseQueryResult } from "@tanstack/react-query" */
/** @import { Commit, LoadingCommit, Milestone, Reference, Side } from "../api/types" */
/** @import { NamingContext, ShownNames } from "./names" */
/**
 * What milestonesQuery gives, by index_milestones
 * @typedef {{
 *   list: Milestone[], by_id: Record<string, Milestone>, by_commit: Record<string, Milestone[]>, short: Milestone[],
 *   favorite_groups: Array<{ section: string, group: string }>,
 * }} Milestones
 */
/** What names need of the page @typedef {NamingContext & {
 *   new_commit?: { id: string, branch?: string, authored_datetime?: string | null }, project: string, reference_branch?: string,
 * }} Naming */
/** @typedef {Omit<Side, "project"> & Pick<Reference, "id" | "project" | "commit" | "milestone" | "error">} KnownReference */
/** @type {(results: UseQueryResult<Commit>[]) => Array<{ id: string | null, pending: boolean }>} */
const heads_state = results => results.map(({ data, isFetched, isFetching }) => ({ id: data?.id ?? null, pending: !isFetched || isFetching }));
/** @type {ShownNames} */
const nothing_shown = {};

// known: the references (their side, their `commit` if we have it, their `id`, `milestone` and `error`)
// naming: { new_commit, new_project, new_batch, new_filter, new_label, project, reference_branch, milestones_known }
// => [{ name, pending, origin, latest, is_default }]. is_default: it's what the page compares with by default, the reference
//    branch's latest commit
/**
 * @param {KnownReference[]} known
 * @param {Milestones} milestones
 * @param {Naming} naming
 * @param {boolean} enabled
 * @returns {Array<{ name?: string } & Pick<Reference, "origin" | "latest" | "is_default"> & { pending: boolean }>}
 */
export function useReferenceNames(known, milestones, naming, enabled) {
  const { project, reference_branch, milestones_known, new_commit } = naming;
  const [shown, setShown] = useState(nothing_shown);
  // another visit: names are chosen again
  if (!enabled && shown !== nothing_shown) setShown(nothing_shown);

  const sides = useMemo(() => known.map(side => ({
    ...side,
    named: is_default_name(side.label) ? undefined : side.label,
    milestone_name: side.milestone ? milestone_name(side.milestone) : undefined,
    // with a filter, they're still the milestone's runs
    saved_as: !side.milestone && side.filter ? milestones_of(milestones, { project: side.project, commit: side.commit_id ?? undefined, batch: side.batch, filter: '' }).map(milestone_name)[0] : undefined,
    is_new_commit: !!side.commit?.id && side.commit.id === new_commit?.id && side.project === naming.new_project,
  })), [known, milestones, new_commit?.id, naming.new_project]);

  // The default reference is the reference branch's latest: we have it already
  const { data: default_commit } = useQuery({ ...commitQuery({ project }), enabled: false });
  // without a reference branch in qaboard.yaml, the server's default reference may be on another branch
  const default_head = default_commit?.id && (!default_commit.branch || default_commit.branch === reference_branch) ? default_commit.id : undefined;
  /** @param {{ project: string, branch: string }} one */
  const is_reference_branch = one => one.project === project && one.branch === reference_branch;
  const asked = enabled ? branches_asked(sides, { project, reference_branch, milestones_known, shown }).filter(one => !(default_head && is_reference_branch(one))) : [];
  const asked_key = JSON.stringify(asked);
  const heads = useQueries({
    combine: heads_state,
    // names don't change while people read: we ask once per visit
    queries: asked.map(one => ({ ...branchHeadQuery(one), refetchOnWindowFocus: false, refetchOnReconnect: false })),
  });

  const named = useMemo(() => {
    const asked = /** @type {Array<{ project: string, branch: string }>} */ (JSON.parse(asked_key));
    /** @param {typeof sides[number]} side */
    const latest_of = side => {
      if (shown[side.id]?.latest !== undefined) return shown[side.id].latest;
      if (!side.commit) return undefined;
      if (default_head && side.project === project && side.commit.branch === reference_branch) return side.commit.id === default_head;
      if (!enabled) return null;
      const at = asked.findIndex(one => one.project === side.project && one.branch === /** @type {LoadingCommit} */ (side.commit).branch);
      // nothing waits for what we don't ask: people named it, we only say why it's there
      if (at < 0 && milestones_known && side.named) return null;
      const head = heads[at];
      return !head || head.pending ? undefined : head.id === null ? null : head.id === side.commit.id;
    };
    const references = sides.map(side => {
      const latest = latest_of(side);
      return { ...side, latest, origin: provenance(side, { ...naming, commit: side.commit, latest }) };
    });
    // a refresh that fails doesn't rename what we know: only the row says that it failed
    const to_name = references.map(side => side.error && side.commit?.branch !== undefined
      ? { ...side, origin: provenance({ ...side, error: undefined }, { ...naming, commit: side.commit, latest: side.latest }) }
      : side);
    const { names, shown: next } = name_references(to_name, naming, shown);
    return { next, references: names.map((name, index) => ({ ...name, origin: references[index].origin, latest: references[index].latest,
      is_default: references[index].latest === true && references[index].project === project && references[index].commit?.branch === reference_branch,
    })) };
  }, [sides, heads, asked_key, default_head, project, reference_branch, naming, shown, milestones_known, enabled]);
  if (enabled && named.next !== shown) setShown(named.next);
  return named.references;
}
