// Generated from backend/backend/openapi.yaml by tests/scripts/api_types.py: change the description there, then run it.
// The server's answers, as they arrive. What the web app makes of them: types.d.ts

/** What a block of a pipeline reads or writes. */
export type BlockStream = {
  name: string;
  /** Shown next to the name, e.g. `BAYER11`. */
  type?: string;
  /** Where a run saves it, relative to its output folder. */
  file?: string;
};

export type UserLimits = {
  /** The limits set for this user; those left out follow the server's settings. */
  limits?: {
    runs_per_person_month?: number;
    requests_per_minute?: number;
  };
  /** Their new runs this month. */
  runs?: Record<string, any>;
};

export type ExportRequest = {
  project: string;
  /**
   * The runs to export (at most 50,000), and what names say about them: `fields` (input, settings, side...),
   * `regions` of interest to export as crops ({name, x, y, w, h, unit: px or fraction}).
   */
  runs: Array<{
    id: number | string;
    side?: "new" | "reference";
    fields?: Record<string, string>;
    regions?: Array<Record<string, any>>;
  }>;
  /** A pattern in each run's folder, e.g. *.png or ** /*.jpg. */
  files: string;
  template?: string;
  /** What replaces the slashes of paths in names. */
  separator?: string;
  /** Names and paths Windows opens. */
  windows?: boolean;
  file_in_names?: true | "auto";
  /** false to export only the crops. */
  whole_files?: boolean;
  /** Export the folders the pattern matches with their files. */
  folders?: boolean;
  /** Folders only: zips have copies. */
  type?: "link" | "copy";
  /**
   * Folders: {name, id} for a new folder, or {path}: a Linux path, or a Windows one on a share the server maps
   * (drive letters, `\\server\share`, either slash, in quotes or not). Zips: `name` and `id` name the zip.
   */
  folder?: {
    name?: string;
    id?: string;
    path?: string;
  };
  /**
   * Into a folder of an agent (`POST /exports/agent`): the agent's name, and the name of one of its folders
   * (`--export-to NAME=FOLDER`).
   */
  agent?: {
    name?: string;
    root?: string;
  };
  /** The commit page the export comes from, for the link back to it. */
  sides?: Record<string, any>;
  /**
   * Folders only (`POST /exports`; zips, buckets and team machines refuse it: `400`, `collection_needs_folder`):
   * save the exported files as a collection of the project. Each file becomes an input (its database is the
   * export's folder) with a lineage edge to the run it comes from and the run's input (`made_from` in `GET
   * /inputs/{input_id}`). Copies only, into files that aren't in the folder yet, and `collections.write` on the
   * project. The registration runs after the files are written: when it fails, the files stay and the answer's
   * `collection` says why. The preview takes it without `name` (`{}`): it then checks all but the name (`GET
   * /collections/name-check`).
   */
  collection?: {
    name?: string;
    description?: string;
    /** The notes of version 1. Empty: where the files come from (commit, batch, filter, pattern, folder). */
    notes?: string;
    /** `false`: only its creator sees it; `true`: everyone on the project. */
    shared?: boolean;
  };
};

export type ExportPreview = {
  nb_files?: number;
  nb_runs?: number;
  nb_crops?: number;
  /** The first 500 files, in order. */
  files?: Array<{
    /** The file's name in the export. */
    to?: string;
    run?: number | string;
    side?: string;
    /** Its path in the run's folder. */
    file?: string;
    region?: string | null;
  }>;
  nb_collisions?: number;
  errors?: Array<string>;
  destination?: "folder" | "zip" | "archive" | "bucket" | "agent";
  /**
   * Exports made later: where they go, for people, e.g. s3://team-results/qaboard/exports/alice/acme/app/,
   * results/alice/acme/app/2027-04-02-night-1a2b3c4d on lab-agent.
   */
  where?: string;
  /** Exports made later: why the destination can't take it now (the export would be refused the same), else null. */
  refusal?: {
    message?: string;
    reason?: string;
  } | null;
  agent?: ExportAgent;
  /** The files downloaded from the projects' buckets. */
  nb_downloads?: number;
  download_bytes?: number;
  /**
   * What the export moves in its request, against what the server moves at most per export
   * (`QABOARD_EXPORT_DOWNLOAD_MAX_MB`): into a folder, what it downloads from buckets; a zip, what its files weigh,
   * crops not counted. `error`: why it's too much, or null.
   */
  limit?: {
    bytes?: number;
    max?: number;
    error?: string | null;
  };
  /** Zips: the file's name, e.g. group-project-1a2b3c4d-night-scenes.zip. */
  filename?: string;
  /** Folders. */
  folder?: string;
  /**
   * With `collection`: whether the files can be saved as that collection, `{name, ref, shared, error, reason}`
   * (`reason`: `forbidden`, `links_break`, `files_exist`, `too_many_files`, `name_taken`; null when it can).
   */
  collection_check?: Record<string, any>;
  /**
   * The export, with `collection`: what was saved, `{id, public_id, name, project, ref, version, size, shared,
   * nb_registered, nb_new, nb_edges}`, or `{error, reason, name}` (`reason`: `name_taken`, `not_copies`,
   * `registration_failed`, `nothing_exported`) with the files exported all the same.
   */
  collection?: Record<string, any>;
  /**
   * Zips: how the web app gets it. `download` at once, or `archive` for big zips (from `archive.from` bytes):
   * prepared with `POST /exports/archive`. Exports made later: their destination.
   */
  delivery?: "download" | "archive" | "bucket" | "agent";
  /**
   * Zips prepared later: from what size (`from`), for how many `days` they're kept, whether the server prepares
   * any.
   */
  archive?: {
    from?: number;
    days?: number;
    /** Whether the server keeps zips to download later. */
    available?: boolean;
  };
  /** Exports made later: whom we email when it's ready, null: nobody (it's in Storage usage → Exports). */
  email?: string | null;
};

/**
 * Into a folder of an agent: which agent, its folder (`root`) and the export's folder in it. While it waits for the
 * agent (previews, queued exports): whether it can take it, `state`: `ready`, `busy` (it runs batches: it takes it
 * when one ends), `offline` (not running), `missing_folder` (running without that folder).
 */
export type ExportAgent = {
  name?: string;
  root?: string;
  folder?: string;
  online?: boolean;
  busy?: boolean;
  state?: "ready" | "busy" | "offline" | "missing_folder";
};

/** An export the server keeps track of, as listed in Storage usage → Exports. */
export type ExportRecord = {
  id?: number;
  public_id?: string;
  name?: string | null;
  project_id?: string | null;
  hexsha?: string | null;
  destination?: "folder" | "archive" | "bucket" | "agent";
  /** The destination, for people: A folder, A zip to download, The project's bucket, A team machine. */
  destination_label?: string;
  /** Where it is, for people: its folder, its zip's name, its s3:// folder, <root>/<folder> on <agent>. */
  where?: string | null;
  state?: "queued" | "running" | "done" | "failed";
  /** Why it failed, or what went wrong with some files. */
  message?: string | null;
  progress?: {
    files?: number | null;
    done?: number | null;
    failed?: number | null;
  };
  bytes?: number | null;
  files?: number | null;
  filename?: string | null;
  /** Zips, once done: where to download them. */
  download_url?: string;
  /** Exports to the project's bucket: their folder there, an s3:// URL. */
  bucket_url?: string;
  /**
   * Exports to the project's bucket: whether deleting it deletes its files (its owners may not let QA-Board delete
   * there).
   */
  bucket_deletes?: boolean;
  /** Exports to the project's bucket, once done: the AWS CLI command that downloads them. */
  sync_command?: string;
  /** Exports to the project's bucket, once done: their folder in the AWS console, for Amazon S3. */
  console_url?: string | null;
  agent?: ExportAgent;
  /** Into a folder of an agent, once done: the folder's path on its machine. */
  agent_path?: string | null;
  /** Into a folder of an agent, once done: what it wrote, as it says (it doesn't count in the server's storage). */
  agent_bytes?: number | null;
  /** Zips prepared later, and failed exports: when they're deleted. */
  expires_at?: string | null;
  deleted_at?: string | null;
  created_at?: string;
};

export type OAuthClient = {
  id?: number;
  client_id?: string;
  name?: string;
  redirect_uris?: Array<string>;
  /** The secret's first characters, to recognize it. */
  secret_prefix?: string;
  created_at?: string;
  created_by?: UserRef;
  revoked_at?: string | null;
  status?: "active" | "revoked";
  /** How many users allowed it and it can get tokens for now. */
  users?: number;
};

/** An app a user allowed. */
export type OAuthGrant = {
  id?: number;
  /**
   * What links and clients use to name it: random, unlike `id`. Null for rows from before public ids, until an
   * admin gives them one (the `public_ids` job). Endpoints take either.
   */
  public_id?: string | null;
  client?: {
    id?: number;
    name?: string;
    client_id?: string;
  };
  scopes?: Array<{
    id?: string;
    description?: string;
  }>;
  resource?: string | null;
  created_at?: string;
  /** When it last called the API or got a token. */
  last_used_at?: string;
  status?: "active" | "revoked" | "idle_expired";
};

export type DataFolder = {
  path?: string;
  /** The server sees the folder. */
  reachable?: boolean;
  /** It's already in the storage QA-Board manages ($QABOARD_STORAGE_ROOTS, the storage locations). */
  in_storage?: boolean;
};

export type BatchCheck = {
  /** Why the batch can't start. Empty when it can. */
  errors?: Array<string>;
  /** What may go wrong, e.g. missing inputs. */
  warnings?: Array<string>;
  /** The errors, in one sentence. */
  error?: string;
  /**
   * Those of the `errors` that say nothing runs batches from here: the server starts none itself
   * (`QABOARD_TUNING_RUNNER`), or no agent of the project can run it.
   */
  runner_problems?: Array<string>;
  /** The batches that would run, aliases resolved. */
  batches?: Array<string>;
  /** Where each batch is defined, in the order `qa batch` reads the files (the last one wins). */
  definitions?: Array<{
    name?: string;
    files?: Array<string>;
    /**
     * `commit`: the commit's `inputs.batches`; `qaboard`: the project's shared and private batches; `sent`:
     * `batches_files`.
     */
    sources?: Array<"commit" | "qaboard" | "sent">;
  }>;
  /**
   * Whether the commit's artifacts are there (`ok`), and if not, whether QA-Board can ask the CI to recreate them
   * (`recreate`).
   */
  artifacts?: {
    ok?: boolean;
    problems?: Array<string>;
    /** The CI job `recreate_artifacts` names, if any. */
    recreate?: string | null;
    recreating?: boolean;
    /** How to set up `recreate_artifacts`. */
    recreate_docs?: string;
  };
};

export type Error = {
  /** What went wrong, for people. */
  error: string;
  /** A stable code for scripts, when there is one, e.g. `token_expired`. */
  reason?: string;
};

/** A file the upload plan said to send in parts, with what the plan gave for it. */
export type UploadInParts = {
  /** The file's path in the run's folder. */
  path: string;
  upload_id: string;
  size: number;
  part_size: number;
  /** Binds the upload to the run, the file and its size. */
  token: string;
};

export type UploadParts = Array<{
  /** From 1. Bytes `(number - 1) * part_size` to `number * part_size` of the file. */
  number?: number;
  /** PUT the part's bytes there, nothing of QA-Board's (no token). */
  url?: string;
  headers?: Record<string, string>;
}>;

/** How to show a metric, from the project's metrics file or the code that returns it. */
export type MetricDefinition = {
  label?: string;
  short_label?: string;
  /** null: QA-Board doesn't know which way is better. */
  smaller_is_better?: boolean | null;
  target?: number | null;
  /** A unit, e.g. ` ms`. */
  suffix?: string;
  /** Values are multiplied by it before they're shown. */
  scale?: number;
  /** Metrics shown together, levels separated by `/`, e.g. `Tests` or `Benchmarks/codec`. */
  group?: string;
  /** How changes are shown: in percent, or in the metric's unit. Default: relative. */
  change?: "relative" | "absolute";
  /** How a commit's value comes from its runs'. Default: average. */
  aggregation?: "sum" | "average" | "median" | "geomean";
  /** The key of the metric this one is a part of, e.g. `passed` of `tests`. */
  part_of?: string;
  /** The color of a part in stacked charts. */
  intent?: "success" | "warning" | "danger" | "none";
  [key: string]: any;
};

export type ProjectLifecycle = {
  id?: string;
  display_name?: string | null;
  namespace?: {
    path?: string;
    kind?: "user" | "org";
    /** Created by the upgrade for existing projects. */
    legacy?: boolean;
  } | null;
  created_at?: string | null;
  created_by?: string | null;
  created_via?: "api" | "ingest" | "webhook" | null;
  archived?: boolean;
  archived_at?: string | null;
  archived_by?: string | null;
  repositories?: Array<{
    git_host?: string | null;
    repo_path?: string;
    subdir?: string;
  }>;
  owners?: Array<Record<string, any>>;
};

export type CreateRefusal = {
  error?: string | null;
  /** project_create_denied, sign_in_required, token_project, invalid_project, exists */
  reason?: string | null;
  /** What to do, for people. */
  hint?: string | null;
  project?: string;
  namespace?: string | null;
  /** A project id you could create instead, e.g. in your own namespace. */
  suggestion?: string | null;
  /** Whom to ask (the namespace's owners, or admins). */
  ask?: Array<Record<string, any>>;
};

export type CommitProject = {
  /** The project's id. */
  project: string;
  /** The commit's full id. */
  commit: string;
  /** How many batches of this commit it has: 0 when they were deleted. */
  batches: number;
  /** When it last got a run of this commit. */
  latest_output_datetime: string | null;
};

export type ProjectSummary = {
  /**
   * The project's data: with `summary=true`, only `git` (name, description, web URL, avatar, default branch...) and
   * `qatools_config.project` (the `project` section of its *qaboard.yaml*).
   */
  data?: Record<string, any>;
  latest_output_datetime?: string | null;
  /** null for projects created before their first results. */
  latest_commit_datetime?: string | null;
  total_commits?: number;
  /** Only with archived=true, for archived projects. */
  archived?: boolean;
  /** When a batch from the web app or someone's terminal last got a run, in the last 90 days. */
  latest_human_activity?: string | null;
  /** Batches that got runs on each of the last 30 days (UTC), oldest first. */
  activity?: Array<number> | null;
  /** Users who viewed it in the last 90 days. */
  views_90d?: number;
  my_last_view?: string | null;
  /** Your latest batch or commit in the last 90 days. Only for signed-in users. */
  my_latest_activity?: string | null;
};

export type ProjectData = {
  /** The project's latest *qaboard.yaml*, as JSON. */
  qatools_config?: Record<string, any>;
  /** The project's metrics definitions. */
  qatools_metrics?: {
    available_metrics?: Record<string, MetricDefinition>;
    default_metric?: string;
    summary_metrics?: Array<string>;
    main_metrics?: Array<string>;
    [key: string]: any;
  };
  /** What the git host says about the repository. */
  git?: Record<string, any>;
  [key: string]: any;
};

export type Commit = {
  /** The full commit sha. */
  id: string;
  /** The branch, without `origin/`. Empty when the client didn't know it. */
  branch: string;
  message: string | null;
  committer_name: string | null;
  committer_avatar_url: string | null;
  authored_datetime: string | null;
  authored_date: string | null;
  latest_output_datetime: string | null;
  /** Whether the commit's artifacts were deleted. Its runs have their own `deleted`. */
  artifacts_deleted: boolean | null;
  /** The former name of `artifacts_deleted`. */
  deleted?: boolean | null;
  /**
   * What QA-Board and clients saved with the commit: its *qaboard.yaml* (`qatools_config`), metrics definitions
   * (`qatools_metrics`), who sent it (`submitted_by`), and any metadata clients add.
   */
  data: Record<string, any>;
  /** Where the commit's runs are saved, as a path on the server (`/s/...`). */
  outputs_url: string;
  /** Where the commit's artifacts (builds, configurations) are saved. */
  artifacts_url: string;
  /** The artifacts of the git repository, for sub-projects. */
  repo_artifacts_url: string;
  /** The commit's batches, by label. The CI batch's label is `default`. */
  batches: Record<string, Batch>;
  /**
   * In lists: the id of a commit of the list with the same *qaboard.yaml* and metrics definitions, that `data`
   * leaves out.
   */
  same_config_as?: string;
};

export type CommitWithRuns = Commit & {
  /** Whether the commit's artifacts are there, to run tests from the web app. */
  artifacts?: {
    ok?: boolean;
    problems?: Array<string>;
    [key: string]: any;
  };
};

/** A batch: runs started together with the same label, e.g. by the CI (`default`) or from the web app. */
export type Batch = {
  id: number;
  /**
   * What links and clients use to name it: random, unlike `id`. Null for rows from before public ids, until an
   * admin gives them one (the `public_ids` job). Endpoints take either.
   */
  public_id: string | null;
  /** The commit's sha. */
  commit_id: string;
  /** `default` for the CI batch, shown as **CI** in the web app. */
  label: string;
  created_date: string;
  /** Where it was started: `ci`, `webapp` or `local`. */
  origin: string | null;
  /** Who started it. */
  user_name: string | null;
  latest_output_datetime: string | null;
  /** The batch's settings and bookkeeping. */
  data: Record<string, any>;
  /** Where its runs are saved, as a path on the server (`/s/...`). */
  batch_dir_url: string;
  /** Runs that finished without failing. */
  valid_outputs: number;
  /** Runs that wait or run. */
  pending_outputs: number;
  running_outputs: number;
  failed_outputs: number;
  /** Among `valid_outputs`, the runs that miss their targets. */
  missed_outputs: number;
  /** Runs whose files were deleted. */
  deleted_outputs: number;
  /** With the `metrics` parameter: `<metric>_median`, `<metric>_average`, `<metric>_sum` and `<metric>_geomean`. */
  aggregated_metrics: Record<string, number>;
  /** Those of the `metrics` parameter that aren't in `aggregated_metrics`, because there are more than 20. */
  metrics_not_aggregated: Array<string>;
  /**
   * With `annotations=true`, in the lists of a project's commits: what its finished runs were scored against. Two
   * batches with the same `tests` and `versions`, and another `digest`, ran the same tests with other annotations.
   * Null when no run got any.
   */
  annotations_used?: {
    tests: string;
    digest: string;
    versions: string;
  } | null;
  /** The runs, by id. Only when runs are asked for. */
  outputs?: Record<string, Run>;
};

export type BatchWithCommit = Batch & ({
  project?: string;
  commit?: {
    id?: string;
    branch?: string;
    message?: string | null;
    committer_name?: string | null;
    authored_datetime?: string | null;
  };
  /** With `same_inputs_as`: it ran `shared` of the `total` inputs of that batch. */
  same_inputs?: {
    shared?: number;
    total?: number;
  };
  /**
   * With `metrics=default`: the project's `default_metric`, else its first main or summary metric, else the first
   * that QA-Board picks: with a target, then a direction.
   */
  default_metric?: string | null;
  /** With `metrics=default`: how to show it. */
  default_metric_info?: MetricDefinition | null;
});

/** A run's files, by path relative to its folder. */
export type RunFiles = Record<string, {
  /** Size in bytes. */
  st_size: number;
  /** Present when the run's files were hashed. */
  md5?: string;
}>;

/** A run of the code on an input with configurations (an *output* in the API). */
export type Run = {
  id: number;
  /**
   * What links and clients use to name the run: random, unlike `id`. `qa` chooses it for the runs it creates (`POST
   * /output/`). Null for runs from before public ids, until an admin gives them one (the `public_ids` job).
   * Endpoints take either.
   */
  public_id: string | null;
  /** `optim_iteration` for the evaluations of automated tunings, else usually empty. */
  output_type: string | null;
  /** The input's id: `/inputs/{input_id}`, its thumbnail. */
  test_input_id: number;
  /** The input's database, e.g. a dataset's folder. */
  test_input_database: string;
  /** The input's path, relative to its database. */
  test_input_path: string;
  /** The input's metadata, from the batch definition. */
  test_input_metadata: Record<string, any>;
  platform: string;
  /** The configurations (`qa --config`): strings and mappings. */
  configurations: Array<unknown>;
  /** The tuning parameters. */
  extra_parameters: Record<string, any>;
  /** The run's metrics, and those added by scripts. */
  metrics: Record<string, any>;
  /** The run waits or runs. */
  is_pending: boolean;
  is_running: boolean;
  is_failed: boolean;
  missed: Missed;
  /** The run's files were deleted. */
  deleted: boolean | null;
  /**
   * What else the server knows: e.g. who sent it (`submitted_by`), the parameters the run reported (`params`),
   * metrics added by scripts and who added them (`added_metrics`). When the run was done again, `attempt` is the
   * number of the attempt these results are from, and `previous_attempts` says how the earlier ones ended
   * (`attempt`, `status`: success, failed or unfinished, `started_at`, `finished_at`, `user`, their `metrics`, and
   * `in_place` when the run was done again in the same folder). `attempt_logs` lists the earlier attempts whose
   * logs are in the run's folder, as `log.attempt<N>.txt`. Failed runs can say why: `stopped` when the run was
   * killed politely (`stopped by SIGTERM after 3 min 5 s (Slurm job 1234)`), `failed_reason` when the server ended
   * it.
   */
  data: {
    /**
     * The annotations the run used: the one it's about first, then those its batch gave it, at most 100. Absent for
     * the others, and for older runs.
     */
    annotations?: Array<RunAnnotation>;
    /**
     * Of all the annotations it used: when two runs' digests (of the same version) differ, someone changed them in
     * between. Absent when its batch gave it none.
     */
    annotations_used?: {
      /** Of what the digest reads: only digests of the same version compare. */
      version: number;
      digest: string;
      count: number;
    };
    /**
     * The run is about a region of its input, and its code never read which: its results are the whole input's.
     * Absent otherwise.
     */
    region_not_read?: boolean;
    [key: string]: any;
  };
  created_date: string;
  queued_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  /** The run's folder, as a path on the server: download files from `<server><output_dir_url>/<file>`. */
  output_dir_url: string;
};

/**
 * Why the run misses its targets, null when it doesn't: the reasons it gave (`reason`), and the metrics with a
 * pass/fail target it doesn't reach (`metric`, `value`, `target`, `smaller_is_better`). It worked: a run that
 * failed (`is_failed`) is only failed, whatever this says. Set when its results arrive: changing a target later
 * doesn't change it. Null too for runs from before QA-Board saved it.
 */
export type Missed = Array<{
  reason?: string;
  metric?: string;
  value?: number;
  target?: number;
  smaller_is_better?: boolean;
}> | null;

export type AddedMetric = {
  value?: number | boolean | string | null;
  at?: string;
  /** The token's user: who added it. */
  user?: string;
  /** The token's name. */
  token?: string;
  script?: string;
  script_sha256?: string;
  qaboard_version?: string;
  note?: string;
  /** The value it replaced. */
  replaced?: unknown;
};

export type ComparedCommit = {
  /** The sha, `null` when no reference was found. */
  id?: string | null;
  branch?: string;
  message?: string;
  committer_name?: string;
  authored_datetime?: string | null;
  batch?: string;
  runs?: {
    total?: number;
    valid?: number;
    failed?: number;
    /** Among `valid`, the runs that miss their targets. */
    missed?: number;
    pending?: number;
    running?: number;
  };
  /**
   * The names of the metrics its runs have numbers for, whatever `metrics` asks for. Finished runs, and not those
   * that failed unless they count (`count_failed_runs`), nor those whose metric ended NaN (`not_finite`).
   */
  metrics?: Array<string>;
};

export type Comparison = {
  project?: string;
  /**
   * `complete`: the numbers are final. `running`: some runs aren't finished. `missing`: runs or the reference are
   * missing, `messages` says what.
   */
  status?: "complete" | "running" | "missing";
  /** Why the comparison is incomplete, and warnings. */
  messages?: Array<string>;
  commit?: ComparedCommit & {
    /** The runs of the batch that were done again. */
    reruns?: {
      /** How many runs were done again. */
      runs?: number;
      /** Those that succeeded after an attempt that failed. */
      after_failure?: number;
      /** Those that succeeded after an attempt that never said how it ended. */
      after_unfinished?: number;
    };
  };
  reference?: ComparedCommit & ({
    /** The reference you asked for, or the default. */
    requested?: string;
    type?: "milestone" | "commit" | "branch";
    /** The milestone's label. */
    milestone?: string | null;
    /**
     * The `gate:` section of the *qaboard.yaml* the reference's results were sent with, `{}` if it had none, `null`
     * if QA-Board doesn't have it. `qa gate` says when a commit loosens the rules.
     */
    gate?: Record<string, any> | null;
    /**
     * `project.reference_branch` in that *qaboard.yaml*. `null` if it sets none, if QA-Board doesn't have it
     * (`gate` is then `null` too), or if the reference is another project's commit.
     */
    reference_branch?: string | null;
    /** The repository's default branch, `null` if QA-Board doesn't know it. It applies without `reference_branch`. */
    default_branch?: string | null;
    /**
     * The reference branch QA-Board uses for the project, whatever the commit is compared with: a commit that
     * changes `project.reference_branch` can be compared with a branch that says the same. `null` if QA-Board
     * wasn't told.
     */
    project_reference_branch?: string | null;
  });
  /** The **Summary**'s numbers, by metric. */
  metrics?: Record<string, {
    label?: string;
    short_label?: string;
    suffix?: string;
    /**
     * Which way is better as the reference declares it, `null` if it doesn't. `qa gate` checks the project's rules
     * this way, whatever the commit declares.
     */
    reference_smaller_is_better?: boolean | null;
    /**
     * The `suffix` and `scale` the reference declares, `null` if it doesn't declare the metric. The project's
     * limits like `1 dB` are in this unit.
     */
    reference_unit?: {
      suffix?: string;
      scale?: number;
    } | null;
    scale?: number;
    /** null: QA-Board doesn't know which way is better. */
    smaller_is_better?: boolean | null;
    /** Nobody said which way is better: `smaller_is_better` is a guess from the metric's name, e.g. `rmse`. */
    direction_guessed?: boolean;
    target?: number | null;
    /**
     * How much the metric may change before it matters: `2%` of the reference's value, `0.1 dB` in the unit
     * QA-Board shows, or a number, a value like those runs return.
     */
    tolerance?: number | string | null;
    /** The change of the medians is within `tolerance`: neither better nor worse. The gate's limits don't use it. */
    within_tolerance?: boolean;
    /** absolute: its changes make sense in its unit, not in percent. */
    change?: "relative" | "absolute" | null;
    /** Whether the metric has a definition. */
    declared?: boolean;
    /** How many new runs have a value, and a reference run with one. */
    compared?: number;
    new?: MetricStats;
    ref?: MetricStats;
    /**
     * How the **Summary** makes one number (`value`) of the runs' values: as the metric's definition says, by
     * default the average.
     */
    aggregation?: "sum" | "average" | "median" | "geomean";
    /**
     * New median minus reference median, without the runs that can't be compared with their reference run
     * (`reference_mismatch.region`, `annotations_changed`). Null when none can.
     */
    delta?: number | null;
    /** `delta` divided by the reference median's absolute value. */
    delta_relative?: number | null;
  }>;
  /** The pass/fail targets of the reference that the commit changes, among the metrics its runs return. */
  target_changes?: Array<{
    metric?: string;
    label?: string;
    suffix?: string;
    scale?: number;
    reference?: {
      target?: number;
      smaller_is_better?: boolean;
    };
    /** `null` when its runs can't miss a target for this metric anymore. */
    commit?: {
      target?: number;
      smaller_is_better?: boolean;
    } | null;
  }>;
  /** The **Metrics diff**'s rows, one per run of the commit. */
  tests?: Array<{
    /** The run's id. */
    id?: number;
    /** The reference run it's compared with. */
    reference_id?: number | null;
    /**
     * `null` when the reference run is the same test. Otherwise what differs (`test_input_path`, `configurations`,
     * `platform`, `extra_parameters`), with the reference run's value. For runs about a region of their input,
     * `region` is the reference run's when the annotation was redrawn since: a run about a region is compared with
     * the same annotation's, else with the same region's, never with another area's.
     */
    reference_mismatch?: Record<string, any> | null;
    /**
     * The run and its reference run didn't get the same annotations: their numbers aren't compared (`delta` is
     * null), and `metrics` leaves the pair out. Absent when they got the same, or both none. Usually someone
     * changed them between the two: `added`, `removed` and `changed` count how, and are absent when there are too
     * many to compare.
     */
    annotations_changed?: {
      /** `true` when their batches ask for other sets, dates or labels: running the reference again changes nothing. */
      asked?: boolean;
      /** Only this one got annotations. */
      only?: "run" | "reference";
      added?: number;
      removed?: number;
      changed?: number;
    };
    test_input_path?: string;
    test_input_database?: string;
    label?: string | null;
    /**
     * For runs about a region of their input: what to call it, its annotation's labels, else its time
     * (`0:12.4–0:15`), size and position. Absent for whole inputs.
     */
    area?: string;
    platform?: string;
    configurations?: Array<unknown>;
    extra_parameters?: Record<string, any>;
    is_failed?: boolean;
    /** `null` without a reference run. */
    reference_is_failed?: boolean | null;
    /** Why the run misses its targets, `null` when it doesn't: see `missed` in the schema `Run`. */
    missed?: Array<Record<string, any>> | null;
    /** The same for its reference run. */
    reference_missed?: Array<Record<string, any>> | null;
    /**
     * The pass/fail targets the reference declares that the run misses, whatever the commit's own are. `qa gate`
     * counts them for the project's limit on missed targets.
     */
    missed_by_reference?: Array<Record<string, any>> | null;
    /**
     * The metrics with a pass/fail target that the reference run returns and this run doesn't: it can't miss them.
     * Only there when there are some.
     */
    targets_not_returned?: Array<string>;
    /** The `batch` of the reference run. Only there when it isn't the run's. */
    reference_batch?: string | null;
    /**
     * The batch of *qaboard.yaml* the run comes from (`qa batch <name>`), `null` if it doesn't say. `qa gate` uses
     * it for the rules on some batches and `expect_batches`.
     */
    batch?: string | null;
    /** Only for runs that were done again. */
    attempts?: {
      /** The attempt these results are from. */
      attempt?: number;
      /** How the earlier attempts ended, the oldest first. */
      previous?: Array<"success" | "failed" | "unfinished" | "unknown">;
      /** Whether the run was done again in the same folder. */
      in_place?: boolean;
    };
    metrics?: Record<string, {
      new?: number;
      ref?: number | null;
      /** Null when the two runs can't be compared: see `annotations_changed` and `reference_mismatch.region`. */
      delta?: number | null;
      delta_relative?: number | null;
      /** Only for metrics with a `tolerance`. */
      within_tolerance?: boolean;
    }>;
    /**
     * Only when there are some: the metrics the reference run has a number for and this run doesn't, with the
     * reference's value. The run didn't return them, or returned `null`, NaN, infinity or a text, or their series
     * ended NaN or infinite (`not_finite`). In failed runs too.
     */
    lost_metrics?: Record<string, number>;
    /**
     * Only when there are some: the metrics whose series ended NaN or infinite, e.g. a training that diverged, and
     * since which step. In `metrics`, they have their last finite value, that isn't the run's result.
     */
    not_finite?: Record<string, number>;
    /** The same for its reference run. */
    reference_not_finite?: Record<string, number>;
    /**
     * With `bit_accuracy=true`: whether the files are the same, `null` if they can't be compared. Files that only
     * one run has don't count, unless none of the reference's is left.
     */
    bit_accurate?: boolean | null;
    /** Only when there are some: the checked files that the reference run has and this run doesn't, at most 20. */
    bit_accuracy_missing?: Array<string>;
    /** Only when there are some: the checked files that only this run has, at most 20. */
    bit_accuracy_added?: Array<string>;
    /** The files that differ. */
    bit_accuracy_mismatch?: Array<string>;
    /**
     * The files that can't be compared: a run's manifest has no hash for them, e.g. because it was killed, or the
     * reference's manifest lists no file.
     */
    bit_accuracy_unknown?: Array<string>;
  }>;
  /**
   * The tests of the reference that didn't run: its finished runs that worked, that no run of the commit is
   * compared with, and that aren't the same test (input, configurations, tuning parameters, platform) as one that
   * is or as a run of the commit, even failed or pending. Its other seeds or reruns of a test aren't there. Sorted
   * by `id`. Older servers don't have it.
   */
  reference_only?: Array<{
    /** The reference run's id. */
    id?: number;
    public_id?: string | null;
    test_input_path?: string;
    test_input_database?: string;
    label?: string | null;
    platform?: string;
    configurations?: Array<unknown>;
    extra_parameters?: Record<string, any>;
    /** The batch of *qaboard.yaml* it comes from. */
    batch?: string | null;
    /** Its metrics that are numbers, among those asked with `metrics`. */
    metrics?: Record<string, number>;
  }>;
  /**
   * With `bit_accuracy=true`: how many runs were checked, mismatched, or couldn't be checked (`unavailable`: a run
   * has no manifest, or it lists files without their hash, or the reference's lists no file).
   */
  bit_accuracy?: {
    checked?: number;
    mismatched?: number;
    unavailable?: number;
    /** How many runs don't have some files of their reference run. */
    missing_files?: number;
    /** How many runs have files that their reference run doesn't. */
    added_files?: number;
  } | null;
  /** Whether failed runs are in the numbers of `metrics`. */
  count_failed_runs?: boolean;
  /**
   * The gate settings the project's owners set in the web app (**Admin → Quality**), `null` if they set none:
   * `rules` in *qaboard.yaml*'s format, `max_failed_runs`, `max_missed_runs` and `max_missing_tests` (only when
   * set), `require_bit_accuracy`, and `on_looser_rules` (`warn` or `fail`). `qa gate` checks them on top of the
   * commit's own rules.
   */
  project_gate?: Record<string, any> | null;
};

export type MetricStats = {
  /**
   * What the **Summary** shows: the metric's `aggregation`, input by input: over the new runs that have a value on
   * both sides, each against its reference run (all the new runs when none has; totals: all the runs, each once).
   * null for the geometric mean of values that aren't all above 0.
   */
  value?: number | null;
  median?: number | null;
  /**
   * Runs with a number for this metric: what `median` is over. `value` only counts those that can be compared: see
   * `compared`.
   */
  count?: number;
  /** Share of runs that meet the target (0 to 1). */
  pass_rate?: number | null;
};

export type Milestone = {
  id?: number;
  /**
   * Random, unlike `id`. Null for rows from before public ids, until an admin gives them one (the `public_ids`
   * job). Endpoints take either.
   */
  public_id?: string | null;
  /**
   * Its number in the project, what links (`/<project>/milestone/<number>-<slug>`) and `#<number>` references use:
   * `GET /milestones/<number>?project=<project>`. Older milestones' number is their `id`. Null for milestones an
   * older server saved, until the next one saved in the project.
   */
  number?: number | null;
  project?: string;
  label?: string;
  group?: string;
  notes?: string;
  shared?: boolean;
  /** The commit's sha. */
  commit?: string;
  /** The commit's project, when it's another project's. */
  commit_project?: string | null;
  batch?: string;
  /** The runs' filter, as in the web app's filter box. */
  filter?: string;
  branch?: string | null;
  committer_name?: string | null;
  message?: string | null;
  /** What its runs used (datasets, batches, platforms). */
  runs?: Record<string, any> | null;
  owner?: {
    user_name?: string;
    full_name?: string | null;
  } | null;
  is_mine?: boolean;
  can_edit?: boolean;
  is_favorite?: boolean;
  slug?: string;
  created_at?: string | null;
  updated_at?: string | null;
};

/** A key of the inputs' `data.metadata`, and its values. */
export type MetadataFacet = {
  key?: string;
  /** How many inputs have it. */
  count?: number;
  /** How many values it has (values over 200 characters aren't counted). */
  distinct?: number;
  /**
   * The JSON type of all its values, `mixed` when they have several. Text that reads as a number (`"800"`,
   * `"1e-3"`) counts as a number, and ranges filter it as one.
   */
  type?: "number" | "string" | "boolean" | "mixed";
  /** Numbers only: some are written as text (`"800"`). */
  numbers_as_text?: boolean;
  /** The 20 most common, as text. */
  values?: Array<{
    value?: string;
    count?: number;
  }>;
  /** Numbers only: the smallest. */
  min?: number;
  /** Numbers only: the largest. */
  max?: number;
  /** Numbers only: all are integers. */
  integers?: boolean;
  /**
   * Numbers only: how many inputs have a value in each bin, from `min` to `max`. 20 bins, `[start, end)` (the last
   * one includes `max`); integers that span fewer than 20 have one bin per integer, `[n, n + 1)`.
   */
  histogram?: Array<{
    start?: number;
    end?: number;
    count?: number;
  }>;
  /**
   * Positive numbers whose max is at least 10 times their min (iso, exposures): the same as `histogram`, with 20
   * bins evenly spaced in log(value), from `min` to `max`.
   */
  log_histogram?: Array<{
    start?: number;
    end?: number;
    count?: number;
  }>;
};

export type DateFacet = {
  /** How many inputs have the date. */
  count?: number;
  /** How many don't. */
  unknown?: number;
  /**
   * Of `recorded` only: how many of `count` don't say when they were recorded, and have their file's date (`file`)
   * or their first run's (`run`).
   */
  estimated?: {
    file?: number;
    run?: number;
  };
  /** The days with inputs, in order: `["2025-03-12", 14]`. */
  days?: Array<Array<string | number>>;
};

/** An input runs used. Inputs are global, a database and a path in it. */
export type Input = {
  id?: number;
  /**
   * What links and clients use to name it: random, unlike `id`. Null for rows from before public ids, until an
   * admin gives them one (the `public_ids` job). Endpoints take either.
   */
  public_id?: string | null;
  database?: string;
  /** Relative to the database. */
  path?: string;
  /** The path's last part, e.g. `street.raw`. */
  name?: string;
  /** The path's folder, e.g. `night` (`""` at the database's root). */
  folder?: string;
  /** The database and the path joined, e.g. `/data/night/street.raw`: what the web app shows and copies. */
  full_path?: string;
  /** What runs said about it, e.g. `metadata`. */
  data?: Record<string, any>;
  /** How many runs of the project (and its subprojects) used it, deleted ones included. */
  runs?: number;
  first_run_at?: string | null;
  last_run_at?: string | null;
  /** `/api/v1/inputs/<id>/thumbnail?project=<the project asked about>`: add `&size=`. */
  thumbnail_url?: string;
  /**
   * When it was recorded, from its metadata or the image's EXIF: the time the clock showed there, without a time
   * zone, e.g. `2025-03-12T14:03:00`. `null`: unknown, or not read yet (a background job reads the dates).
   */
  recorded_at?: string | null;
  /**
   * When its file was created, or modified if that's earlier (a copy starts a new creation date). Stands for
   * `recorded_at` when it's `null`.
   */
  file_created_at?: string | null;
  /** When its file was last modified. `null`: the server doesn't read the file, or hasn't yet. */
  file_modified_at?: string | null;
  /**
   * The account that owns its file, or its folder: `alice`. `null`: the server doesn't know the account's name (it
   * tries again daily), the server doesn't read the file, or hasn't yet, or it's in a bucket.
   */
  file_owner?: string | null;
  /** When the server found its file missing (its folder reachable). `null`: found, or not checked. */
  file_missing_since?: string | null;
  /** The file under `/s/`, like runs' `output_dir_url`. `null` when the database isn't an absolute path. */
  url?: string | null;
  /**
   * The size of its image as shown (EXIF orientation, or a video's rotation, applied), when the server knows it:
   * recorded when it decodes the input (thumbnails) or reads its header. Boxes and regions are in these pixels.
   */
  image_width?: number | null;
  image_height?: number | null;
  /** On the Inputs page and collections' pages: how many annotations (boxes) it has in the sets shown. */
  annotations?: number;
  /** In a collection's inputs: the region of the input the member is about (a crop), absent for a whole input. */
  region?: Region;
};

/**
 * Who sees the set: `everyone` who can open the input, from any project; `project`, only from its project and those
 * under it; `personal`, only its creator.
 */
export type AnnotationSetVisibility = "everyone" | "project" | "personal";

/** Who edits its annotations: its `creator`, or `everyone` who sees it. Always `creator` for personal sets. */
export type AnnotationSetEditors = "creator" | "everyone";

/**
 * A set of annotations of inputs. Shared like the inputs: seen from every project, by who can open the input,
 * unless it's restricted to a project or personal. Its creator edits it, and says whether everyone who sees it
 * does.
 */
export type AnnotationSet = {
  id?: number;
  /** What links and clients use to name it. Endpoints take either. */
  public_id?: string | null;
  /** The project it's restricted to: seen from it and its subprojects. Null: seen from every project. */
  project?: string | null;
  name?: string;
  visibility?: AnnotationSetVisibility;
  editors?: AnnotationSetEditors;
  /** You created it. */
  mine?: boolean;
  description?: string;
  color?: AnnotationColor;
  /** Which of the web app's colors it has when `color` is null. */
  color_index?: number;
  created_by?: UserRef;
  created_at?: string;
  updated_at?: string;
  archived?: boolean;
  archived_at?: string | null;
  /** You add, change and delete its annotations. */
  can_edit?: boolean;
  /**
   * You rename, describe, color and archive it, say who sees it and who edits its annotations: you created it, or
   * you're a server admin.
   */
  can_share?: boolean;
  /** It's restricted to an ancestor of the project you look from. */
  inherited?: boolean;
  /**
   * Its annotations: on the input, with an input's annotations; on the project's inputs, in lists with `counts=1`.
   * Else not there.
   */
  count?: number;
  /** With `counts=1`: how many of the project's inputs it has annotations on. */
  inputs?: number;
  /** With `counts=1`: its annotations on inputs the project doesn't have. */
  elsewhere?: number;
  /** With `counts=1`: the last change of its annotations. */
  changed_at?: string | null;
};

/**
 * Something said about an input, in a set: for now a `region`, with labels, a description, a color and attributes.
 * With `api.hide_integer_ids`, the `*_id` fields are the public ids, like the sets' and inputs' `id`.
 */
export type Annotation = {
  id?: number;
  public_id?: string | null;
  /** Its set's id. */
  set_id?: number;
  set_public_id?: string | null;
  /** The input's id. */
  input_id?: number;
  input_public_id?: string | null;
  /**
   * Null for the whole input; else a box, in the input's pixels, with the input's size when it was drawn, or some
   * time of a sound or a video.
   */
  region?: null | AnnotationRegion;
  labels?: AnnotationLabels;
  description?: AnnotationDescription;
  color?: AnnotationColor;
  attributes?: AnnotationAttributes;
  /** `manual`, `script`, `import` or `model:<name>`. */
  method?: string;
  /** The run that made it. */
  output_id?: number | null;
  output_public_id?: string | null;
  created_by?: UserRef;
  created_at?: string;
  updated_by?: UserRef;
  updated_at?: string;
  deleted_at?: string | null;
  /** +1 per change: send it with edits. */
  version?: number;
  /** What the file or tool it was imported from calls it (`POST /annotations/import`). Null when it wasn't imported. */
  external_id?: string | null;
  can_edit?: boolean;
};

/**
 * What part of the input: a box, or some time of a sound or a video. Skip those whose `type` you don't know: others
 * may come.
 */
export type AnnotationRegion = BoxRegion | IntervalRegion;

/**
 * A box in the input's pixels, as the image or the video is shown (EXIF orientation, or rotation, applied), kept to
 * 1/100th of a pixel. On a video, it's about all of it.
 */
export type BoxRegion = {
  /** What the region is: always in answers. */
  type?: "bbox";
  x: number;
  y: number;
  w: number;
  h: number;
  /** The input's size it's in: to scale it on images of other sizes. */
  image_width?: number;
  image_height?: number;
};

/**
 * Some time of a sound or a video, `start` < `end`. On videos it can have a box, like a `bbox`: `x`, `y`, `w` and
 * `h`, or none of them for the whole picture. The box doesn't follow what moves.
 */
export type IntervalRegion = {
  type: "interval";
  /** In seconds from the start of the file, kept to the microsecond. */
  start: number;
  /** In seconds, excluded: one frame of a video ends when the next one starts. */
  end: number;
  x?: number;
  y?: number;
  w?: number;
  h?: number;
  /** With a box: the size of the video it's in. */
  image_width?: number;
  image_height?: number;
};

/**
 * An annotation a run used, as the run got it (as it was when the collection the run comes from was saved, when
 * it's from one): it may have been moved or relabeled since. Its current state: `GET
 * /inputs/{input_id}/annotations`.
 */
export type RunAnnotation = {
  /** The annotation's public id. */
  id: string | number;
  /** The name of its set, e.g. `review/flare`. Absent when the collection didn't keep it. */
  set?: string;
  /** The set's project, if it has one. */
  project?: string;
  /** Its labels. Their order means nothing. */
  labels?: Array<string>;
  /** Its description, if it had one. */
  description?: string;
  /** Its color, else its set's, if either had one. */
  color?: string;
  /** What a tool or a script said besides. When it's long, only its `digest`: the run got it all. */
  attributes?: Record<string, any>;
  /** The annotation's version. */
  version?: number;
  region?: AnnotationRegion;
};

/** Its labels, in any order: `[car, occluded]`. Trimmed, without duplicates. Empty for a region without labels. */
export type AnnotationLabels = Array<string>;

/** Why it's there and what to look at, with line breaks. Viewers show it when people point at the region. */
export type AnnotationDescription = string;

/**
 * `#e5484d`, `#e54`, or the name of a color in CSS. Null: a box's set's color, or an automatic one for a set, the
 * same everywhere.
 */
export type AnnotationColor = string | null;

/**
 * What a tool or a script says besides, e.g. `{occluded: true, score: 0.9}`: any JSON, 10,000 characters at most.
 * The web app keeps them.
 */
export type AnnotationAttributes = Record<string, any> | null;

export type AnnotationChange = {
  /** The annotation's version after the change. */
  version?: number;
  action?: "create" | "update" | "delete" | "restore";
  changed_by?: UserRef;
  changed_at?: string;
  /** `region, labels, description, color, attributes, method` before (null for create). */
  before?: Record<string, any> | null;
  /** The same, after. */
  after?: Record<string, any>;
};

/**
 * A region of an input: a box in its pixels as shown (EXIF orientation applied), or some time of it. When the
 * server knows the input's size, a box of another size is refused (`image_size_mismatch`), one without a size gets
 * the input's.
 */
export type Region = AnnotationRegion & ({
  /**
   * The annotation it came from, as it was when this version of the collection was saved. Send its `id` only: the
   * server adds the rest.
   */
  annotation?: {
    /** Its integer or public id (stored as its public id): one you see from the project, on this input. */
    id: number | string;
    /** Its labels. Their order means nothing. */
    labels?: Array<string>;
    /** Its description, if it had one. */
    description?: string;
    /** Its color, else its set's, if either had one. */
    color?: string;
    /** What a tool or a script said besides, if anything. */
    attributes?: Record<string, any>;
    /** The name of its set. */
    set?: string;
    /** The set's project, if it has one. */
    project?: string;
    /** The version of the annotation (`Annotation.version`). */
    version?: number;
  };
});

export type Member = {
  /** The input's integer or public id. */
  input: number | string;
  region: Region;
};

export type InputRun = {
  id?: number;
  /** The run's project, the project asked or a subproject. */
  project?: string;
  batch?: string;
  commit?: string;
  branch?: string | null;
  user?: string | null;
  /** `ci`, `local`, `webapp`... */
  origin?: string | null;
  platform?: string | null;
  configurations?: Array<unknown>;
  created_date?: string | null;
  deleted?: boolean;
  is_failed?: boolean;
  missed?: Missed;
  is_pending?: boolean;
  is_running?: boolean;
  output_dir_url?: string | null;
  /**
   * The input is in the repository (a relative database) and the run's commit doesn't have it as it is: the run
   * can't be reproduced from its commit. `null` otherwise.
   */
  input_git?: "outside" | "ignored" | "untracked" | "modified" | null;
};

export type UserRef = {
  id?: number;
  /** What links name the user by: random, unlike `id`. */
  public_id?: string | null;
  user_name?: string | null;
  full_name?: string | null;
} | null;

/** A named, versioned list of inputs of a project. Its subprojects see it too. */
export type Collection = {
  id?: number;
  /**
   * What links and clients use to name it: random, unlike `id`. Null for rows from before public ids, until an
   * admin gives them one (the `public_ids` job). Endpoints take either.
   */
  public_id?: string | null;
  project?: string;
  /** `/` nests groups, e.g. `night/hard-cases`. */
  name?: string;
  description?: string;
  created_by?: UserRef;
  /** Who saved the latest version. */
  updated_by?: UserRef;
  created_at?: string;
  updated_at?: string;
  archived?: boolean;
  archived_at?: string | null;
  latest_version?: number;
  /** How many members the latest version has: inputs, and regions of inputs. */
  size?: number;
  /**
   * How many of them are regions of inputs. In the project's list only (`GET /collections`), like the next one;
   * absent when the collections are too big to count them quickly.
   */
  regions?: number;
  /** How many inputs these regions are of. */
  region_inputs?: number;
  /** In your favorites. */
  favorite?: boolean;
  /** The groups it's pinned for. `id` null is everyone on the project. */
  pinned_for?: Array<PinnedFor>;
  /** Pinned for everyone or for one of your groups. */
  pinned?: boolean;
  /** You can save versions, rename and archive it. */
  can_edit?: boolean;
  /** Seen by everyone on the project. `false`: personal, only its creator sees it. */
  shared?: boolean;
  /** You created it. */
  mine?: boolean;
  /** You own its project: you can pin it for everyone. With `can_edit`, you can pin it for your groups. */
  can_pin_everyone?: boolean;
  /** How the project asked about names it: `name`, or `project:name` when it's an ancestor's. */
  ref?: string;
  /** It's an ancestor's collection. */
  inherited?: boolean;
};

export type PinnedFor = {
  id?: number | null;
  name?: string | null;
};

/** Versions never change once saved. */
export type CollectionVersion = {
  version?: number;
  created_by?: UserRef;
  created_at?: string;
  notes?: string;
  /** How many members it has: inputs, and regions of inputs. */
  size?: number;
  /**
   * How many of them are regions of inputs. In a collection's own page only (`GET /collections/{collection_id}`),
   * like the next ones; absent from old versions of big collections.
   */
  regions?: number;
  /** How many inputs these regions are of. */
  region_inputs?: number;
  /**
   * How many members it has that the version before hadn't (a moved region is one added, one removed). Null for the
   * first one.
   */
  added?: number | null;
  /** How many it hasn't that the version before had. */
  removed?: number | null;
  /** How many regions are at the same place with other labels or another description. */
  changed?: number | null;
};

export type Pin = {
  /** A group's id, `null` for everyone. */
  group?: number | null;
};

export type Me = {
  is_authenticated: boolean;
  is_anonymous?: boolean;
  user_id?: number;
  user_name?: string;
  full_name?: string | null;
  email?: string | null;
  login_type?: string | null;
  /** `human`, or `service` for service accounts. */
  kind?: string;
  status?: string;
  is_admin?: boolean;
  /**
   * Your picture, from your sign-in method, served by QA-Board to signed-in users
   * (`/api/v1/users/<id>/picture?v=…`). `null` when it has none.
   */
  avatar_url?: string | null;
  /** What your sign-in method says about you, updated at each sign-in. */
  profile?: {
    title?: string;
    department?: string;
    organization?: string;
    /** The sign-in method these fields come from. */
    source?: string;
    updated_at?: string;
    /** The sign-in method the picture comes from. */
    picture_source?: string;
    picture_updated_at?: string;
  };
  /** The token you sent, if any. */
  token?: {
    id?: number;
    name?: string;
    /** The token's first characters, to recognize it. */
    prefix?: string;
    /**
     * `personal`, `cli` (`qa auth login`), `service`, `ci`, `batch`, `oauth` (an app the user allowed, e.g. an MCP
     * client), `legacy`.
     */
    kind?: string;
    scopes?: Array<"read" | "ingest" | "act" | "admin">;
    /** The projects it's restricted to, empty: all. */
    projects?: Array<string>;
    expires_at?: string | null;
    idle_expiry_days?: number | null;
    /** Before this request. */
    last_used_at?: string | null;
  };
  reason?: string;
  error?: string;
};

/** A user, as admins see them. */
export type AdminUser = {
  id?: number;
  user_name?: string;
  full_name?: string | null;
  email?: string | null;
  /** `service`: a service account, that only uses tokens. */
  kind?: "human" | "service";
  /** `pending`: waits for an admin. `disabled`: can't sign in, their tokens stop working. */
  status?: "active" | "pending" | "disabled";
  /** An admin, from their account or from `$QABOARD_ADMINS`. */
  is_admin?: boolean;
  /** An admin because of `$QABOARD_ADMINS`: can't be removed here. */
  is_admin_from_env?: boolean;
  /** How they signed in first, e.g. `LOCAL`, `LDAP`, `SAML`. */
  login_type?: string | null;
  created_date?: string | null;
  last_login_at?: string | null;
  /** How many of their tokens work now. */
  active_tokens?: number | null;
  avatar_url?: string | null;
  /** The sign-in methods (provider ids) they unlinked. `allow_sign_in` allows one again. */
  unlinked_sign_in?: Array<string>;
};

/** An access token. Its secret is never shown again. */
export type AdminToken = {
  id?: number;
  name?: string;
  /**
   * `cli`: created by `qa auth login`; `service`: a service account's; `legacy`: created before scopes; `oauth`: an
   * app's (OAuth); `batch`: a batch's that QA-Board started; `images`: to view images in `qa mcp`.
   */
  kind?: "personal" | "cli" | "service" | "legacy" | "oauth" | "batch" | "images";
  /** The secret's first characters, to recognize it, e.g. `qab_pat_Xk3f`. */
  prefix?: string;
  scopes?: Array<"read" | "ingest" | "act" | "admin">;
  /** The projects it can access. Empty: all those of its user. */
  projects?: Array<string>;
  created_at?: string | null;
  expires_at?: string | null;
  /** It stops working when unused for this many days. */
  idle_expiry_days?: number | null;
  last_used_at?: string | null;
  last_used_ip?: string | null;
  revoked_at?: string | null;
  status?: "active" | "expired" | "idle_expired" | "revoked";
  legacy?: boolean;
  /** What QA-Board knows about it, e.g. the batch of a `batch` token. */
  data?: Record<string, any>;
  /** Whose it is. Only in the admin endpoints that list tokens of several users. */
  user?: UserRef;
};

export type AuditEvent = {
  id?: number;
  created_at?: string;
  /** `token`: a user's token; `system`: e.g. the `qaboard-admin` CLI or a background job. */
  actor_kind?: "user" | "token" | "system" | "anonymous";
  actor_user_id?: number | null;
  actor_token_id?: number | null;
  /** The user's name then, or the system's label. */
  actor_label?: string | null;
  /** Not in a project's audit log. */
  ip?: string | null;
  /** Not in a project's audit log. */
  user_agent?: string | null;
  /** `<category>.<verb>`: labels in `GET /audit/actions`. */
  action?: string;
  target_type?: string | null;
  target_id?: string | null;
  target_label?: string | null;
  project_id?: string | null;
  /** What changed: `{"<field>": {"from": ..., "to": ...}}`. */
  changes?: Record<string, any>;
  /** Details that depend on the action. */
  meta?: Record<string, any>;
};

export type AuditEvents = {
  events?: Array<AuditEvent>;
  /** Send it as `before_id` for the next page. `null`: no more events. */
  next_before_id?: number | null;
};

/** A pending user waiting for an admin (`instance`), or a user asking for a role on a project (`project`). */
export type AccessRequest = {
  id?: number;
  kind?: "instance" | "project";
  /** What the user wrote. */
  message?: string;
  status?: "pending" | "approved" | "denied";
  created_at?: string;
  decided_at?: string | null;
  /** `project` requests: the project, an id or a prefix. */
  project?: string | null;
  /** `project` requests: the role asked. */
  role?: "viewer" | "developer" | "owner" | null;
  user?: {
    id?: number;
    user_name?: string;
    full_name?: string | null;
    email?: string | null;
    avatar_url?: string | null;
  } | null;
};

export type ChecklistItem = {
  id?: string;
  ok?: boolean;
  /** `info` when it's ok. */
  severity?: "info" | "warning" | "danger";
  title?: string;
  /** What to do when it's not ok, else what to know, if anything. */
  detail?: string | null;
};

export type Group = {
  id?: number;
  name?: string;
  description?: string;
  created_at?: string;
  member_count?: number;
  rule_count?: number;
};

export type GroupDetail = Group & ({
  members?: Array<{
    user?: {
      id?: number;
      user_name?: string;
      full_name?: string | null;
      email?: string | null;
      avatar_url?: string | null;
    } | null;
    /** `manual`: added by an admin. `rule`: a rule matched at sign-in, checked again at each one. */
    source?: "manual" | "rule";
    added_at?: string;
  }>;
  rules?: Array<GroupRule>;
});

/** Users join the group when they sign in with a claim among `values`. */
export type GroupRule = {
  id?: number;
  /** The sign-in method. `null`: any. */
  provider_id?: string | null;
  /** An OpenID Connect claim, an LDAP or SAML attribute, or `email_domain`. */
  claim?: string;
  values?: Array<string>;
  created_at?: string;
};

/**
 * The background job that updates everyone's groups (kind `sync_groups`), as in **Admin → Storage → Jobs**. `null`
 * when one is already queued.
 */
export type GroupSyncJob = {
  id?: number;
  kind?: "sync_groups";
  status?: string;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  error?: string | null;
} | null;

export type RoleGrant = {
  id?: number;
  /** Who has the role, a user or a group. */
  subject?: {
    type?: "user" | "group";
    id?: number;
    /** The user or group name, `#<id>` if it was deleted. */
    name?: string;
    /** Users only. */
    full_name?: string | null;
    /** Users only. */
    kind?: "human" | "service" | null;
    /** Users only. */
    avatar_url?: string | null;
  };
  role?: "viewer" | "developer" | "owner";
  /** `instance`: all projects. */
  resource_type?: "instance" | "project";
  /** The project, an id or a prefix. `null` for all projects. */
  resource_id?: string | null;
  inherited?: boolean;
  /** `manual`, `request` (an approved access request), `import:yaml`. */
  source?: string;
  expires_at?: string | null;
  expired?: boolean;
  /** The admin or owner who granted it, as `subject`. */
  granted_by?: Record<string, any> | null;
  granted_at?: string;
};

export type UsagePeriod = {
  since?: string;
  until?: string;
};

export type UsageCounts = {
  /** People with events, signed in or named by `qa`. */
  users?: number;
  web_users?: number;
  cli_users?: number;
  /** Names `qa` sent without a token. */
  unverified_cli_users?: number;
  /** People whose first event ever is in the period. */
  new_users?: number;
  commits_viewed?: number;
  comparisons?: number;
  outputs_opened?: number;
  image_viewer_uses?: number;
  /** From the web app and the CLI. */
  batches_started?: number;
  batches_started_by_kind?: {
    tuning?: number;
    automated_tuning?: number;
    run_tests?: number;
    redo?: number;
    cli?: number;
  };
  cli_commands?: number;
  exports?: number;
  milestones?: number;
  events?: number;
  /** Runs of batches from the CI. */
  ci_runs?: number;
};

export type UsageSummary = UsagePeriod & ({
  project?: string | null;
  counts?: UsageCounts;
  /** The same counts for the period of the same length just before, for trends. */
  previous_counts?: UsageCounts;
});

export type UsageUser = {
  /** `null`: a name `qa` sent, without an account. */
  user_id?: number | null;
  user_name?: string | null;
  full_name?: string | null;
  /** `false`: some events came from `qa` without a token. */
  verified?: boolean;
  active_days?: number;
  web_events?: number;
  cli_commands?: number;
  commits_viewed?: number;
  batches_started?: number;
  events?: number;
  last_seen_at?: string | null;
  /** Their 3 most used projects. */
  projects?: Array<string>;
};

export type UsageGroup = {
  group_id?: number;
  name?: string;
  members?: number;
  active_members?: number;
  /** Days with events, summed over the members. */
  active_days?: number;
  commits_viewed?: number;
  batches_started?: number;
  cli_commands?: number;
  events?: number;
};

export type UsageProject = {
  project_id?: string;
  /** The project's first path segment. */
  product?: string;
  /**
   * `new`: its first event ever is in the period; `active`: people used it; `ci_only`: CI runs, nobody looked;
   * `quiet`: nothing now, some activity in the period before.
   */
  status?: "new" | "active" | "ci_only" | "quiet";
  /** Who looked at its pages, people or anonymous browsers. */
  people?: number;
  commits_viewed?: number;
  outputs_opened?: number;
  batches_started?: number;
  cli_commands?: number;
  ci_runs?: number;
  events?: number;
};

export type UserUsage = UsagePeriod & ({
  user_id?: number;
  /** Events in the period. */
  total?: number;
  /** Sent by `qa` without a token, as this user's name: anyone could have. */
  unverified?: number;
  active_days?: number;
  /** Their first event ever. */
  first_seen_at?: string | null;
  last_seen_at?: string | null;
  by_event?: Array<{
    event?: string;
    count?: number;
  }>;
  /** At most 50, most used first. */
  by_project?: Array<{
    project_id?: string;
    count?: number;
  }>;
});

export type SetupRefusal = Error & {
  /** The field to fix. */
  field?: string;
};

export type SettingsAnswer = {
  settings?: Array<Setting>;
  groups?: Array<SettingGroup>;
  /** The variables that only come from the server's environment, read-only here. */
  server?: Array<ServerVariable>;
  encryption?: EncryptionStatus;
};

/** A setting, with its value and where it comes from. Secrets are masked. */
export type Setting = {
  key?: string;
  kind?: "setting";
  label?: string;
  /** A `SettingGroup`'s id. */
  group?: string;
  /** The value QA-Board uses. Secrets: `••••••••`, or `https://host/…` for URLs. */
  value?: unknown;
  /** The value isn't null, empty, or an empty list. */
  is_set?: boolean;
  /** The default value. */
  default?: unknown;
  /** Explains a default that depends on something else. */
  default_text?: string | null;
  /** Encrypted in the database, never shown again. */
  secret?: boolean;
  /** Where `value` comes from: the environment wins over the database. */
  source?: "env" | "database" | "default";
  /** Its environment variable. */
  env?: string | null;
  description?: string;
  /** `list`: of texts. `records`: of objects with `fields`. */
  type?: "bool" | "int" | "str" | "list" | "records";
  choices?: Array<string> | null;
  /** Can be empty. */
  nullable?: boolean;
  minimum?: number | null;
  maximum?: number | null;
  unit?: string | null;
  placeholder?: string | null;
  /** A link to its docs. */
  docs?: string | null;
  multiline?: boolean;
  /** `records` settings: the fields of a record (besides `id`, kept to update a record). */
  fields?: Array<{
    name?: string;
    label?: string;
    type?: "str" | "bool" | "choice" | "list" | "hostname" | "url";
    required?: boolean;
    /** Shown as `true`/`false` (set or not). */
    secret?: boolean;
    choices?: Array<string> | null;
    placeholder?: string | null;
    help?: string | null;
    default?: unknown;
  }> | null;
  /** The field that identifies a record, unique, e.g. `hostname`. */
  record_key?: string | null;
  record_noun?: string | null;
  /** `false` when its environment variable sets it. */
  editable?: boolean;
  /** What each layer says. */
  layers?: {
    env?: {
      name?: string | null;
      set?: boolean;
      value?: unknown;
      /** Why the variable's value is invalid (it's ignored). */
      error?: string | null;
    };
    database?: {
      set?: boolean;
      value?: unknown;
      /** A user name. */
      updated_by?: string | null;
      updated_at?: string | null;
      error?: string | null;
    };
    default?: {
      value?: unknown;
      text?: string | null;
    };
  };
  /** Saved here, but the environment wins. */
  shadowed?: boolean;
  env_matches_database?: boolean;
  /** `POST /admin/settings/{key}/import-env` would save the environment's value here. */
  can_import_env?: boolean;
  error?: string | null;
};

export type SettingGroup = {
  id?: "sign_in" | "access" | "tokens" | "git" | "jenkins" | "email" | "web_app" | "analytics" | "storage" | "actions" | "security" | "server";
  title?: string;
  icon?: string;
  description?: string;
  docs?: string | null;
};

/** A variable of the server's environment, shown but not changed here. */
export type ServerVariable = {
  key?: string;
  kind?: "environment";
  label?: string;
  group?: string;
  env?: string;
  /** What the server uses, `null` when not set. Secrets are hidden. */
  value?: unknown;
  is_set?: boolean;
  secret?: boolean;
  source?: "env" | "default";
  description?: string;
  /** Why it can't be changed in the web app. */
  why?: string;
  default_text?: string | null;
  docs?: string | null;
  /** What admins must know about its value. */
  warning?: string | null;
  editable?: false;
};

export type EncryptionKey = {
  id?: string;
  source?: "env" | "file" | "generated" | "previous";
  /** The variable or file it comes from. */
  origin?: string;
  created_at?: string | null;
} | null;

export type EncryptionStatus = {
  key?: EncryptionKey;
  can_encrypt?: boolean;
  /** Where the server generates a key when none is set. */
  generated_file?: string;
  previous_keys?: Array<EncryptionKey>;
  secrets?: {
    total?: number;
    /** Secrets by key id. */
    by_key?: Record<string, number>;
    /** Secrets no key decrypts. */
    unreadable?: Array<{
      kind?: string;
      label?: string;
      key_id?: string | null;
    }>;
    /** Secrets saved before they were encrypted. */
    plaintext?: number;
    /** What `POST /admin/encryption/rotate` would re-encrypt. */
    to_rotate?: number;
  } | null;
  /** The key is too short. */
  weak?: boolean;
  problems?: Array<string>;
};

export type SignInAnswer = {
  providers?: Array<SignInProvider>;
  /** Client secrets can be saved (the server has an encryption key). */
  can_encrypt?: boolean;
  /** The server's public URL, in redirect URIs. */
  public_url?: string;
};

/** A sign-in method. Never its secret. */
export type SignInProvider = {
  id?: string;
  /** GitHub is `oidc` with `preset: github`. */
  type?: "local" | "ldap" | "saml" | "oidc";
  /** `password`: the sign-in form; `redirect`: a button. */
  kind?: "password" | "redirect";
  name?: string;
  recommended?: boolean;
  start_url?: string | null;
  preset?: "google" | "microsoft" | "github" | "gitlab" | null;
  /** `env`: set in the server's environment, changed there. */
  source?: "env" | "database";
  enabled?: boolean;
  position?: number;
  /** OIDC: the fields of `SignInProviderFields` (without the secret), with the preset's defaults filled in. */
  config?: Record<string, any>;
  has_secret?: boolean;
  /** OIDC: register it at the provider. */
  redirect_uri?: string;
};

/**
 * An OpenID Connect provider's fields. With a `preset`, `issuer` comes from it (Google, Microsoft with `tenant`,
 * GitLab with `base_url`; GitHub has none), and its scopes and claims are defaults.
 */
export type SignInProviderFields = {
  /** On the sign-in button. Defaults to the preset's name, or the id. */
  name?: string;
  enabled?: boolean;
  position?: number;
  /** Shown first, as the recommended way to sign in. */
  recommended?: boolean;
  /** Without a preset. Required. */
  issuer?: string;
  /** Required. */
  client_id?: string;
  /** Encrypted. Needs an encryption key. */
  client_secret?: string;
  /** Or: the environment variable that holds the secret. */
  client_secret_env?: string | null;
  /** Must include `openid` (except GitHub). A text, comma- or space-separated, is accepted. */
  scopes?: Array<string>;
  /** The claims to read, when they aren't the defaults. */
  claims?: {
    username?: string;
    email?: string;
    name?: string;
    groups?: string;
    picture?: string;
    title?: string;
    department?: string;
    organization?: string;
  };
  /**
   * Whether users of existing accounts (e.g. LDAP) are signed in to them: by user name, by verified email, or not.
   * `username` is refused for public services, where anyone chooses their user name.
   */
  match_users?: "none" | "username" | "email";
  /** Overrides the redirect URI, e.g. behind a proxy. */
  redirect_uri?: string | null;
  /** Users' photos, read with their access token. */
  picture_url?: string | null;
  /** Read users' groups daily with refresh tokens. Needs an encryption key; not GitHub. */
  refresh_groups?: boolean;
  /** `microsoft`: the tenant id or domain, or `organizations`, `common`, `consumers`. */
  tenant?: string | null;
  /** `google`: the Google Workspace domain. */
  hosted_domain?: string | null;
  /** `github`, `gitlab`: a self-hosted server, `https://...`. */
  base_url?: string | null;
  /** `github`: only members of these organizations sign in (adds the `read:org` scope). */
  allowed_organizations?: Array<string> | null;
};

export type StorageLocation = {
  id?: number;
  url?: string;
  path?: string;
  projects?: Array<string>;
  outside_storage_roots?: boolean;
  /** The server sees the folder. */
  reachable?: boolean;
  /** How many runs are in it. */
  runs?: number;
};

export type JobKind = "hard_delete" | "garbage_collect" | "delete_artifacts" | "storage_usage" | "delete_runs" | "sync_groups" | "measure_deleted" | "scan_storage" | "delete_paths" | "delete_exports" | "import_runs" | "fail_stuck_runs" | "clean_history";

export type Job = {
  id?: number;
  kind?: JobKind;
  kind_label?: string;
  /** What it does, for people. */
  description?: string;
  /** Its parameters, validated, with their defaults. */
  params?: Record<string, any>;
  dry_run?: boolean;
  status?: "queued" | "running" | "done" | "done_with_errors" | "failed" | "cancelled";
  cancel_requested?: boolean;
  /** Counters that depend on the kind. */
  progress?: Record<string, any>;
  error?: string | null;
  created_at?: string;
  /** A user name, or `schedule: <name>`. */
  created_by?: string | null;
  schedule_id?: number | null;
  started_at?: string | null;
  finished_at?: string | null;
  heartbeat_at?: string | null;
  worker?: string | null;
  attempts?: number | null;
  /** Its last messages. Not in lists. */
  log?: Array<{
    at?: string;
    level?: string;
    message?: string;
  }>;
};

export type JobBusy = Error & {
  job?: Job;
};

/** Who runs jobs. Without a worker online, jobs stay queued. */
export type JobWorkers = {
  online?: Array<{
    id?: string;
    started_at?: string;
    seen_at?: string;
    job_id?: number | null;
    version?: string | null;
  }>;
  last_seen_at?: string | null;
};

export type JobError = {
  id?: number;
  created_at?: string;
  kind?: string;
  message?: string;
  project_id?: string | null;
  batch_id?: number | null;
  output_id?: number | null;
  path?: string | null;
  owner?: string | null;
};

export type JobErrorCounts = Array<{
  value?: string | null;
  count?: number;
}>;

/**
 * A job's parameters, which depend on its `kind`. Projects are selected with globs on their ids (`*` matches `/`
 * too): a list, or a text with one per line or comma-separated. Durations are like `3days`, `2weeks`, `1month`;
 * dates like `2026-01-31` (UTC). `storage_usage` and `sync_groups` take none. `delete_paths`, `delete_exports` and
 * `import_runs` are started by the scans' and exports' pages.
 */
export type JobParams = HardDeleteParams | GarbageCollectParams | DeleteArtifactsParams | DeleteRunsParams | MeasureDeletedParams | ScanStorageParams | FailStuckRunsParams | CleanHistoryParams | DeletePathsParams | DeleteExportsParams | ImportRunsParams | Record<string, any>;

/** Deletes runs' rows and what's left of their files; batches left without runs too. Milestones are never deleted. */
export type HardDeleteParams = {
  projects?: Array<string>;
  exclude_projects?: Array<string>;
  /** `deleted`: runs users deleted. `missing_files`: runs whose folder is gone (their files are never deleted). */
  runs?: "deleted" | "missing_files" | "both";
  /** A date or a duration before the job starts. */
  created_before?: string;
  created_after?: string;
  dry_run?: boolean;
};

/**
 * Deletes old results, after how long each project keeps them (its Retention page, else the setting
 * `retention.default`).
 */
export type GarbageCollectParams = {
  projects?: Array<string>;
  exclude_projects?: Array<string>;
  /**
   * Instead of how long the projects keep their results, but never less than an admin's override of a project.
   * Refused with `projects: ['*']`.
   */
  older_than?: string;
  /** The former default of schedules: used if it's longer than `retention.default`. */
  default_older_than?: string;
  can_delete_reference_branch?: boolean;
  delete_outputs?: boolean;
  delete_artifacts?: boolean;
  dry_run?: boolean;
};

/** Deletes commits' artifacts. */
export type DeleteArtifactsParams = {
  projects?: Array<string>;
  exclude_projects?: Array<string>;
  /** Since the commit's latest run. */
  older_than: string;
  keep?: Array<string>;
  can_delete_reference_branch?: boolean;
  dry_run?: boolean;
};

/** Deletes batches' runs, e.g. a user's, from **Storage usage**. */
export type DeleteRunsParams = {
  batch_ids: Array<number>;
  /** A user name. */
  owner?: string | null;
  folder?: string | null;
  description?: string | null;
  dry_run?: boolean;
};

/** Measures what deleted runs left on disk. */
export type MeasureDeletedParams = {
  projects?: Array<string>;
  exclude_projects?: Array<string>;
};

/** Scans the storage: see `/admin/scans`. */
export type ScanStorageParams = {
  /** Absolute folders. Without them, the projects' folders. */
  roots?: Array<string>;
  /** Default: `["*"]` without `roots`, else none. */
  projects?: Array<string>;
  exclude_projects?: Array<string>;
  exclude_paths?: Array<string>;
  /** Smaller entries are summed in their parent. */
  min_size_mb?: number;
  threads?: number;
};

/** Fails runs that never ended. */
export type FailStuckRunsParams = {
  projects?: Array<string>;
  exclude_projects?: Array<string>;
  older_than?: string;
  only_running?: boolean;
  dry_run?: boolean;
};

/**
 * Deletes old scans of the storage and old jobs, with their logs and errors, from the database. Never files, runs
 * or results. Keeps what's in use, and the latest job of each kind and status.
 */
export type CleanHistoryParams = {
  delete_scans?: boolean;
  /** How many of the latest finished scans to keep. */
  keep_scans?: number;
  delete_jobs?: boolean;
  /** Since the job ended. */
  jobs_older_than?: string;
  /**
   * Gives the space back to the disk (`VACUUM FULL`). Scans and jobs can't be read meanwhile, and the disk needs
   * free space for the rows that stay. Without it, new rows reuse the space.
   */
  compact?: boolean;
  dry_run?: boolean;
};

export type DeletePathsParams = {
  scan_id: number;
  paths: Array<string>;
  requested_by?: string | null;
  description?: string | null;
};

export type DeleteExportsParams = {
  export_ids: Array<number>;
  requested_by?: string | null;
  description?: string | null;
  /** {export id: ISO date}: skipped if exported into since. */
  updated_at?: Record<string, string>;
};

export type ImportRunsParams = {
  scan_id: number;
  paths: Array<string>;
  requested_by?: string | null;
};

export type JobScheduleFields = {
  name?: string;
  kind?: JobKind;
  params?: JobParams;
  /** 5 fields. */
  cron?: string;
  timezone?: string;
  enabled?: boolean;
};

export type JobSchedule = {
  id?: number;
  name?: string;
  kind?: JobKind;
  kind_label?: string;
  description?: string;
  params?: Record<string, any>;
  cron?: string;
  timezone?: string;
  enabled?: boolean;
  next_run_at?: string | null;
  last_run_at?: string | null;
  last_job_id?: number | null;
  /** Why the last run was skipped, e.g. a job of the kind was running. */
  last_message?: string | null;
  updated_at?: string | null;
};

export type ProjectOverview = {
  project_id?: string;
  /** Without the deleted ones. */
  runs?: number;
  deleted_runs?: number;
  /** `null` without runs. */
  deleted_percent?: number | null;
  /** What its runs take. */
  bytes?: number;
  /** What deleted runs left on disk. */
  deleted_bytes?: number;
  /** Deleted runs whose leftovers weren't measured (job `measure_deleted`). */
  deleted_unmeasured?: number;
  batches?: number;
  commits?: number;
  inputs?: number;
  /** Inputs whose runs were all deleted. */
  inputs_all_deleted?: number;
  /** People who have runs. */
  people?: number;
  last_run_at?: string | null;
  created_at?: string | null;
  archived_at?: string | null;
};

export type Scan = {
  id?: number;
  job_id?: number | null;
  job?: Job | null;
  roots?: Array<string>;
  status?: "running" | "done" | "failed" | "cancelled";
  created_at?: string;
  finished_at?: string | null;
  /** Entries smaller than this are summed in their parent. */
  min_bytes?: number;
  bytes?: number;
  files?: number;
  errors?: number;
  /** Bytes by kind of entry. */
  by_kind?: Record<string, number>;
  /** What QA-Board doesn't track. */
  untracked_bytes?: number;
  /** Roughly what the scan takes in the database, in the list of scans. `null` until PostgreSQL has statistics. */
  database?: {
    rows?: number;
    bytes?: number;
  } | null;
};

export type ScanEntry = {
  path?: string;
  parent?: string | null;
  name?: string;
  depth?: number;
  is_dir?: boolean;
  kind?: "run" | "deleted_run" | "untracked_run" | "artifacts" | "deleted_artifacts" | "export" | "untracked_export" | "batch" | "folder" | "file" | "untracked_files";
  bytes?: number;
  files?: number;
  newest_mtime?: string | null;
  /** Bytes by owner. */
  owners?: Record<string, any>;
  owner?: string | null;
  /** Bytes by kind, inside it. */
  kinds?: Record<string, number>;
  /** What QA-Board knows of it, e.g. its run's id. */
  ref?: Record<string, any>;
  /** Smaller entries summed here. */
  small?: Record<string, any>;
  /** What a job is doing or did to it. */
  action?: string | null;
  /** QA-Board doesn't use it: `POST /admin/scans/{scan_id}/delete` can delete it. */
  deletable?: boolean;
};

export type ScanPaths = {
  /** Paths of the scan's entries. */
  paths: Array<string>;
};

/**
 * A bucket's settings, as `POST /project/storage` and `POST /project/storage/preview` read them. When changing a
 * bucket (`id`), what isn't sent stays as it was.
 */
export type BucketSettings = {
  /** A project's id, a group of projects with a final slash (`team-a/`), or `*` for all projects. */
  scope: string;
  /** A connected bucket of this scope, to change it. */
  id?: number;
  /**
   * What the bucket takes: the runs' big files, the commits' artifacts (`qa save-artifacts`), or both. A string is
   * read as a list of one. The scope's other buckets stop taking these. Default: `[runs]` (when changing, what it
   * had).
   */
  purposes?: Array<"runs" | "artifacts"> | "runs" | "artifacts";
  /** `aws`: Amazon S3. `r2`: Cloudflare R2. `s3`: another S3-compatible storage (MinIO, Ceph...). */
  provider?: "aws" | "r2" | "s3";
  /** The bucket's name, without `s3://`. Can't change. */
  bucket?: string;
  /** The folder in the bucket, e.g. `qaboard` or `teams/vision/qaboard`. Can't change. */
  prefix?: string;
  /** Required for `aws`, e.g. `eu-west-1`. Others: default `auto` for `r2`, `us-east-1` for `s3`. */
  region?: string;
  /**
   * Not for `aws`; required for the others: a scheme and a host, one of those admins allow in
   * `QABOARD_BUCKET_ENDPOINTS` (`server.endpoints` in `GET /project/storage`).
   */
  endpoint?: string;
  /** `path`: https://endpoint/bucket/key, `virtual`: https://bucket.endpoint/key. Default: the client's choice. */
  addressing?: "path" | "virtual";
  /**
   * `keys`: an access key (`access_key_id`, `secret_access_key`). `role`: an AWS role the server assumes, with an
   * external id it chooses (`aws` only; `role_arn`; its trust policy from `POST /project/storage/preview`).
   * `server`: the server's own identity, for admins only.
   */
  credentials?: "keys" | "role" | "server";
  /** With `keys`. */
  access_key_id?: string;
  /**
   * With `keys`. Never returned. When changing a bucket, not sending it keeps the saved one, unless `access_key_id`
   * or `endpoint` changed.
   */
  secret_access_key?: string;
  /** With `role`. */
  role_arn?: string;
  /** Check uploads with SHA-256. Turn off for storages that don't support it. */
  checksums?: boolean;
  /** QA-Board deletes files there (with their runs). `false`: the credentials need no `s3:DeleteObject`. */
  delete?: boolean;
  /**
   * Files smaller than this (bytes) stay on the server. At most the server's (`server.inline_max`). Default: the
   * server's.
   */
  inline_max?: number;
  /** The largest file runs may keep in the bucket, in bytes. Default: 5 GiB (`server.default_max_file_size`). */
  max_file_size?: number;
  /** What a TB costs per month there, for the quotas' cost estimates, e.g. `23`. */
  price_per_tb_month?: number | null;
};

/** A connected bucket. Never its secret. */
export type Bucket = {
  id?: number;
  /** A project's id, a group (`team-a/`) or `*`. */
  scope?: string;
  url?: string;
  /** Whether the scope's new files (of its purposes) go there. */
  enabled?: boolean;
  purposes?: Array<"runs" | "artifacts">;
  provider?: "aws" | "r2" | "s3";
  bucket?: string;
  /** `""` or ending with `/`. */
  prefix?: string;
  region?: string;
  endpoint?: string;
  addressing?: "path" | "virtual";
  credentials?: "keys" | "role" | "server";
  access_key_id?: string;
  role_arn?: string;
  /** With `role`: what the role's trust policy must require. */
  external_id?: string;
  checksums?: boolean;
  delete?: boolean;
  /** `null`: the server's. */
  inline_max?: number | null;
  max_file_size?: number;
  price_per_tb_month?: number;
  has_secret?: boolean;
  /** The last connection test, `null` if none. */
  status?: BucketTest | null;
  /** A user name. */
  created_by?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  /** How many runs have files there. */
  runs?: number;
  /** How many commits have their artifacts there. */
  commits?: number;
  /** The IAM policy the credentials need. Not in `GET /admin/buckets`. */
  policy?: Record<string, any>;
  /** With `role`: who the role must trust. Not in `GET /admin/buckets`. */
  trust_policy?: Record<string, any>;
};

/** The connection test, step by step. The first step that fails stops it. */
export type BucketTest = {
  ok?: boolean;
  at?: string;
  steps?: Array<{
    id?: "connect" | "write" | "read" | "list" | "parts" | "delete";
    label?: string;
    ok?: boolean;
    /** When it failed. */
    error?: string;
    /** When it failed: what to fix, e.g. the permission to allow. */
    hint?: string;
  }>;
};

/** What the server allows for buckets, from its environment. */
export type BucketServerInfo = {
  /** Who connects buckets (`QABOARD_PROJECT_BUCKETS`): projects' owners and admins, admins only, or nobody. */
  policy?: "owners" | "admins" | "off";
  /** S3-compatible endpoints allowed (`QABOARD_BUCKET_ENDPOINTS`); `*`: any public HTTPS one. Amazon S3 always is. */
  endpoints?: Array<string>;
  /** The server's AWS identity, what roles must trust. `null`: roles can't be used. */
  identity?: string | null;
  /** Files smaller than this (bytes) stay on the server (`QABOARD_INLINE_MAX`). */
  inline_max?: number;
  /** The most `max_file_size` can be (5 TiB). */
  max_object_size?: number;
  default_max_file_size?: number;
  /** Files the server always keeps, e.g. `log.txt`, `metrics.json`. */
  index_files?: Array<string>;
};

/** The buckets of a scope, and where a project's new files go. */
export type ProjectStorage = {
  scope?: string;
  /** Whether you can connect and change buckets here. */
  can_manage?: boolean;
  buckets?: Array<Bucket>;
  /** For a project: where its new runs' big files go, `null` for the server's storage. */
  effective?: {
    url?: string;
    scope?: string;
    /** A bucket of a group, or of all projects. */
    inherited?: boolean;
    inline_max?: number;
    max_file_size?: number;
  } | null;
  /** For a project: where its commits' new artifacts go, `null` for the server. */
  effective_artifacts?: {
    url?: string;
    scope?: string;
    inherited?: boolean;
    max_file_size?: number;
  } | null;
  /** Whether the server takes uploaded runs (of the project): without it, nothing is sent anywhere. */
  uploads?: {
    enabled?: boolean;
    off_reason?: string | null;
  };
  server?: BucketServerInfo;
};

/** A limit on a metric, as in qaboard.yaml's `gate.rules`. Give one of the limits. */
export type GateRule = {
  /** A metric, a list of metrics, or shell patterns like `latency_*`: a rule per metric. */
  metric: string | Array<string>;
  /** e.g. `1%`, `1 dB` in the metric's unit, or a number. */
  max_regression?: string | number;
  /** The same, test by test. */
  per_test_max_regression?: string | number;
  /** e.g. `0.1%` or `0.5 dB`, or a number: how much it may move, up or down. */
  max_change?: string | number;
  /** The same, test by test. */
  per_test_max_change?: string | number;
  min?: number;
  max?: number;
  /** The same, for each run. */
  per_test_min?: number;
  /** The same, for each run. */
  per_test_max?: number;
  /** With per-test limits, how many tests may be over: a count, or a percentage of the tests compared, e.g. `5%`. */
  allowed_tests?: number | string;
  /**
   * When a run doesn't return the metric, or returns NaN or infinity, and its reference run has it. Limits on
   * values only fail for runs whose series ended NaN or infinite.
   */
  missing_values?: "fail" | "ignore";
  /**
   * What this rule compares with rather than the gate's reference: a branch, a shared milestone or a commit. Only
   * for limits on changes.
   */
  reference?: string;
  /** `warn`: a broken rule is said, and doesn't fail the gate. */
  on_fail?: "fail" | "warn";
  /**
   * How runs are aggregated: `median` (the default), `mean`, `geomean`, `sum`, `min`, `max`, or a percentile like
   * `p99`. Not with per-test limits.
   */
  aggregate?: string;
  /** Only the runs of these batches (`qa batch <name>`): names or patterns. */
  batch?: string | Array<string>;
  /** Only the runs with these labels (`qa --label`): names or patterns. */
  label?: string | Array<string>;
  /** Only the runs on these inputs: paths, labels or patterns. */
  input?: string | Array<string>;
  /** Only the runs with these configurations: names or patterns, `key=value` for those that are objects. */
  configuration?: string | Array<string>;
  /** Only the runs on these platforms: names or patterns. */
  platform?: string | Array<string>;
};

/** A project's gate settings: qaboard.yaml's `gate:`, checked on top of each commit's own. */
export type GateSettings = {
  rules?: Array<GateRule>;
  /** `null`: the commit's own limit applies. */
  max_failed_runs?: number | null;
  /** How many runs may miss their targets. Absent or `null`: the commit's own limit applies, if it has one. */
  max_missed_runs?: number | null;
  /**
   * How many tests of the reference may not run (`reference_only` of the comparison). Absent or `null`: the
   * commit's own limit applies, if it has one.
   */
  max_missing_tests?: number | null;
  /** `true`: the files both runs have must be identical. `strict`: and none of the reference's may be missing. */
  require_bit_accuracy?: false | true | "strict";
  /** When a commit's own rules are looser than the reference's: say so, or fail the gate. */
  on_looser_rules?: "warn" | "fail";
  /**
   * Who may accept a regression with `/qa accept` on the pull request: people who can write to the repository
   * (GitLab: merge into the target branch), those of them who didn't open the pull request, nobody. Absent or
   * `null`: nobody can accept what breaks the project's rules, and commits decide for their own.
   */
  accept?: "write" | "others" | "never" | null;
  /** The batches that must have runs: a list, or a list per label (`*` for all). */
  expect_batches?: Array<string> | Record<string, Array<string>>;
};

export type MetricsSettings = {
  /** The metrics shown first, the most important first. Empty: those the code marks, else the metrics file's. */
  key?: Array<string>;
  /** What the owners decide about metrics, by name. */
  definitions?: Record<string, {
    /** `null`: neither way is better. */
    smaller_is_better?: boolean | null;
    /**
     * How much it may change before it matters: `2%` of the reference's value, `0.1 dB` in the unit QA-Board shows,
     * or a number, a value like those runs return. The gate only uses its own limits.
     */
    tolerance?: number | string;
  }>;
  /**
   * Failed runs count in comparisons and in the gate's rules on all the runs, with what they returned before they
   * failed. Left out when `false`.
   */
  count_failed_runs?: boolean;
};

export type ProjectMetrics = {
  project?: string;
  /** The project's reference branch. */
  branch?: string | null;
  /** Whose runs these are, `null` when the project has no results. */
  batch?: {
    label?: string;
    commit?: string;
    message?: string;
    branch?: string | null;
    authored_datetime?: string | null;
    is_reference?: boolean;
    /** The runs read. */
    runs?: number;
    /** The batch has more runs than those. */
    more_runs?: boolean;
  } | null;
  /** At most 500. */
  metrics?: Array<{
    metric?: string;
    /** What the code and the metrics file say about it, without what the owners set. `null`: nothing. */
    definition?: Record<string, any> | null;
    kind?: "number" | "check" | "label";
    /** How many runs have it. */
    runs?: number;
    aggregation?: "median" | "average" | "sum" | "geomean";
    /** Numbers: over the runs, by `aggregation`. Checks: the share of the runs that pass. */
    value?: number | null;
    /**
     * Numbers, for the first 20: how much it usually moves between two commits of the reference branch, over at
     * most 20 commits. `null`: too few commits.
     */
    usual_change?: {
      /** 0.01 is 1%. `null`: from 0. */
      relative?: number | null;
      absolute?: number;
      /** How many changes this is the median of. */
      changes?: number;
    } | null;
    /** Labels: how many different values. */
    distinct?: number;
    /** Labels: `{value, runs}`, the most common first. `null` over 20 values. */
    values?: Array<Record<string, any>> | null;
  }>;
  /** How many metrics the runs have. */
  total?: number;
  /** The metrics shown first when the owners don't choose them. */
  default_key?: {
    source?: "code" | "file" | "automatic";
    metrics?: Array<string>;
  };
};

export type RetentionSettings = {
  /**
   * How long after a commit's last run the files of its runs are kept: `2weeks`, `1month`, `1year`... or `forever`.
   * `null`: the server's default.
   */
  results?: string | null;
  /** The same for the commit's artifacts, or `results`: deleted with the results. */
  artifacts?: string;
  /** Artifacts never deleted: groups, paths or patterns. */
  keep_artifacts?: Array<string>;
  /** Also delete old results on the reference branch. Its latest commit is always kept. */
  reference_branch?: boolean;
};

/** What applies to a project. */
export type AppliedRetention = {
  results?: string;
  artifacts?: string;
  keep_artifacts?: Array<string>;
  reference_branch?: boolean;
  /**
   * Who says so, overrides aside. `qaboard.yaml`: its older `storage.garbage`, until a cleanup or an owner saves
   * the settings.
   */
  source?: "project" | "parent" | "server" | "qaboard.yaml";
  source_project?: string | null;
  /** The server's `retention.max` shortened it. */
  capped?: boolean;
  /** Why it can't be known: nothing is deleted. */
  error?: string | null;
};

export type ProjectSettings = {
  /** How long the project's results and artifacts are kept. */
  retention?: {
    /** What its owners set, `null` if it inherits. */
    own?: RetentionSettings | null;
    own_updated?: {
      at?: string | null;
      /** A user name. */
      by?: string | null;
    } | null;
    applies?: AppliedRetention;
    /** What would apply if its owners set nothing, overrides aside. */
    inherited?: AppliedRetention;
    /** What the server's admins impose, on this project or one of its parents. */
    override?: {
      results?: string | null;
      artifacts?: string | null;
      reason?: string;
      project?: string;
      at?: string | null;
      by?: string | null;
    } | null;
    server?: {
      default?: string;
      /** `forever`: no maximum. */
      max?: string;
    };
  };
  project?: string;
  can_manage?: boolean;
  /** The owners' gate settings, `null` if none. */
  gate?: GateSettings | null;
  gate_updated?: {
    at?: string;
    /** A user name. */
    by?: string | null;
  } | null;
  /** What the owners set about the project's metrics, `null` if nothing. */
  metrics?: MetricsSettings | null;
  metrics_updated?: {
    at?: string;
    /** A user name. */
    by?: string | null;
  } | null;
  agents?: {
    /** How long the project's batches wait when no agent can take them, `null` for the server's. 0: until one comes. */
    wait_minutes?: number | null;
    /** The server's `agents.wait_minutes`. */
    server_wait_minutes?: number;
  };
  agents_updated?: {
    at?: string;
    /** A user name. */
    by?: string | null;
  } | null;
  /** The `gate:` of the qaboard.yaml the reference branch last sent, as `qa gate` reads it. */
  reference?: {
    has_config?: boolean;
    has_gate?: boolean;
    rules?: Array<{
      /** A metric, or a pattern. */
      metric?: string;
      kind?: "max_regression" | "per_test_max_regression" | "max_change" | "per_test_max_change" | "min" | "max" | "per_test_min" | "per_test_max";
      limit?: number;
      /**
       * Of limits on changes: `%` (`limit` is then a fraction), or the metric's unit, e.g. `dB`. Without it, a
       * value like those runs return.
       */
      unit?: string;
      aggregate?: string | null;
      batch?: Array<string> | null;
      label?: Array<string> | null;
      input?: Array<string> | null;
      configuration?: Array<string> | null;
      platform?: Array<string> | null;
      /** How many tests may be over a per-test limit: a count, or e.g. `5%`. */
      allowed_tests?: number | string | null;
      missing_values?: "fail" | "ignore";
      /** `null`: the gate's. */
      reference?: string | null;
      on_fail?: "fail" | "warn";
    }>;
    max_failed_runs?: number | null;
    /** How many runs may miss their targets, `null`: not checked. */
    max_missed_runs?: number | null;
    /** How many tests of its reference a commit may not run, `null`: not checked. */
    max_missing_tests?: number | null;
    require_bit_accuracy?: false | true | "strict";
    /** Who may accept a regression from the pull request, `null`: not set, people who can write to the repository. */
    accept?: "write" | "others" | "never" | null;
    reference?: string | null;
    labels?: Array<string>;
    /** `labels`, by its older name. */
    batches?: Array<string>;
    expect_batches?: Record<string, Array<string>>;
    /** Why the `gate:` is invalid. */
    error?: string | null;
    /** The reference branch. */
    branch?: string;
    /** Whether the project exists. */
    exists?: boolean;
  };
};

export type ProjectVisibility = {
  effective?: "public" | "internal" | "private";
  /** The project's own rule. */
  own?: "public" | "internal" | "private" | null;
  /** The group of projects whose rule applies. */
  inherited_from?: string | null;
  /** The server's default (`projects.default_visibility`). */
  default?: string;
  /** What removing the project's own rule would give. */
  parent?: string;
};

/** A user or a group. */
export type ProjectGrantSubject = {
  type?: "user" | "group";
  id?: number;
  name?: string;
  /** Users only. */
  full_name?: string | null;
  /** Users only. */
  kind?: string | null;
  /** Users only. */
  avatar_url?: string | null;
};

/** A role given to a user or a group on a project, a group of projects, or all projects. */
export type ProjectGrant = {
  id?: number;
  subject?: ProjectGrantSubject;
  role?: "viewer" | "developer" | "owner";
  /** `instance`: all projects. */
  resource_type?: "project" | "instance";
  resource_id?: string | null;
  /** From a group of projects or all projects: changed there. */
  inherited?: boolean;
  /** e.g. `manual`, `request`. */
  source?: string | null;
  expires_at?: string | null;
  expired?: boolean;
  granted_by?: ProjectGrantSubject | null;
  granted_at?: string | null;
};

export type ProjectAccessRequest = {
  id?: number;
  kind?: "project";
  message?: string | null;
  status?: "pending" | "approved" | "denied";
  created_at?: string | null;
  decided_at?: string | null;
  project?: string;
  role?: "viewer" | "developer" | "owner";
  user?: {
    id?: number;
    user_name?: string;
    full_name?: string | null;
    email?: string | null;
    avatar_url?: string | null;
  } | null;
};

export type ProjectAccess = {
  project?: string;
  my_role?: "viewer" | "developer" | "owner" | null;
  /** How you got your role. */
  via?: "admin" | "grant" | "group" | "signed_in" | "visibility" | "yaml" | null;
  can_manage?: boolean;
  visibility?: ProjectVisibility;
  /** Whom to ask (signed-in users). */
  owners?: Array<ProjectGrantSubject>;
  my_request?: ProjectAccessRequest | null;
  /** With `can_manage`. */
  grants?: Array<ProjectGrant>;
  /** With `can_manage`: the pending ones. */
  requests?: Array<ProjectAccessRequest>;
};

export type QuotaSettings = {
  /** `report`: only show who is over. `enforce`: refuse files over quota. */
  mode?: "report" | "enforce";
  /** The share of a limit from which it warns, e.g. 0.8. */
  warn_at?: number;
  currency?: string;
};

/** A usage and its limit. */
export type QuotaMeter = {
  subject?: "project" | "group" | "user" | "member";
  /** The project, group or user name. */
  id?: string;
  place?: "server" | "bucket";
  /** Bytes. */
  used?: number;
  /** `null`: no limit. */
  limit?: number | null;
  ratio?: number | null;
  state?: "unlimited" | "ok" | "warning" | "over";
  /** Members only. */
  project?: string;
  /** The limit that applies: the subject's own, or a default (`default: true`). */
  source?: {
    id?: number;
    subject?: string;
    scope?: string;
    user_name?: string;
    default?: boolean;
    note?: string;
    updated_by?: string | null;
    updated_at?: string | null;
  } | null;
};

/**
 * The storage quota with the least room left after files were sent, among those that apply to them and are at least
 * `storage.quota_warn_at` full.
 */
export type QuotaLeft = {
  scope?: "member" | "user" | "project" | "group";
  /** Whose limit it is. */
  id?: string;
  place?: "server" | "bucket";
  /** Bytes. */
  limit?: number;
  /** Bytes. */
  used?: number;
  /** Bytes, 0 when it's full. */
  left?: number;
  state?: "warning" | "over";
  /** `report`: nothing is refused. */
  mode?: "report" | "enforce";
  /** All of it for people, with what to do. */
  message?: string;
};

/** A request for a bigger storage quota. */
export type QuotaRequest = {
  id?: number;
  subject?: "member" | "user" | "project";
  scope?: string;
  user_name?: string;
  place?: "server" | "bucket";
  /** The limit, in words. */
  about?: string;
  /** Bytes. */
  requested?: number;
  granted?: number | null;
  message?: string | null;
  answer?: string | null;
  status?: "pending" | "approved" | "denied" | "cancelled";
  created_at?: string | null;
  decided_at?: string | null;
  /** A user name. */
  decided_by?: string | null;
  user?: {
    id?: number;
    user_name?: string;
    full_name?: string | null;
  } | null;
  /** Members' requests: the project's owners decide. Else admins. */
  decided_by_owners?: boolean;
  /** Pending requests, in some answers: the usage and limit now. */
  now?: QuotaMeter;
};

export type StorageStatus = {
  /** When the numbers were computed. */
  updated_at?: string | null;
  /** The job computing them now, if any. */
  building?: StorageJob | null;
  can_delete_others?: boolean;
  can_see_others?: "all" | "some" | "none";
  /** The `storage.others_visible_to` setting. */
  others_visible_to?: string | null;
};

export type StorageCount = {
  bytes?: number;
  runs?: number;
  batches?: number;
};

export type StorageTotals = {
  bytes?: number;
  runs?: number;
  batches?: number;
  commits?: number;
  projects?: number;
  /** What deleted runs left. */
  deleted?: {
    runs?: number;
    bytes?: number;
    unmeasured?: number;
  };
};

export type StorageUser = {
  user_name?: string;
  bytes?: number;
  runs?: number;
  batches?: number;
  commits?: number;
  projects?: number;
  last_run_at?: string | null;
  top_project?: {
    project_id?: string;
    bytes?: number;
  };
};

/** A batch, a commit or a branch, and the storage of its runs. */
export type StorageItem = {
  /** To select it: a batch's id, a commit's id, or `[project, branch]`. */
  key?: number | Array<string>;
  project_id?: string;
  batch_id?: number;
  ci_commit_id?: number;
  hexsha?: string;
  branch?: string | null;
  batch_label?: string;
  folder?: string | null;
  /** Commits: some of their batches' labels. */
  labels?: Array<string>;
  /** Branches. */
  commits?: number;
  batches?: number;
  bytes?: number;
  runs?: number;
  last_run_at?: string | null;
  /** Only some of its runs are in the `folder` filter. */
  partial?: boolean;
  users?: Array<string>;
  nb_users?: number;
  /** Batches: a milestone, kept. */
  milestone?: boolean;
  /** Commits: their milestones. */
  milestones?: Array<string>;
  commit?: {
    message?: string | null;
    details?: string | null;
    author?: string | null;
    authored_at?: string | null;
  } | null;
};

/** What to delete, from **Storage usage**. */
export type StorageSelection = {
  /** Whose runs. Users only delete their own. */
  scope?: "me" | "all" | "user";
  /** With `scope: user`. */
  user?: string;
  group?: "batch" | "commit" | "branch";
  /**
   * The items' `key` (`GET /storage/items`). Without it, everything that matches the filters, which can't all be
   * empty.
   */
  keys?: Array<number | Array<string>>;
  filters?: {
    /** Projects, a list or separated by commas. */
    project?: string | Array<string>;
    folder?: string;
    branch?: string;
    older_than_days?: number;
    search?: string;
  };
};

export type StoragePreview = {
  /** Whose runs are deleted: `null` for everyone's (admins). */
  owner?: string | null;
  folder?: string | null;
  runs?: number;
  bytes?: number;
  batches?: number;
  commits?: number;
  projects?: Array<{
    project_id?: string;
    bytes?: number;
  }>;
  /** Batches only partly in the folder: the numbers are a maximum. */
  partial_batches?: number;
  kept?: {
    milestones?: StorageCount;
    others?: StorageCount & {
      /** At most 10, where you may see them. */
      users?: Array<string>;
    };
  };
  /** For big deletions: what to send as `confirm`. */
  confirm_phrase?: string | null;
};

/** A folder runs were exported to. */
export type StorageExport = {
  id?: number;
  path?: string;
  name?: string | null;
  project_id?: string | null;
  hexsha?: string | null;
  batch_label?: string | null;
  created_by?: string | null;
  owner?: string | null;
  source?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  bytes?: number | null;
  linked_bytes?: number | null;
  files?: number | null;
  measured_at?: string | null;
  deleted_at?: string | null;
  /** How many times it was exported to. */
  exports?: number;
  exported_by?: Array<string>;
  in_chosen_folder?: boolean;
};

/** A background job, here a deletion started from **Storage usage**. */
export type StorageJob = {
  id?: number;
  /** `delete_runs`, `delete_exports`, `delete_paths` (and `storage_usage` in `building`). */
  kind?: string;
  kind_label?: string;
  description?: string;
  params?: Record<string, any>;
  dry_run?: boolean;
  /** `queued`, `running`, then e.g. `done`, `failed`, `cancelled`. */
  status?: string;
  cancel_requested?: boolean;
  progress?: Record<string, any>;
  error?: string | null;
  created_at?: string | null;
  created_by?: string | null;
  schedule_id?: number | null;
  started_at?: string | null;
  finished_at?: string | null;
  heartbeat_at?: string | null;
  worker?: string | null;
  attempts?: number | null;
  /** In some answers: the job's log. */
  log?: Array<unknown>;
};

/** An access token, without its secret. */
export type Token = {
  id?: number;
  name?: string;
  /** `personal`, `cli` (`qa auth login`), `service`, `ci`, `batch`, `oauth`, `images`, `legacy`. */
  kind?: string;
  /** The token's first characters, to recognize it. */
  prefix?: string;
  scopes?: Array<"read" | "ingest" | "act" | "admin">;
  /** The project patterns it's restricted to, empty: all. */
  projects?: Array<string>;
  created_at?: string | null;
  expires_at?: string | null;
  /** It stops working after this many days unused. */
  idle_expiry_days?: number | null;
  last_used_at?: string | null;
  last_used_ip?: string | null;
  revoked_at?: string | null;
  status?: "active" | "revoked" | "expired" | "idle_expired";
  legacy?: boolean;
  /** What the server knows of where it's used, e.g. `client`, `hostname`, `ip` for `qa auth login`'s. */
  data?: Record<string, any>;
};

/** A token just created, with its secret. */
export type NewToken = Token & {
  /** The secret (`qab_pat_…`, `qab_svc_…`), only returned now. */
  token?: string;
};

export type TokenRequest = {
  /** E.g. where you'll use it. */
  name: string;
  scopes: Array<"read" | "ingest" | "act" | "admin">;
  /**
   * Restrict it to these projects: ids or patterns like `group/*`. Also a text, separated by commas or spaces.
   * Empty or absent: all the projects its user can reach.
   */
  projects?: Array<string> | string;
  /**
   * Absent: the server's default (`tokens.default_lifetime_days`). `null`: never expires, refused when the server
   * sets `tokens.max_lifetime_days`. At most `tokens.max_lifetime_days`.
   */
  expires_in_days?: number | null;
  /** Stops working after this many days unused. */
  idle_expiry_days?: number | null;
};

/** A pending `qa auth login`, as the person approving it sees it. */
export type DeviceRequest = {
  user_code?: string;
  client_name?: string;
  hostname?: string | null;
  /** The address it was started from. */
  ip?: string | null;
  scopes?: Array<"read" | "ingest" | "act" | "admin">;
  created_at?: string;
  expires_at?: string;
  status?: "pending" | "approved" | "denied" | "expired";
};

/** CI jobs a service account trusts. Their OIDC ID tokens are exchanged for its tokens (`/auth/token-exchange`). */
export type CiTrustPolicy = {
  id?: string;
  provider?: "github" | "gitlab" | "other";
  issuer?: string;
  /** The `aud` the ID token must have: the server's URL by default. */
  audience?: string;
  /** Claims of the ID token, and the patterns (globs) one of which each must match. */
  conditions?: Record<string, Array<string>>;
  /** A user name. */
  created_by?: string | null;
  created_at?: string;
  last_used_at?: string | null;
};

export type ServiceAccount = {
  id?: number;
  name?: string;
  /** `<name>[bot]`, or `<project>/<name>[bot]` for a project's. */
  user_name?: string;
  description?: string;
  owner_type?: "instance" | "project";
  /** The project it belongs to. */
  project?: string | null;
  /** Its role on its project, or on all projects for the instance's. */
  role?: "viewer" | "developer" | "owner" | null;
  status?: string;
  created_at?: string | null;
  /** A user name. */
  created_by?: string | null;
  active_tokens?: number;
  /** When one of its tokens was last used. */
  last_used_at?: string | null;
  ci_trust?: Array<CiTrustPolicy>;
  /** Its tokens, newest first. CI jobs' short-lived tokens only while they're active. Not in lists. */
  tokens?: Array<Token>;
};

/** A browser signed in to your account. */
export type SignInSession = {
  id?: number;
  /** The session of this request. */
  current?: boolean;
  /** The sign-in method it used. */
  provider_id?: string | null;
  created_at?: string;
  last_seen_at?: string;
  expires_at?: string;
  ip?: string | null;
  user_agent?: string | null;
  status?: "active" | "revoked" | "expired" | "idle";
};

/** A sign-in method linked to your account. */
export type SignInIdentity = {
  id?: number;
  provider_id?: string;
  provider_name?: string;
  provider_type?: string | null;
  /** Your id at the provider. */
  subject?: string;
  email?: string | null;
  created_at?: string | null;
  last_login_at?: string | null;
};

/** A sign-in method, as the sign-in page shows it. */
export type SignInMethod = {
  id?: string;
  type?: string;
  kind?: string;
  name?: string;
  recommended?: boolean;
  start_url?: string | null;
  preset?: string | null;
};

/** A request to use QA-Board, or a project. */
export type AccountAccessRequest = {
  id?: number;
  kind?: string;
  message?: string;
  status?: string;
  created_at?: string;
  decided_at?: string | null;
  project?: string | null;
  role?: string | null;
  user?: {
    id?: number;
    user_name?: string;
    full_name?: string | null;
    email?: string | null;
    avatar_url?: string | null;
  } | null;
};

export type AccountAuditEvent = {
  id?: number;
  created_at?: string;
  actor_kind?: string | null;
  actor_user_id?: number | null;
  actor_token_id?: number | null;
  actor_label?: string | null;
  ip?: string | null;
  user_agent?: string | null;
  /** Labels: `GET /audit/actions`. */
  action?: string;
  target_type?: string | null;
  target_id?: string | null;
  target_label?: string | null;
  project_id?: string | null;
  changes?: Record<string, any>;
  meta?: Record<string, any>;
};

export type MyGroups = {
  groups?: Array<{
    id?: number;
    name?: string;
    /** `manual` (added by an admin), or `rule` (a rule of the group's). */
    source?: string;
  }>;
  /** Where your groups can be read again: `LDAP`, sign-in providers' names. Empty: nowhere. */
  sources?: Array<string>;
  refreshed_at?: string | null;
};

export type GroupsRefresh = {
  /** Read now. Else throttled, or every source failed. */
  refreshed?: boolean;
  throttled?: boolean;
  changed?: boolean;
  sources?: Array<string>;
  groups?: Array<string>;
  added?: Array<string>;
  removed?: Array<string>;
  refreshed_at?: string | null;
  errors?: Array<string>;
};

export type MyUsage = {
  user_id?: number;
  since?: string;
  until?: string;
  /** Events in the period. */
  total?: number;
  /** Sent by `qa` without a token, as your user name: anyone could have sent them. */
  unverified?: number;
  active_days?: number;
  first_seen_at?: string | null;
  last_seen_at?: string | null;
  by_event?: Array<{
    event?: string;
    count?: number;
  }>;
  by_project?: Array<{
    project_id?: string | null;
    count?: number;
  }>;
};
