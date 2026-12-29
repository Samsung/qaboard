// The sets of annotations of a run's input, as layers (runLayers.js): QA-Board's, and those of the site's apps. For the image viewers and
// the cards' thumbnails, that share what the server answers.
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';

import { errorMessage, isAbort } from '../../api/http';
import { useSiteConfig } from '../../hooks/server';
import { annotatedInputsQuery } from '../../inputs/annotations';
import { useLayerChoices } from './layerChoices';
import { annotationProvider, regionProviders, regions_on_image, QABOARD_ANNOTATIONS } from './regionProviders';
import { regionsQuery } from './regionSearch';
import { annotation_layers, source_layers } from './runLayers';

// context: { output_new, project }. asked: the run's `view.images.annotations`
// => { layers, failed, on_image }. layers: their regions are in the input's pixels, on_image(layer, output, size) are those on an image of
// the size, null if it isn't known. failed: the sources that couldn't answer: [{ id, label, error, retry }]
export const useAnnotationLayers = (context, asked) => {
  const queryClient = useQueryClient();
  const { project, output_new } = context;
  const { annotation_sources } = useSiteConfig();
  const choices = useLayerChoices(project);
  // QA-Board's annotations are asked for only for the inputs that have some: one request per project, not one per run for nothing
  const { data: annotated_inputs } = useQuery(annotatedInputsQuery(project));
  const with_inputs = { ...context, annotated_inputs };
  const available = provider => !provider.available || provider.available(with_inputs);
  const providers = [...regionProviders(), ...(annotation_sources ?? []).map(annotationProvider)]
    // the annotations the run used show anyway: it has them
    .filter(provider => provider.auto && (available(provider) || provider.source === QABOARD_ANNOTATIONS));
  const found = useQueries({ queries: providers.map(provider => ({ ...regionsQuery(provider, context), enabled: available(provider) })) });
  const layers = providers.flatMap((provider, i) => (provider.source === QABOARD_ANNOTATIONS
    ? annotation_layers(found[i].data, output_new, asked, choices)
    : source_layers(provider, found[i].data)).map(layer => ({ ...layer, provider })));
  const failed = providers.flatMap((provider, i) => found[i].error && !isAbort(found[i].error) ? [{
    id: `retry:${provider.id}`, label: provider.label, error: errorMessage(found[i].error),
    retry: () => queryClient.fetchQuery(regionsQuery(provider, context, 'high')).catch(() => {}),
  }] : []);
  const on_image = ({ provider, regions }, output, size) => regions_on_image(provider, regions, output, size) ?? [];
  return { layers, failed, on_image };
};
