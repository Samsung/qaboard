// The room viewers take before their code and files are there: about what they'll need, so that what's under them doesn't
// move when they show. Cards use it as soon as they know their visualizations, before the run's files are listed.
// Sizes don't have to be exact: a few dozen pixels off is barely seen, a viewer that opens from 100px to 600px is.
import { useContext } from "react";

import { InStripContext, sheet_height_css, useContactSheet } from "../layouts/layout";
import { at_most } from "../utils/atMost";
import { is_same_data } from "../utils/sameData";
import { is_trajectory } from "./fileTypes";
import { is_image } from "./images/utils";
import { ViewerLoading } from "./ViewerStates";

// OutputViewer.jsx picks the viewers by the same rules
export const is_plot = ({ type, path }) => type ? type === 'plotly/json' : !!path?.endsWith('plotly.json');
const shows_trajectory = ({ type, path }) => type ? type === '6dof/txt' : is_trajectory(path);

// a figure's usual height, and the row of buttons above it (plotly/PlotComparison.jsx)
const plot_toolbar = 32;
export const plot_height = layout => (typeof layout?.height === 'number' ? layout.height : 380) + plot_toolbar;
// make_layout() of slam/SlamOutputCard.jsx: 7 axes in .tum files, else about 6
export const room_of_trajectory = path => is_trajectory(path) ? 695 : 610;

// Like image-viewer/ImageViewer.jsx sizes images: as wide as the card, side by side or one, no higher than the window
// allows (QaboardImageViewer.jsx's maxHeight), and 4:3 until it knows their size. Above them, its toolbar.
const ImageLoading = ({ path, path_ref = path, manifests, output_ref, image_mode, style }) => {
  const contact_sheet = useContactSheet();
  const in_strip = useContext(InStripContext);
  // it shows identical images once
  const identical = is_same_data(path, manifests?.new?.[path], manifests?.reference?.[path_ref]);
  const side_by_side = !!output_ref && !identical && (image_mode ?? 'side-by-side') === 'side-by-side';
  return <div aria-busy="true" data-testid="image-loading" style={{ width: at_most(style?.width), maxWidth: '100%', paddingTop: contact_sheet ? 0 : output_ref && !identical ? 108 : 52 }}>
    <div style={{ aspectRatio: side_by_side ? '8 / 3' : '4 / 3', maxHeight: in_strip ? sheet_height_css : 'calc(100vh - 260px)', minHeight: 100, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <ViewerLoading/>
    </div>
  </div>;
};

// view: a visualization, with the viewers' props when they're known (OutputCard.jsx)
export const LoadingRoom = view => {
  if (is_image(view)) return <ImageLoading {...view}/>;
  if (is_plot(view)) return <ViewerLoading height={plot_height(view.layout)}/>;
  if (shows_trajectory(view)) return <ViewerLoading height={room_of_trajectory(view.path)}/>;
  return <ViewerLoading height={view.style?.height}/>;
};
