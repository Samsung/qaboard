// The parameters the project describes for the tests chosen in Run tests / tuning: asks the server for them
// (POST /api/v1/tests/params), and says where that stands. What the answer means: params.js.
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { DateTime } from "luxon";
import { Button, Classes, Icon, Intent, PopoverNext, Spinner } from "@blueprintjs/core";

import { http, errorMessage } from "../../api/http";
import { toRelative } from "../../utils/dates";
import { catalog_from, describe_configuration, no_catalog, structural_changes } from "./params";

const plural = (n, word) => `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;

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

/**
 * {catalog, loading, pending, error, computed_at, changes}: the parameters the project describes for `selection`.
 * `sets`: the values people chose (model.js). A structural parameter given one value, e.g. another version of a
 * block, changes which parameters exist: the project is asked again with it (`changes`).
 */
export const useProjectParams = ({ project, selection, commit_id, available_tests_files, is_logged, batches_files, run_on, sets }) => {
  const selected = selection.join(', ');
  // the changes belong to the batches they were found for: others aren't asked with them
  const [found, setFound] = useState({ selected: null, changes: no_changes });
  const changes = found.selected === selected ? found.changes : no_changes;
  const { data, error, isFetching, isPlaceholderData, refetch } = useQuery({
    queryKey: ['tests-params', project, selected, commit_id ?? null, available_tests_files, batches_files ?? null, run_on ?? null, changes],
    queryFn: async ({ signal }) => {
      const params = { project, name: selection.length > 1 ? selection : selection[0], commit: commit_id, ...(run_on ? { run_on } : {}) };
      const body = { groups: Object.values(available_tests_files ?? {}), changes, ...(batches_files ? { batches_files } : {}) };
      return (await http.post('/api/v1/tests/params', body, { params, signal, background: true })).data;
    },
    enabled: !!selected && !!commit_id && is_logged,
    placeholderData: keepPreviousData,
    staleTime: query => query.state.data?.pending || query.state.data?.agents ? 0 : STALE_TIME,
    gcTime: GC_TIME,
    refetchInterval: next_poll,
    retry: transient_failure,
  });
  // the previous question's answer says nothing about this one: neither its names, nor the values it refuses
  const answer = !selected || error || isPlaceholderData || data?.pending ? null : data;
  const catalog = useMemo(() => answer ? catalog_from(answer) : no_catalog, [answer]);
  const loading = !!selected && ((isFetching && !answer) || !!data?.pending) && (!error || isFetching);

  // One more question per edit of the values: an answer may imply other changes than those it was asked with, and
  // following each answer would never end. `followed`: the values the last changes came from
  const followed = useRef(null);
  useEffect(() => {
    followed.current = null;
  }, [selected]);
  // the values whose question failed: with others, we start again from the answer without changes
  const failed = useRef(null);
  useEffect(() => {
    if (!error) {
      failed.current = null;
      return;
    }
    const values = JSON.stringify(sets);
    failed.current ??= values;
    if (values === failed.current || changes === no_changes) return;
    followed.current = null;
    setFound({ selected, changes: no_changes });
  }, [error, sets, changes, selected]);
  useEffect(() => {
    if (!answer) return;
    const next = structural_changes(catalog, sets);
    const values = JSON.stringify(sets);
    if (JSON.stringify(next) === JSON.stringify(changes) || values === followed.current) return;
    followed.current = values;
    setFound({ selected, changes: next });
  }, [answer, catalog, sets, changes, selected]);

  return {
    catalog, loading, changes,
    pending: isPlaceholderData ? null : data?.pending ?? null,
    error: error && !isFetching ? errorMessage(error) : null,
    retry: refetch,
    computed_at: answer?.computed_at ?? null,
  };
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
    <strong>{plural(configuration.tests, 'test')}</strong>{' '}
    <span className={Classes.TEXT_MUTED}>{files.length + extras.length > 0 ? 'with' : 'without configuration'}</span>
    {files.map(file => <div key={file} style={{ overflowWrap: 'anywhere' }}><code>{file}</code></div>)}
    {extras.map(({ key, value }, index) => <div key={index} style={{ overflowWrap: 'anywhere' }}><code>{key} = {value}</code></div>)}
  </div>;
};

/** One line above the values: being read, how many parameters (a click tells for which tests), or why there are none */
export const ParamsStatus = ({ catalog, loading, pending, error, retry, computed_at, changes }) => {
  // (warnings come without parameters too: a server that runs no projects' code says so)
  const problems = [...catalog.errors, ...catalog.warnings];
  if (!loading && !error && !catalog.available && !problems.length) return null;
  const when = described(computed_at);
  return <div className={Classes.TEXT_MUTED} style={{ fontSize: 13, marginBottom: 10, display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }} data-testid="tuning-params-status" aria-live="polite">
    {loading && <><Spinner size={14}/> {loading_text(pending)} You can type names meanwhile. The first answer on a commit can take a few minutes.</>}
    {error && <span style={{ color: 'var(--qa-text-danger)' }}><Icon icon="warning-sign" size={12}/> Could not read the project's parameters: {error.replace(/\.$/, '')}. You can still type names. <Button variant="minimal" size="small" intent={Intent.PRIMARY} onClick={() => retry()}>Try again</Button></span>}
    {catalog.available && <PopoverNext placement="bottom-start" content={<div style={{ padding: 14, maxWidth: 480, maxHeight: 400, overflow: 'auto', fontSize: 12 }}>
      <div>The project describes them in its code, for the tests you chose{when && <> ({when})</>}.</div>
      {Object.keys(changes).length > 0 && <div style={{ marginTop: 6 }}>With {Object.entries(changes).map(([key, value]) => <code key={key} style={{ marginRight: 6 }}>{key} = {String(value)}</code>)}</div>}
      {catalog.configurations.map((configuration, index) => <Configuration key={index} configuration={configuration}/>)}
    </div>}>
      <Button variant="minimal" size="small" icon={<Icon icon="tick-circle" size={12} intent={Intent.SUCCESS}/>} endIcon="caret-down" data-testid="tuning-params-count"
        text={`${plural(catalog.params.size, 'parameter')} to choose from`}/>
    </PopoverNext>}
    {problems.map(problem => <div key={problem} style={{ flexBasis: '100%', color: 'var(--qa-text-warning)' }}>{problem}</div>)}
  </div>;
};
