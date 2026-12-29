/**
 * The commit page's views (routing/views.js): one registry, ids named like the views, older ids still read.
 */
import { VIEWS, VIEW_ALIASES, normalize_view, normalize_views, shows_reference_bar, metrics_views, view_label, has_view_options } from '../views';
import { batch_name, pretty_label } from '../../utils/batchName';
import schema from 'qaboard-schemas/qaboard.schema.json';

describe('views', () => {
  it('are the ones qaboard.yaml may name (outputs.default_tab_details, in its schema)', () => {
    // (the simulation is of one run, that only the URL names)
    const allowed = schema.$defs.tab.enum;
    expect(allowed).toEqual(expect.arrayContaining([...Object.keys(VIEWS).filter(id => id !== 'simulation'), ...Object.keys(VIEW_ALIASES)]));
    expect(allowed.filter(id => !Object.hasOwn(VIEWS, normalize_view(id)))).toEqual([]);
  });

  it('reads older ids, and underscores, as the views\' ids', () => {
    expect(normalize_view('bit-accuracy')).toBe('output-files');
    expect(normalize_view('bit_accuracy')).toBe('output-files');
    expect(normalize_view('output_list')).toBe('visualizations');
    expect(normalize_view('table-kpi')).toBe('metrics-table');
    expect(normalize_view('table-compare')).toBe('metrics-diff');
    expect(normalize_view('groups')).toBe('test-lists');
    expect(normalize_view('optimization')).toBe('tuning-analysis');
    expect(normalize_view('parameters')).toBe('artifacts');
    expect(normalize_view('local_changes')).toBe('local-changes');
    expect(normalize_view('summary')).toBe('summary');
    expect(normalize_view('metrics')).toBe('metrics-table');
    expect(normalize_view('unknown-view')).toBe('unknown-view');
    expect(normalize_views(undefined)).toBeUndefined();
    expect(normalize_views('output_list')).toEqual(['visualizations']);
  });

  it('leaves out ids that name no view: without any other, the page opens on its default view', () => {
    expect(normalize_views(['unknown-view', 'logs'])).toEqual(['logs']);
    expect(normalize_views('unknown-view')).toBeUndefined();
    expect(normalize_views(['constructor', 3, null, ''])).toBeUndefined();
    expect(normalize_views([])).toBeUndefined();
  });

  it('every alias names a view, and every view has a name, an icon and a hint', () => {
    for (const id of Object.values(VIEW_ALIASES)) expect(VIEWS[id]).toBeDefined();
    for (const view of Object.values(VIEWS)) {
      expect(view.label).toMatch(/^[A-Z][a-z]+( [a-z&/]+)*$/); // sentence case
      expect(view.icon).toBeTruthy();
      expect(view.hint).toBeTruthy();
    }
    expect(view_label('groups')).toBe('Test lists');
  });

  it('the metrics views, and the views about the new commit only', () => {
    expect(metrics_views).toEqual(['summary', 'metrics-table', 'metrics-diff']);
    expect(['visualizations', 'logs', 'simulation', 'tuning'].filter(has_view_options)).toEqual(['visualizations', 'logs']);
    expect(shows_reference_bar(['visualizations'])).toBe(true);
    // people compare a run's log with its reference's
    expect(shows_reference_bar(['logs'])).toBe(true);
    expect(shows_reference_bar(['test-lists'])).toBe(false);
    expect(shows_reference_bar(['tuning'])).toBe(false);
  });
});

describe('batch names', () => {
  it('the CI\'s batch is "default", like its label', () => {
    expect(batch_name({ label: 'default', origin: 'ci' })).toBe('default');
    expect(batch_name({ label: 'default' })).toBe('default');
    expect(pretty_label({ label: 'default' })).toBe('default');
    expect(batch_name({ label: 'sweep' })).toBe('sweep');
  });
  it('local batches: their own name, or with their user', () => {
    expect(batch_name({ label: '@alice| tune' })).toBe('tune');
    expect(batch_name({ label: '@alice| default' })).toBe('local run');
    expect(pretty_label({ label: '@alice| tune' })).toBe('alice 🏠 tune');
    expect(pretty_label({ label: '@alice| default' })).toBe('alice 🏠');
  });
});
