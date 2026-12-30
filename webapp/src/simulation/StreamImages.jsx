// The images of a run: what its pipeline started from and what it gave, in the app's image viewer. After a simulation, its
// output is shown with the original run's.
import { useMemo } from "react";

import { ProvideComparison, useComparison } from "../comparison/useComparison";
import { OutputCard } from "../viewers/OutputCard";
import { image_colors } from "./Palette";

const alone = [];

/** The stream an image is, on its tab */
export const StreamTab = ({ image }) => image && <span className="qa-sim-stream-tab">{image.name}</span>;

/** Up to which block the runs shown went, when one stopped before the end: "up to denoise" */
export const until_label = ({ label, original, images, original_images }) => {
  const [until, before] = [images.until, original ? original_images.until : images.until];
  if (until === before) return until && `up to ${until}`;
  return [until && `${label}: up to ${until}`, before && `original: up to ${before}`].filter(Boolean).join(', ');
};

/** `file_ref`: the original run's image, another file when they didn't stop after the same block */
export const StreamFile = ({ image, file_ref, max_height, card_props }) => {
  if (!image) return <p className="qa-sim-note">The project doesn't say where runs save this image.</p>;
  // the card reads what to show in a project's configuration: this one shows the image's file
  const config = { outputs: { visualizations: [{ name: 'stream', path: image.file, path_ref: file_ref, style: { maxHeight: max_height }, one_run: true }] } };
  return <OutputCard key={image.file} {...card_props} config={config}/>;
};

/** What every image of a simulation gets: the run shown and the original one, their names and colors */
export const useCardProps = ({ project, commit, output, original, label, palette, controls, onControlsChange }) => {
  const labels = useMemo(() => ({ new: label, reference: 'original', colors: image_colors[palette] }), [label, palette]);
  return {
    project, commit, controls, onControlsChange, labels,
    output_new: output, output_ref: original ?? undefined, no_header: true, compact: true, viewable: true, keep_files: true,
  };
};

/** The page's references aren't what this screen compares: viewers only get its runs */
export const OnlyTheseRuns = ({ labels, children }) => {
  const page = useComparison();
  const comparison = useMemo(() => ({ ...page, sides: null, together: alone, labels }), [page, labels]);
  return <ProvideComparison value={comparison}>{children}</ProvideComparison>;
};

export const has_files = ({ images }) => !!(images.input || images.output);

/** For projects that don't say where the images are: what the run's card shows */
export const Visualizations = ({ project, commit, config, output, original, label, has_blocks, palette, controls, onControlsChange }) => {
  const card_props = useCardProps({ project, commit, output, original, label, palette, controls, onControlsChange });
  return <OnlyTheseRuns labels={card_props.labels}>
    <div className="qa-sim-visualizations">
      {has_blocks && <p className="qa-sim-note">The project doesn't say where runs save their images: these are the run's visualizations.</p>}
      <OutputCard {...card_props} config={config}/>
    </div>
  </OnlyTheseRuns>;
};
