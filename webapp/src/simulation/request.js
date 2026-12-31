// One run of a commit, run again with other parameters: a batch of this run only, that the page defines and sends with
// the request (`batches_files`), so the project's batch files don't change. A run's simulations are the runs of one
// batch of the commit: that's their history.
import { updateSelected } from '../routing/selection';
import { run_ref } from '../utils/runFilters';

// The page's keys in the URL: the run, and which of its simulations is open
export const url_defaults = { simulation: undefined, simulated: undefined };
/** Opens the simulation of a run: its card's Simulation button */
export const open_simulation = output => updateSelected({ selected_views: 'simulation', simulation: String(run_ref(output)), simulated: undefined });

/** Back to the runs it was opened from */
export const close_simulation = () => updateSelected({ selected_views: 'visualizations', ...url_defaults });

/** The run of a commit that `?simulation=` names, and its batch: {run, batch}, or null */
export const find_run = (commit, ref) => {
  for (const batch of Object.values(commit?.batches ?? {}))
    for (const run of Object.values(batch.outputs ?? {})) if ([run_ref(run), run.id].map(String).includes(String(ref ?? ''))) return { run, batch };
  return null;
};

/** Another run in the simulation, maybe of another commit. Without one: people choose it. "All runs" then shows its batch */
export const show_run = (run, batch, commit_id) => updateSelected({
  ...(commit_id ? { new_commit_id: commit_id } : {}),
  simulation: run ? String(run_ref(run)) : undefined,
  simulated: undefined,
  ...(run ? { selected_batch_new: batch?.label } : {}),
}, { defaults: { ...url_defaults, selected_batch_new: 'default' } });

// What the batch is called in the file we send, and what people see it as
const batch_name = 'simulation';

/** The label of the batch a run's simulations go to: "sim-chart-x7k2p9qa" */
export const simulation_label = output => {
  const input = String(output.test_input_path ?? '').split('/').pop().replace(/\.[^.]*$/, '').replace(/[^\w.@=-]+/g, '-').slice(0, 40);
  return ['sim', input, run_ref(output)].filter(Boolean).join('-');
};

/** The batch file that defines it (JSON is YAML) */
export const simulation_batches = output => [{
  path: 'simulation.yaml',
  content: JSON.stringify({
    [batch_name]: {
      inputs: [output.test_input_path],
      ...(output.test_input_database ? { database: output.test_input_database } : {}),
      configurations: output.configurations ?? [],
    },
  }, null, 2),
}];
export const simulation_selection = [batch_name];

/** What POST /api/v1/commit/<id>/batch takes. `parameters`: {key: value}, all of the new run's */
export const simulation_request = ({ project, output, parameters, user }) => ({
  project,
  batch_label: simulation_label(output),
  platform: output.platform,
  tuning_search: {
    search_type: 'grid',
    search_options: {},
    parameter_search: Object.fromEntries(Object.entries(parameters).map(([key, value]) => [key, [value]])),
  },
  selected_group: batch_name,
  groups: [],
  batches_files: simulation_batches(output),
  user,
  overwrite: true,
});

const sorted = value => Array.isArray(value) ? value.map(sorted)
  : value !== null && typeof value === 'object' ? Object.fromEntries(Object.keys(value).sort().map(key => [key, sorted(value[key])]))
  : value;
export const same_value = (a, b) => JSON.stringify(sorted(a)) === JSON.stringify(sorted(b));

/** The run's simulations, the oldest first: [{number, output, changes: {key: value}}], `changes` from the run's own */
export const simulations_of = (commit, output) => {
  const own = output.extra_parameters ?? {};
  return Object.values(commit?.batches?.[simulation_label(output)]?.outputs ?? {})
    .filter(simulated => !simulated.deleted)
    .sort((a, b) => String(a.created_date ?? '').localeCompare(String(b.created_date ?? '')) || a.id - b.id)
    .map((simulated, index) => ({
      number: index + 1,
      output: simulated,
      changes: Object.fromEntries(Object.entries(simulated.extra_parameters ?? {}).filter(([key, value]) => !(key in own) || !same_value(own[key], value))),
    }));
};

/** The commit's runs by batch, without the batches of their simulations: [{batch, runs}], sorted by input: its configurations are together */
export const runs_by_batch = commit => {
  const by_input = (a, b) => String(a.test_input_path).localeCompare(String(b.test_input_path), undefined, { numeric: true }) || a.id - b.id;
  const batches = Object.entries(commit?.batches ?? {}).map(([label, batch]) => ({ batch: { ...batch, label }, runs: Object.values(batch.outputs ?? {}).filter(run => !run.deleted).sort(by_input) }));
  const simulated = new Set(batches.flatMap(({ runs }) => runs.map(simulation_label)));
  return batches.filter(({ batch, runs }) => runs.length > 0 && !simulated.has(batch.label));
};

/** The run of another commit with the same input, configuration and values, from the same batch if it's there: {run, batch} */
export const same_run = (commit, run, batch) => {
  const id = ({ test_input_database, test_input_path, configurations, extra_parameters }) => [test_input_database ?? null, test_input_path, configurations ?? [], extra_parameters ?? {}];
  const found = runs_by_batch(commit).flatMap(({ batch, runs }) => runs.filter(other => same_value(id(other), id(run))).map(run => ({ run, batch })));
  return found.find(other => other.batch.label === batch?.label) ?? found[0] ?? null;
};

/** "strength=0.8, mode=fast": runs of a tuning batch differ by them */
export const values_label = parameters => Object.entries(parameters ?? {}).map(([key, value]) => `${key}=${typeof value === 'string' ? value : JSON.stringify(value)}`).join(', ');
