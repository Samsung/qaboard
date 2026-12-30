// What the web app and Python must spell the same, from one list, tests/fixtures/same-names.json: it says where else each
// is written. Python's side: tests/test_same_names.py, backend/tests/test_same_names.py
import fs from 'fs';
import path from 'path';

import { AGGREGATIONS, summary_aggregation } from '../utils/compare';
import { AGGREGATIONS as TRENDS_AGGREGATIONS } from '../trends/model';
import { STATUSES, MAX_DAYS, MAX_DAYS_WITH_CI } from '../runs/state';
import { folder_header, folder_words, folder_details } from '../inputs/folders';
import { input_file_path } from '../utils/paths';
import { REGION_TYPES, INPUT_REGION, INPUT_ANNOTATIONS, is_region } from '../utils/runArea';
import { app_paths } from '../routing/route_paths';
import { matchRoutes } from '../routing/router';
import { WHERE } from '../export/destinations';
import { describe_link, form_from_link, parse_prefill_link } from '../components/tuning/prefill_link';
import { TILE, MAX_SCALE, STEPS_PER_OCTAVE, DIFFERENCES } from '../image-viewer/serverTiles';
import { AGGREGATIONS as DIFF_AGGREGATIONS } from '../image-viewer/metrics';

const names = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, '../../../tests/fixtures/same-names.json'), 'utf8'));
const value = name => names[name].value;
// '' when it's the same, else what to change
const differs = (found, name) => {
  const text = x => JSON.stringify(Array.isArray(x) ? [...new Set(x)].sort() : x);
  return text(found) === text(value(name)) ? ''
    : `${name} is ${text(found)} here, ${text(value(name))} in tests/fixtures/same-names.json. Update it there, and everywhere it's written:\n- ${names[name].where.join('\n- ')}`;
};

it("metrics' aggregations", () => {
  expect(differs(AGGREGATIONS, 'metric_aggregations')).toBe('');
  expect(differs(Object.keys(TRENDS_AGGREGATIONS), 'metric_aggregations')).toBe('');
  expect(differs(value('metric_aggregations').filter(aggregation => summary_aggregation({ aggregation }) === aggregation), 'metric_aggregations')).toBe('');
});

it('the Runs page', () => {
  expect(differs(STATUSES, 'runs_statuses')).toBe('');
  expect(differs(MAX_DAYS, 'runs_max_days')).toBe('');
  expect(differs(MAX_DAYS_WITH_CI, 'runs_max_days_with_ci')).toBe('');
});

it('regions of inputs', () => {
  expect(differs(REGION_TYPES, 'region_types')).toBe('');
  expect(differs([INPUT_REGION, INPUT_ANNOTATIONS], 'input_parameters')).toBe('');
  const region = { x: 0, y: 1, w: 2, h: 3, start: 1.5, end: 2 };
  expect(differs(value('region_types').filter(type => is_region({ ...region, type })), 'region_types')).toBe('');
});

it('folder inputs: words for each kind', () => {
  expect(differs(folder_header, 'folder_header')).toBe('');
  expect(differs(value('folder_kinds').filter(kind => folder_words({ kind, count: 2 })), 'folder_kinds')).toBe('');
  expect(differs(value('folder_kinds').filter(kind => folder_details({ kind, count: 2 }) !== 'A folder'), 'folder_kinds')).toBe('');
});

it('inputs in buckets', () => {
  const file = input_file_path('s3://bucket/data', 'a.png', ['s3://bucket/data/']);
  expect(differs(file.slice(0, file.indexOf('/bucket')), 'bucket_inputs_root')).toBe('');
});

it("people's pages", () => {
  const person = matchRoutes([{ path: app_paths.person }], `/${value('people_prefix')}alice`);
  expect(person.match.params).toEqual({ user_name: 'alice' });
});

it('where people export', () => {
  expect(differs(WHERE.map(where => where.offer), 'export_destinations')).toBe('');
});

it('links that fill the tuning form', () => {
  const sent = { label: 'a', batches: ['night'], parameter_search: { gain: [1, 2] }, search_type: 'sampler', n_iter: 3 };
  expect(differs(Object.keys(sent), 'tuning_prefill')).toBe('');
  const { prefill, warnings } = parse_prefill_link(JSON.stringify(sent));
  expect(warnings).toEqual([]);
  expect(differs(Object.keys(prefill), 'tuning_prefill')).toBe('');
  expect(Object.keys(form_from_link(prefill)).length).toBeGreaterThanOrEqual(value('tuning_prefill').length);
  expect(describe_link(prefill)).toHaveLength(4);
});

it("tiles from the images' values", () => {
  const { difference_codes, ...tiles } = value('value_tiles');
  // also in names.value_tiles.where
  expect({ tile: TILE, max_scale: MAX_SCALE, steps_per_octave: STEPS_PER_OCTAVE, aggregations: Object.keys(DIFF_AGGREGATIONS) }).toEqual(tiles);
  for (const [code, difference] of Object.entries(difference_codes)) expect(DIFFERENCES[code]).toBeCloseTo(difference, 4);
});

it('views of the app of qa mcp', () => {
  const folder = path.join(import.meta.dirname, '../mcp-app');
  const source = fs.readdirSync(folder).filter(name => name.endsWith('.jsx')).map(name => fs.readFileSync(path.join(folder, name), 'utf8')).join('\n');
  const routes = /routeOf[^]*?^}/m.exec(fs.readFileSync(path.join(folder, 'nav.js'), 'utf8'))[0];
  const views = [...source.matchAll(/\.view === "(\w+)"/g), ...routes.matchAll(/case "(\w+)"/g)].map(match => match[1]);
  expect(differs([...new Set([...views, 'text'])], 'mcp_app_views')).toBe('');
});
