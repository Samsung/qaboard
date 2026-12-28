// Reads trajectories: { columns: [names, the last at the top], values: { name: [numbers] }, t, kind }. Throws when a file
// isn't one. The same reading as qaboard/trajectories.py, both tested on tests/fixtures/trajectories/.
// - kind tum: `timestamp x y z q_x q_y q_z q_w`, what most SLAM tools write (evo, ORB-SLAM, Open3D...). No header, spaces,
//   `#` starts comments
// - kind kitti: 12 numbers a line, a 3x4 matrix, without times: we read the positions, and count the poses
// - kind tsv: tab-separated, with a header line: t, and any columns
// - kind tsv too, without a header: rX rY rZ x y z t, in ms. An old format of ours
import { tsvParse } from "d3-dsv";

const is_number = word => /^[-+]?nan$/i.test(word) || (word !== '' && Number.isFinite(Number(word)));
const TUM = ['x', 'y', 'z', 'q_x', 'q_y', 'q_z', 'q_w'];
// the plots go from the bottom to the top: positions first
const TUM_SHOWN = [...TUM].reverse();
const LEGACY = ['rX', 'rY', 'rZ', 'x', 'y', 'z', 't'];

export const parse_poses = text => {
  const lines = text.split(/\r\n|\r|\n/).map(line => line.trim()).filter(line => line && !line.startsWith('#'));
  const first = lines[0]?.split(/\s+/) ?? [];
  if ((first.length === 8 || first.length === 12) && first.every(is_number)) return parse_numbers(lines, first.length);
  return parse_tsv(text);
};

const parse_numbers = (lines, width) => {
  const rows = lines.map(line => line.split(/\s+/));
  // a run that's still writing: its last line may be cut
  if (rows.length > 1 && rows.at(-1).length < width) rows.pop();
  const wrong = rows.findIndex(row => row.length !== width || !row.every(is_number));
  if (wrong !== -1) throw new Error(`pose ${wrong + 1} isn't ${width} numbers`);
  const numbers = rows.map(row => row.map(Number));
  const column = i => numbers.map(row => row[i]);
  if (width === 12)
    return { kind: 'kitti', columns: ['z', 'y', 'x'], values: { x: column(3), y: column(7), z: column(11) }, t: numbers.map((_, i) => i) };
  const values = Object.fromEntries(TUM.map((name, i) => [name, column(i + 1)]));
  same_signs(values);
  return { kind: 'tum', columns: TUM_SHOWN, values, t: column(0) };
};

// q and -q are the same rotation: tools switch from one to the other, which looks like a jump. We start with q_w >= 0, and
// stay on the side of the pose before
const same_signs = values => {
  const parts = ['q_w', 'q_x', 'q_y', 'q_z'].map(name => values[name]);
  parts[0].forEach((w, i) => {
    const side = i === 0 ? w : parts.reduce((sum, part) => sum + part[i] * part[i - 1], 0);
    if (side < 0) parts.forEach(part => { part[i] = -part[i]; });
  });
};

const parse_tsv = text => {
  let data = tsvParse(text);
  const legacy = !data.columns.includes('t');
  if (legacy) {
    const words = text.split('\n', 1)[0].trim().split('\t');
    if (words.length < LEGACY.length || !words.every(is_number)) throw new Error("neither a header with t, nor numbers");
    data = tsvParse(`${LEGACY.join('\t')}\n${text}`);
  }
  const columns = data.columns.filter(name => name !== 't');
  // we ignore the 1st point, often far away in time...
  const rows = data.slice(1);
  return {
    kind: 'tsv',
    columns,
    values: Object.fromEntries(columns.map(name => [name, rows.map(row => parseFloat(row[name]))])),
    t: rows.map(row => parseFloat(row.t) / (legacy ? 1000 : 1)),
  };
};

// TUM's times are often dates (1.4e9 s): from the new run's first pose. A file about another time (the truth from 0, the
// estimate from its recording's date) starts at its own first pose.
export const from_start = (poses, poses_new) => {
  if (!poses || poses.kind !== 'tum') return poses;
  const { t } = poses, base = poses_new?.kind === 'tum' ? poses_new.t : t;
  const overlaps = t[0] <= base.at(-1) && base[0] <= t.at(-1);
  const start = overlaps ? base[0] : t[0];
  return { ...poses, t: t.map(value => value - start) };
};
