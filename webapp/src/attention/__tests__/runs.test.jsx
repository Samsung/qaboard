// The order and the groups of the runs above them, and their sections. Run with: cd webapp && npm test -- attention
import { act, fireEvent, screen, within } from '@testing-library/react';
import { renderWithProviders } from '../../test-utils';

import { ComparisonContext } from '../../comparison/useComparison';
import { history } from '../../routing/router';
import { usePrefsStore } from '../../stores/prefs';
import { RunsSection } from '../RunsSection';
import { RunsToolbar } from '../RunsToolbar';
import { Reason } from '../Reason';
import { useSections } from '../sections';

const psnr = { key: 'psnr', label: 'PSNR', short_label: 'PSNR', scale: 1, suffix: ' dB', smaller_is_better: false };
const time = { key: 'time', label: 'Time', short_label: 'Time', scale: 1, suffix: '', smaller_is_better: null };
const outputs = {
  1: { data: { batch: 'night' }, test_input_metadata: { scene: 'a' } }, 2: { data: { batch: 'day' }, test_input_metadata: { scene: 'b' } },
  3: { data: { batch: 'day' }, test_input_metadata: { scene: 'b' } }, 4: { data: { batch: 'day' }, test_input_metadata: { scene: 'b' } },
};
const comparison = rest => ({
  sorting: { by: 'attention', order: 1, default_by: 'attention' },
  grouping: { by: 'attention', default_by: 'attention', sections: [] },
  new_batch: { outputs, used_metrics: new Set(['psnr', 'time']), metrics_with_refs: new Set(['psnr']) },
  metrics: { available_metrics: { psnr, time } },
  sides: [], moved: 0, reorder: vi.fn(), ...rest,
});
const toolbar = (rest, props) => renderWithProviders(<ComparisonContext.Provider value={comparison(rest)}><RunsToolbar groups {...props}/></ComparisonContext.Provider>);
const select = name => screen.getByRole('combobox', { name });
const query = () => Object.fromEntries(new URLSearchParams(history.location.search));

describe('the order and the groups', () => {
  beforeEach(() => act(() => history.replace('/p/commit/abc')));

  test('says which metrics decide what changed', () => {
    const text = (judged_on, rest) => {
      const { unmount } = toolbar({ new_batch: { ...comparison().new_batch, judged_on }, ...rest });
      const found = screen.queryByTestId('judged-on')?.textContent;
      unmount();
      return found;
    };
    expect(text(['psnr'])).toBe('judged on PSNR');
    expect(text(['psnr', 'time'])).toBe('judged on 2 metrics');
    // no reference, or another order
    expect(text([])).toBeUndefined();
    expect(text(['psnr'], { sorting: { by: 'psnr', order: 1, default_by: 'attention' }, grouping: { by: 'none', default_by: 'none', sections: null } })).toBeUndefined();
  });

  test('the default order needs no direction, and is not in the URL', () => {
    toolbar();
    expect(select('Sort runs by')).toHaveDisplayValue('What changed');
    expect(screen.queryByRole('combobox', { name: 'Sort order' })).toBeNull();
    fireEvent.change(select('Sort runs by'), { target: { value: 'psnr' } });
    expect(query()).toMatchObject({ sort_by: 'psnr' });
    fireEvent.change(select('Sort runs by'), { target: { value: 'attention' } });
    expect(query().sort_by).toBeUndefined();
  });

  test('metrics start worst first, by their change: largest first', () => {
    const { unmount } = toolbar({ sorting: { by: 'psnr', order: 1, default_by: 'attention' } });
    expect(select('Sort order')).toHaveDisplayValue('Lowest (worst) first');
    fireEvent.change(select('Sort order'), { target: { value: '-1' } });
    expect(query().sort_order).toBe('-1');
    unmount();
    toolbar({ sorting: { by: 'change:psnr', order: -1, default_by: 'attention' } });
    expect(select('Sort order')).toHaveDisplayValue('Largest change first');
    // only the metrics the reference runs have
    expect(screen.queryByRole('option', { name: 'Change of Time' })).toBeNull();
  });

  test('offers what tells runs apart', () => {
    toolbar();
    expect(within(select('Sort runs by')).getByRole('option', { name: 'Batch' })).toBeInTheDocument();
    // all the runs have the same database
    expect(screen.queryByRole('option', { name: 'Database' })).toBeNull();
    expect(within(select('Group runs by')).getAllByRole('option').map(option => option.textContent)).toEqual(['None', 'What changed', 'Batch', 'scene']);
    fireEvent.change(select('Group runs by'), { target: { value: 'meta.scene' } });
    expect(query().group_by).toBe('meta.scene');
  });

  test('tables have no groups; one run has no order', () => {
    toolbar({}, { groups: false }).unmount();
    toolbar({ new_batch: { outputs: { 1: outputs[1] } } });
    expect(screen.queryByRole('group', { name: 'Order of the runs' })).toBeNull();
  });

  test('new results are put in order when people ask, or by themselves at the top of the page', () => {
    const reorder = vi.fn();
    window.scrollY = 800;
    const { unmount } = toolbar({ moved: 3, reorder });
    expect(reorder).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '3 new results: reorder' }));
    expect(reorder).toHaveBeenCalledTimes(1);
    unmount();
    window.scrollY = 0;
    toolbar({ moved: 1, reorder });
    expect(reorder).toHaveBeenCalledTimes(2);
  });
});

const attention = {
  1: { kind: 'regressed', change: { key: 'psnr', delta: -2, delta_relative: -0.05, size: 0.05 }, others: [] },
  2: { kind: 'regressed', change: { key: 'psnr', delta: -4, delta_relative: -0.1, size: 0.1 }, others: [] },
  3: { kind: 'same', change: null, others: [] },
};
const sections = [
  { key: 'attention:regressed', label: 'Regressed', kind: 'regressed', ids: ['1', '2'] },
  { key: 'attention:same', label: 'Same metrics', kind: 'same', ids: ['3'] },
];
const Sections = ({ sections: shown = sections }) => {
  const { is_folded, fold } = useSections({ project: 'p', sections: shown });
  return shown.map(section => <RunsSection key={section.key} section={section} folded={is_folded(section)} onFold={folded => fold(section, folded)} attention={attention} available_metrics={{ psnr }} reference="main">
    {section.ids.map(id => <div key={id} className="output-card" data-output-id={id}>run {id}</div>)}
  </RunsSection>);
};

describe('sections', () => {
  test("what can be skipped starts folded, with its count; people's choice is remembered", () => {
    const { unmount } = renderWithProviders(<Sections/>);
    expect(screen.getByRole('button', { name: /Regressed\s*2\s*largest: PSNR -4 dB \(-10%\)/ })).toHaveAttribute('aria-expanded', 'true');
    const same = screen.getByRole('button', { name: /Same metrics\s*1/ });
    expect(same).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('run 3')).toBeNull();
    fireEvent.click(same);
    expect(screen.getByText('run 3')).toBeInTheDocument();
    unmount();
    renderWithProviders(<Sections/>);
    expect(screen.getByText('run 3')).toBeInTheDocument();
    // back to the default: nothing to remember
    fireEvent.click(screen.getByRole('button', { name: /Same metrics/ }));
    expect(usePrefsStore.getState().sectionsFolded.p).toEqual({});
  });

  test('when nothing needs a look, the runs show', () => {
    renderWithProviders(<Sections sections={[sections[1]]}/>);
    expect(screen.getByText('run 3')).toBeInTheDocument();
  });

  test('sections that are not about what changed say how many runs need a look', () => {
    renderWithProviders(<Sections sections={[{ key: 'meta.scene:night', label: 'night', kind: null, ids: ['1', '2', '3'] }]}/>);
    expect(screen.getByRole('button', { name: /night/ })).toHaveTextContent('night32 regressed1 same metrics');
  });
});

test('cards say why a run needs a look, unless they say it already', () => {
  const { rerender } = renderWithProviders(<Reason attention={attention[1]} available_metrics={{ psnr }}/>);
  expect(screen.getByTestId('run-reason')).toHaveTextContent('RegressedPSNR -2 dB');
  rerender(<Reason attention={{ kind: 'failed', like_reference: false }}/>);
  expect(screen.queryByTestId('run-reason')).toBeNull();
  rerender(<Reason attention={{ kind: 'failed', like_reference: true }} reference="main"/>);
  expect(screen.getByTestId('run-reason')).toHaveTextContent('Fails in main too');
});

test("cards don't repeat their section, their metrics' tags, or that nothing changed", () => {
  const props = { available_metrics: { psnr }, reference: 'main' };
  const reason = () => screen.queryByTestId('run-reason');
  const shown_metrics = new Set(['psnr']);
  const { rerender } = renderWithProviders(<Reason {...props} attention={attention[1]} in_kind/>);
  expect(reason()).toHaveTextContent('Regressed: PSNR -2 dB');
  expect(screen.getByText('Regressed:')).toHaveClass('qa-sr-only');
  rerender(<Reason {...props} attention={attention[1]} shown_metrics={shown_metrics}/>);
  expect(reason()).toHaveTextContent(/^Regressed$/);
  rerender(<Reason {...props} attention={attention[1]} in_kind shown_metrics={shown_metrics}/>);
  expect(reason()).toBeNull();
  rerender(<Reason {...props} attention={attention[3]}/>);
  expect(reason()).toBeNull();
  rerender(<Reason {...props} attention={{ ...attention[1], kind: 'small' }}/>);
  expect(reason()).toBeNull();
  // among the improved ones
  rerender(<Reason {...props} attention={{ kind: 'improved', change: null, others: [], fixed: true }} in_kind/>);
  expect(reason()).toHaveTextContent('FixedFailed in main');
});
