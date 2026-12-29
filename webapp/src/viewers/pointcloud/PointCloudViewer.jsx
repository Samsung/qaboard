import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useInView } from "react-intersection-observer";
import { Button, ButtonGroup, Checkbox, Colors, HTMLSelect, InputGroup, SegmentedControl, Slider, Spinner, Switch } from "@blueprintjs/core";

import { fileQuery } from "../../api/queries";
import { run_file_url } from "../../utils/paths";
import { plot_color } from "../../design/sideColors";
import { useIsDark } from "../../design/theme";
import { useLabels } from "../../comparison/useComparison";
import { file_state, state_of_file } from "../fileState";
import { ViewerError } from "../ViewerStates";
import { MAX_POINTS } from "./cloud";
import { color_labels, color_normals, color_values, COLORMAPS, format_value, gradient_css, label_counts, label_css, lut_of, value_range } from "./colors";
import { frame_of, PointCloudScene } from "./scene";
import { run_task } from "./tasks";

const GROUNDTRUTH = Colors.GREEN4;
// people stopped turning the cloud, in ms
const SAVE_DELAY = 400;

// The clouds, drawn in this order. The new run and its reference have the names and colors of what we compare, like
// in the other viewers (src/design/sideColors.js): blue and purple by default. The ground truth is green.
// color: for the 3D view, in the theme; css: for the page
export const pointCloudLayers = (labels, is_dark) => {
  return [
    { key: 'groundtruth', label: 'ground truth', color: GROUNDTRUTH, css: GROUNDTRUTH },
    { key: 'reference', label: labels.reference, color: plot_color(labels.colors.reference, is_dark), css: labels.colors.reference.css },
    { key: 'new', label: labels.new, color: plot_color(labels.colors.new, is_dark), css: labels.colors.new.css },
  ];
};

// What points can be colored by. has: whether a cloud has what it needs. continuous: through a colormap
export const colorModes = ({ clouds, labels }) => {
  const loaded = Object.values(clouds).filter(Boolean);
  const any = field => loaded.some(cloud => cloud[field]);
  return [
    { value: 'cloud', label: 'Cloud', available: true },
    { value: 'height', label: 'Height (z)', available: loaded.length > 0, continuous: true },
    { value: 'intensity', label: 'Intensity', available: any('intensity'), continuous: true },
    { value: 'rgb', label: 'RGB', available: any('rgb') },
    { value: 'label', label: 'Label', available: any('label') },
    { value: 'normals', label: 'Normals', available: any('normals') },
    { value: 'groundtruth', label: 'Distance to the ground truth', available: !!clouds.groundtruth && !!(clouds.new || clouds.reference), continuous: true, distance: true },
    { value: 'reference', label: `Distance to ${labels.reference}`, available: !!clouds.new && !!clouds.reference, continuous: true, distance: true },
  ];
};

// Which clouds are colored by their distance to which: { target, measured }
const distance_of = mode => (mode === 'groundtruth'
  ? { target: 'groundtruth', measured: ['new', 'reference'] }
  : mode === 'reference' ? { target: 'reference', measured: ['new'] } : null);

// What each cloud is colored with: { values, stride, offset, add, count } through the colormap, { rgb }, { labels },
// { normals }, or null for its color (e.g. clouds without intensity, or the ground truth by distance to it)
export const sources_of = (clouds, frame, mode, distances) => {
  const result = {};
  for (const key of ['groundtruth', 'reference', 'new']) {
    const cloud = clouds[key];
    if (!cloud) continue;
    if (mode === 'height') result[key] = { values: cloud.positions, stride: 3, offset: 2, add: frame.shifts[key][2], count: cloud.count };
    else if (mode === 'intensity' && cloud.intensity) result[key] = { values: cloud.intensity, count: cloud.count };
    else if (mode === 'rgb' && cloud.rgb) result[key] = { rgb: cloud.rgb };
    else if (mode === 'label' && cloud.label) result[key] = { labels: cloud.label };
    else if (mode === 'normals' && cloud.normals) result[key] = { normals: cloud.normals };
    else if (distances?.[key]) result[key] = { values: distances[key].distances, count: cloud.count };
    else result[key] = null;
  }
  return result;
};

// The colors' range by default: distances from 0 to the 95th percentile of the farthest cloud's; other values from
// the 1st to the 99th percentile of the clouds shown
export const auto_range_of = (mode, sources, shown_keys, distances) => {
  if (!mode.continuous) return null;
  if (mode.distance) {
    const p95 = Math.max(0, ...Object.values(distances ?? {}).map(d => d?.stats?.p95 ?? 0));
    return distances ? [0, p95 > 0 ? p95 : 1] : null;
  }
  const shown = shown_keys.map(key => sources[key]).filter(source => source?.values);
  return shown.length ? value_range(shown) : null;
};

const is_touch = () => !!window.matchMedia?.('(pointer: coarse)').matches;
const px = (value, fallback) => parseFloat(String(value ?? fallback).replace(/px$/, ''));
const minus = (a, b) => a.map((v, i) => v - b[i]);

// Read in a Web Worker (tasks.js): only the cloud is cached, not the file's bytes
const useCloud = (url, is_running) => {
  const file = fileQuery(url, { is_running, responseType: 'arraybuffer' });
  const query = useQuery({
    queryKey: ['pointcloud', url, MAX_POINTS],
    queryFn: async context => {
      const buffer = await file.queryFn(context);
      return run_task('parse', { buffer, max_points: MAX_POINTS }, buffer instanceof ArrayBuffer ? [buffer] : []);
    },
    enabled: !!url,
    staleTime: file.staleTime,
  });
  return url ? query : { isPending: false, data: undefined };
};

const ordinal = n => {
  const suffix = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' })[n % 10] ?? 'th';
  return `${n}${suffix}`;
};
// "1,234 points", or "5,000,000 of 12,000,000 points (every 3rd)" for large clouds
export const count_text = cloud => {
  const points = cloud.step > 1
    ? `${cloud.count.toLocaleString('en')} of ${cloud.total.toLocaleString('en')} points (every ${ordinal(cloud.step)})`
    : `${cloud.count.toLocaleString('en')} points`;
  return cloud.invalid ? `${points}, ${cloud.invalid.toLocaleString('en')} without coordinates` : points;
};

// A bound of the colors' range, typed by people: applied on Enter or when they leave the field
const RangeInput = ({ value, onChange, label }) => {
  const [text, setText] = useState(null);
  const commit = () => {
    if (text === null) return;
    const number = parseFloat(text);
    if (Number.isFinite(number)) onChange(number);
    setText(null);
  };
  return <InputGroup
    size="small"
    aria-label={label}
    value={text ?? format_value(value)}
    onChange={event => setText(event.target.value)}
    onBlur={commit}
    onKeyDown={event => event.key === 'Enter' && commit()}
    style={{ width: 64, textAlign: 'center' }}
  />;
};


// Point clouds (PCD, PLY, LAS files) of the new run, its reference and an optional ground truth, on the same 3D axes,
// z up. Drag to orbit, right-drag to pan, scroll to zoom. Colored by cloud, height, intensity, RGB, label, normals or
// distance to the ground truth or the reference; overlaid, or side by side with one camera.
// The page's controls (../controls.js), kept in its link: cloud_color and cloud_layout ('overlay', 'side-by-side'), the
// same for all its clouds, and cloud_camera, where people look at the last one they turned from. Without
// onControlsChange, e.g. in a preview, the viewer keeps its own.
const PointCloudViewer = ({
  output_new, output_ref, path, path_groundtruth, style, point_size: initial_point_size = 2, color_by = 'cloud', labels: labels_,
  cloud_color, cloud_layout, cloud_camera, onControlsChange,
}) => {
  const labels = useLabels(labels_);
  const is_dark = useIsDark();
  const layers = pointCloudLayers(labels, is_dark);
  // the width asked for, at most the room there is. On touch screens, the view also leaves room above and below, in both
  // orientations: people scroll the page from around it, a finger on it turns the clouds
  const asked_width = px(style?.width, 840);
  const [box, setBox] = useState(null);
  const [box_width, setBoxWidth] = useState(null);
  const [page_height, setPageHeight] = useState(null);
  useLayoutEffect(() => {
    if (!box || typeof ResizeObserver === 'undefined') return undefined;
    const measure = () => {
      setBoxWidth(Math.round(box.clientWidth));
      // not innerHeight: it changes as people scroll, with the browser's bars
      setPageHeight(document.documentElement.clientHeight);
    };
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    window.addEventListener('resize', measure);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [box]);
  const width = Math.min(asked_width, box_width || Infinity);
  const asked_height = px(style?.height, 480);
  const height = page_height && is_touch() ? Math.min(asked_height, width, Math.max(200, page_height - 160)) : asked_height;
  const query_new = useCloud(run_file_url(output_new, path), output_new?.is_running);
  const query_reference = useCloud(run_file_url(output_ref, path), output_ref?.is_running);
  const query_groundtruth = useCloud(run_file_url(output_new, path_groundtruth), output_new?.is_running);
  const data_new = query_new.data?.count ? query_new.data : undefined;
  const data_reference = query_reference.data?.count ? query_reference.data : undefined;
  const data_groundtruth = query_groundtruth.data?.count ? query_groundtruth.data : undefined;
  const clouds = useMemo(
    () => ({ groundtruth: data_groundtruth, reference: data_reference, new: data_new }),
    [data_groundtruth, data_reference, data_new],
  );
  // one frame for all clouds, their box, the grid
  const frame = useMemo(() => frame_of(clouds), [clouds]);
  const loaded = layers.filter(({ key }) => clouds[key]);
  const is_pending = [query_new, query_reference, query_groundtruth].some(q => q.isPending && q.isFetching);

  const [hidden, setHidden] = useState({});
  const [own, setOwn] = useState({});
  const chosen = onControlsChange ? { cloud_color, cloud_layout } : own;
  const choose = changes => onControlsChange ? onControlsChange(changes) : setOwn(own => ({ ...own, ...changes }));
  const mode_chosen = chosen.cloud_color ?? color_by;
  const [colormap, setColormap] = useState('viridis');
  const [range_chosen, setRange] = useState(null);   // { mode, range }
  const [point_size, setPointSize] = useState(initial_point_size);
  const [show_grid, setShowGrid] = useState(true);
  const [webgl_error, setWebglError] = useState(null);
  const scene = useRef(null);

  const modes = colorModes({ clouds, labels });
  const mode = modes.find(m => m.value === mode_chosen && m.available) ?? modes[0];
  const side_by_side = chosen.cloud_layout === 'side-by-side' && !!clouds.new && !!clouds.reference;

  // distances to the ground truth or the reference, computed in the worker when asked, for the clouds near the screen:
  // the page's other clouds are colored the same way
  const { ref: in_view_ref, inView: in_view } = useInView({ rootMargin: '200px', fallbackInView: true });
  const distance = distance_of(mode.value);
  const measured = distance?.measured.filter(key => clouds[key]) ?? [];
  const distances = useQuery({
    queryKey: ['pointcloud-distances', distance?.target, ...measured, query_new.dataUpdatedAt, query_reference.dataUpdatedAt, query_groundtruth.dataUpdatedAt],
    queryFn: async () => {
      const target = clouds[distance.target];
      const results = await run_task('distances', {
        target: target.positions,
        clouds: measured.map(key => ({ positions: clouds[key].positions, shift: minus(clouds[key].origin, target.origin) })),
      });
      return Object.fromEntries(measured.map((key, i) => [key, results[i]]));
    },
    enabled: in_view && !!distance && !!clouds[distance.target] && measured.length > 0,
    staleTime: Infinity,
    gcTime: 60 * 1000,
  });
  const distances_data = distance ? distances.data : undefined;

  // what each cloud is colored with
  const sources = sources_of(clouds, frame, mode.value, distances_data);
  const shown_keys = loaded.map(({ key }) => key).filter(key => !hidden[key]).join();
  // the colors' range: chosen, or from the values of the clouds shown
  const { continuous, distance: by_distance } = mode;
  const auto_range = auto_range_of({ continuous, distance: by_distance }, sources, shown_keys.split(','), distances_data);
  const range = range_chosen?.mode === mode.value ? range_chosen.range : auto_range;
  const legend_labels = mode.value === 'label' ? label_counts(shown_keys.split(',').map(key => sources[key]?.labels).filter(Boolean)) : [];

  // Where people look from goes in the link once they stop: each change of the controls renders the page's cards
  const linked_camera = state_of_file(cloud_camera, output_new, path);
  const [first_camera] = useState(linked_camera);
  const saveCamera = () => {
    const camera = scene.current?.getCamera();
    if (camera) onControlsChange?.({ cloud_camera: file_state(output_new, path, camera) });
  };
  const latest_save = useRef(saveCamera);
  useEffect(() => { latest_save.current = saveCamera; });
  const saving = useRef(null);
  const saveSoon = useCallback(() => {
    clearTimeout(saving.current);
    saving.current = setTimeout(() => latest_save.current(), SAVE_DELAY);
  }, []);
  useEffect(() => () => clearTimeout(saving.current), []);

  // the scene, once, with the canvas
  const attach = useCallback(node => {
    if (!node) return;
    let created;
    try {
      created = new PointCloudScene(node, { onMove: saveSoon });
    } catch (error) {
      setWebglError(error);
      return;
    }
    scene.current = created;
    created.setCamera(first_camera);
    return () => {
      created.dispose();
      scene.current = null;
    };
  }, [saveSoon, first_camera]);
  useEffect(() => { scene.current?.setSize(width, height); }, [width, height]);

  // the clouds: the camera is placed when the first arrives, and stays where people put it
  useEffect(() => {
    scene.current?.setClouds(Object.fromEntries(Object.entries(clouds).filter(([, cloud]) => cloud)), frame);
  }, [clouds, frame]);

  // colors
  const [color_groundtruth, color_reference, color_new] = layers.map(({ color }) => color);
  useEffect(() => {
    const s = scene.current;
    if (!s) return;
    const solid = { groundtruth: color_groundtruth, reference: color_reference, new: color_new };
    const lut = lut_of(colormap);
    for (const [key, source] of Object.entries(sources)) {
      let fill = null;
      if (source?.values && range) fill = out => color_values({ ...source, range, lut, out });
      else if (source?.rgb) fill = out => out.set(source.rgb);
      else if (source?.labels) fill = out => color_labels(source.labels, out);
      else if (source?.normals) fill = out => color_normals(source.normals, out);
      s.setColors(key, { fill, color: solid[key] });
    }
  }, [sources, range, colormap, color_groundtruth, color_reference, color_new, frame]);

  useEffect(() => {
    for (const key of ['groundtruth', 'reference', 'new']) scene.current?.setShown(key, !hidden[key]);
  }, [hidden, frame]);
  useEffect(() => { scene.current?.setPointSize(point_size); }, [point_size, frame]);
  useEffect(() => { scene.current?.setGrid(show_grid, is_dark); }, [show_grid, is_dark]);
  useEffect(() => { scene.current?.setSides(side_by_side ? [['new', 'groundtruth'], ['reference', 'groundtruth']] : null); }, [side_by_side]);

  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  const is_ready = !is_pending && loaded.length > 0;
  const view = name => {
    scene.current?.view(name);
    clearTimeout(saving.current);
    // back to the first view: the link needs nothing, unless it has another cloud's
    if (name !== 'home' || side_by_side) saveCamera();
    else if (linked_camera) onControlsChange?.({ cloud_camera: undefined });
  };
  const computing = !!distance && distances.isFetching;
  return <div ref={in_view_ref} className="pointcloud-viewer" data-state={is_ready ? 'ready' : 'loading'} style={{ width: '100%', maxWidth: asked_width }}>
    {query_reference.isError && <ViewerError path={path} error={query_reference.error}/>}
    {query_groundtruth.isError && <ViewerError path={path_groundtruth} error={query_groundtruth.error}/>}
    {webgl_error && <ViewerError path={path} error={new Error(`3D views need WebGL, which this browser doesn't give: ${webgl_error.message}`)}/>}

    <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', marginBottom: 4 }}>
      {loaded.map(({ key, label, css }) =>
        <Checkbox
          key={key}
          className={`pointcloud-layer-${key}`}
          inline
          style={{ marginBottom: 0 }}
          checked={!hidden[key]}
          onChange={() => setHidden({ ...hidden, [key]: !hidden[key] })}
          labelElement={<>
            <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 5, background: css, marginRight: 6 }}/>
            {label} <span className="bp6-text-muted" title={`${clouds[key].format}: ${clouds[key].fields.join(' ')}`}>{count_text(clouds[key])}</span>
          </>}
        />
      )}
      {is_pending && <Spinner size={16} aria-label="Loading point clouds"/>}
    </div>

    {is_ready && <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 6, fontSize: 12 }}>
      <HTMLSelect
        minimal
        size="small"
        aria-label="Color the points by"
        value={mode.value}
        onChange={event => choose({ cloud_color: event.target.value })}
        options={modes.filter(m => m.available).map(({ value, label }) => ({ value, label: `Color: ${label}` }))}
      />
      {mode.continuous && <HTMLSelect
        minimal
        size="small"
        aria-label="Colormap"
        value={colormap}
        onChange={event => setColormap(event.target.value)}
        options={Object.entries(COLORMAPS).map(([value, { label }]) => ({ value, label }))}
      />}
      <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        Point size
        {/* Blueprint's sliders are at least 150px wide */}
        <span style={{ width: 150, display: 'inline-block', margin: '0 8px 0 6px' }}>
          <Slider
            min={1} max={10} stepSize={0.5} labelRenderer={false}
            value={point_size}
            onChange={setPointSize}
            handleHtmlProps={{ 'aria-label': 'Point size' }}
          />
        </span>
      </span>
      <ButtonGroup variant="minimal" size="small" aria-label="Views">
        <Button icon="reset" onClick={() => view('home')} title="Back to the first view">Reset view</Button>
        <Button onClick={() => view('top')} title="From above, looking down z, without perspective">Top</Button>
        <Button onClick={() => view('front')} title="Looking along y, z up, without perspective">Front</Button>
        <Button onClick={() => view('side')} title="Looking along x, z up, without perspective">Side</Button>
      </ButtonGroup>
      <Switch checked={show_grid} label="Grid" onChange={event => setShowGrid(event.target.checked)} style={{ marginBottom: 0 }}/>
      {clouds.new && clouds.reference && <SegmentedControl
        aria-label="Overlay or side by side"
        size="small"
        options={[{ value: 'overlay', label: 'Overlay' }, { value: 'side-by-side', label: 'Side by side' }]}
        value={side_by_side ? 'side-by-side' : 'overlay'}
        onValueChange={value => choose({ cloud_layout: value })}
      />}
    </div>}

    <div ref={setBox} style={{ position: 'relative', height }}>
      {/* absolute: cards are at least as wide as what they show, so it would keep its card wide */}
      <canvas ref={attach} aria-label="Point clouds, in 3D" style={{ position: 'absolute', width, height, display: 'block', cursor: 'grab' }}/>
      {side_by_side && [['new', 0], ['reference', 1]].map(([key, s]) => {
        const layer = layers.find(l => l.key === key);
        return <span key={key} className="bp6-text-muted" style={{ position: 'absolute', top: 4, left: s * width / 2 + 8, fontSize: 12 }}>
          <span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 4, background: layer.css, marginRight: 4 }}/>
          {layer.label}{clouds.groundtruth && !hidden.groundtruth ? ' and ground truth' : ''}
        </span>;
      })}
      {side_by_side && <div style={{ position: 'absolute', top: 0, bottom: 0, left: width / 2, borderLeft: `1px solid ${is_dark ? Colors.DARK_GRAY5 : Colors.LIGHT_GRAY1}` }}/>}
      {computing && <span style={{ position: 'absolute', top: 8, right: 8, display: 'flex', gap: 6, alignItems: 'center', fontSize: 12 }}>
        <Spinner size={14}/> Computing distances…
      </span>}
    </div>

    {is_ready && <div className="pointcloud-legend" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', marginTop: 6, fontSize: 12 }}>
      {mode.continuous && range && <span style={{ display: 'flex', alignItems: 'center', gap: 6 }} aria-label="Colorbar">
        <RangeInput label="Lowest value colored" value={range[0]} onChange={min => setRange({ mode: mode.value, range: [min, range[1]] })}/>
        <span style={{ display: 'inline-block', width: 160, height: 10, borderRadius: 2, background: gradient_css(colormap) }}/>
        <RangeInput label="Highest value colored" value={range[1]} onChange={max => setRange({ mode: mode.value, range: [range[0], max] })}/>
        {range_chosen?.mode === mode.value && <Button size="small" variant="minimal" onClick={() => setRange(null)}>Auto</Button>}
      </span>}
      {mode.value === 'label' && legend_labels.slice(0, 12).map(({ label, count }) => <span key={label} title={`${count.toLocaleString('en')} points`}>
        <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 2, background: label_css(label), marginRight: 4 }}/>
        {format_value(label)}
      </span>)}
      {mode.value === 'label' && legend_labels.length > 12 && <span className="bp6-text-muted">{legend_labels.length - 12} more labels</span>}
      {mode.distance && measured.map(key => {
        const stats = distances.data?.[key]?.stats;
        if (!stats) return null;
        return <span key={key} className="pointcloud-distance-stats">
          {layers.find(l => l.key === key).label}: median {format_value(stats.median)}, 95% under {format_value(stats.p95)}, RMSE {format_value(stats.rmse)}, max {format_value(stats.max)}
        </span>;
      })}
      {frame && <span className="bp6-text-muted" title="In the files' units, often meters">
        {show_grid && <>Grid cells: {format_value(frame.grid.step)} · </>}
        Size: {frame.extent.map(format_value).join(' × ')}
        {show_grid && <> · Axes: x red, y green, z blue, {frame.axes.at_origin ? 'at the origin' : 'at a corner of the grid'}</>}
      </span>}
    </div>}
  </div>;
};

export default PointCloudViewer;
