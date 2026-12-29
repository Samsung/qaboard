// @ts-check
// The sections of the runs on the commit page (?group_by=): by what changed in them, their batch, their configuration,
// or a key of their inputs' metadata (`meta.scene`). Pure functions.
import { attention_kinds, attention_order } from "./attention";
import { configurationSummary } from "../configurations/tokens";
import { is_pipeline } from "../utils/runName";
/** @import { Attention, AttentionKind, Run, RunsSection } from "../api/types" */

export const no_group = 'none';
const meta_prefix = 'meta.';
/** @param {string} key */
export const meta_key = key => `${meta_prefix}${key}`;

// In the order of what needs a look, the sections say where each kind starts. Any other order has none.
/** @param {string} sort_by */
export const default_group_by = sort_by => sort_by === 'attention' ? 'attention' : no_group;

/** @type {(value: any) => string | undefined} */
const text_of = value => value === undefined || value === null || value === '' ? undefined : typeof value === 'object' ? JSON.stringify(value) : String(value);
/** @type {Record<string, (output: Run) => any>} */
const value_of = {
  batch: output => output.data?.batch,
  configuration: output => configurationSummary(output),
};
/** @type {(output: Run, group_by: string) => string | undefined} */
export const group_value = (output, group_by) => text_of(group_by.startsWith(meta_prefix)
  ? output.test_input_metadata?.[group_by.slice(meta_prefix.length)]
  : value_of[group_by]?.(output));

// What's worth a section per value: [{ value, label }]. Values that all runs share, or that nearly each run has its
// own of (ids, dates...), don't make sections.
/** @type {(outputs: Record<string, Run> | undefined) => Array<{ value: string, label: string, is_metadata?: boolean }>} */
export const group_options = outputs => {
  const runs = Object.values(outputs ?? {}).filter(output => output && output.output_type !== 'optim_iteration');
  const meta_keys = new Set(runs.flatMap(output => Object.keys(output.test_input_metadata ?? {})));
  /** @param {string} key */
  const useful = key => {
    const values = new Set(runs.map(output => group_value(output, key)));
    return values.size > 1 && values.size <= Math.max(2, Math.min(30, runs.length / 2));
  };
  return [
    { value: 'batch', label: 'Batch' },
    { value: 'configuration', label: 'Configuration' },
    ...[...meta_keys].filter(key => !['label', 'id'].includes(key)).sort().map(key => ({ value: meta_key(key), label: key, is_metadata: true })),
  ].filter(({ value }) => useful(value));
};

/** @type {(group_by: string) => string} */
export const group_label = group_by => group_by.startsWith(meta_prefix) ? group_by.slice(meta_prefix.length)
  : ({ attention: 'What changed', none: 'None', batch: 'Batch', configuration: 'Configuration' })[group_by] ?? group_by;

const pipelines_key = 'pipelines';
const says_nothing = new Set(['area', 'unmatched', 'uncompared', 'pending']);
/**
 * The sections, or null without groups: [{ key, label, kind, ids }], each with at least one run.
 * - key: identifies the section, also when it's folded. kind: for sections by what changed, a key of attention_kinds.
 * - By what changed: in the order of attention_order, or reversed when the runs are. By a value: the section of the
 *   first run comes first, so the one with the worst run when those are first; runs without a value are last.
 * - Pipelines have their own section before the others, whatever the groups and the order: they started the other runs.
 * attention: id => attention_of. reversed: what needs a look comes last
 * @type {(ids: string[], outputs: Record<string, Run>, group_by: string | undefined, attention: (id: string) => Attention, reversed?: boolean) => RunsSection[] | null}
 */
export const grouped = (ids, outputs, group_by, attention, reversed = false) => {
  if (!group_by || group_by === no_group) return null;
  const pipelines = ids.filter(id => is_pipeline(outputs[id]));
  if (pipelines.length > 0 && pipelines.length < ids.length) {
    const sections = grouped(ids.filter(id => !is_pipeline(outputs[id])), outputs, group_by, attention, reversed);
    return sections && [{ key: pipelines_key, label: 'Pipelines', kind: null, ids: pipelines }, ...sections];
  }
  const by_kind = group_by === 'attention';
  /** @type {Map<string | undefined, string[]>} */
  const groups = new Map();
  for (const id of ids) {
    const value = by_kind ? attention(id).kind : group_value(outputs[id], group_by);
    if (!groups.has(value)) groups.set(value, []);
    /** @type {string[]} */ (groups.get(value)).push(id);
  }
  if (by_kind) {
    const kinds = /** @type {AttentionKind[]} */ ([...groups.keys()]).sort((a, b) => attention_order.indexOf(a) - attention_order.indexOf(b));
    // one section that says nothing, e.g. for a project without metrics: the runs alone
    if (kinds.length === 1 && says_nothing.has(kinds[0])) return null;
    if (reversed) kinds.reverse();
    return kinds.map(kind => ({ key: `attention:${kind}`, label: attention_kinds[kind].label, kind, ids: /** @type {string[]} */ (groups.get(kind)) }));
  }
  const missing = groups.get(undefined);
  groups.delete(undefined);
  const sections = [...groups].map(([value, ids]) => ({ key: `${group_by}:${value}`, label: /** @type {string} */ (value), kind: null, ids }));
  if (missing) sections.push({ key: `${group_by}:`, label: `No ${group_label(group_by).toLowerCase()}`, kind: null, ids: missing });
  return sections;
};

// Whether a section starts folded: nothing to see in its runs, and something to see in others. When nothing needs a
// look, the page shows the runs rather than a list of closed sections. Pipelines don't count: they're always open.
/** @type {(section: RunsSection, sections: RunsSection[]) => boolean} */
export const starts_folded = (section, sections) => !!attention_kinds[/** @type {AttentionKind} */ (section.kind)]?.folded
  && sections.some(({ kind, key }) => key !== pipelines_key && !attention_kinds[/** @type {AttentionKind} */ (kind)]?.folded);
