// @ts-check
// The region of its input a run is about: a collection's member about a region (a crop). `qa batch` gives it to the run as the
// parameter `input_region`, and tells QA-Board which annotation it is (`annotations`, qaboard/payloads.py).
// Which runs are compared: like qaboard/matching.py, both tested on tests/fixtures/matching.json.
/** @import { Mismatch, Run } from "../api/types" */
/** @import { RunAnnotation } from "../api/schema" */
import { is_number, is_object } from "./types";

export const INPUT_REGION = 'input_region';
/** @typedef {{ type?: string, x: number, y: number, w: number, h: number }} Box */
/** @typedef {{ box: string, region: Box, annotation: RunAnnotation | null }} Area */

// Else `input_region` is a project's own parameter
/** @param {any} value @returns {value is Box} */
export const is_box = value => is_object(value) && ['x', 'y', 'w', 'h'].every(key => is_number(value[key]));

/** @type {(region: Box) => string} */
const box_key = region => [region.type ?? 'bbox', region.x, region.y, region.w, region.h].join();
// The annotation whose region is the run's: a crop's run has one
/** @type {(annotations: unknown, region: Box) => RunAnnotation | null} */
const annotation_of = (annotations, region) => {
  const found = Array.isArray(annotations) ? annotations.filter(is_object) : [];
  return /** @type {RunAnnotation | undefined} */ (found.length > 1 ? found.find(a => is_box(a.region) && box_key(a.region) === box_key(region)) : found[0]) ?? null;
};
// null for a run on the whole input
/** @type {(run: Partial<Pick<Run, "extra_parameters" | "data">> | null | undefined) => Area | null} */
export const area_of = run => {
  const region = run?.extra_parameters?.[INPUT_REGION];
  if (!is_box(region)) return null;
  return { box: box_key(region), region, annotation: annotation_of(run?.data?.annotations, region) };
};

// Whether a reference run on the same input can be compared with a run: 0 for the same annotation, even redrawn since, then 1
// for the same box. Never another area, however close: null. Nor a whole input with a region of it. 0 for two whole inputs
/** @type {(area: Area | null, reference: Area | null) => 0 | 1 | null} */
export const area_rank = (area, reference) => {
  if (!area || !reference) return area === reference ? 0 : null;
  if (area.annotation?.id !== undefined && area.annotation.id === reference.annotation?.id) return 0;
  return area.box === reference.box ? 1 : null;
};

// "256×128 at (120, 64)"
/** @type {(region: Box) => string} */
export const box_text = ({ x, y, w, h }) => `${w}×${h} at (${x}, ${y})`;

// What a comparison says of a reference run about another area (`region` of matching_output's mismatch), null for the same one
/** @type {(mismatch: Mismatch | null | undefined) => string | null} */
export const area_change = mismatch => !mismatch?.region ? null : mismatch.region.redrawn ? 'area redrawn' : 'other area';
