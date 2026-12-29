import { useLayoutEffect, useMemo, useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { tsvParse } from "d3-dsv";

import Plot, { usePreloadPlotly } from "../../components/Plot";
import { fileQuery } from "../../api/queries";
import { plot_color } from "../../design/sideColors";
import { useIsDark } from "../../design/theme";
import { useLabels } from "../../comparison/useComparison";
import { ViewerLoading } from "../ViewerStates";
import { is_groundtruth_name } from "../fileTypes";
import { room_of_trajectory } from "../loadingRoom";
import { loadable } from "../../utils/loadable";
import { run_file_url } from "../../utils/paths";
import { from_start, parse_poses } from "./poses";

const TextViewer = loadable(() => import('../textViewer'), { fallback: () => <ViewerLoading/> });

// No "Upload to Cloud" button: it would send the data to Plotly's servers (also the default in components/PlotlyPlot)
const config = {
  displayModeBar: true,
  showSendToCloud: false,
};

// the new and reference traces have the names and colors of what we compare (src/design/sideColors.js)
const groundtruth = { name: "groundtruth", color: "#4daf4a" };


// The files are tab-separated values
const text_file_query = url => ({
  ...fileQuery(url, { responseType: 'text' }),
  // while we load other outputs, we keep showing the current ones
  placeholderData: keepPreviousData,
});

// Without url, there is nothing to load
const useTextFile = url => {
  const query = useQuery(text_file_query(url));
  return {
    data: url ? query.data : undefined,
    is_settled: !url || query.isSuccess || query.isError,
  };
};

// Returns undefined if the data is missing or can't be parsed
const try_parse = (text, parse) => {
  if (text === undefined) return undefined;
  try {
    return parse(text);
  } catch {
    return undefined;
  }
};

// The ground truth: the file qaboard.yaml says, else one of the run's next to the trajectory, named like one, of the same
// format first. Without the list of its files: GT_final.txt.
export const groundtruth_path = ({ path, path_groundtruth, files }) => {
  if (path_groundtruth) return !files || files[path_groundtruth] ? path_groundtruth : undefined;
  if (!files) return LEGACY_GROUNDTRUTH;
  if (is_groundtruth_name(path)) return undefined;
  const folder = path.slice(0, path.lastIndexOf('/') + 1), extension = path.slice(path.lastIndexOf('.'));
  const near = Object.keys(files).sort().filter(file => file.startsWith(folder) && !file.slice(folder.length).includes('/')
    && /\.(tum|txt|tsv|csv)$/i.test(file) && is_groundtruth_name(file));
  return near.find(file => file.endsWith(extension)) ?? near[0] ?? (files[LEGACY_GROUNDTRUTH] ? LEGACY_GROUNDTRUTH : undefined);
};
const LEGACY_GROUNDTRUTH = 'GT_final.txt';

// what the times are, for the formats that don't name them
const times = { tum: 'seconds', kitti: 'pose' };
const default_columns = ['q_w', 'q_x', 'q_y', 'q_z', 'x', 'y', 'z'];


const px = (value, fallback) => parseFloat(String(value ?? fallback).replace(/px$/, ''));

// path_groundtruth: a file of the new run, else groundtruth_path() finds it. fallback_to_text: the file was picked by its
// name, we show it as text if it isn't a trajectory
const SlamOutputCard = ({ output_new, output_ref, manifests, path_groundtruth, fallback_to_text, show_debug, select_debug = "", path = 'camera_poses_debug.csv', path_ref = path, show_3d = true, layout, style, labels: labels_ }) => {
  const labels = useLabels(labels_);
  // the card's width, shared by the plots of each axis and the 3D view: at most the room there is (phones). Side by side
  // when each gets 300 px, else one above the other
  const [box, setBox] = useState(null);
  const [box_width, setBoxWidth] = useState(null);
  useLayoutEffect(() => {
    if (!box || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(([entry]) => setBoxWidth(Math.round(entry.contentRect.width)));
    observer.observe(box);
    return () => observer.disconnect();
  }, [box]);
  const width = Math.min(px(style?.width, 700), box_width || Infinity);
  const side_by_side = show_3d && (width - 16) / 2 >= 300;
  const plot_width = side_by_side ? Math.floor((width - 16) / 2) : width;
  const files = manifests?.new;
  const gt_path = useMemo(() => groundtruth_path({ path, path_groundtruth, files }), [path, path_groundtruth, files]);
  // projects say with translation_aape: null that the run's GT_final.txt means nothing
  const has_groundtruth = !!gt_path && (gt_path !== LEGACY_GROUNDTRUTH || output_new.metrics?.translation_aape !== null);
  const has_reference = output_ref !== undefined && output_ref !== null && output_ref.output_dir_url !== undefined;

  usePreloadPlotly();
  const file_new = useTextFile(run_file_url(output_new, path));
  const file_gt = useTextFile(has_groundtruth ? run_file_url(output_new, gt_path) : null);
  const file_ref = useTextFile(has_reference ? run_file_url(output_ref, path_ref) : null);
  const file_debug_new = useTextFile(show_debug ? `${output_new.output_dir_url}/DebugExtensions.txt` : null);
  const file_debug_ref = useTextFile(show_debug && has_reference ? `${output_ref.output_dir_url}/DebugExtensions.txt` : null);

  const read_new = useMemo(() => try_parse(file_new.data, parse_poses), [file_new.data]);
  const read_gt = useMemo(() => try_parse(file_gt.data, parse_poses), [file_gt.data]);
  const read_ref = useMemo(() => try_parse(file_ref.data, parse_poses), [file_ref.data]);
  // on the same axis: the seconds since the new run's first pose
  const poses_new = useMemo(() => from_start(read_new, read_new), [read_new]);
  const poses_gt = useMemo(() => from_start(read_gt, read_new), [read_gt, read_new]);
  const poses_ref = useMemo(() => from_start(read_ref, read_new), [read_ref, read_new]);
  const data_debug_new = useMemo(() => try_parse(file_debug_new.data, parse_debug), [file_debug_new.data]);
  const data_debug_ref = useMemo(() => try_parse(file_debug_ref.data, parse_debug), [file_debug_ref.data]);

  // the traces' names and colors: what the commit page calls the runs
  const is_dark = useIsDark();
  const style_new = useMemo(() => ({ name: labels.new, color: plot_color(labels.colors.new, is_dark) }), [labels.new, labels.colors.new, is_dark]);
  const style_ref = useMemo(() => ({ name: labels.reference, color: plot_color(labels.colors.reference, is_dark) }), [labels.reference, labels.colors.reference, is_dark]);

  // other traces are made with regards to the columns of the new data
  const columns = poses_new?.columns ?? default_columns;
  const traces_6dof = useMemo(() => ({
    groundtruth: poses_gt && make_traces(poses_gt, "groundtruth", columns, groundtruth),
    reference: poses_ref && make_traces(poses_ref, "reference", columns, style_ref),
    new: poses_new && make_traces(poses_new, "new", columns, style_new),
  }), [poses_gt, poses_ref, poses_new, columns, style_new, style_ref]);
  const traces_3d = useMemo(() => ({
    groundtruth: poses_gt && make_traces3d(poses_gt, "groundtruth", groundtruth),
    reference: poses_ref && make_traces3d(poses_ref, "reference", style_ref),
    new: poses_new && make_traces3d(poses_new, "new", style_new),
  }), [poses_gt, poses_ref, poses_new, style_new, style_ref]);
  const traces_debug = useMemo(() => ({
    new: data_debug_new && make_traces_debug(data_debug_new, "new", select_debug, style_new),
    reference: data_debug_ref && make_traces_debug(data_debug_ref, "reference", select_debug, style_ref),
  }), [data_debug_new, data_debug_ref, select_debug, style_new, style_ref]);

  const is_loaded = file_new.is_settled && file_gt.is_settled && file_ref.is_settled;
  if (!is_loaded) {
    return <ViewerLoading height={room_of_trajectory(path)}/>;
  }
  if (fallback_to_text && file_new.data !== undefined && !poses_new)
    return <TextViewer output_new={output_new} output_ref={output_ref} path={path} path_ref={path_ref} manifests={manifests} labels={labels_}/>;

  let traces = [];
  ["groundtruth", "reference", "new"].forEach(label => {
    if (traces_6dof[label])
      traces = [...traces, ...traces_6dof[label]];
  });
  if (show_debug) {
    ["reference", "new"].forEach(label => {
      if (traces_debug[label])
        traces = [...traces, ...traces_debug[label]];
    });
  }

  const data_3d = ["groundtruth", "reference", "new"]
    .map(label => traces_3d[label])
    .filter(trace => !!trace);

  // people's zoom and 3D view survive redraws (the theme, the card's width...) as long as the files are the same
  const uirevision = [output_new.output_dir_url, has_reference ? output_ref.output_dir_url : '', path].join(' ');

  return <div ref={setBox} style={{ display: 'flex', flexWrap: 'wrap', gap: 16, alignItems: 'flex-start' }}>
    <Plot
      data={traces}
      layout={{
        ...make_layout(show_debug, traces_debug.new, columns, times[poses_new?.kind]),
        width: plot_width,
        uirevision,
        ...layout
      }}
      config={config}
    />
    {show_3d &&
      <Plot
        data={data_3d}
        layout={{ ...layout3d, scene: scene3d(data_3d), width: plot_width, height: Math.min(plot_width, 500), uirevision }}
        config={config}
      />
    }
  </div>
}

const parse_debug = text_string => {
  let data = tsvParse(text_string);
  var output = {};
  data.columns.forEach(c => (output[c] = []));

  let t0 = data[0]["t"];
  for (let i = 1; i < data.length; i++) {
    // we don't plot the 1st point, often far away in time...
    let row = data[i];
    row["t"] = parseFloat(row["t"] - t0);
    data.columns.forEach(c => output[c].push(parseFloat(row[c])));
  }
  return output;
};

// A trace per axis. columns: the plots', those of the new run. style: the traces' { name, color }
const make_traces = (poses, label, columns, style) => poses.columns.filter(c => columns.includes(c)).map((c, i) => ({
  x: poses.t,
  y: poses.values[c],
  line: {
    color: style.color,
    width: label === "reference" ? 3 : 2 // ref wider to highlight bit accuracy
  },
  marker: {
    color: style.color,
    size: 5
  },
  mode: "lines",
  name: style.name,
  legendgroup: label,
  yaxis: `y${columns.indexOf(c) + 1}`,
  // once per run, whatever its columns
  showlegend: i === 0
}));

// Long trajectories are drawn in 3D with a pose out of 5: WebGL is slow with too many
const MAX_POSES = 5000;
const make_traces3d = (poses, label, style) => {
  if (!['x', 'y', 'z'].every(axis => poses.columns.includes(axis))) return undefined;
  const sample = values => poses.t.length > MAX_POSES ? values.filter((_, i) => i % 5 === 0) : values;
  return {
    type: "scatter3d",
    x: sample(poses.values.x),
    y: sample(poses.values.y),
    z: sample(poses.values.z),
    mode: "lines",
    line: {
      width: label === "reference" ? 3 : 2,
      color: style.color,
      opacity: 0.8
    },
    name: style.name,
    legendgroup: label,
    showlegend: true
  };
};

const make_traces_debug = (data, label, select_string, style) => {
  if (!data) return [];
  var select = c => {
    if (select_string.length === 0) return false;
    let searched = c.toLowerCase();
    let tokens = select_string.split(" ");
    for (var i in tokens) {
      let search = tokens[i].toLowerCase();
      if (searched.includes(search)) return true;
    }
    return false;
  };
  let traces = Object.keys(data)
    .filter(select)
    .filter(c => c !== "t")
    .sort()
    .map((c, index) => {
      return {
        x: data.t,
        y: data[c],
        line: {
          color: style.color,
          width: label === "reference" ? 3 : 2 // reference wider to highlight bit accuracy
        },
        marker: {
          color: style.color,
          size: 5
        },
        mode: "lines",
        name: c,
        legendgroup: label,
        yaxis: `y${7 + index}`,
        showlegend: false
      };
    });
  return traces;
};

const make_layout = (show_debug, debug_data, columns, time) => {
  var axes = columns;
  var n_columns = axes.length;  

  // 6dof+confidence and the debug info
  var n_yaxis =
    (show_debug && debug_data !== undefined) ? (n_columns + Object.keys(debug_data).length) : n_columns;
  const height = (show_debug ? 120 : 85) * n_yaxis + 100;
  var layout = {
    type: "scattergl", // try scatter
    height,
    width: 350,
    // autosize: false,
    // named, else Plotly forgets the zoom at each redraw, whatever the uirevision
    xaxis: { autorange: true, ...(time ? { title: { text: time, standoff: 4, font: { size: 12 } } } : {}) },
    margin: { l: 60, r: 0, b: 40, t: 60, pad: 10 },
    // under the toolbar, which would take its clicks
    legend: { orientation: 'h', x: 0, y: 1 - 32 / height, yanchor: 'top', yref: 'container', traceorder: "grouped", tracegroupgap: 0 },
    annotations: [],
  };
  if (show_debug && debug_data !== undefined) {
    let debug_axes = Object.values(debug_data).map(t => t.name);
    axes = axes.concat(debug_axes);
  }
  axes.forEach((title, index) => {
    let yaxis = `yaxis${index === 0 ? "" : index + 1}`;
    // each has a fifth of its row above it, for its name: beside it, long names would run into the next axis'
    const top = (index + 0.8) / axes.length;
    layout[yaxis] = { domain: [index / axes.length, top], nticks: 4 };
    layout.annotations.push({ text: title, xref: 'paper', x: 0, xanchor: 'left', yref: 'paper', y: top, yanchor: 'bottom', showarrow: false, font: { size: 12 }, borderpad: 0 });
  });
  return layout;
};

// The same scale on x and y: a trajectory isn't stretched. z keeps some height: robots mostly drive on a floor. And what
// climbs much higher than it moves (a rocket, a drone) keeps some width, else its path is a thin line.
const MIN_HEIGHT = 0.25, MIN_WIDTH = 0.4;
// Where people look from at first, towards the center: at least that far, and as far as it takes to see the box whole. Else
// large ones are cut, like those of paths in a camera's axes (z forward), as tall as they are wide. VIEW: what Plotly's
// camera sees on each side of its axis, at a distance of 1, with room for the axes' labels.
const EYE = [-0.35, -1.15, 0.85];
const VIEW = Math.tan(Math.PI / 8) * 0.8;
const eye_of = size => {
  const length = Math.hypot(...EYE);
  const [x, y, z] = EYE.map(v => v / length);
  const across = Math.hypot(x, y);
  const right = [-y / across, x / across, 0], up = [-z * x / across, -z * y / across, across];
  // half the box, along a direction: its furthest corner
  const reach = axis => axis.reduce((sum, v, i) => sum + Math.abs(v) * size[i] / 2, 0);
  const distance = Math.max(length, Math.max(reach(right), reach(up)) / VIEW + reach([x, y, z]) / 2);
  return { x: x * distance, y: y * distance, z: z * distance };
};
export const scene3d = traces => {
  const range = axis => {
    const values = traces.flatMap(t => t[axis]).filter(Number.isFinite);
    return values.length ? Math.max(...values) - Math.min(...values) : 0;
  };
  const [x, y, z] = ['x', 'y', 'z'].map(range);
  const largest = Math.max(x, y, z) || 1;
  const wider = Math.max(1, MIN_WIDTH * largest / (Math.max(x, y) || largest));
  const size = [Math.max(wider * x / largest, 0.1), Math.max(wider * y / largest, 0.1), Math.max(z / largest, MIN_HEIGHT)];
  return {
    aspectmode: 'manual',
    aspectratio: { x: size[0], y: size[1], z: size[2] },
    camera: { eye: eye_of(size) },
  };
};

const layout3d = {
  width: 350,
  height: 350,
  margin: { l: 0, r: 0, b: 0, t: 30, pad: 0 },
  legend: { x: 0, y: 1, traceorder: "grouped", tracegroupgap: 0, orientation: 'h' },
};

export default SlamOutputCard;
