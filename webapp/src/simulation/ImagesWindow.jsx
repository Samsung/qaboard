// The window of a simulation's images (imagesWindow.js): those of the run shown in the simulation, its input next to its
// output, as large as the window. It covers the page it's in.
// Under its caption, one toolbar for the image selected: its viewer puts its tools there, its analysis under the images
// and its values in the last line (`outside`). The input is large, small on the left, or folded in a strip along the side.
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button, Spinner } from "@blueprintjs/core";

import { is_running } from "../runs/runStatus";
import { usePrefsStore } from "../stores/prefs";
import { ImageViewerOutside } from "../viewers/images/outside";
import { PalettePicker, tile_colors } from "./Palette";
import { Arrow, PixelSign } from "./PixelIcons";
import { OnlyTheseRuns, StreamFile, StreamTab, Visualizations, has_files, until_label, useCardProps } from "./StreamImages";
import { useSimulationView } from "./imagesWindow";
import "./simulation.css";
import "./chrome.css";
import "./clean.css";
import "./night.css";

export const ImagesWindow = ({ id, project, commit, config, palette, look }) => {
  const [view, change] = useSimulationView(id);
  const onControlsChange = useMemo(() => controls => change({ controls }), [change]);
  // the page names its tab after the commit, and again when its runs change
  const title = view && `Images · ${view.label}`;
  useEffect(() => {
    if (!title) return;
    const say = () => { if (document.title !== title) document.title = title; };
    say();
    const observer = new MutationObserver(say);
    observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [title]);

  const fullScreen = usePageFullScreen();

  return <ImagesPage {...{ view, project, commit, config, palette, look, onControlsChange, fullScreen }} testid="simulation-images-window">
    <Button size="small" variant="minimal" icon="import" text="Put back" title="Close this window: the images go back in the simulation" onClick={() => window.close()}/>
  </ImagesPage>;
};

// The window as large as the screen, as it is: all its images with their tools
const usePageFullScreen = () => {
  const [on, setOn] = useState(false);
  useEffect(() => {
    const onScreenChange = () => setOn(document.fullscreenElement === document.documentElement);
    document.addEventListener('fullscreenchange', onScreenChange);
    return () => document.removeEventListener('fullscreenchange', onScreenChange);
  }, []);
  return useMemo(() => document.fullscreenEnabled ? {
    on, onChange: shows => shows ? document.documentElement.requestFullscreen() : document.exitFullscreen(),
  } : undefined, [on]);
};

/** The images over the whole page: of their own window, or of the simulation (their full screen). `children`: the button that leaves them. `fullScreen`: what the tools' button does, see the viewer's `outside` */
export const ImagesPage = ({ view, project, commit, config, palette, look, onControlsChange, fullScreen, testid, children }) => {
  // the page behind is there for its data only
  useEffect(() => {
    const page = document.documentElement;
    page.dataset.simImages = '';
    return () => { delete page.dataset.simImages; };
  }, []);

  return <div className="qa-sim" data-full-screen data-testid={testid}>
    <div className="qa-sim-bar">
      <div className="qa-sim-run">
        <h2>Images</h2>
        {view && <span>{view.output.test_input_path} · {view.label}</span>}
      </div>
      <PalettePicker {...{ palette, look }}/>
      <div className="qa-sim-end">{children}</div>
    </div>
    {!view ? <div className="qa-sim-sheet qa-sim-note"><Spinner size={16} style={{ display: 'inline-flex', marginRight: 8 }}/>Waiting for the simulation…</div>
      : view.output.is_pending || !has_files(view)
        ? <div className="qa-sim-sheet"><StreamsOf {...{ view, project, commit, config, palette, onControlsChange }}/></div>
        : <Images {...view} {...{ project, commit, palette, onControlsChange, fullScreen }}/>}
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
const not_selected = { tools: null, values: null, analysis: null, icons };
// between the images compared. In the simulation, with little room, as much as at the sides of a page: --around (simulation.css)
const wide_gap = 27;
const small_gap = 12;
// between the input and the output, one over the other (simulation.css)
const stacked_gap = 4;
const names_height = 24;
const difference_height = 30;
// in the simulation, over the output alone: what the viewer says about the run
const alone_margin = 14;

// The room there is for the images in a frame: what its tabs and its page's edges leave. Its content doesn't change it
// `share`: when frames are one over the other, each as high as its images: the second has up to "half", the first the "rest"
const useRoom = share => {
  const [element, setElement] = useState(null);
  const [height, setHeight] = useState(null);
  useEffect(() => {
    if (!element) return;
    const measure = () => {
      const [tabs, page] = element.children;
      const { paddingTop, paddingBottom } = getComputedStyle(page);
      const all = element.parentElement;
      const free = share ? all.clientHeight - parseFloat(getComputedStyle(all).paddingBottom || 0) - stacked_gap : 0;
      const its_height = share === 'half' ? free / 2 : share === 'rest' ? free - all.lastElementChild.offsetHeight : element.clientHeight;
      setHeight(its_height - tabs.offsetHeight - (parseFloat(paddingTop) || 0) - (parseFloat(paddingBottom) || 0));
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    for (const measured of share ? [element.parentElement, element.parentElement.lastElementChild] : [element]) observer.observe(measured);
    return () => observer.disconnect();
  }, [element, share]);
  return [setElement, height];
};

// An image, or two when they're compared, on a page as wide as they are. A click selects it, but not on the arrows that resize it
// `beside`: the image is at the height of the output's (simulation.css), under the room of its names and of the difference's settings. `onSize(width, height)`: of the images
// `until`: up to which block the runs went, when they stopped before the end
const Frame = ({ title, name, selected, onSelect, outside, sensor, after, beside, onSize, gap = wide_gap, share, alone, until, tileColors, ...file }) => {
  const [room, height] = useRoom(share);
  const [width, setWidth] = useState(null);
  const onStageSize = useMemo(() => (width, height) => {
    setWidth(width);
    onSize?.(width, height);
  }, [onSize]);
  // (the output stays alone while the tools are the input's)
  const { withoutReference, onWithoutReferenceChange } = outside;
  const around = useMemo(() => ({ ...(selected ? outside : not_selected), withoutReference, onWithoutReferenceChange, sensor, gap, evenly: true, tileColors, onStageSize }), [selected, outside, withoutReference, onWithoutReferenceChange, sensor, tileColors, onStageSize, gap]);
  // (what its viewer puts elsewhere, e.g. its sensor's settings, isn't the image)
  const select = event => { if (event.currentTarget.contains(event.target) && !event.target.closest('.qa-sim-folds')) onSelect(); };
  return <section ref={room} className="qa-sim-panel qa-sim-frame" aria-label={`${title} of ${name}`} data-selected={selected || undefined} style={file.image && width ? { '--images': `${width}px` } : undefined} onPointerDownCapture={select} onFocusCapture={select}>
    <h3><strong>{title}</strong><StreamTab image={file.image}/>{until && <small className="qa-sim-until" title={until}>{until}</small>}{after}</h3>
    <div className="qa-sim-room">
      <ImageViewerOutside value={around}>
        {height !== null && <StreamFile {...file} max_height={Math.max(100, height - (beside ? names_height + difference_height : alone ? alone_margin : 0))}/>}
      </ImageViewerOutside>
    </div>
  </section>;
};


/**
 * The sensor's settings (pattern, black level...) are about the raw image: the button is the input's, whichever image is
 * selected. {input, output: what their viewers get, button: in its place when the input doesn't show: it shows it}
 * Without an input, it's the selected image's, as in other pages.
 */
const useSensor = ({ has_input, input_open, openInput }) => {
  const [element, place] = useState(null);
  const [open, onOpenChange] = useState(false);
  const [input, output] = useMemo(() => has_input ? [{ place, element, open, onOpenChange }, { place }] : [], [has_input, element, open]);
  const button = has_input && !input_open && element && createPortal(<span className="qiv-sensor-tool">
    <button type="button" className="qiv-button" title="The sensor of the input: its pattern, black level... It shows the input" onClick={() => {
      openInput();
      onOpenChange(true);
    }}>{icons.sensor}<span>Sensor</span></button>
  </span>, element);
  return { input, output, button };
};

// The output's menu of what it's compared with also offers it alone, without the original run's: the same in the simulation and in its window
const useOutputAlone = () => {
  const withoutReference = usePrefsStore(state => state.simulationOutputAlone);
  const onWithoutReferenceChange = usePrefsStore(state => state.setSimulationOutputAlone);
  return { withoutReference, onWithoutReferenceChange };
};

const Images = ({ project, commit, output, original, label, images, original_images, palette, controls, onControlsChange, fullScreen }) => {
  const card_props = useCardProps({ project, commit, output, original, label, palette, controls, onControlsChange });
  const saved_size = usePrefsStore(state => state.simulationInput);
  const setSize = usePrefsStore(state => state.setSimulationInput);
  const showAnalysis = usePrefsStore(state => state.simulationAnalysis);
  const onShowAnalysisChange = usePrefsStore(state => state.setSimulationAnalysis);
  const { withoutReference, onWithoutReferenceChange } = useOutputAlone();
  const [selection, setSelection] = useState('out');
  const [tools, setTools] = useState(null);
  const [values, setValues] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [output_height, setOutputHeight] = useState(0);
  const [input_height, setInputHeight] = useState(0);
  const onInputSize = useMemo(() => (_, height) => setInputHeight(height), []);
  const onOutputSize = useMemo(() => (_, height) => setOutputHeight(height), []);
  // under the images: the regions of interest, or the analysis
  const [showRegions, onShowRegionsChange] = useState(false);
  const outside = useMemo(() => ({ tools, values, analysis, icons, showAnalysis, onShowAnalysisChange, showRegions, onShowRegionsChange, withoutReference, onWithoutReferenceChange, fullScreen }), [tools, values, analysis, showAnalysis, onShowAnalysisChange, showRegions, withoutReference, onWithoutReferenceChange, fullScreen]);
  const size = !images.input ? 'none' : ['small', 'closed'].includes(saved_size) ? saved_size : 'large';
  const selected = selection === 'in' && ['large', 'small'].includes(size) ? 'in' : 'out';
  const frame_of = (title, side, image) => ({ title, name: label, image, selected: selected === side, onSelect: () => setSelection(side), outside });
  const sensor = useSensor({ has_input: !!images.input, input_open: size !== 'closed', openInput: () => setSize('small') });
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
    {sensor.button}
    <div className="qa-sim-frames" data-input={size} data-compared={(!!original && !withoutReference) || undefined} style={{ '--output-height': `${output_height}px`, '--input-height': `${['large', 'small'].includes(size) ? input_height : 0}px` }}>
      {/* the same run's: what it's compared with is picked in its tools */}
      {['large', 'small'].includes(size) && <Frame
        {...frame_of('Input', 'in', images.input)}
        sensor={sensor.input}
        beside={!!original && !withoutReference}
        onSize={onInputSize}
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
        {...frame_of('Output', 'out', images.output)}
        sensor={sensor.output}
        onSize={onOutputSize}
        file_ref={original ? original_images.output?.file : undefined}
        until={until_label({ label, original: withoutReference ? null : original, images, original_images })}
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
 * in a window at the right of the simulation (`tools`: its element), and the analysis opens under the output, in the place of the input.
 */
export const PanelImages = ({ tools, project, commit, output, original, label, images, original_images, palette, controls, onControlsChange, fullScreen }) => {
  const card_props = useCardProps({ project, commit, output, original, label, palette, controls, onControlsChange });
  const shows_input = usePrefsStore(state => state.simulationPanelInput);
  const setShowsInput = usePrefsStore(state => state.setSimulationPanelInput);
  const { withoutReference, onWithoutReferenceChange } = useOutputAlone();
  const [selection, setSelection] = useState('out');
  const [values, setValues] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [showAnalysis, setShowAnalysis] = useState(false);
  const [showRegions, setShowRegions] = useState(false);
  // the input that the analysis folded: it comes back with its end
  const [folded, setFolded] = useState(false);
  const has_panel = !!(showAnalysis || showRegions);
  const input_open = shows_input && !folded;
  const selected = selection === 'in' && input_open && images.input ? 'in' : 'out';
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
      withoutReference, onWithoutReferenceChange, fullScreen,
    };
  }, [tools, values, analysis, showAnalysis, showRegions, has_panel, selected, withoutReference, onWithoutReferenceChange, fullScreen]);
  const toggleInput = () => {
    setShowsInput(!input_open);
    setFolded(false);
  };
  const frame_of = (title, side, image) => ({ title, name: label, image, selected: selected === side, onSelect: () => setSelection(side), outside });
  const input = frame_of('Input', 'in', images.input);
  const sensor = useSensor({ has_input: !!images.input, input_open, openInput: toggleInput });
  const fold = <button type="button" className="qa-sim-sign-fold" aria-expanded={input_open} aria-label={`${input_open ? 'Hide' : 'Show'} the input`} title={`${input_open ? 'Hide' : 'Show'} the input`} onClick={toggleInput}><PixelSign name={input_open ? 'minus' : 'plus'}/></button>;
  return <OnlyTheseRuns labels={card_props.labels}>
    {sensor.button}
    <div className="qa-sim-docked">
      <div className="qa-sim-docked-images">
        <div className="qa-sim-frames" data-stacked>
          {images.input && (input_open ? <Frame
            {...input}
            share="rest"
            sensor={sensor.input}
            card_props={{ ...card_props, output_ref: undefined, labels: { ...card_props.labels, new: 'Input' } }}
            after={<span className="qa-sim-folds">{fold}</span>}
          /> : <div className="qa-sim-folded"><strong>Input</strong> {images.input.name}{fold}</div>)}
          <Frame
            {...frame_of('Output', 'out', images.output)}
            sensor={sensor.output}
            gap={small_gap}
            share={images.input && input_open ? 'half' : undefined}
            alone={!original || withoutReference}
            file_ref={original ? original_images.output?.file : undefined}
            until={until_label({ label, original: withoutReference ? null : original, images, original_images })}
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
    </div>
  </OnlyTheseRuns>;
};

/** What there is without images: the run isn't done, or the project doesn't say where they are. The same in the window and in the simulation */
export const StreamsOf = ({ view, ...props }) => view.output.is_pending
  ? <div className="qa-sim-note"><Spinner size={16} style={{ display: 'inline-flex', marginRight: 8 }}/>{view.label} {is_running(view.output) ? 'is running' : 'waits to start'}…</div>
  : <Visualizations {...view} {...props}/>;
