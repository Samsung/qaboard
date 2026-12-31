// @ts-check
/** @import { AnyBatch, Metrics, Project, QaboardYaml } from "./api/types" */

/** @type {Metrics} */
const default_metrics = {
	available_metrics: {},
	default_metric: undefined,
	summary_metrics: [],
	main_metrics: [],
	dashboard_metrics: []
};

/** @type {QaboardYaml} */
const default_qatools_config = {
	// no reference_branch: reference_branch_of() says it, like the backend and `qa`
	project: {},
	lsf: {
		user: 'root',
	},
	storage: {
		linux: '/mnt/qaboard',
	},
	inputs: {
		configuration: 'base',
		database: {
			linux: null,
			windows: null,
		}
	},
	outputs: {
		// no style: cards take the whole row, see OutputCard
		visualizations: [],
	}
}


/** @type {Pick<Project, "data" | "is_favorite"> & { git: {} }} */
export const default_project = {
	// what is stored as json metadata in the database, with default values
	data: {
		qatools_metrics: default_metrics,
		qatools_config: default_qatools_config
	},
	git: {},
	is_favorite: false,
}

/** @type {AnyBatch} */
export const empty_batch = {
    label: '',
	valid_outputs: 0,
	running_outputs: 0,
	pending_outputs: 0,
	failed_outputs: 0,
	missed_outputs: 0,
	outputs: {},
};


// The project's reference branch, like the backend (backend/reference_branch.py) and `qa`: its qaboard.yaml's
// project.reference_branch, else its repository's default branch, else main (tests/fixtures/reference-branch.json).
// `fallback`: when nothing says, e.g. null to tell
/**
 * @template {string | null} [T=string]
 * @param {Pick<Project, "data"> | null} [project_data]
 * @param {T} [fallback]
 * @returns {string | T}
 */
export const reference_branch_of = (project_data, fallback = /** @type {T} */ ('main')) =>
  project_data?.data?.qatools_config?.project?.reference_branch
    || project_data?.data?.git?.default_branch
    || fallback;

// Whether the project's runs never sent a qaboard.yaml: created by qaboard.start_run() or `qa upload`
/** @type {(project_data?: Pick<Project, "data"> | null) => boolean} */
export const without_qaboard_yaml = project_data => !project_data?.data?.qatools_config?.project?.name;
