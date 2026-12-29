// The regions with a time that people marked on a run's input (docs/design/annotations-editor.md), over the run's sounds and videos,
// read-only: they're made in the Inputs page. Those the run used, as they were then, and the sets', but those people hid on images.
// Images have layers instead (images/runLayers.js): there, what isn't about the run is off until people ask for it. Here there's no menu, and
// they're on a track of their own, that covers nothing.
import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { annotatedInputsQuery, annotation_label, inputAnnotationsQuery } from "../inputs/annotations";
import { area_of, is_box, is_interval, labels_text } from "../utils/runArea";
import { is_layer_on, namespace_of, set_key } from "./images/runLayers";
import { place_on_image } from "./images/regionPlacement";
import { set_color } from "./images/regionProviders";
import { useLayerChoices } from "./images/layerChoices";

const place = ({ x, y, w, h, start, end, image_width, image_height }) => ({
  start, end, ...(is_box({ x, y, w, h }) ? { x, y, w, h, ...(image_width && image_height ? { imageWidth: image_width, imageHeight: image_height } : {}) } : {}),
});
const same_time = (a, b) => a.start === b.start && a.end === b.end;

// `found`: inputAnnotationsQuery's answer, undefined until then. `boxes`: whether the viewer shows them (not the sounds')
// => the viewers' `editableRegions`, undefined when there are none
export const timed_annotations = (found, output, choices, { boxes = false } = {}) => {
  // the run is about a part of its input: its files may be only that part, and we can't tell where they start
  if (is_interval(area_of(output)?.region) && output.data?.region_not_read !== true) return undefined;
  const fits = region => is_interval(region) && (boxes || !is_box(region));
  const used = (Array.isArray(output?.data?.annotations) ? output.data.annotations : []).filter(a => fits(a?.region)).map(a => ({
    id: `used:${a.id}`, of: String(a.id), ...place(a.region), label: labels_text(a) || a.set || 'Annotation', description: a.description || undefined,
    layer: { label: 'Used by this run' }, readOnly: true,
  }));
  const groups = new Map((found?.groups ?? []).map(group => [group.id, group]));
  const shown = group => !!group && is_layer_on({ id: set_key(group), group: namespace_of(group.name), by_default: true }, choices);
  const others = (found?.annotations ?? []).filter(a => fits(a.region) && shown(groups.get(a.group))
    // not twice
    && !used.some(u => [String(a.id), String(a.public_id)].includes(u.of) && same_time(u, a))).map(a => {
    const group = groups.get(a.group);
    return {
      id: String(a.id), ...place(a), label: annotation_label(a) || group.name, description: a.description || undefined, color: a.color ?? set_color(group),
      layer: { label: group.name }, readOnly: true,
    };
  });
  const all = [...used.map(u => ({ ...u, of: undefined })), ...others];
  // a box is where it is in the input: elsewhere when the video is a crop of it
  const regions = [...all.filter(region => !is_box(region)), ...place_on_image(all.filter(is_box), output)];
  return regions.length ? regions : undefined;
};

export const useTimedAnnotations = (output, project, { boxes = false, enabled = true } = {}) => {
  const input_id = output?.test_input_public_id;
  const choices = useLayerChoices(project);
  // one request for the page, that says which inputs have some
  const { data: annotated } = useQuery({ ...annotatedInputsQuery(project), enabled: enabled && !!project && !!input_id });
  const has_some = annotated === null || !!annotated?.has(input_id);
  const { data: found } = useQuery({ ...inputAnnotationsQuery(input_id, project), enabled: enabled && !!project && !!input_id && !output.deleted && has_some });
  return useMemo(() => enabled ? timed_annotations(found, output, choices, { boxes }) : undefined, [found, output, choices, boxes, enabled]);
};
