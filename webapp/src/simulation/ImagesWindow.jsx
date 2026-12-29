// The window of a simulation's images (imagesWindow.js): the block selected in the simulation, its input next to its
// output, as large as the window. It covers the page it's in.
import { useEffect, useMemo } from "react";
import { Button, Spinner } from "@blueprintjs/core";

import { is_running } from "../runs/runStatus";
import { useLook, usePalette } from "./Palette";
import { StreamImages } from "./StreamImages";
import { useSimulationView } from "./imagesWindow";
import { useWindowSize } from "./useWindowSize";
import "./simulation.css";
import "./chrome.css";
import "./clean.css";

export const ImagesWindow = ({ id, project, commit, config }) => {
  const palette = usePalette();
  useLook();
  const [view, change] = useSimulationView(id);
  const { width, height } = useWindowSize();
  const columns = width > height && width >= 1000;
  const onControlsChange = useMemo(() => controls => change({ controls }), [change]);
  const onPick = useMemo(() => pick => change({ pick }), [change]);
  // the page behind is there for its data only
  useEffect(() => {
    const page = document.documentElement;
    page.dataset.simImages = '';
    return () => { delete page.dataset.simImages; };
  }, []);
  // the page names its tab after the commit, and again when its runs change
  const title = view && `Images · ${[view.block?.name, view.label].filter(Boolean).join(' · ')}`;
  useEffect(() => {
    if (!title) return;
    const say = () => { if (document.title !== title) document.title = title; };
    say();
    const observer = new MutationObserver(say);
    observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [title]);

  return <div className="qa-sim" data-full-screen data-testid="simulation-images-window">
    <div className="qa-sim-bar">
      <div className="qa-sim-run">
        <h2>Images {view?.block?.name}</h2>
        {view && <span>{view.output.test_input_path} · {view.label}</span>}
      </div>
      <div className="qa-sim-end">
        <Button size="small" variant="minimal" icon="import" text="Put back" title="Close this window: the images go back in the simulation" onClick={() => window.close()}/>
      </div>
    </div>
    <div className="qa-sim-sheet" data-columns={columns ? (view?.original ? 'compared' : 'even') : undefined}>
      {!view ? <div className="qa-sim-note"><Spinner size={16} style={{ display: 'inline-flex', marginRight: 8 }}/>Waiting for the simulation…</div>
        : <StreamsOf {...{ view, project, commit, config, palette, columns, onControlsChange, onPick }} height={height - 50}/>}
    </div>
  </div>;
};

/** The images of a view, or why there are none (its run isn't done, or stopped before the block): the same in the window and in the simulation */
export const StreamsOf = ({ view, ...props }) => view.output.is_pending
  ? <div className="qa-sim-note"><Spinner size={16} style={{ display: 'inline-flex', marginRight: 8 }}/>{view.label} {is_running(view.output) ? 'is running' : 'waits to start'}…</div>
  : view.not_run ? <p className="qa-sim-note">{view.not_run}</p>
  : <StreamImages {...view} {...props}/>;
