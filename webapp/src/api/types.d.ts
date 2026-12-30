// What the web app works with. The server's answers are in schema.d.ts (generated), prepared by normalize.js when they
// arrive, then by selectors/ and comparison/ for the page. In JavaScript files that start with `// @ts-check`:
//   /** @import { Run, Commit } from "../api/types" */      then      /** @param {Run} output */
// The code says "output" for a run, like the API.
import type * as api from "./schema";

// ---------------------------------------------------------------------------- what the server answers, once prepared

/** How to show a metric, with the defaults filled in (metrics_fill_defaults in metrics/metricDefinitions.js) */
export type MetricInfo = api.MetricDefinition & {
  key: string;
  label: string;
  short_label: string;
  scale: number;
  suffix: string;
  /** null: we don't know which way is better */
  smaller_is_better: boolean | null;
  /** false: neither the metrics file, the code nor the owners say anything about it (metric_info) */
  declared: boolean;
  /** The code marks it as one of the first to show */
  is_key?: boolean;
  /** Nobody said it: guessed from the metric's name (metrics/metricDirections.js). What shows the direction says so */
  direction_guessed?: boolean;
  description?: string;
  /** Runs that don't reach the target miss it */
  target_passfail?: boolean;
  /** How much it may change before it matters: "2%", "0.1 dB", 0.05 (utils/tolerance.js) */
  tolerance?: number | string;
  /** Significant digits */
  precision?: number;
  plot_scale?: "log" | "linear";
  [key: string]: any;
};

/** A project's metrics: its metrics file, with what its code and its owners say (normalize_metrics, with_key_metrics) */
export type Metrics = {
  available_metrics: Record<string, MetricInfo>;
  /** undefined when the metrics file is empty and the owners only set definitions */
  main_metrics?: string[];
  summary_metrics?: string[];
  default_metric?: string | null;
  dashboard_metrics?: string[];
  dashboard_evolution_metrics?: string[];
  dashboard_breakdown_by_tag?: boolean;
  /** The owners chose the metrics shown first, or the code marks them: main_metrics and summary_metrics are those */
  has_key_metrics?: boolean;
  /** Those that only the commit's code marks, after those the owners chose */
  new_key_metrics?: string[];
  /** Failed runs count in the numbers: only the owners say it */
  count_failed_runs?: boolean;
  [key: string]: any;
};

/** A qaboard.yaml, as JSON: people write it, anything can be missing or of another type */
export type QaboardYaml = Record<string, any>;

/** What a run differs by from its reference run, by field: null for what is the same */
export type Mismatch = {
  configurations: Run["configurations"] | null;
  platform: string | null;
  test_input_path: string | null;
  extra_parameters: Run["extra_parameters"] | null;
  /** The runs are about regions of their input, and the reference run's is another. `redrawn`: the same annotation, moved or
   * resized since. Without x, y, w, h when the reference run is on the whole input. undefined for the same area */
  region?: { redrawn: boolean; type?: string; x?: number; y?: number; w?: number; h?: number };
  /** how many other reference runs are as close. undefined without any */
  alternatives?: number;
};

/** How we found a run's reference run (matching_output in matching/match.js) */
export type ReferenceMatch = {
  by: "pin" | "pair" | "input" | "id";
  /** how many more reference runs could do */
  others: number;
  /** of those, how many are as close */
  tied: number;
  /** what people prefer changed the pick */
  preferred: boolean;
};

/** What stands for the reference run of a run that has none: `id === undefined` tells it from a run */
export type NoRun = { id?: undefined; is_failed?: undefined; metrics?: undefined; extra_parameters: Record<string, never> };

/** A run (normalize_output) */
export type Run = Omit<api.Run, "id"> & {
  /** its public id on servers that hide integer ids (docs/design/public-ids.md) */
  id: RunRef;
  /** its input: database/path */
  input_path: string;
  /** its configurations as JSON, to compare and filter them */
  configurations_str: string;
  extra_parameters_str: string;
  /** all its parameters: the mappings of its configurations, then its tuning parameters */
  params: Record<string, any>;
  /** for runs about a region of their input, what to call it next to its batch's others (area_labels in utils/runArea.js) */
  area_label?: string;
  /** metrics that scripts added after the run, by name */
  added_metrics: Record<string, api.AddedMetric>;
};

/** A run next to its reference run (compute_batches in selectors/batches.js) */
export type ComparedRun = Run & {
  /** the id of its run in the reference's batch: ref_batch.outputs[reference_id]. undefined without one */
  reference_id?: RunRef;
  reference_mismatch?: Mismatch | null;
  /** null without one. undefined when we didn't look for it: the filter hides the run */
  reference_match?: ReferenceMatch | null;
};

/** A file in a run's manifest or among a commit's artifacts. It can have no hash (compare_data in utils/sameData.js) */
export type ManifestFile = {
  st_size?: number;
  md5?: string;
  sha256?: string;
  /** for images: of their pixels */
  md5_data?: string;
  [attribute: string]: any;
};

/** A batch, its runs by id (normalize_batch) */
export type Batch = Omit<api.Batch, "id" | "outputs" | "data"> & {
  /** like a run's */
  id: RunRef;
  outputs: Record<string, Run>;
  data: Record<string, any> & { qatools_metrics?: Metrics | null; qatools_config?: QaboardYaml };
};

/** What we need of a batch to show it, e.g. when the commit has none (empty_batch in defaults.js) */
export type AnyBatch = Partial<Batch> & Pick<Batch, "label" | "outputs">;

/** A batch with the ids of its runs that its filter keeps, in the page's order */
export type FilteredBatch<R extends Run = Run> = Omit<AnyBatch, "outputs"> & {
  outputs: Record<string, R>;
  /** the ids, and how many of them are valid, failed... (filter_batch in utils/runFilters.js) */
  filtered: { outputs: string[] } & Partial<Pick<Batch, "valid_outputs" | "running_outputs" | "pending_outputs" | "failed_outputs" | "missed_outputs" | "deleted_outputs">>;
};

/** The batch of new results a page shows (compute_batches) */
export type NewBatch = FilteredBatch<ComparedRun> & {
  used_metrics: Set<string>;
  /** the metrics of the runs that have a reference run */
  metrics_with_refs: Set<string>;
  /** the metrics that say what changed in the runs */
  judged_on: string[];
  /** the reference run of any of its runs, also of those the filter hides */
  reference_of: (output: Run) => Run | undefined;
  /** the parameters that vary between runs, and their values */
  extra_parameters: Record<string, Set<any>>;
  /** their names, those with the most values first */
  sorted_extra_parameters: string[];
};

/** A batch's runs that aren't pending, and their positions by what we look for (index_outputs in matching/match.js) */
export type RunIndex = {
  outputs: Run[];
  by_input_path: Map<string, number[]>;
  by_test_input_path: Map<string, number[]>;
  /** test_input_metadata.id: people write it, often a text or a number */
  by_metadata_id: Map<any, number[]>;
  /** String(run.id) */
  by_id: Map<string, number>;
  /** the same input, settings and platform */
  exact: Map<string, number>;
};

/** A commit, with its batches by label (normalize_commit) */
export type Commit = Omit<api.Commit, "batches" | "data"> & {
  batches: Record<string, Batch>;
  data: Record<string, any> & { qatools_metrics?: Metrics | null; qatools_config?: QaboardYaml };
  /** can its artifacts run tests? Only on its page */
  artifacts?: { ok?: boolean; problems?: string[]; [key: string]: any };
};

/** A commit in a list (commitsQuery, commitsPagesQuery) */
export type ListedCommit = Commit & {
  /** pushed in the last seconds: its CI may still be running */
  is_recent: boolean;
};

/** A batch in a list, with its commit (batchesPagesQuery) */
export type ListedBatch = Omit<api.BatchWithCommit, "id"> & {
  /** deleted batches' (`deleted-12`) opens nothing */
  id: number | string;
  /** it had runs and was deleted. by: null for the cleanup of old results */
  deleted?: { at: string | null; by: string | null; runs: number | null };
};

/** An earlier batch that ran inputs of another one, `shared` of its `total` (sameInputsQuery) */
export type SimilarBatch = api.BatchWithCommit & { project: string; commit: { id: string }; same_inputs: { shared: number; total: number } };

/** What `qa save-artifacts` saved for a commit (artifactsQuery). Nothing saved, or deleted: no files */
export type CommitArtifacts = {
  /** by path in the repository. in_git: the commit's own file, unchanged. Older versions of `qa` don't say */
  files: Record<string, ManifestFile & { in_git?: boolean; groups: string[] }>;
  groups: string[];
  hash?: string | null;
  saved_at: string | null;
  sent_by?: { user_name: string | null; trusted: boolean };
  /** why some of them can't be listed */
  problems: string[];
  deleted?: boolean;
};

/**
 * A commit as useCommit() gives it (hooks/commits.js): while it loads, or when it failed to, only its id (or not even),
 * and what a list knew of it.
 */
export type LoadingCommit = Partial<Omit<Commit, "batches">> & {
  batches: Record<string, Batch>;
  /** we have its runs */
  is_loaded?: boolean;
  error?: string;
};

/** A project (normalize_project), or the defaults while it loads (useProjectData) */
export type Project = Omit<api.ProjectSummary, "data"> & {
  id?: string;
  data: {
    qatools_config: QaboardYaml;
    /** null when its metrics file is empty */
    qatools_metrics: Metrics | null;
    /** what its git host says about the repository */
    git?: api.ProjectData["git"];
    /** what its owners chose on its Quality page */
    metrics_settings?: api.MetricsSettings;
    [key: string]: any;
  };
  is_favorite?: boolean;
  is_loaded?: boolean;
  /** its whole configuration is there, not only what lists of projects have */
  has_config?: boolean;
};

/** Who uses the page (userQuery): logged_out_user when signed out */
export type User = {
  is_logged: boolean;
  user_id: number | null;
  user_name: string | null;
  full_name: string | null;
  email: string | null;
  is_admin: boolean;
  login_type?: string | null;
  /** human, or service */
  kind?: string;
  status?: string;
  /** the access token of the request: null for the web app's session */
  token?: api.Me["token"] | null;
  /** why they are signed out: "user_disabled", "user_pending" */
  reason?: string | null;
  /** what the page of accounts that wait for an admin shows */
  pending?: Record<string, any>;
  error?: string | null;
  [key: string]: any;
};

export type Milestone = api.Milestone;

/** What a failed request throws (HttpError in http.js). Without a response when there was no answer, e.g. the network failed */
export type RequestError = {
  message?: string;
  response?: { status: number; statusText?: string; data?: any; headers?: Headers };
};

/**
 * The server's configuration (_site_config in backend/backend/api/site_config.py), with the defaults for what it doesn't
 * say: default_site_config in queries.js, that says what each is for. The optional fields have no default.
 */
export type SiteConfig = {
  /** the URL of the image server for files with these extensions ("raw,hex"), or "default" */
  image_servers: Record<string, string>;
  /** LOCAL, LDAP, SAML... */
  login_type: string;
  login_required: boolean;
  /** the newer name of login_required */
  require_sign_in?: boolean;
  local_signup?: boolean;
  /** a new server, without accounts */
  setup_required?: boolean;
  login_hint: string | null;
  ingest_auth: "off" | "warn" | "token";
  /** the most that local runs record of how their code differs from their commit */
  local_changes?: "patch" | "summary" | "off";
  uploads?: { enabled: boolean; max_file_size: number; off_reason: string | null };
  tokens: { default_lifetime_days: number; max_lifetime_days: number | null; ci_lifetime_minutes?: number };
  /** what the server does for projects, by action ("batches", "ci_jobs"...). {} when signed out: we don't know */
  server_actions?: Record<string, boolean>;
  /** why the server can't start batches or redo runs itself: "no_runner", "unknown_runner", "no_lsf_bridge". null: it can */
  batches?: { start: string | null; redo: string | null };
  /** [windows_prefix, linux_prefix] */
  path_mappings: Array<[string, string]>;
  storage: { shared_folders: boolean; shared_paths: boolean; data_folders?: boolean };
  /** null until the server says */
  exports: { destinations: ExportDestination[] } | null;
  /** the Inputs page finds images by what they show */
  smart_search?: boolean;
  sandbox_html: boolean;
  annotation_sources: Array<{ id: string; label: string; description: string | null; group_noun: string | null }>;
  docs_root: string;
  cli_requirements: string[];
  /** with {user_name} */
  avatar_url_template: string | null;
  /** null when signed out */
  git_web_url: string | null;
  git_hosts: Array<{ type: string; url: string; name: string }>;
  webcde_installer: string | null;
  email_notifications: boolean;
  app_name: string;
  logo_url: string | null;
  footer: string | null;
  support_url: string;
  /** where to report a user's file that abuses the server. null: its admins didn't say */
  report_url?: string | null;
  welcome: { title: string | null; text: string | null };
  featured_projects: string[];
  showcases: Array<{ project: string; title: string; text: string | null; link: string }>;
  /** times in ISO 8601, UTC */
  banner: { text: string; level: "info" | "warning" | "danger"; starts_at: string | null; ends_at: string | null } | null;
  read_only: { message: string | null } | null;
  sentry_dsn: string | null;
  sentry_environment: string;
  sentry_traces_sample_rate: number;
  sentry_trace_lifecycle: "static" | "stream";
  posthog_api_key: string | null;
  posthog_host: string | null;
  analytics_enabled?: boolean;
};

/** Where people can export runs' files (backend/backend/export_destinations) */
export type ExportDestination = "folder" | "zip" | "bucket" | "agent";

// ---------------------------------------------------------------------------- what the URL says (routing/selection.js)

/** One of the results compared: a commit, its batch and the filter of its runs */
export type Side = {
  /** null on the pages without a project */
  project: string | null;
  /** null: the default, '': none */
  commit_id: string | null;
  batch: string;
  filter: string;
  /** what people call it, '' by default */
  label: string;
  /** the number of its color, undefined by default (comparison/references.js side_colors) */
  color?: number;
  /** shown with the others. The reference compared always is */
  together: boolean;
};

/** Runs whose name has `from` compare with the reference run that has `to` instead: whole parts of the name */
export type PairRule = { from: string; to: string };
/** What is known of a run, e.g. { key: "param:gain", value: "4" } (run_facts in matching/rules.js) */
export type Fact = { key: string; value: string };
/** How runs find their reference run, beyond the default (matching/rules.js) */
export type ReferenceRules = {
  pairs: PairRule[];
  prefer: Fact[];
  /** the id of a run => its reference run's: texts from the URL, numbers when people just picked it */
  pins: Record<string, RunRef>;
  /** people changed them */
  custom: boolean;
};

/** Which page it is (route_info) */
export type Route = {
  is_home: boolean; is_committer: boolean; is_commits: boolean; is_commit: boolean; is_history: boolean; is_access: boolean;
  is_runs: boolean; is_project_admin: boolean; is_inputs: boolean; is_collection: boolean;
  /** a list of commits */
  is_list: boolean;
  /** of the project's Admin pages: gate, storage... null elsewhere */
  section: string | null;
};

/** What names a run or a batch in links: its public id, or its integer id for older ones (publicIds.js) */
export type RunRef = string | number;

/** What people selected: all of it comes from the URL (selection_from_url, useSelected) */
export type Selection = {
  project: string | null;
  route: Route;
  /** the whole query string, parsed */
  query: Record<string, any>;
  branch: string | null;
  committer: string | null;
  new_project: string | null;
  ref_project: string | null;
  /** null: the default, '': none */
  new_commit_id: string | null;
  ref_commit_id: string | null;
  selected_batch_new: string;
  selected_batch_ref: string;
  filter_batch_new: string;
  filter_batch_ref: string;
  label_new: string;
  label_ref: string;
  color_new?: number;
  color_ref?: number;
  /** all the references, in the order people picked them. The one compared is references[ref_index] */
  references: Side[];
  ref_index: number;
  search: string;
  /** null: the default */
  scope: "mine" | "all" | null;
  /** someone else's work */
  user: string | null;
  hide_ci: boolean | null;
  list_view: "batches" | "commits" | null;
  /** undefined: the default */
  sort_by?: string;
  sort_order?: 1 | -1;
  group_by?: string;
  selected_views?: string[];
  selected_metrics?: string[];
  date_range: [Date, Date];
  has_dates: boolean;
  /** several references together, or one at a time. null: what people last chose */
  together_mode: "all" | "one" | null;
  /** the baseline */
  base: "new" | "reference";
  reference_rules: ReferenceRules;
};

/**
 * What to change in the selection, for updateSelected(). undefined, null and the defaults leave the URL.
 * Other keys are pages' own options, or names of the URL's query string.
 */
export type SelectionChanges = {
  branch?: string | null;
  committer?: string | null;
  new_project?: string | null;
  ref_project?: string | null;
  new_commit_id?: string | null;
  ref_commit_id?: string | null;
  selected_batch_new?: string;
  selected_batch_ref?: string;
  filter_batch_new?: string;
  filter_batch_ref?: string;
  label_new?: string;
  label_ref?: string;
  color_new?: number;
  color_ref?: number;
  /** the references but the one compared */
  other_refs?: Array<Partial<Side>>;
  ref_index?: number;
  together_mode?: Selection["together_mode"];
  base?: Selection["base"];
  current_run?: RunRef | null;
  [option: string]: any;
};

// ---------------------------------------------------------------------------- the comparison (comparison/)

/** The color of a side (design/sideColors.js) */
export type SideColor = {
  slot?: number;
  /** a CSS variable, that follows the theme */
  css: string;
  /** for what is drawn on images */
  hex: string;
  hex_dark: string;
  /** what reads on it */
  text: string;
};

/** How to call the new and reference results, and their colors: useLabels() */
export type Labels = { new: string; reference: string; colors: { new: SideColor; reference: SideColor } };

/** The run of a reference that a new run is compared with */
export type Found = { output?: Run; mismatch?: Mismatch | null };

/** One of the results shown, in the order of the header: useSides() (shown_sides in comparison/sides.js) */
export type ShownSide = {
  key: string;
  /** the same wherever its row goes */
  id: string;
  label: string;
  color: SideColor;
  /** the baseline: what the others are compared with */
  is_base: boolean;
  /** we don't have its runs yet, or could not load them: not the same as having none */
  loading: boolean;
  error: boolean;
} & (
  | { is_new: true; is_compared: false; index?: undefined; find?: undefined; batch?: undefined }
  /** the reference compared: its runs are the page's ref_batch. index: its row among the references */
  | { is_new: false; is_compared: true; index: number; find?: undefined; batch?: undefined }
  /** the other references */
  | { is_new: false; is_compared: false; index: number; find: (output: Run | undefined) => Found; batch: FilteredBatch }
);

/** A side with its run, for a new run (side_runs) */
export type SideRun = ShownSide & Found & {
  from_code: boolean;
  /** how the annotations the new run used changed since this run (utils/annotationsChange.js), null when they didn't */
  annotations_changed?: import("../utils/annotationsChange").AnnotationsChange | null;
};

/** Why a reference is there. What each kind means: comparison/provenance.js */
export type Provenance = {
  kind: "loading" | "error" | "milestone" | "same-runs" | "same-commit" | "latest" | "behind" | "on-branch" | "experiment" | "earlier" | "later" | "commit";
  branch?: string;
};

/** One of the references, with its row in the header: useComparison().references (useReferences) */
export type Reference = Omit<Side, "color" | "project"> & {
  project: string;
  /** the same wherever its row goes: its project, commit, batch and filter */
  id: string;
  /** people want to see it with the others. `together`: it is shown with the one compared, e.g. not one at a time */
  ticked: boolean;
  index: number;
  /** its row's, from 1 */
  number: number;
  /** the one compared: its commit is the page's ref_commit */
  is_shown: boolean;
  /** undefined until we have it, or when it could not be loaded. With its runs only when they are shown */
  commit?: LoadingCommit;
  /** of those shown with the one compared: we don't have its runs yet */
  loading: boolean;
  /** never the one compared's: it's ref_commit.error */
  error?: string;
  milestone?: Milestone;
  /** what to call it. `label` is only what people wrote */
  display_label: string;
  /** its name if people clear theirs */
  default_label: string;
  /** we don't know its name yet: show a placeholder */
  name_pending: boolean;
  origin: Provenance;
  /** is it its branch's latest commit: null when we can't know, undefined while we ask */
  latest?: boolean | null;
  /** what the page compares with by default */
  is_default: boolean;
  color: SideColor;
};

/** A reference shown with the one compared: useReferencesTogether() (useTogether) */
export type TogetherReference = Pick<Reference, "id" | "index" | "number" | "color" | "project" | "commit" | "loading" | "error"> & {
  key: string;
  label: string;
  /** its runs, with its filter */
  batch: FilteredBatch;
  /** its run that a new run is compared with */
  match: (output: Run | undefined) => Run | undefined;
  find: (output: Run | undefined) => Found;
};

/** The new results or the reference compared: useComparison().compared */
export type ComparedSide<B extends FilteredBatch = FilteredBatch> = {
  key: "new" | "reference";
  id: string;
  label: string;
  default_label: string;
  name_pending: boolean;
  color: SideColor;
  project: string;
  /** null: none is selected. undefined: nothing to show yet */
  commit: LoadingCommit | null | undefined;
  batch: B;
  filter: string;
  milestone?: Milestone;
  /** only the reference's */
  number?: number;
  latest?: boolean | null;
};

/** The commits a project's page lists: useCommitsList() (useCommitsListState in commitLists/commitsList.js) */
export type CommitsList = {
  data: ListedCommit[] | undefined;
  /** those to show */
  commits: ListedCommit[];
  ids: string[];
  /** the branch's, or the reference branch's */
  latest_commit?: ListedCommit;
  date_range: [Date, Date];
  project: string | null;
  search: string;
  paginated: boolean;
  qatools_metrics?: Metrics | null;
  scope: "mine" | "all";
  /** people can choose the scope on this page */
  has_scope: boolean;
  /** they have nothing here: everyone's instead */
  fell_back?: boolean;
  hide_ci: boolean;
  /** which commits it has, whatever their dates: for commitsQuery */
  filters: { project: string | null; branch?: string; committer?: string; scope?: "mine"; viewer?: number | null; user?: string; origin?: string };
  /** the scope and hide_ci are known */
  ready: boolean;
  /** whose list, when it's someone else's */
  user: string | null;
  error: Error | null;
  refetch: () => Promise<unknown>;
  isPending: boolean;
  isSuccess: boolean;
  isFetching: boolean;
  isPlaceholderData: boolean;
  /** undefined for lists that aren't paginated */
  hasNextPage?: boolean;
  fetchNextPage?: () => Promise<unknown>;
  isFetchingNextPage?: boolean;
};

/** Selection on a project's page, where there is always a project */
export type ProjectSelection = Omit<Selection, "project" | "new_project" | "ref_project" | "references"> & {
  project: string;
  new_project: string;
  ref_project: string;
  references: Array<Side & { project: string }>;
};

/** The runs of a section of the page (grouped in selectors/groups.js) */
export type RunsSection = {
  key: string;
  label: string;
  /** null when runs are grouped by something else than what changed */
  kind: AttentionKind | null;
  ids: string[];
};

/** The batches compared, by compute_batches (selectors/batches.js) */
export type ComputedBatches = {
  /** the labels of the batches shown: not always those selected (available_batch) */
  selected_batch_new: string;
  selected_batch_ref: string;
  new_batch: NewBatch;
  ref_batch: FilteredBatch;
  /** the reference's runs, to pick others */
  ref_lookup: RunIndex;
  sorting: { by: string; order: 1 | -1; default_by: string };
  /** sections: null without groups */
  grouping: { by: string; default_by: string; sections: RunsSection[] | null };
  /** by run id, for the runs that the filter keeps */
  attention: Record<string, Attention>;
  /** the reference ran none of the new results' inputs */
  unrelated_reference: boolean;
};

/** The configuration and metrics of the results shown, by compute_config (selectors/batches.js) */
export type ComputedConfig = {
  /** what the git host says about the repository */
  git?: Record<string, any>;
  /** the project's qaboard.yaml */
  project_config: QaboardYaml;
  /** the batch's qaboard.yaml, else its commit's, else the project's */
  config: QaboardYaml;
  project_metrics: Metrics;
  metrics: Metrics;
  selected_metrics: string[];
};

/** What the project's pages compare and list: useComparison() (useComparisonState in comparison/useComparison.js) */
export type Comparison = ComputedBatches & ComputedConfig & {
  selected: ProjectSelection;
  project: string;
  /** the page's, in its URL */
  pathname: string;
  project_data: Project;
  /** the commits listed */
  list: CommitsList;
  /** ...without the search of the URL */
  unsearched_list: CommitsList;
  /** null: none is selected. undefined: nothing to show yet. Without its runs outside the commit's page */
  new_commit: LoadingCommit | null | undefined;
  ref_commit: LoadingCommit | null | undefined;
  /** how many runs would move if we sorted them again, now that others finished: reorder() */
  moved: number;
  reorder: () => void;
  /** the views shown */
  selected_views: string[];
  default_views: string[];
  /** all of them, in the header's order. The one compared is references[selected.ref_index] */
  references: Reference[];
  compared: [ComparedSide<NewBatch>, ComparedSide];
  labels: Labels;
  /** the references shown with the one compared */
  together: TogetherReference[];
  together_mode: "all" | "one";
  /** the results shown, in order */
  sides: ShownSide[];
};

/** What run cards need of the comparison (usePage()) */
export type Page = Pick<Comparison, "project" | "labels" | "ref_batch" | "ref_lookup" | "unrelated_reference"> & {
  reference_rules: ReferenceRules;
  /** which new results the page shows, whatever they are compared with */
  new_key: string;
  /** ...and which reference */
  key: string;
};

/** What a run needs: a look first, or nothing (attention_of in selectors/attention.js) */
export type AttentionKind = "failed" | "missed" | "regressed" | "changed" | "improved" | "area" | "annotations" | "unmatched" | "uncompared" | "pending" | "small" | "same";

/** What changed in a run vs its reference run (attention_of) */
export type Attention = {
  kind: AttentionKind;
  /** the change that decided */
  change: MetricChange | null;
  /** the other changes the same way, the largest first */
  others: MetricChange[];
  /** the key of a target it misses and its reference run met */
  missed: string | null;
  /** of "missed" runs: what they miss */
  reasons: NonNullable<api.Missed> | null;
  /** it failed or misses its targets, and so did its reference run */
  like_reference: boolean;
  /** it works, and its reference run failed */
  fixed: boolean;
};

/** A change between two values (diff_cell in utils/compare.js) */
export type Change = {
  delta: number;
  /** null from 0 */
  delta_relative: number | null;
  /** within the metric's tolerance. undefined when it has none */
  tolerated?: boolean;
};

/** How a metric changed vs its value in the reference run (metric_change) */
export type MetricChange = Change & {
  key: string;
  /** of the relative change: Infinity from 0 */
  size: number;
  /** null when we don't know which way is better */
  direction: "worse" | "better" | null;
  /** more than a small change */
  notable: boolean;
};
