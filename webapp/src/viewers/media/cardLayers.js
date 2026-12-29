// The layers of a card's logged images, for its thumbnails: the same as in the image viewer (../images/runLayers.js). The thumbnails draw the
// boxes themselves, by label (media.js); of the layers, they draw the sets of annotations.
import { coloredLayers, layerRegions } from "../../image-viewer/layers";
import { input_page_of } from "../../inputs/runInput";
import { useAnnotationLayers } from "../images/annotationLayers";
import { asked_images } from "../images/askedView";
import { OWN_LAYERS, changeLayerChoices, useLayerChoices, useLayersOfLink } from "../images/layerChoices";
import { filters_of, is_layer_on, logged_layers, missing_layers, shown_groups, with_choice, with_filters } from "../images/runLayers";
import { run_view } from "../runView";
import { boxRegions } from "./media";

// items, items_ref: the images logged, for the layers of their boxes. run_views: false when people turned off what runs ask to show
// => { menu: the props of the Layers menu, nb_sets, nb_on: sets of annotations on the input, and those that show, regions_on }
// regions_on(output): size => the annotations to draw on an image of the run, in its pixels
export const useCardLayers = ({ output_new, project, items, items_ref, names, colors, run_views }) => {
  const choices = useLayerChoices(project);
  const of_link = useLayersOfLink();
  const asked = asked_images(run_views !== false ? run_view(output_new).images : null).annotations;
  const annotations = useAnnotationLayers({ output_new, project }, asked);
  const logged = logged_layers({ boxes: items.flatMap(boxRegions), boxes_ref: items_ref.flatMap(boxRegions), names, colors });
  const of_input = [...logged, ...annotations.layers];
  const layers = [...of_input, ...missing_layers(of_input, choices, asked)];
  const shown = layers.filter(layer => is_layer_on(layer, choices)).map(layer => layer.id);
  const filters = filters_of(choices);
  const drawn = of_input.slice(logged.length).filter(layer => shown.includes(layer.id));
  const sets = of_input.slice(logged.length).filter(layer => layer.section !== 'This run' && layer.regions.length > 0);
  const input_page = input_page_of(output_new, project);
  return {
    menu: {
      actions: input_page ? [{ id: 'input', icon: 'draw-rectangle', label: input_page.text, title: input_page.title, onClick: input_page.open }] : [],
      close: () => {},
      // with the colors of their swatches, like in the viewer
      layers: coloredLayers(layers), shown, filters, groupsKept: shown_groups(choices),
      onChange: (on, { layer, group }) => changeLayerChoices(project, latest => with_choice(latest, layers, { shown: on, layers: [layer], group })),
      onFiltersChange: next => changeLayerChoices(project, latest => with_filters(latest, next)),
      resetText: of_link ? OWN_LAYERS : undefined,
      onReset: of_link || Object.keys(choices).length ? () => changeLayerChoices(project, () => null) : undefined,
    },
    nb_sets: sets.length,
    nb_on: sets.filter(layer => shown.includes(layer.id)).length,
    regions_on: drawn.length === 0 ? undefined : output => size => layerRegions(drawn.map(layer => ({ ...layer, regions: annotations.on_image(layer, output, size) })), shown, filters)
      .map(region => ({ ...region, ...in_pixels(region, size) })),
  };
};

// Regions say the size of the image they're drawn on
const in_pixels = ({ x, y, w, h, imageWidth, imageHeight }, size) => {
  const [kx, ky] = [imageWidth ? size.width / imageWidth : 1, imageHeight ? size.height / imageHeight : 1];
  return { x: x * kx, y: y * ky, w: w * kx, h: h * ky };
};
