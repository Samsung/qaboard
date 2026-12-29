// @ts-check
/** @import { Run } from "../api/types" */
import { with_area } from "./runArea";

// A run's name: the label of its input's metadata, else its input (absolute when its database is /). For a run
// about a region of its input, then the region's: "street.png · flat-dark, sky"
/** @type {(output: Pick<Run, "test_input_path" | "test_input_database"> & Partial<Run>) => string} */
export const runName = output => {
  if (output.test_input_metadata?.label) return with_area(output.test_input_metadata.label, output)
  if (output.output_type === "pipeline" || output.test_input_path === "PIPELINE") return `${output.data?.batch} (pipeline)`
  return with_area(`${output.test_input_database === '/' ? '/' : ''}${output.test_input_path}`, output)
}
