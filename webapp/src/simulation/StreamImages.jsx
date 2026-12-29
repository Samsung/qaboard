// The images of the block selected: what it reads and what it writes, in the app's image viewer. After a simulation,
// each is shown with the original run's.
import { useMemo } from "react";

import { ProvideComparison, useComparison } from "../comparison/useComparison";
import { OutputCard } from "../viewers/OutputCard";
import { image_colors } from "./Palette";

const alone = [];

// The stream shown: the one picked, else the first that runs save
export const shownStream = (streams, picked) => streams.find(stream => stream.file && stream.name === picked) ?? streams.find(stream => stream.file);

// Streams are tabs, also when there's only one: the input and the output look the same
export const StreamTabs = ({ streams, shown, onPick }) => streams.map(stream => <button
  key={stream.name}
  type="button"
  aria-pressed={stream === shown}
  disabled={!stream.file}
  title={stream.file ? undefined : "The runs don't save this stream"}
  onClick={() => onPick(stream.name)}
>{stream.name}</button>);

export const StreamFile = ({ streams, shown, max_height, card_props }) => {
  if (!shown) return <p className="qa-sim-note">The runs don't save {streams.length > 1 ? 'these streams' : 'this stream'}.</p>;
  // the card reads what to show in a project's configuration: this one shows the stream's file
  const config = { outputs: { visualizations: [{ name: 'stream', path: shown.file, style: { maxHeight: max_height }, one_run: true }] } };
  return <OutputCard key={shown.file} {...card_props} config={config}/>;
};

const StreamImage = ({ title, streams, name, picked, onPick, max_height, card_props }) => {
  if (streams.length === 0) return null;
  const shown = shownStream(streams, picked);
  return <section className="qa-sim-image" aria-label={`${title} of ${name}`}>
    <h4>
      {title}
      <StreamTabs {...{ streams, shown, onPick }}/>
    </h4>
    <StreamFile {...{ streams, shown, max_height, card_props }}/>
  </section>;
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

export const has_files = ({ inputs, block }) => [...inputs, ...block?.outputs ?? alone].some(stream => stream.file);
export const pick_key = (side, block) => `${side} ${block?.id}`;

/**
 * `output`: the run shown, `original`: the run it was simulated from (null when it's the one shown).
 * `picks`: the stream people chose, by block and side: {"in denoise": "raw"}, `onPick(picks)`: the one that changed.
 * `height`: the room there is, for the input and the output one under the other
 */
export const StreamImages = ({ project, commit, config, output, original, label, block, inputs, picks, onPick, height, palette, controls, onControlsChange }) => {
  const card_props = useCardProps({ project, commit, output, original, label, palette, controls, onControlsChange });
  const outputs = block?.outputs ?? alone;
  // without scrolling: each also has its title, and the viewer's toolbar and values
  const n_shown = [inputs, outputs].filter(streams => streams.some(stream => stream.file)).length;
  const max_height = Math.max(140, Math.round(height / Math.max(1, n_shown)) - 140);
  const image_of = (title, side, streams) => {
    const key = pick_key(side, block);
    return <StreamImage key={key} title={title} name={block?.name} streams={streams} picked={picks[key]} onPick={stream => onPick({ [key]: stream })} max_height={max_height} card_props={card_props}/>;
  };
  return <OnlyTheseRuns labels={card_props.labels}>
    {has_files({ inputs, block }) ? <>
      {image_of('Input', 'in', inputs)}
      {image_of('Output', 'out', outputs)}
    </> : <div className="qa-sim-visualizations">
      {block && <p className="qa-sim-note">The project doesn't say where runs save this block's streams: these are the run's visualizations.</p>}
      <OutputCard {...card_props} config={config}/>
    </div>}
  </OnlyTheseRuns>;
};
