// The window of a simulation's images (imagesWindow.js): the block selected in the simulation, its input next to its
// output, as large as the window. It covers the page it's in.
// Under its caption, one toolbar for the image selected: its viewer puts its tools there, its analysis under the images
// and its values in the last line (`outside`). The input is large, small on the left, or folded in a strip along the side.
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { Button, Spinner } from "@blueprintjs/core";

import { is_running } from "../runs/runStatus";
import { usePrefsStore } from "../stores/prefs";
import { ImageViewerOutside } from "../viewers/images/outside";
import { PalettePicker, tile_colors } from "./Palette";
import { PixelSign } from "./PixelIcons";
import { OnlyTheseRuns, StreamFile, StreamImages, StreamTabs, has_files, pick_key, shownStream, useCardProps } from "./StreamImages";
import { useSimulationView } from "./imagesWindow";
import { useWindowSize } from "./useWindowSize";
import "./simulation.css";
import "./chrome.css";
import "./clean.css";

export const ImagesWindow = ({ id, project, commit, config, palette, look }) => {
  const [view, change] = useSimulationView(id);
  const onControlsChange = useMemo(() => controls => change({ controls }), [change]);
  const onPick = useMemo(() => pick => change({ pick }), [change]);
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

  return <ImagesPage {...{ view, project, commit, config, palette, look, onControlsChange, onPick }} testid="simulation-images-window">
    <Button size="small" variant="minimal" icon="import" text="Put back" title="Close this window: the images go back in the simulation" onClick={() => window.close()}/>
  </ImagesPage>;
};

/** The images over the whole page: of their own window, or of the simulation (their full screen). `children`: the button that leaves them */
export const ImagesPage = ({ view, project, commit, config, palette, look, onControlsChange, onPick, testid, children }) => {
  const { height } = useWindowSize();
  // the page behind is there for its data only
  useEffect(() => {
    const page = document.documentElement;
    page.dataset.simImages = '';
    return () => { delete page.dataset.simImages; };
  }, []);

  return <div className="qa-sim" data-full-screen data-testid={testid}>
    <div className="qa-sim-bar">
      <div className="qa-sim-run">
        <h2>Images {view?.block?.name}</h2>
        {view && <span>{view.output.test_input_path} · {view.label}</span>}
      </div>
      <PalettePicker {...{ palette, look }}/>
      <div className="qa-sim-end">{children}</div>
    </div>
    {!view ? <div className="qa-sim-sheet qa-sim-note"><Spinner size={16} style={{ display: 'inline-flex', marginRight: 8 }}/>Waiting for the simulation…</div>
      : view.output.is_pending || view.not_run || !has_files(view)
        ? <div className="qa-sim-sheet"><StreamsOf {...{ view, project, commit, config, palette, onControlsChange, onPick }} height={height - 50}/></div>
        : <Images {...view} {...{ project, commit, palette, onControlsChange, onPick }}/>}
  </div>;
};

// the viewer's names of its icons
const icons = Object.fromEntries(Object.entries({
  'split-columns': 'side_by_side', 'drag-handle-vertical': 'wipe', media: 'single', contrast: 'difference',
  comparison: 'compare_with', document: 'compare_with', exchange: 'swap', 'eye-off': 'blind', 'eye-open': 'blind',
  detection: 'regions', flash: 'adjust', clipped: 'burned', numerical: 'values', 'timeline-area-chart': 'histogram',
  search: 'zoom', 'actual-size': 'actual_size', duplicate: 'copy', 'key-command': 'keyboard', fullscreen: 'screen',
  sensor: 'sensor', 'region-diffs': 'region_diffs', 'region-presets': 'eye', 'timeline-line-chart': 'profile', th: 'table',
}).map(([icon, name]) => [icon, <PixelSign key={icon} name={name}/>]));
const not_selected = { tools: null, values: null, analysis: null };
// between the images compared: each lies on its own sheet, with a border (simulation.css)
// (as wide as at the sides of a page, --around, with the borders of two sheets)
const gap = 27;
const sheet_tabs_height = 33;

// The room there is for the images in a frame: what its tabs and its page's edges leave. Its content doesn't change it
const useRoom = () => {
  const [element, setElement] = useState(null);
  const [height, setHeight] = useState(null);
  useEffect(() => {
    if (!element) return;
    const measure = () => {
      const [tabs, page] = element.children;
      const { paddingTop, paddingBottom } = getComputedStyle(page);
      setHeight(element.clientHeight - tabs.offsetHeight - (parseFloat(paddingTop) || 0) - (parseFloat(paddingBottom) || 0));
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  return [setElement, height];
};

// An image, or two when they're compared, on a page as wide as they are. A click selects it, but not on the arrows that resize it
// `on_sheet`: the page's tab is its title, and the streams are tabs of the image's sheet, like the names of images compared
const Frame = ({ title, name, selected, onSelect, outside, after, on_sheet, tileColors, ...streams }) => {
  const [room, height] = useRoom();
  const [width, onStageWidth] = useState(null);
  const around = useMemo(() => ({ ...(selected ? outside : not_selected), gap, evenly: true, tileColors, onStageWidth }), [selected, outside, tileColors]);
  const select = event => { if (!event.target.closest('.qa-sim-folds')) onSelect(); };
  return <section ref={room} className="qa-sim-panel qa-sim-frame" aria-label={`${title} of ${name}`} data-selected={selected || undefined} style={streams.shown && width ? { '--images': `${width}px` } : undefined} onPointerDownCapture={select} onFocusCapture={select}>
    <h3><strong className={on_sheet ? 'qa-sim-page-tab' : undefined}>{title}</strong>{!on_sheet && <StreamTabs {...streams}/>}{after}</h3>
    <div className="qa-sim-room">
      {on_sheet && <div className="qa-sim-sheet-tabs"><StreamTabs {...streams}/></div>}
      <ImageViewerOutside value={around}>
        {height !== null && <StreamFile {...streams} max_height={Math.max(100, height - (on_sheet ? sheet_tabs_height : 0))}/>}
      </ImageViewerOutside>
    </div>
  </section>;
};

const Arrow = ({ to }) => <svg width="4" height="7" viewBox="0 0 4 7" shapeRendering="crispEdges" aria-hidden style={{ transform: { left: 'scaleX(-1)', down: 'rotate(90deg)' }[to] }}>
  <path fill="currentColor" d="M0 0h1v7h-1zM1 1h1v5h-1zM2 2h1v3h-1zM3 3h1v1h-1z"/>
</svg>;

const Images = ({ project, commit, output, original, label, block, inputs, picks, onPick, palette, controls, onControlsChange }) => {
  const card_props = useCardProps({ project, commit, output, original, label, palette, controls, onControlsChange });
  const saved_size = usePrefsStore(state => state.simulationInput);
  const setSize = usePrefsStore(state => state.setSimulationInput);
  const showAnalysis = usePrefsStore(state => state.simulationAnalysis);
  const onShowAnalysisChange = usePrefsStore(state => state.setSimulationAnalysis);
  const [selection, setSelection] = useState('out');
  const [tools, setTools] = useState(null);
  const [values, setValues] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  // under the images: the regions of interest, or the analysis
  const [showRegions, onShowRegionsChange] = useState(false);
  const outside = useMemo(() => ({ tools, values, analysis, icons, showAnalysis, onShowAnalysisChange, showRegions, onShowRegionsChange }), [tools, values, analysis, showAnalysis, onShowAnalysisChange, showRegions]);
  const size = inputs.length === 0 ? 'none' : ['small', 'closed'].includes(saved_size) ? saved_size : 'large';
  const selected = selection === 'in' && ['large', 'small'].includes(size) ? 'in' : 'out';
  const frame_of = (title, side, streams) => {
    const key = pick_key(side, block);
    return { title, name: block?.name, streams, shown: shownStream(streams, picks[key]), onPick: stream => onPick({ [key]: stream }), selected: selected === side, onSelect: () => setSelection(side), outside };
  };
  // Without the panel, a large input would leave the output as small, in the middle of empty space: it's small meanwhile
  const has_panel = !!(showAnalysis || showRegions);
  const had_panel = useRef(has_panel);
  const shrunk = useRef(false);
  const fitInput = useEffectEvent(() => {
    if (had_panel.current === has_panel) return;
    had_panel.current = has_panel;
    if (!has_panel && size === 'large') setSize('small');
    else if (has_panel && shrunk.current && size === 'small') setSize('large');
    shrunk.current = !has_panel && size === 'large';
  });
  useEffect(() => fitInput(), [has_panel]);
  const resize = (to, arrow, title) => <button type="button" className="qa-sim-fold" title={title} aria-label={title} onClick={() => setSize(to)}><Arrow to={arrow}/></button>;
  return <OnlyTheseRuns labels={card_props.labels}>
    <div className="qa-sim-tools" ref={setTools}/>
    <div className="qa-sim-frames" data-input={size} data-compared={!!original || undefined}>
      {/* the same run's: what it's compared with is picked in its tools */}
      {['large', 'small'].includes(size) && <Frame
        {...frame_of('Input', 'in', inputs)}
        on_sheet
        card_props={{ ...card_props, output_ref: undefined, labels: { ...card_props.labels, new: 'Input' } }}
        after={<span className="qa-sim-folds">
          {size === 'large' ? resize('small', 'left', 'Make the input small') : <>
            {resize('closed', 'left', 'Fold the input to the side')}
            {resize('large', 'right', 'Make the input large')}
          </>}
        </span>}
      />}
      {size === 'closed' && <button type="button" className="qa-sim-strip" title="Show the input" onClick={() => setSize('small')}><Arrow to="right"/>Input</button>}
      <Frame
        {...frame_of('Output', 'out', block?.outputs ?? [])}
        tileColors={tile_colors[palette]}
        card_props={card_props}
      />
    </div>
    <div className="qa-sim-panel qa-sim-analysis" ref={setAnalysis} hidden={!has_panel}>
      <button type="button" className="qa-sim-fold" title="Fold this panel: the images get larger. Histogram, in the tools, opens it again" aria-label="Fold the panel" onClick={() => {
        onShowRegionsChange(false);
        onShowAnalysisChange(false);
      }}><Arrow to="down"/></button>
    </div>
    <div className="qa-sim-status" ref={setValues}/>
  </OnlyTheseRuns>;
};

/**
 * The same in the simulation, where there is little room: the input is over the output and folds in its title, the tools are
 * in a column at the right, and the analysis opens under the output, in the place of the input.
 */
export const PanelImages = ({ project, commit, output, original, label, block, inputs, picks, onPick, palette, controls, onControlsChange }) => {
  const card_props = useCardProps({ project, commit, output, original, label, palette, controls, onControlsChange });
  const shows_input = usePrefsStore(state => state.simulationPanelInput);
  const setShowsInput = usePrefsStore(state => state.setSimulationPanelInput);
  const [selection, setSelection] = useState('out');
  const [tools, setTools] = useState(null);
  const [values, setValues] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [showAnalysis, setShowAnalysis] = useState(false);
  const [showRegions, setShowRegions] = useState(false);
  // the input that the analysis folded: it comes back with its end
  const [folded, setFolded] = useState(false);
  const has_panel = !!(showAnalysis || showRegions);
  const input_open = shows_input && !folded;
  const selected = selection === 'in' && input_open && inputs.length > 0 ? 'in' : 'out';
  const outside = useMemo(() => {
    // (that of the input is under the input: both stay)
    const opens = (open, still) => {
      if (open && !has_panel) setFolded(selected === 'out');
      else if (!open && !still) setFolded(false);
    };
    return {
      tools, values, analysis, icons,
      showAnalysis, onShowAnalysisChange: shows => { setShowAnalysis(shows); opens(shows, showRegions); },
      showRegions, onShowRegionsChange: shows => { setShowRegions(shows); opens(shows, showAnalysis); },
    };
  }, [tools, values, analysis, showAnalysis, showRegions, has_panel, selected]);
  const toggleInput = () => {
    setShowsInput(!input_open);
    setFolded(false);
  };
  const frame_of = (title, side, streams) => {
    const key = pick_key(side, block);
    return { title, name: block?.name, streams, shown: shownStream(streams, picks[key]), onPick: stream => onPick({ [key]: stream }), selected: selected === side, onSelect: () => setSelection(side), outside };
  };
  const input = frame_of('Input', 'in', inputs);
  const fold = <button type="button" className="qa-sim-sign-fold" aria-expanded={input_open} aria-label={`${input_open ? 'Hide' : 'Show'} the input`} title={`${input_open ? 'Hide' : 'Show'} the input`} onClick={toggleInput}><PixelSign name={input_open ? 'minus' : 'plus'}/></button>;
  return <OnlyTheseRuns labels={card_props.labels}>
    <div className="qa-sim-docked">
      <div className="qa-sim-docked-images">
        <div className="qa-sim-frames" data-stacked>
          {inputs.length > 0 && (input_open ? <Frame
            {...input}
            card_props={{ ...card_props, output_ref: undefined, labels: { ...card_props.labels, new: 'Input' } }}
            after={<span className="qa-sim-folds">{fold}</span>}
          /> : <div className="qa-sim-folded"><strong>Input</strong> {input.shown?.name}{fold}</div>)}
          <Frame
            {...frame_of('Output', 'out', block?.outputs ?? [])}
            tileColors={tile_colors[palette]}
            card_props={card_props}
          />
        </div>
        <div className="qa-sim-panel qa-sim-analysis" ref={setAnalysis} hidden={!has_panel}>
          <button type="button" className="qa-sim-fold" title="Close it: the images get larger" aria-label="Fold the panel" onClick={() => {
            setShowRegions(false);
            setShowAnalysis(false);
            setFolded(false);
          }}><Arrow to="down"/></button>
        </div>
        <div className="qa-sim-values" ref={setValues}/>
      </div>
      <div className="qa-sim-tools" ref={setTools}/>
    </div>
  </OnlyTheseRuns>;
};

/** The images of a view, or why there are none (its run isn't done, or stopped before the block): the same in the window and in the simulation */
export const StreamsOf = ({ view, ...props }) => view.output.is_pending
  ? <div className="qa-sim-note"><Spinner size={16} style={{ display: 'inline-flex', marginRight: 8 }}/>{view.label} {is_running(view.output) ? 'is running' : 'waits to start'}…</div>
  : view.not_run ? <p className="qa-sim-note">{view.not_run}</p>
  : <StreamImages {...view} {...props}/>;
