// The menus of the simulation's header: another run of the commit, or the same run on another commit.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, InputGroup, Intent, Menu, MenuDivider, MenuItem, PopoverNext, Spinner } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { commitQuery, commitsQuery } from "../api/queries";
import { commit_counts } from "../commitPage/pickerLogic";
import { configs_label } from "../components/tuning/params";
import { toaster } from "../toaster";
import { batch_name } from "../utils/batchName";
import { is_placeholder_commit } from "../utils/commits";
import { time_ago } from "../utils/dates";
import { run_status } from "../runs/runStatus";
import { runs_by_batch, same_run, show_run, values_label } from "./request";

const commits_limit = 30;
// all of the branch's history: the server would else only look at its last days with commits
const since_ever = '2000-01-01T00:00:00.000Z';
// more runs than people read: they search
const runs_limit = 200;
const search_from = 8;

const first_line = text => (text ?? '').split('\n')[0];
const short = id => id.slice(0, 7);
/** What a run is called besides its input: its configuration, and its values in a tuning batch */
const variant = run => [configs_label(run.configurations), values_label(run.extra_parameters)].filter(Boolean).join(', ');
const commit_name = commit => is_placeholder_commit(commit.id) ? 'Runs without a commit' : first_line(commit.message) || short(commit.id);

const Where = ({ label, title, testid, text, menu }) => <span className="qa-sim-where">
  <span className={Classes.TEXT_MUTED}>{label}</span>
  <PopoverNext placement="bottom-start" minimal popoverClassName="qa-sim-menu" content={menu}>
    <Button size="small" variant="outlined" endIcon="caret-down" title={title} text={text} data-testid={testid}/>
  </PopoverNext>
</span>;

const Search = ({ value, onChange, placeholder }) => <InputGroup autoFocus size="small" leftIcon="search" value={value} onValueChange={onChange} placeholder={placeholder} aria-label={placeholder}/>;
const matches = (search, ...texts) => search.toLowerCase().split(/\s+/).every(word => texts.join(' ').toLowerCase().includes(word));

const RunMenu = ({ commit, run }) => {
  const [search, setSearch] = useState('');
  const batches = runs_by_batch(commit);
  const total = batches.reduce((n, { runs }) => n + runs.length, 0);
  const found = batches.flatMap(({ batch, runs }) => runs.filter(r => matches(search, r.test_input_path, variant(r))).map(run => ({ batch, run })));
  const listed = found.slice(0, runs_limit);
  const shown = batches.map(({ batch }) => ({ batch, runs: listed.filter(item => item.batch === batch).map(item => item.run) })).filter(({ runs }) => runs.length > 0);
  return <div className="qa-sim-picker">
    {total > search_from && <Search value={search} onChange={setSearch} placeholder="Find a run"/>}
    <Menu>
      {shown.map(({ batch, runs }) => [
        batches.length > 1 && <MenuDivider key={`batch-${batch.label}`} title={`Batch: ${batch_name(batch, { with_user: true })}`}/>,
        ...runs.map(r => <MenuItem
          key={r.id}
          icon={run_status(r) === 'failed' ? 'error' : 'blank'}
          text={r.test_input_path}
          label={variant(r)}
          active={r.id === run?.id}
          onClick={() => show_run(r, batch)}
        />),
      ])}
      {shown.length === 0 && <MenuItem disabled text={total ? 'No run matches' : 'No runs on this commit'}/>}
      {found.length > runs_limit && <MenuItem disabled text={`The first ${runs_limit} runs: type to find others`}/>}
    </Menu>
  </div>;
};

export const RunPicker = ({ commit, run }) => <Where
  label="Run"
  testid="simulation-run-picker"
  title="Choose another run of this commit"
  text={run ? <><b>{run.test_input_path}</b> <span className={Classes.TEXT_MUTED}>{variant(run)}</span></> : 'Choose a run'}
  menu={<RunMenu commit={commit} run={run}/>}
/>;

const CommitMenu = ({ project, commit, run, batch }) => {
  const [search, setSearch] = useState('');
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery(commitsQuery({ project, branch: commit.branch, from: since_ever, limit: commits_limit }));
  const commits = data ?? [];
  const shown = commits.filter(c => matches(search, c.message, c.id, c.committer_name ?? ''));
  // the same input and configuration there
  const open = async ({ id }) => {
    try {
      const other = await queryClient.fetchQuery(commitQuery({ project, id }));
      const found = run && same_run(other, run, batch);
      if (run && !found) toaster.show({ message: `${run.test_input_path} did not run with ${variant(run)} on ${short(id)}: choose another run`, intent: Intent.WARNING, timeout: 8000 }, 'simulation');
      show_run(found?.run, found?.batch, id);
    } catch (error) {
      toaster.show({ message: `Could not open ${short(id)}: ${errorMessage(error)}`, intent: Intent.DANGER, timeout: 10000 }, 'simulation');
    }
  };
  return <div className="qa-sim-picker">
    {commits.length > search_from && <Search value={search} onChange={setSearch} placeholder="Find a commit"/>}
    <Menu>
      {!!commit.branch && <MenuDivider title={`Latest on ${commit.branch.replace(/^origin\//, '')}`}/>}
      {shown.map(c => {
        const { valid, failed, pending } = commit_counts(c);
        const has_runs = valid + failed + pending > 0;
        return <MenuItem
          key={c.id}
          icon="blank"
          text={commit_name(c)}
          label={[short(c.id), has_runs ? time_ago(c.authored_datetime) : 'no runs'].filter(Boolean).join(' · ')}
          disabled={!has_runs}
          active={c.id === commit.id}
          onClick={() => c.id !== commit.id && open(c)}
        />;
      })}
      {isLoading && <MenuItem disabled icon={<Spinner size={12}/>} text="Loading the commits…"/>}
      {!!error && <MenuItem disabled text={`Could not list the commits: ${errorMessage(error)}`}/>}
      {!!data && shown.length === 0 && <MenuItem disabled text="No commit matches"/>}
    </Menu>
  </div>;
};

export const CommitPicker = ({ project, commit, run, batch }) => <Where
  label="Commit"
  testid="simulation-commit"
  title={[commit.message, commit.id, 'Open the same run on another commit'].filter(Boolean).join('\n')}
  text={<>{commit_name(commit)} {!is_placeholder_commit(commit.id) && <span className={Classes.TEXT_MUTED}>{short(commit.id)}</span>}</>}
  menu={<CommitMenu project={project} commit={commit} run={run} batch={batch}/>}
/>;
