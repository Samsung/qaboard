// The parameters the project describes for the tests chosen in Run tests / tuning: asks the server for them
// (POST /api/v1/tests/params), and says where that stands. What the answer means: params.js.
import { useMemo, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import { DateTime } from "luxon";
import { Button, Classes, Icon, Intent, PopoverNext, Spinner } from "@blueprintjs/core";

import { http, errorMessage } from "../../api/http";
import { toRelative } from "../../utils/dates";
import { plural_number } from "../../utils/plural";
import { catalog_from, describe_configuration, no_catalog, structural_changes } from "./params";

// Asking runs the project's code, for minutes on some projects: the answers are kept, here and in the server
const STALE_TIME = 30 * 60 * 1000;
const GC_TIME = 2 * 60 * 60 * 1000;
// Who computes an answer tells the others it's `pending`: asked again, less and less often. The server forgets the
// questions nobody asks again for 45 s (params_agents.ASKED_SECONDS)
export const next_poll = query => {
  const { data, dataUpdateCount } = query.state;
  if (data?.pending) return Math.min(10, 1 + dataUpdateCount) * 1000;
  // the project's agents aren't running: one may start
  return data?.agents ? 30 * 1000 : false;
};
// (not a 504, params() took too long: it would again)
const transient_failure = (failure_count, error) => failure_count < 2 && [502, 503].includes(error?.response?.status);
const no_changes = {};

// One question: what the project describes with these `changes`. No answer while it's `pending`
const useDescription = ({ project, selection, commit_id, available_tests_files, batches_files, run_on, changes, enabled }) => {
  // the next time it's asked, the server forgets the answer it kept
  const refresh = useRef(false);
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ['tests-params', project, selection, commit_id ?? null, available_tests_files, batches_files ?? null, run_on ?? null, changes],
    queryFn: async ({ signal }) => {
      const params = { project, name: selection.length > 1 ? selection : selection[0], commit: commit_id, ...(run_on ? { run_on } : {}) };
      const body = { groups: Object.values(available_tests_files ?? {}), changes, ...(batches_files ? { batches_files } : {}), ...(refresh.current ? { refresh: true } : {}) };
      refresh.current = false;
      return (await http.post('/api/v1/tests/params', body, { params, signal, background: true })).data;
    },
    enabled: enabled && selection.length > 0 && !!commit_id,
    staleTime: query => query.state.data?.pending || query.state.data?.agents ? 0 : STALE_TIME,
    gcTime: GC_TIME,
    refetchInterval: next_poll,
    retry: transient_failure,
  });
  const answer = error || data?.pending ? null : data;
  const catalog = useMemo(() => answer ? catalog_from(answer) : no_catalog, [answer]);
  return {
    catalog, changes,
    loading: ((isFetching && !answer) || !!data?.pending) && (!error || isFetching),
    pending: data?.pending ?? null,
    error: error && !isFetching ? errorMessage(error) : null,
    retry: refetch,
    describe_again: () => {
      refresh.current = true;
      refetch();
    },
    refreshing: isFetching && !!answer,
    computed_at: answer?.computed_at ?? null,
  };
};

/**
 * {catalog, loading, pending, error, retry, describe_again, refreshing, computed_at, changes}: the parameters the project
 * describes for `selection`. `sets`: the values people chose (model.js). A structural parameter given one value, e.g.
 * another version of a block, changes which parameters exist: the project is asked again with it (`changes`). They come
 * from the answer without changes only: following each answer could never end, and would depend on the order of the edits.
 */
export const useProjectParams = ({ sets, is_logged, ...question }) => {
  const as_it_is = useDescription({ ...question, changes: no_changes, enabled: is_logged });
  const changes = structural_changes(as_it_is.catalog, sets);
  const changed = Object.keys(changes).length > 0;
  const with_changes = useDescription({ ...question, changes, enabled: is_logged && changed });
  // most parameters are the same: we suggest and check with those until the answer comes, it can take minutes
  const updating = useMemo(() => ({ ...as_it_is.catalog, updating: true }), [as_it_is.catalog]);
  if (!changed) return as_it_is;
  return with_changes.loading ? { ...with_changes, catalog: updating } : with_changes;
};


const loading_text = pending => pending?.by !== 'agent' ? "Reading the project's parameters…"
  : pending.status === 'waiting' ? "Waiting for an agent of the project to read its parameters…"
  : `${pending.agent ? `The agent ${pending.agent}` : 'An agent'} is reading the project's parameters…`;

// "described 3 hours ago". Under a minute, or from a server whose clock is ahead: "just described"
const described = computed_at => {
  const at = computed_at ? DateTime.fromISO(computed_at, { zone: 'utc' }) : null;
  if (!at?.isValid) return null;
  return DateTime.now().diff(at, 'seconds').seconds < 60 ? 'just described' : `described ${toRelative(at)}`;
};

// One configuration of the batch's tests: its files, its extra parameters, how many tests have it
const Configuration = ({ configuration }) => {
  const { extras, files } = describe_configuration(configuration.configs);
  return <div style={{ marginTop: 10 }} data-testid="tuning-params-configuration">
    <strong>{plural_number(configuration.tests, 'test')}</strong>{' '}
    <span className={Classes.TEXT_MUTED}>{files.length + extras.length > 0 ? 'with' : 'without configuration'}</span>
    {files.map(file => <div key={file} style={{ overflowWrap: 'anywhere' }}><code>{file}</code></div>)}
    {extras.map(({ key, value }, index) => <div key={index} style={{ overflowWrap: 'anywhere' }}><code>{key} = {value}</code></div>)}
  </div>;
};

/** One line above the values: being read, how many parameters (a click tells for which tests), or why there are none */
export const ParamsStatus = ({ catalog, loading, pending, error, retry, describe_again, refreshing, computed_at, changes }) => {
  // (warnings come without parameters too: a server that runs no projects' code says so)
  const problems = [...catalog.errors, ...catalog.warnings];
  if (!loading && !error && !catalog.available && !problems.length) return null;
  const when = described(computed_at);
  const failed = catalog.params.size === 0 && catalog.errors.length > 0;
  return <div className={Classes.TEXT_MUTED} style={{ fontSize: 13, marginBottom: 10, display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }} data-testid="tuning-params-status" aria-live="polite">
    {loading && <><Spinner size={14}/> {loading_text(pending)} {catalog.updating
      ? <>Those below are from before{Object.keys(changes).length > 0 && <> {Object.entries(changes).map(([key, value], index) => <span key={key}>{index > 0 && ', '}<code>{key} = {String(value)}</code></span>)}</>}.</>
      : 'You can type names meanwhile. The first answer on a commit can take a few minutes.'}</>}
    {error && <span style={{ color: 'var(--qa-text-danger)' }}><Icon icon="warning-sign" size={12}/> Could not read the project's parameters: {error.replace(/\.$/, '')}. You can still type names. <Button variant="minimal" size="small" intent={Intent.PRIMARY} onClick={() => retry()}>Try again</Button></span>}
    {catalog.available && <PopoverNext placement="bottom-start" content={<div style={{ padding: 14, maxWidth: 480, maxHeight: 400, overflow: 'auto', fontSize: 12 }}>
      <div>The project describes them in its code, for the tests you chose{when && <> ({when})</>}. <Button variant="minimal" size="small" intent={Intent.PRIMARY} icon="refresh" text="Describe again" loading={refreshing} onClick={describe_again}/></div>
      {Object.keys(changes).length > 0 && <div style={{ marginTop: 6 }}>With {Object.entries(changes).map(([key, value]) => <code key={key} style={{ marginRight: 6 }}>{key} = {String(value)}</code>)}</div>}
      {catalog.configurations.map((configuration, index) => <Configuration key={index} configuration={configuration}/>)}
    </div>}>
      <Button variant="minimal" size="small" icon={failed ? <Icon icon="warning-sign" size={12} intent={Intent.WARNING}/> : <Icon icon="tick-circle" size={12} intent={Intent.SUCCESS}/>} endIcon="caret-down" data-testid="tuning-params-count"
        text={failed ? "The project's params() failed" : `${plural_number(catalog.params.size, 'parameter')} to choose from`}/>
    </PopoverNext>}
    {problems.map(problem => <div key={problem} style={{ flexBasis: '100%', color: 'var(--qa-text-warning)' }}>{problem}</div>)}
  </div>;
};
