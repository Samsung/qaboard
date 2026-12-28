// Fields of numbers (simulations, elevations, weather, images of the sky, any 2D array) next to the reference's: the same colors
// for the same values, and their difference in the field's own unit. Docs: /docs/viewers#fields
//
// It's the image viewer, with images drawn from numbers: its modes, zoom, keys and overlays (regions...) are the same as
// for images. What's particular to numbers is here and in FieldHeader.jsx: which variable, the color scale, the difference
// and its statistics, the values under the pointer. Reading and computing happen in a worker (engine.js).
import { useState } from "react";
import { Button } from "@blueprintjs/core";

import { ImageViewer } from "../../image-viewer";
import "../images/image-viewer-theme.css";
import { useLabels } from "../../comparison/useComparison";
import { is_running } from "../../runs/runStatus";
import { at_most } from "../../utils/atMost";
import { is_same_data } from "../../utils/sameData";
import { loadable } from "../../utils/loadable";
import { run_file_url } from "../../utils/paths";
import { ViewerError, ViewerLoading } from "../ViewerStates";
import { get_values, load_tile, useFieldFile, usePlanes } from "./client";
import { DEFAULT_COLORMAP, DIVERGING, known_colormap } from "./colors";
import { FieldHeader } from "./FieldHeader";
import { default_window } from "./plane";
import { matching_plane } from "./select";
import { NOT_A_FIELD } from "./not_a_field";
import styles from "./fields.module.css";

const TextViewer = loadable(() => import('../textViewer'), { fallback: () => <ViewerLoading/> });

// Larger files wait for a click: they're downloaded whole
const ASK_ABOVE = 300 * 1e6;

const has_file = (manifest, file) => !!file && (!manifest || !!manifest[file]);

const FieldViewer = ({
  output_new, output_ref, path, path_ref = path, manifests, style, labels: labels_, fullscreen, image_mode, onControlsChange,
  // the file was picked by a name that other files have
  fallback_to_text,
  window: initial_window,
  colormap: initial_colormap = DEFAULT_COLORMAP,
  unit,
  variable: initial_variable,
  // the app shows the file by itself (runView.js): nobody said it's a field
  automatic,
}) => {
  const labels = useLabels(labels_);
  const [accepted, setAccepted] = useState(false);
  const size = Math.max(manifests?.new?.[path]?.st_size ?? 0, output_ref ? manifests?.reference?.[path_ref]?.st_size ?? 0 : 0);
  const enabled = size <= ASK_ABOVE || accepted;
  // identical files: one is enough, the card says it
  const identical = is_same_data(path, manifests?.new?.[path], manifests?.reference?.[path_ref]);
  const has_reference = !!output_ref && !identical && has_file(manifests?.reference, path_ref);
  const file_new = useFieldFile(run_file_url(output_new, path), { is_running: is_running(output_new), enabled });
  const file_ref = useFieldFile(has_reference ? run_file_url(output_ref, path_ref) : undefined, { is_running: is_running(output_ref), enabled });

  const [variable_chosen, setVariable] = useState(initial_variable ?? null);
  // by variable: the indices of its steps
  const [steps, setSteps] = useState({});
  const [window_chosen, setWindow] = useState(Array.isArray(initial_window) && initial_window.length === 2 ? initial_window.map(Number) : null);
  const [colormap, setColormap] = useState(initial_colormap);
  const [reach_chosen, setReach] = useState(null);
  const [local_mode, setLocalMode] = useState(undefined);

  const variables = file_new.data?.variables;
  const index = Math.max(0, variables?.findIndex(({ name }) => name === variable_chosen) ?? 0);
  const variable = variables?.[index];
  const at = variable ? variable.steps.map(({ size: n }, i) => Math.min(n - 1, steps[variable.name]?.[i] ?? 0)) : null;
  const match = variable && file_ref.data ? matching_plane(variable, at, file_ref.data.variables) : null;
  const names = { first: labels?.new ?? 'new', second: labels?.reference ?? 'reference' };
  // both together: never a time step of one next to another step of the other
  const waits = file_ref.isPending && file_ref.isFetching;
  const planes = usePlanes(
    variable && !waits ? { file: file_new.data.id, variable: index, at } : null,
    match && !match.missing ? { file: file_ref.data.id, variable: match.variable, at: match.at } : null,
    names,
  );

  if (!enabled) return <div className={styles.large}>
    <code>{path}</code> is large ({Math.round(size / 1e6)} MB): the browser downloads it whole to show it.
    <Button size="small" icon="eye-open" text="Show it" onClick={() => setAccepted(true)}/>
  </div>;
  if (fallback_to_text && file_new.error?.message === NOT_A_FIELD)
    return <TextViewer output_new={output_new} output_ref={output_ref} path={path} path_ref={path_ref} manifests={manifests} labels={labels_}/>;
  if (automatic && file_new.error?.unreadable) return <div className={styles.quiet}><code>{path}</code> isn't drawn. {file_new.error.message}</div>;
  if (file_new.isError) return <ViewerError path={path} error={file_new.error}/>;
  if (planes.isError) return <ViewerError path={path} error={planes.error}/>;
  if (!planes.data) return <ViewerLoading height={style?.height}/>;

  const { first, second, difference } = planes.data;
  const window = window_chosen ?? default_window([first.stats, second?.stats]);
  const reach = reach_chosen ?? (Math.abs(difference?.stats?.largest ?? 0) || 1);
  const colors = known_colormap(colormap);
  const image = (plane, label, color, href) => ({
    key: JSON.stringify([plane.ref, window, colors]),
    tiles: {
      width: plane.width,
      height: plane.height,
      load: tile => load_tile({ first: plane.ref, ...tile, window, colormap: colors }),
    },
    ref: plane.ref,
    label,
    color: color?.hex,
    textColor: color?.text,
    href,
  });
  const notes = [
    file_ref.isError && `${path_ref} of ${names.second} can't be shown: ${file_ref.error.message}`,
    match?.missing && `${names.second} ${match.missing}`,
    ...(file_new.data.refused ?? []),
  ].filter(Boolean);

  return <div className={`field-viewer ${styles.viewer}`} data-state="ready">
    <ImageViewer
      className="qaboard-image-viewer"
      style={{ width: fullscreen ? '100%' : at_most(style?.width), maxWidth: '100%' }}
      image={image(first, names.first, labels?.colors?.new, run_file_url(output_new, path))}
      reference={second ? image(second, names.second, labels?.colors?.reference, run_file_url(output_ref, path_ref)) : null}
      quietToolbar
      mode={(onControlsChange ? image_mode : local_mode) ?? 'side-by-side'}
      onModeChange={value => (onControlsChange ? onControlsChange({ image_mode: value, diff: undefined }) : setLocalMode(value))}
      // the same input's images and fields are synced
      syncKey={output_new.test_input_path ?? null}
      maxHeight={height => height - (fullscreen ? 160 : 320)}
      getPixels={get_values}
      numeric={{
        refused: difference?.refused ?? null,
        differenceKey: String(reach),
        getDifferenceTile: (a, b, tile) => load_tile({ first: a.ref, second: b.ref, ...tile, window: [-reach, reach], colormap: DIVERGING }),
        renderHeader: props => <FieldHeader
          {...props}
          variables={variables}
          variable={variable}
          at={at}
          onVariable={setVariable}
          onStep={(i, value) => setSteps({ ...steps, [variable.name]: at.map((k, n) => (n === i ? value : k)) })}
          planes={{ a: first, b: second }}
          difference={difference}
          window={window}
          onWindow={setWindow}
          is_auto={!window_chosen}
          colormap={colors}
          onColormap={setColormap}
          reach={reach}
          onReach={setReach}
          is_auto_reach={reach_chosen === null}
          notes={notes}
          unit={unit ? String(unit) : undefined}
        />,
      }}
    />
  </div>;
};

export default FieldViewer;
