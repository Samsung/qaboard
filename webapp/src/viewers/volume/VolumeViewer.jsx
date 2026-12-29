import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, ButtonGroup, Colors, HTMLSelect, SegmentedControl, Slider, Spinner, Switch } from "@blueprintjs/core";

import { fileQuery } from "../../api/queries";
import { is_running } from "../../runs/runStatus";
import { useIsDark } from "../../design/theme";
import { useLabels } from "../../comparison/useComparison";
import { loadable } from "../../utils/loadable";
import { run_file_url } from "../../utils/paths";
import { LevelInput } from "../LevelInput";
import { ViewerError, ViewerLoading } from "../ViewerStates";
import { LabelsTable } from "./LabelsTable";
import { measure_labels } from "./measures";
import { NOT_A_VOLUME } from "./nifti";
import { draw_pane } from "./pane";
import { AXES, clamp_position, COLORMAPS, format_value, gradient_css, label_name, lut_of, pane_to_slice, pane_transform, PLANES, value_at } from "./slices";
import { run_task } from "./tasks";

const TextViewer = loadable(() => import('../textViewer'), { fallback: () => <ViewerLoading/> });

const GROUNDTRUTH = Colors.GREEN4;
const GAP = 8;
const MAX_ZOOM = 32;

const px = (value, fallback) => {
  const number = parseFloat(String(value ?? '').replace(/px$/, ''));
  return Number.isFinite(number) ? number : fallback;
};

// Read in a Web Worker (tasks.js): only the volume is cached, not the file's bytes
const useVolume = (url, running, kind) => {
  const file = fileQuery(url, { is_running: running, responseType: 'arraybuffer' });
  const query = useQuery({
    queryKey: ['volume', url, kind ?? 'values'],
    queryFn: async context => {
      const buffer = await file.queryFn(context);
      return run_task('parse', { buffer, kind }, buffer instanceof ArrayBuffer ? [buffer] : []).catch(error => {
        error.unreadable = true;
        throw error;
      });
    },
    // a file we can't read won't read better the next time
    retry: (failures, error) => !error?.unreadable && failures < 2,
    enabled: !!url,
    staleTime: file.staleTime,
  });
  return url ? query : { isPending: false, isError: false, data: undefined };
};

// What is measured in each label of a map (measures.js), once all the volumes are there: undefined until then
const useMeasures = (volume, labels, groundtruth, files) => {
  const loading = [volume, labels, groundtruth].some(query => query.isPending && query.isFetching);
  return useQuery({
    queryKey: ['volume-measures', ...files, ...[volume, labels, groundtruth].map(query => query.dataUpdatedAt)],
    queryFn: ({ signal }) => measure_labels(volume.data, labels.data, groundtruth.data, { signal }),
    enabled: !loading && !!volume.data && !!labels.data,
    staleTime: Infinity,
  }).data;
};

// The width the card gives the viewer
const useWidth = fallback => {
  const [width, setWidth] = useState(null);
  const attach = useCallback(node => {
    if (!node || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [width || fallback, attach];
};

const Dot = ({ color }) => <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 5, background: color, marginRight: 6, flex: 'none' }}/>;

const tag_style = { position: 'absolute', top: 4, left: 4, padding: '0 5px', borderRadius: 3, fontSize: 11, lineHeight: '17px', color: '#fff', background: 'rgba(17, 20, 24, 0.6)', pointerEvents: 'none', fontVariantNumeric: 'tabular-nums' };

// One slice of one volume. The position, the zoom and the window are the viewer's: all panes move together.
const Pane = ({ scene, width, height, title, onPosition, onView, onHover }) => {
  const canvas = useRef(null);
  const drag = useRef(null);
  const { volume, plane, position, view } = scene;
  const { axis, u, v } = PLANES[plane];
  const size = { width, height };

  useEffect(() => {
    if (canvas.current) draw_pane(canvas.current, { width, height }, scene);
  });

  // where the pointer is: the voxel (not rounded) of this slice
  const locate = event => {
    const rect = canvas.current.getBoundingClientRect();
    return pane_to_slice(pane_transform(volume, plane, size, view), event.clientX - rect.left, event.clientY - rect.top);
  };
  const voxel_at = event => {
    const [su, sv] = locate(event);
    const at = [...position];
    at[u] = Math.floor(su);
    at[v] = Math.floor(sv);
    return at;
  };
  const center = view.center ?? volume.dims.map(n => (n - 1) / 2);

  const zoom_at = (event, factor) => {
    const zoom = Math.min(MAX_ZOOM, Math.max(1, view.zoom * factor));
    if (zoom === view.zoom) return;
    if (zoom === 1) return onView({ zoom: 1, center: null });
    // the voxel under the pointer stays under it
    const [su, sv] = locate(event);
    const next = [...center];
    next[u] = su - 0.5 - (su - 0.5 - center[u]) * view.zoom / zoom;
    next[v] = sv - 0.5 - (sv - 0.5 - center[v]) * view.zoom / zoom;
    onView({ zoom, center: next });
  };

  // wheel listeners added by React are passive: they can't keep the page from scrolling
  const handlers = useRef({});
  useEffect(() => {
    handlers.current.wheel = event => {
      event.preventDefault();
      if (event.ctrlKey || event.metaKey) return zoom_at(event, Math.exp(-event.deltaY * 0.01));
      if (!event.deltaY) return;
      const next = [...position];
      next[axis] += event.deltaY > 0 ? 1 : -1;
      onPosition(next);
    };
  });
  useEffect(() => {
    const node = canvas.current;
    const wheel = event => handlers.current.wheel?.(event);
    node.addEventListener('wheel', wheel, { passive: false });
    return () => node.removeEventListener('wheel', wheel);
  }, []);

  const onPointerDown = event => {
    if (event.button > 1) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (event.button === 1 || event.shiftKey) {
      event.preventDefault();
      drag.current = { pan: [event.clientX, event.clientY], center };
    } else {
      drag.current = { move: true };
      onPosition(voxel_at(event));
    }
  };
  const onPointerMove = event => {
    if (drag.current?.move) return onPosition(voxel_at(event));
    if (drag.current?.pan) {
      const { scale_u, scale_v } = pane_transform(volume, plane, size, view);
      const next = [...drag.current.center];
      next[u] -= (event.clientX - drag.current.pan[0]) / scale_u;
      next[v] -= (event.clientY - drag.current.pan[1]) / scale_v;
      return onView({ zoom: view.zoom, center: next });
    }
    // on this slice, wherever it goes next
    const at = voxel_at(event);
    at[axis] = null;
    onHover(at);
  };
  const onPointerUp = () => { drag.current = null; };
  const onKeyDown = event => {
    const step = { ArrowLeft: [u, -1], ArrowRight: [u, 1], ArrowUp: [v, -1], ArrowDown: [v, 1], PageUp: [axis, 1], PageDown: [axis, -1] }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = [...position];
    next[step[0]] += step[1];
    onPosition(next);
  };

  return <div style={{ position: 'relative', width, height, borderRadius: 3, overflow: 'hidden' }}>
    <canvas
      ref={canvas}
      tabIndex={0}
      role="img"
      aria-label={`${title}, ${PLANES[plane].name} slice ${AXES[axis]} = ${position[axis]}`}
      data-plane={plane}
      style={{ width, height, display: 'block', cursor: 'crosshair', touchAction: 'none', outlineOffset: -2 }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onPointerLeave={() => onHover(null)}
      onDoubleClick={() => onView({ zoom: 1, center: null })}
      onKeyDown={onKeyDown}
    />
    <span style={tag_style}>{PLANES[plane].name} · {AXES[axis]} {Math.min(position[axis], volume.dims[axis] - 1)}</span>
  </div>;
};

// `unit`: the visualization's, for files that can't say theirs. It names the sizes, it doesn't convert them
const UNIT_NAMES = { A: 'Å', angstrom: 'Å', um: 'µm' };
const unit_of = (volume, unit) => (unit ? UNIT_NAMES[unit] ?? String(unit) : volume.unit || 'mm');
const describe = (volume, unit) => [
  `${volume.dims.join(' × ')} voxels`,
  `${volume.spacing.map(format_value).join(' × ')} ${unit_of(volume, unit)}`,
  volume.datatype,
  volume.volumes > 1 && `the first of ${volume.volumes} volumes`,
].filter(Boolean).join(' · ');

const same_grid = (a, b) => !!a && !!b && a.dims.every((n, i) => n === b.dims[i]);
// the files of a run we know: we don't ask for files it doesn't have
const has_file = (manifest, file) => !!file && (!manifest || !!manifest[file]);

// 3D volumes (NIfTI files and MRC maps: medical scans, microscopy stacks, cryo-EM maps, simulation fields) of the new run and its reference: the
// three slices through a point, the same point, zoom and window on both. Label maps (path_labels, a ground truth)
// are drawn over them; label_names: {1: 'Lesion'}. fallback_to_text: the file was picked by a name other files have. Click or drag to move the point, scroll through the slices, Ctrl+scroll to zoom.
const VolumeViewer = ({
  output_new, output_ref, path, path_ref = path, path_labels, path_groundtruth, manifests, style, labels: labels_, label_names,
  window: initial_window, colormap: initial_colormap = 'gray', opacity: initial_opacity = 0.3, plane: initial_plane = 'all', unit, fallback_to_text,
}) => {
  const labels = useLabels(labels_);
  const is_dark = useIsDark();
  const [width, attach] = useWidth(px(style?.width, 840));
  const running_new = is_running(output_new);
  const running_ref = is_running(output_ref);
  const has_new_labels = has_file(manifests?.new, path_labels);
  const has_groundtruth = has_file(manifests?.new, path_groundtruth);
  const query_new = useVolume(run_file_url(output_new, path), running_new);
  const query_ref = useVolume(run_file_url(output_ref, path_ref), running_ref);
  const query_labels = useVolume(has_new_labels ? run_file_url(output_new, path_labels) : undefined, running_new, 'labels');
  const query_ref_labels = useVolume(has_file(manifests?.reference, path_labels) ? run_file_url(output_ref, path_labels) : undefined, running_ref, 'labels');
  const query_groundtruth = useVolume(has_groundtruth ? run_file_url(output_new, path_groundtruth) : undefined, running_new, 'labels');

  const measures_new = useMeasures(query_new, query_labels, query_groundtruth, [run_file_url(output_new, path), path_labels, path_groundtruth]);
  const measures_ref = useMeasures(query_ref, query_ref_labels, query_groundtruth, [run_file_url(output_ref, path_ref), path_labels, run_file_url(output_new, path_groundtruth)]);

  const [position_chosen, setPosition] = useState(null);
  const [hover, setHover] = useState(null);
  const [view, setView] = useState({ zoom: 1, center: null });
  const [levels_chosen, setLevels] = useState(Array.isArray(initial_window) && initial_window.length === 2 ? initial_window.map(Number) : null);
  const [colormap, setColormap] = useState(COLORMAPS[initial_colormap] ? initial_colormap : 'gray');
  const [layout, setLayout] = useState(PLANES[String(initial_plane).toLowerCase()] ? String(initial_plane).toLowerCase() : 'all');
  const [show_labels, setShowLabels] = useState(true);
  const [fill, setFill] = useState(Math.min(1, Math.max(0, Number(initial_opacity) || 0)));
  const [show_groundtruth, setShowGroundtruth] = useState(true);
  const [show_reference_outlines, setShowReferenceOutlines] = useState(true);

  if (fallback_to_text && query_new.error?.message === NOT_A_VOLUME)
    return <TextViewer output_new={output_new} output_ref={output_ref} path={path} path_ref={path_ref} manifests={manifests} labels={labels_}/>;
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  const volume = query_new.data;
  if (!volume || (query_ref.isPending && query_ref.isFetching)) return <div ref={attach}><ViewerLoading height={style?.height}/></div>;

  const reference = query_ref.data;
  const new_labels = query_labels.data;
  const reference_labels = query_ref_labels.data;
  const groundtruth = query_groundtruth.data;
  const sides = [
    { key: 'new', label: labels?.new ?? 'new', css: labels?.colors?.new?.css, volume, labels: new_labels },
    reference && { key: 'reference', label: labels?.reference ?? 'reference', css: labels?.colors?.reference?.css, volume: reference, labels: reference_labels },
  ].filter(Boolean);
  const reference_color = labels?.colors?.reference?.hex_dark ?? '#9c4bf5';

  const position = clamp_position(volume, position_chosen ?? volume.dims.map(n => (n - 1) / 2));
  const levels = levels_chosen ?? volume.stats.window;
  const lut = lut_of(colormap);
  const background = is_dark ? Colors.BLACK : Colors.LIGHT_GRAY3;
  const can_outline_reference = same_grid(new_labels, reference_labels);
  const moveTo = next => setPosition(clamp_position(volume, next));
  const zoom = factor => setView(({ zoom: current, center }) => {
    const next = Math.min(MAX_ZOOM, Math.max(1, current * factor));
    // zooming with the buttons goes to the point people look at
    return next === 1 ? { zoom: 1, center: null } : { zoom: next, center: center ?? position };
  });

  // the panes: all three slices of each side, one side per row; or one slice, the sides next to each other
  const planes = layout === 'all' ? Object.keys(PLANES) : [layout];
  const columns = layout === 'all' ? planes.length : sides.length;
  const pane_width = Math.max(80, Math.floor((width - GAP * (columns - 1)) / columns));
  const shape = plane => (volume.dims[PLANES[plane].v] * volume.spacing[PLANES[plane].v]) / (volume.dims[PLANES[plane].u] * volume.spacing[PLANES[plane].u]);
  const max_height = px(style?.height, layout === 'all' ? 420 : 560);
  const pane_height = Math.round(Math.max(80, Math.min(max_height, pane_width * Math.max(...planes.map(shape)))));

  const pane = (side, plane) => <Pane
    key={`${side.key}-${plane}`}
    title={side.label}
    width={pane_width}
    height={pane_height}
    onPosition={moveTo}
    onView={setView}
    onHover={at => setHover(at)}
    scene={{
      volume: side.volume,
      plane,
      position: clamp_position(side.volume, position),
      view,
      levels,
      lut,
      background,
      labels: show_labels ? side.labels : undefined,
      fill,
      outlines: [
        show_labels && { labels: side.labels },
        side.key === 'new' && show_reference_outlines && can_outline_reference && sides.length > 1 && { labels: reference_labels, color: reference_color, dash: [4, 3] },
        show_groundtruth && { labels: groundtruth, color: GROUNDTRUTH },
      ].filter(Boolean),
    }}
  />;
  const header = side => <div key={`header-${side.key}`} style={{ display: 'flex', alignItems: 'center', minWidth: 0, fontSize: 12, gridColumn: layout === 'all' ? '1 / -1' : undefined }}>
    <Dot color={side.css}/>
    <span style={{ fontWeight: 600, marginRight: 8, whiteSpace: 'nowrap' }}>{side.label}</span>
    <span className="bp6-text-muted bp6-text-overflow-ellipsis" title={side.volume.description || undefined}>{describe(side.volume, unit)}</span>
  </div>;

  // what is under the pointer, else at the crosshair
  const hovered = hover?.map((p, i) => p ?? position[i]);
  const at = hovered?.every((p, i) => p >= 0 && p < volume.dims[i]) ? hovered : position;
  const label_at = map => (same_grid(map, volume) ? value_at(map, at) : undefined);
  const readout_labels = [
    new_labels && [sides[0].label, label_at(new_labels)],
    reference_labels && reference && [sides[1].label, value_at(reference_labels, clamp_position(reference_labels, at))],
    groundtruth && ['ground truth', label_at(groundtruth)],
  ].filter(Boolean);

  // the label maps, with what is measured in each: the reference's too is compared with the new run's ground truth
  const maps = [
    new_labels && { key: 'new', name: sides[0].label, css: sides[0].css, map: new_labels, measures: measures_new, has_values: same_grid(new_labels, volume), has_dice: same_grid(new_labels, groundtruth) },
    reference_labels && reference && { key: 'reference', name: sides[1].label, css: sides[1].css, map: reference_labels, measures: measures_ref, has_values: same_grid(reference_labels, reference), has_dice: same_grid(reference_labels, groundtruth) },
    groundtruth && { key: 'groundtruth', name: 'ground truth', css: GROUNDTRUTH, map: groundtruth },
  ].filter(Boolean);
  const has_overlays = maps.length > 0;
  const different_grid = reference && !same_grid(reference, volume);
  const labels_grid_errors = [
    new_labels && !same_grid(new_labels, volume) && path_labels,
    groundtruth && !same_grid(groundtruth, volume) && path_groundtruth,
  ].filter(Boolean);

  return <div className="volume-viewer" data-state="ready" ref={attach} style={{ width: '100%', maxWidth: style?.width, minWidth: 320 }}>
    {query_ref.isError && <ViewerError path={path_ref} error={query_ref.error}/>}
    {query_labels.isError && <ViewerError path={path_labels} error={query_labels.error}/>}
    {query_groundtruth.isError && <ViewerError path={path_groundtruth} error={query_groundtruth.error}/>}
    {path_labels && !has_new_labels && <div className="bp6-text-muted" style={{ fontSize: 12 }}>This run has no <code>{path_labels}</code>.</div>}
    {labels_grid_errors.map(file => <div key={file} className="bp6-text-muted" style={{ fontSize: 12 }}>
      <code>{file}</code> isn't drawn: its grid isn't the volume's ({volume.dims.join(' × ')} voxels).
    </div>)}
    {different_grid && <div className="bp6-text-muted" style={{ fontSize: 12 }}>
      The volumes don't have the same grid: they are matched voxel by voxel, from the first one.
    </div>}

    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 6, fontSize: 12 }}>
      <SegmentedControl
        aria-label="Slices shown"
        size="small"
        options={[{ value: 'all', label: 'All' }, ...Object.entries(PLANES).map(([value, { name }]) => ({ value, label: name }))]}
        value={layout}
        onValueChange={setLayout}
      />
      <span style={{ display: 'flex', alignItems: 'center', gap: 6 }} aria-label="Window">
        <span title="The values drawn from the first to the last color of the colormap. By default, the 1st and 99th percentiles of the new volume.">Window</span>
        <LevelInput format={format_value} label="Lowest value of the window" value={levels[0]} onChange={low => setLevels([low, levels[1]])}/>
        <span style={{ display: 'inline-block', width: 80, height: 10, borderRadius: 2, background: gradient_css(colormap) }}/>
        <LevelInput format={format_value} label="Highest value of the window" value={levels[1]} onChange={high => setLevels([levels[0], high])}/>
        {levels_chosen && <Button size="small" variant="minimal" onClick={() => setLevels(null)}>Auto</Button>}
      </span>
      <HTMLSelect
        minimal
        size="small"
        aria-label="Colormap"
        value={colormap}
        onChange={event => setColormap(event.target.value)}
        options={Object.entries(COLORMAPS).map(([value, { label }]) => ({ value, label }))}
      />
      <ButtonGroup variant="minimal" size="small" aria-label="Zoom">
        <Button icon="zoom-in" aria-label="Zoom in" title="Zoom in (Ctrl + scroll)" onClick={() => zoom(1.5)} disabled={view.zoom >= MAX_ZOOM}/>
        <Button icon="zoom-out" aria-label="Zoom out" title="Zoom out (Ctrl + scroll)" onClick={() => zoom(1 / 1.5)} disabled={view.zoom <= 1}/>
        <Button icon="zoom-to-fit" title="Show the whole slices (double-click)" onClick={() => setView({ zoom: 1, center: null })} disabled={view.zoom === 1 && !view.center}>Fit</Button>
      </ButtonGroup>
      {[query_labels, query_ref_labels, query_groundtruth].some(q => q.isPending && q.isFetching) && <Spinner size={14} aria-label="Loading the labels"/>}
    </div>

    {has_overlays && <div className="volume-overlays" style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', marginBottom: 6, fontSize: 12 }}>
      {(new_labels || reference_labels) && <Switch checked={show_labels} label="Labels" onChange={event => setShowLabels(event.target.checked)} style={{ marginBottom: 0 }}/>}
      {(new_labels || reference_labels) && <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        Fill
        <span style={{ width: 80, display: 'inline-block', margin: '0 12px 0 6px' }}>
          <Slider
            min={0} max={1} stepSize={0.05} labelRenderer={false}
            value={fill}
            onChange={setFill}
            disabled={!show_labels}
            handleHtmlProps={{ 'aria-label': 'Opacity of the labels: 0 for their outlines only' }}
          />
        </span>
      </span>}
      {can_outline_reference && sides.length > 1 && <Switch
        checked={show_reference_outlines}
        labelElement={<><span style={{ display: 'inline-block', width: 14, borderTop: `2px dashed ${reference_color}`, verticalAlign: 'middle', marginRight: 6 }}/>{sides[1].label}'s outlines on {sides[0].label}</>}
        onChange={event => setShowReferenceOutlines(event.target.checked)}
        style={{ marginBottom: 0 }}
      />}
      {groundtruth && <Switch
        checked={show_groundtruth}
        labelElement={<><span style={{ display: 'inline-block', width: 14, borderTop: `2px solid ${GROUNDTRUTH}`, verticalAlign: 'middle', marginRight: 6 }}/>Ground truth</>}
        onChange={event => setShowGroundtruth(event.target.checked)}
        style={{ marginBottom: 0 }}
      />}
    </div>}

    <div className="volume-panes" style={{ display: 'grid', gridTemplateColumns: `repeat(${columns}, ${pane_width}px)`, gap: `4px ${GAP}px` }}>
      {layout === 'all'
        ? sides.flatMap(side => [header(side), ...planes.map(plane => pane(side, plane))])
        : [...sides.map(header), ...sides.map(side => pane(side, layout))]}
    </div>
    <div style={{ display: 'grid', gridTemplateColumns: `repeat(${planes.length}, 1fr)`, gap: GAP, marginTop: 6, fontSize: 12 }}>
      {planes.map(plane => {
        const { axis } = PLANES[plane];
        return <label key={plane} style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '0 10px 0 2px' }}>
          <span style={{ minWidth: 44, fontVariantNumeric: 'tabular-nums' }}>{AXES[axis]} {position[axis]}</span>
          <span style={{ flex: 1 }}>
            <Slider
              min={0} max={Math.max(1, volume.dims[axis] - 1)} stepSize={1} labelRenderer={false}
              disabled={volume.dims[axis] < 2}
              value={position[axis]}
              onChange={value => moveTo(position.map((p, i) => (i === axis ? value : p)))}
              handleHtmlProps={{ 'aria-label': `${PLANES[plane].name} slice: ${AXES[axis]}` }}
            />
          </span>
        </label>;
      })}
    </div>

    <div className="volume-readout" style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginTop: 6, fontSize: 12, fontVariantNumeric: 'tabular-nums' }}>
      <span><span className="bp6-text-muted">{at === hovered ? 'Under the pointer' : 'At the crosshair'}</span> x {at[0]}, y {at[1]}, z {at[2]}</span>
      <span className="bp6-text-muted">{at.map((p, i) => format_value(p * volume.spacing[i])).join(', ')} {unit_of(volume, unit)}</span>
      <span>
        {sides.map(side => <span key={side.key} style={{ marginRight: 12 }}><Dot color={side.css}/>{format_value(value_at(side.volume, clamp_position(side.volume, at)))}</span>)}
      </span>
      {readout_labels.length > 0 && <span>
        <span className="bp6-text-muted">Label </span>
        {readout_labels.map(([name, label]) => `${name}: ${label ? label_name(label_names, label) : 'none'}`).join(' · ')}
      </span>}
    </div>

    <LabelsTable maps={maps} names={label_names} unit={unit && unit_of({}, unit)} onSelect={moveTo}/>
  </div>;
};

export default VolumeViewer;
