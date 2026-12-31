// @ts-check
/** @import { Run } from "../api/types" */
import { with_area } from "./runArea";

// Pipelines run batches and commands one after the other (qaboard/pipelines.py). Most have no input of their own.
/** @type {(output: Partial<Pick<Run, "output_type" | "test_input_path">> | null | undefined) => boolean} */
export const is_pipeline = output => !!output && (output.output_type === "pipeline" || output.test_input_path === "PIPELINE");

// Among a pipeline's configurations, its steps: {batch: ...} or {run: ...}. Cards show them as steps, not as settings.
/** @type {(configuration: unknown) => boolean} */
const is_step = configuration => !!configuration && typeof configuration === 'object' && !Array.isArray(configuration) && ('run' in configuration || 'batch' in configuration);
/** @type {(output: Partial<Pick<Run, "output_type" | "test_input_path" | "configurations">>, configurations?: unknown) => unknown} */
export const without_steps = (output, configurations = output.configurations) => {
  if (!is_pipeline(output) || !Array.isArray(configurations) || !configurations.some(is_step)) return configurations;
  return configurations.filter(c => !is_step(c));
};

// A run's name: the label of its input's metadata, else its input (absolute when its database is /). For a run
// about a region of its input, then the region's: "street.png · flat-dark, sky"
/** @type {(output: Pick<Run, "test_input_path" | "test_input_database"> & Partial<Run>) => string} */
export const runName = output => {
  if (output.test_input_metadata?.label) return with_area(output.test_input_metadata.label, output)
  if (is_pipeline(output)) return `${output.data?.batch} (pipeline)`
  return with_area(`${output.test_input_database === '/' ? '/' : ''}${output.test_input_path}`, output)
}
