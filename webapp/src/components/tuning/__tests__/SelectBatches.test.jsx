/**
 * Tests for the batch selector of the commit navbar.
 * Run with: cd webapp && npm test -- SelectBatches
 */
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react';
import { act } from 'react';

import { SelectBatchesNav } from '../SelectBatches';


const make_commit = () => ({
  id: 'abc123',
  batches: Object.fromEntries(
    ['default', ...Array.from({length: 30}, (_, i) => `batch-${String(i).padStart(2, '0')}`)].map(label => [label, {
      label,
      data: {commands: {c: {user: 'alice'}}},
      outputs: {1: {output_type: 'slam', is_pending: false, is_failed: false}},
    }]),
  ),
});

const renderNav = (props = {}) => {
  const all = {commit: make_commit(), batch: {label: 'batch-05'}, milestone_batches: [], onChange: () => {}, ...props};
  const utils = render(<SelectBatchesNav {...all} />);
  return {...utils, rerenderNav: more => utils.rerender(<SelectBatchesNav {...all} {...more} />)};
};

const open = () => fireEvent.click(screen.getByRole('button'));
const listbox = () => screen.getByRole('listbox');
const activeLabel = () => listbox().querySelector('.bp6-active')?.textContent;


describe('SelectBatchesNav', () => {
  it('a long name can be cut in its middle, screen readers and the menu say it whole', () => {
    const label = 'night-outdoor/guided-denoise-sweep-strength-0.75';
    const commit = make_commit();
    commit.batches[label] = {...commit.batches['batch-05'], label};
    renderNav({commit, batch: {label}, compact: true});
    expect(screen.getByRole('button', {name: `Batch: ${label} 1/1`})).toBeInTheDocument();
    expect(document.querySelector('.qa-batch-name-end')).toHaveTextContent('-strength-0.75');
    open();
    expect(within(listbox()).getByText(label)).toBeInTheDocument();
  });

  it('lists the batches, CI first', () => {
    renderNav();
    open();
    const items = within(listbox()).getAllByRole('option');
    expect(items).toHaveLength(31);
    expect(items[0].textContent).toContain('default');
  });

  it('keeps the scroll position when the parent re-renders', async () => {
    // jsdom has no layout: fake 30px-high items in a 90px-high menu, so that Blueprint can scroll them into view
    const height = 30;
    const spies = [
      vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function () {
        const li = this.closest('li');
        return li ? [...li.parentElement.children].indexOf(li) * height : 0;
      }),
      vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(() => height),
      vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(() => 3 * height),
    ];
    const { rerenderNav } = renderNav();
    open();
    listbox().style.padding = '0px';
    // Blueprint scrolls to the selected batch, below the fold, a frame after its next update: wait for it, else it
    // happens after the re-render below (a frame isn't always enough under load), as if the re-render had scrolled
    await waitFor(() => expect(listbox().scrollTop).toBeGreaterThan(0));
    listbox().scrollTop = 500;
    // the navbar re-renders, and the commit was re-fetched, with the same content
    await act(async () => rerenderNav({filter: 'something', commit: make_commit()}));
    await act(() => new Promise(r => requestAnimationFrame(r)));
    expect(listbox().scrollTop).toBe(500);
    spies.forEach(s => s.mockRestore());
  });

  it('starts on the selected batch and keeps the active item across re-renders', async () => {
    const { rerenderNav } = renderNav();
    open();
    expect(activeLabel()).toContain('batch-05');
    fireEvent.keyDown(screen.getByRole('combobox'), {key: 'ArrowDown'});
    expect(activeLabel()).toContain('batch-06');
    await act(async () => rerenderNav({filter: 'something', commit: make_commit()}));
    expect(activeLabel()).toContain('batch-06');
  });

  it('shows updates to the batches', async () => {
    const { rerenderNav } = renderNav();
    expect(screen.getByRole('button').textContent).toContain('1/1');
    expect(screen.getByTitle('1 of 1 run finished')).toBeInTheDocument();
    const commit = make_commit();
    commit.batches['batch-05'].outputs[2] = {output_type: 'slam', is_failed: true};
    await act(async () => rerenderNav({commit, milestone_batches: ['batch-05']}));
    expect(within(screen.getByRole('button')).getByTitle('Milestone')).toBeInTheDocument();
    expect(screen.getByRole('button').textContent).toContain('batch-05');
    expect(screen.getByTitle('1 of 2 runs finished')).toHaveTextContent('1/2');
    expect(screen.getByTitle('1 failed')).toHaveTextContent('1');
  });

  it('compact: says how the runs did in words, with a ✓ only when all ended well', () => {
    const run = {output_type: 'slam', is_pending: false, is_failed: false};
    const commit = outputs => ({id: 'abc123', batches: {ci: {label: 'ci', outputs}}});
    const { rerenderNav } = renderNav({compact: true, batch: {label: 'ci'}, commit: commit({1: run, 2: run})});
    const button = screen.getByRole('button');
    expect(button).toHaveTextContent('ci2/2');
    expect(button.querySelector('[data-icon="tick-circle"]')).toBeInTheDocument();
    rerenderNav({commit: commit({1: run, 2: {...run, is_failed: true}})});
    expect(button).toHaveTextContent('ci1 failed of 2');
    expect(button.querySelector('[data-icon="tick-circle"]')).toBeNull();
    // not done yet: no ✓ either
    rerenderNav({commit: commit({1: run, 2: {...run, is_pending: true, is_running: true}, 3: {...run, is_pending: true}})});
    expect(button).toHaveTextContent('ci1/31 running');
    expect(screen.getByTitle('1 running, 1 waiting')).toBeInTheDocument();
    expect(button.querySelector('[data-icon="tick-circle"]')).toBeNull();
    rerenderNav({commit: commit({1: run, 2: {...run, is_pending: true}})});
    expect(button).toHaveTextContent('ci1/21 waiting');
  });

  it('re-opens on the selected batch', async () => {
    renderNav();
    open();
    fireEvent.keyDown(screen.getByRole('combobox'), {key: 'ArrowDown'});
    expect(activeLabel()).toContain('batch-06');
    fireEvent.keyDown(screen.getByRole('combobox'), {key: 'Escape'});
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    open();
    expect(activeLabel()).toContain('batch-05');
  });

  it('selects a batch on click', () => {
    const onChange = vi.fn();
    renderNav({onChange});
    open();
    fireEvent.click(screen.getByText('batch-10'));
    expect(onChange).toHaveBeenCalledWith({target: {value: 'batch-10'}});
  });

  it("puts a batch in the other row, with its button or Shift", () => {
    const onChange = vi.fn(), pick = vi.fn();
    renderNav({onChange, other: {key: 0, label: 'main', color: 'purple', pick}});
    open();
    const option = screen.getByText('batch-10').closest('[role="option"]');
    fireEvent.click(option.querySelector('.qa-batch-other'));
    expect(pick).toHaveBeenLastCalledWith('batch-10');
    open();
    fireEvent.click(screen.getByText('batch-11'), {shiftKey: true});
    expect(pick).toHaveBeenLastCalledWith('batch-11');
    expect(onChange).not.toHaveBeenCalled();
  });

  it('filters by user and status', () => {
    renderNav();
    open();
    fireEvent.change(screen.getByRole('combobox'), {target: {value: 'batch-2'}});
    expect(within(listbox()).getAllByRole('option')).toHaveLength(10);
  });

  it("doesn't say a batch has no results while the commit loads", () => {
    const { rerenderNav } = renderNav({commit: {id: 'abc123', batches: {}, is_loaded: false}});
    expect(screen.queryByText(/no results/)).not.toBeInTheDocument();
    rerenderNav({commit: {id: 'abc123', batches: {}, is_loaded: true}});
    expect(screen.getByRole('button')).toHaveTextContent('batch-05 (no results)');
  });

  it("doesn't show a select for a commit that failed to load", () => {
    renderNav({commit: {id: 'abc123', batches: {}, is_loaded: true, error: '500 Internal Server Error'}});
    expect(screen.queryByRole('button')).toBeNull();
  });

  it("doesn't check batches without runs", () => {
    renderNav({commit: {id: 'abc123', batches: {empty: {label: 'empty', outputs: {}}}}, batch: {label: 'empty'}});
    expect(screen.getByText('no runs')).toBeInTheDocument();
    expect(screen.queryByTitle(/runs? finished/)).not.toBeInTheDocument();
  });

  it("names a user's local batches once", () => {
    const local = (label, user) => ({label, data: {type: 'local', commands: {c: {user}}}, outputs: {1: {output_type: 'slam', is_pending: false, is_failed: false}}});
    const commit = {id: 'abc123', batches: {'@root| default': local('@root| default', 'root'), '@root| tuned': local('@root| tuned', 'root'), '@bob| x': local('@bob| x', 'alice')}};
    renderNav({commit, batch: {label: '@root| default'}});
    const button = screen.getByRole('button');
    expect(button).toHaveAccessibleName(/^Batch: root 🏠/);
    expect(button.textContent).not.toMatch(/root.*root/);
    open();
    const options = within(listbox()).getAllByRole('option').map(o => o.textContent);
    expect(options.find(o => o.includes('tuned'))).not.toMatch(/tuned.*root/);
    // someone else ran it: we say who
    expect(options.find(o => o.includes('bob'))).toContain('alice');
    // and users can still filter by who ran them
    fireEvent.change(screen.getByRole('combobox'), {target: {value: 'alice'}});
    expect(within(listbox()).getAllByRole('option')).toHaveLength(1);
  });
});
