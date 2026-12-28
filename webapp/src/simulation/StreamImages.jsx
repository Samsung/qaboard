// The images of the block selected: what it reads and what it writes, in the app's image viewer. After a simulation,
// each is shown with the original run's.
import { useMemo, useState, useSyncExternalStore } from "react";

import { ComparisonContext, SidesContext, TogetherContext, useComparison } from "../hooks";
import { side_color } from "../sideColors";
import { OutputCard } from "../viewers/OutputCard";

const alone = [];

const onResize = callback => {
  window.addEventListener('resize', callback);
  return () => window.removeEventListener('resize', callback);
};
const useWindowHeight = () => useSyncExternalStore(onResize, () => window.innerHeight);

const StreamImage = ({ title, streams, name, max_height, card_props }) => {
  const [picked, setPicked] = useState(null);
  const saved = streams.filter(stream => stream.file);
  const shown = saved.find(stream => stream.name === picked) ?? saved[0];
  const file = shown?.file;
  // the card reads what to show in a project's configuration: this one shows the stream's file
  const config = { outputs: { visualizations: [{ name: 'stream', path: file, style: { maxHeight: max_height } }] } };
  if (streams.length === 0) return null;
  return <section className="qa-sim-image" aria-label={`${title} of ${name}`}>
    <h4>
      {title}
      {saved.length > 1 ? saved.map(stream => <button key={stream.name} type="button" aria-pressed={stream === shown} onClick={() => setPicked(stream.name)}>{stream.name}</button>)
        : <span className="qa-sim-stream">{(shown ?? streams[0]).name}</span>}
    </h4>
    {file ? <OutputCard key={file} {...card_props} config={config}/> : <p className="qa-sim-note">The runs don't save this stream.</p>}
  </section>;
};

/**
 * `output`: the run shown, `original`: the run it was simulated from (null when it's the one shown).
 * `around`: how much of the window's height the panel doesn't have
 */
export const StreamImages = ({ project, commit, config, output, original, label, block, inputs, around, controls, onControlsChange }) => {
  const window_height = useWindowHeight();
  const labels = useMemo(() => ({ new: label, reference: 'original', colors: { new: side_color(0), reference: side_color(1) } }), [label]);
  const card_props = {
    project, commit, controls, onControlsChange, labels,
    output_new: output, output_ref: original ?? undefined, no_header: true, compact: true, viewable: true, keep_files: true,
  };
  const outputs = block?.outputs ?? alone;
  // the input and the output share the panel, without scrolling: each also has its title and the viewer's toolbar
  const n_shown = [inputs, outputs].filter(streams => streams.some(stream => stream.file)).length;
  const max_height = Math.max(140, Math.round((window_height - around - 40) / Math.max(1, n_shown)) - 110);
  const has_files = [...inputs, ...outputs].some(stream => stream.file);
  // the page's references aren't what this screen compares: viewers only get the runs above
  const page = useComparison();
  const comparison = useMemo(() => ({ ...page, sides: undefined, together: alone, labels }), [page, labels]);
  return <ComparisonContext value={comparison}><TogetherContext value={alone}><SidesContext value={null}>
    {has_files ? <>
      <StreamImage key={`in ${block.id}`} title="Input" name={block.name} streams={inputs} max_height={max_height} card_props={card_props}/>
      <StreamImage key={`out ${block.id}`} title="Output" name={block.name} streams={outputs} max_height={max_height} card_props={card_props}/>
    </> : <>
      {block && <p className="qa-sim-note">The project doesn't say where runs save this block's streams: these are the run's visualizations.</p>}
      <OutputCard {...card_props} config={config}/>
    </>}
  </SidesContext></TogetherContext></ComparisonContext>;
};
