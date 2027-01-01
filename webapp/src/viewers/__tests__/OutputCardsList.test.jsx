/**
 * Tests for the list of output cards: incremental rendering and shared manifests.
 * Run with: cd webapp && npm test -- OutputCardsList
 */
import { screen, waitFor, fireEvent, within } from '@testing-library/react';
import { act } from 'react';
import { setupIntersectionMocking, resetIntersectionMocking, mockAllIsIntersecting } from 'react-intersection-observer/test-utils';
import { MemoryRouter } from 'react-router';
import { renderWithProviders, test_labels } from '../../test-utils';
import { ProvideComparison, TogetherContext } from '../../comparison/useComparison';
import { side_color } from '../../design/sideColors';

import { OutputCardsList } from '../OutputCardsList';
import { CardWidthButton } from '../../commitPage/CardWidthButton';
import { LayoutSwitch } from '../../layouts/LayoutSwitch';
import { usePrefsStore } from '../../stores/prefs';
import { goToRun, useCurrentRunStore } from '../../routing/currentRun';


const make_output = (id, extra) => ({
  id,
  output_type: 'slam',
  platform: 'linux',
  configurations: [],
  extra_parameters: {},
  is_failed: false,
  is_pending: false,
  is_running: false,
  data: {},
  metrics: {},
  output_dir_url: `/s/out/${id}`,
  test_input_database: '/db',
  test_input_path: `input_${id}`,
  test_input_metadata: {},
  created_date: '2026-09-01T10:00:00Z',
  ...extra,
});

// what the image viewer was last given
let image_viewer_props;
vi.mock('../images/QaboardImageViewer', () => ({
  default: props => {
    image_viewer_props = props;
    return <div data-testid="image-viewer"/>;
  },
}));

// loaded when a card first shows it: here, so that findBy* waits for it to render, not for a busy machine to transform its modules
beforeAll(() => import('../media/LoggedMedia'), 30_000);

const render_list = props => renderWithProviders(<MemoryRouter><OutputCardsList {...props} /></MemoryRouter>);
const cards = container => container.querySelectorAll('div.output-card:not(.bp6-card)');

const batches = nb_outputs => {
  const outputs = Object.fromEntries([...Array(nb_outputs).keys()].map(i => [i, make_output(i, { reference_id: 1000 })]));
  return {
    new_batch: { outputs, filtered: { outputs: Object.keys(outputs).map(Number) } },
    ref_batch: { outputs: { 1000: make_output(1000) } },
  };
};

const props = {
  project: 'proj',
  config: { outputs: { visualizations: [] } },
  metrics: { main_metrics: [], available_metrics: {} },
  new_commit: { id: 'abc', branch: 'main' },
  controls: { show: {}, dynamic_options: {}, dynamic_options_sync: {} },
};

beforeEach(() => {
  setupIntersectionMocking(vi.fn);
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ 'log.txt': { st_size: 10, md5: 'x' } }), { status: 200 })));
});

afterEach(() => {
  resetIntersectionMocking();
  vi.unstubAllGlobals();
});


describe('OutputCardsList', () => {
  test('in sections: folded ones render no card, and going to one of their runs shows it', async () => {
    const shown = batches(4);
    const sections = [{ key: 'attention:improved', label: 'Improved', kind: 'improved', ids: [2, 0] }, { key: 'attention:same', label: 'Same metrics', kind: 'same', ids: [1, 3] }];
    const { container } = render_list({ ...props, ...shown, sections });
    const ids = () => [...cards(container)].map(card => card.dataset.outputId);
    expect(ids()).toEqual(['2', '0']);
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    // what j and k go through
    expect(useCurrentRunStore.getState().shown).toEqual([2, 0]);
    act(() => goToRun(3));
    expect(ids()).toEqual(['2', '0', '1', '3']);
    await waitFor(() => expect(scrollIntoView.mock.contexts.map(card => card.dataset.outputId)).toEqual(['3']));
    expect(container.querySelector('[aria-current]').dataset.outputId).toBe('3');
    expect(document.activeElement.dataset.outputId).toBe('3');
    expect(screen.getByTestId('run-position')).toHaveTextContent('2 of 2');
    delete Element.prototype.scrollIntoView;
  });

  it('says why a run failed when we know, else points to the logs', () => {
    const outputs = {
      1: make_output(1, { is_failed: true }),
      2: make_output(2, { is_failed: true, data: { stopped: 'stopped by SIGTERM after 3 min 5 s (Slurm job 1234_7)' } }),
      3: make_output(3, { is_failed: true, data: { failed_reason: 'Its batch was stopped.' } }),
    };
    render_list({ ...props, new_batch: { outputs, filtered: { outputs: [1, 2, 3] } }, ref_batch: { outputs: {} } });
    act(() => mockAllIsIntersecting(true));
    expect(screen.getAllByRole('button', { name: /^Failed/ }).map(button => button.textContent)).toEqual([
      'Failed: see the logs', 'Failed: stopped by SIGTERM after 3 min 5 s (Slurm job 1234_7)', 'Failed: Its batch was stopped.',
    ]);
  });

  it('goes to the card of the sound or point cloud that a link opens', async () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    const controls = JSON.stringify({ audio_region: { run: 2, path: 'out.wav', start: 1, end: 2 } });
    window.history.replaceState(null, '', `/?controls=${encodeURIComponent(controls)}`);
    render_list({ ...props, ...batches(3) });
    await waitFor(() => expect(scrollIntoView.mock.contexts.map(card => card.dataset.outputId)).toEqual(['2']));
    // it isn't the current run: nothing else changes in the page
    expect(useCurrentRunStore.getState().run).toBeNull();
    window.history.replaceState(null, '', '/');
    delete Element.prototype.scrollIntoView;
  });

  it('renders all the cards of usual batches, so that Ctrl+F finds them', () => {
    const { container } = render_list({ ...props, ...batches(300) });
    expect(cards(container)).toHaveLength(300);
    expect(screen.queryByText(/Show all/)).toBeNull();
  }, 30_000);

  it('gives cards the whole row by default, at most the width qaboard.yaml sets', () => {
    const { container, unmount } = render_list({ ...props, ...batches(2) });
    cards(container).forEach(card => expect(card.style.flexBasis).toBe('100%'));
    unmount();
    const narrow = render_list({ ...props, ...batches(2), config: { outputs: { visualizations: [], style: { width: '840px' } } } });
    // min(840px, 100%): jsdom doesn't parse min(), we only check it isn't the whole row
    cards(narrow.container).forEach(card => expect(card.style.flexBasis).not.toBe('100%'));
    // whatever a viewer needs, a card isn't wider than the page
    cards(narrow.container).forEach(card => expect(card.style.maxWidth).toBe('100%'));
  });

  it('makes all the cards as wide as the page with the button above them, whatever width qaboard.yaml sets', () => {
    const config = { outputs: { visualizations: [], style: { width: '840px' } } };
    const { container } = renderWithProviders(<MemoryRouter>
      <CardWidthButton project="proj" width="840px"/>
      <OutputCardsList {...props} {...batches(2)} config={config}/>
    </MemoryRouter>);
    cards(container).forEach(card => expect(card.style.flexBasis).not.toBe('100%'));
    fireEvent.click(screen.getByRole('button', { name: 'Cards as wide as the page' }));
    cards(container).forEach(card => expect(card.style.flexBasis).toBe('100%'));
    // remembered for this project only
    expect(usePrefsStore.getState().cardsFullWidth).toEqual({ proj: true });
    // back: jsdom ignores min(840px, 100%) and keeps the previous width, so we check the preference
    fireEvent.click(screen.getByRole('button', { name: 'Cards at most 840px wide' }));
    expect(usePrefsStore.getState().cardsFullWidth).toEqual({});
  });

  it('switches between the cards and their contact sheet from above them', () => {
    const switch_of = () => <LayoutSwitch layouts={['cards', 'sheet', 'tiles', 'rows']} layout={usePrefsStore.getState().runsLayout}/>;
    const { rerender } = renderWithProviders(switch_of());
    expect(screen.getByRole('radio', { name: 'Cards' })).toBeChecked();
    fireEvent.click(screen.getByRole('radio', { name: 'Sheet' }));
    expect(usePrefsStore.getState().runsLayout).toBe('sheet');
    rerender(switch_of());
    expect(screen.getByRole('radio', { name: 'Sheet' })).toBeChecked();
    fireEvent.click(screen.getByRole('radio', { name: 'Cards' }));
    expect(usePrefsStore.getState().runsLayout).toBe('cards');
  });

  it('keeps cards light until they come into view, but the first ones, on screen when the page opens', () => {
    const { container } = render_list({ ...props, ...batches(4) });
    expect(screen.getByText('input_3')).toBeInTheDocument();
    expect(screen.getAllByLabelText('Run actions')).toHaveLength(2);
    act(() => mockAllIsIntersecting(true));
    expect(screen.getAllByLabelText('Run actions')).toHaveLength(4);
    expect(cards(container)).toHaveLength(4);
  });

  it("keeps what people chose in a card they saw, off the screen or once its run was redone", async () => {
    two_scenes();
    const controls = { ...props.controls, dynamic_options: { scene: ['b'] }, dynamic_options_sync: { scene: false } };
    const list = data => <MemoryRouter><OutputCardsList {...props} {...data} config={scene_config} controls={controls} onRegisterOutputOptions={vi.fn()}/></MemoryRouter>;
    const data = batches(1);
    const { rerender } = renderWithProviders(list(data));
    act(() => mockAllIsIntersecting(true));
    const select = await screen.findByRole('combobox');
    fireEvent.change(select, { target: { value: 'a' } });
    act(() => mockAllIsIntersecting(false));
    expect(screen.getByRole('combobox')).toBe(select);
    expect(select).toHaveValue('a');

    const with_run = extra => ({ ...data, new_batch: { ...data.new_batch, outputs: { 0: { ...data.new_batch.outputs[0], ...extra } } } });
    rerender(list(with_run({ is_pending: true })));
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    rerender(list(with_run({ is_pending: false })));
    expect(await screen.findByRole('combobox')).toHaveValue('a');
  });

  it('keeps the viewers of the first cards when the runs are in another order', async () => {
    two_scenes();
    const controls = { ...props.controls, dynamic_options: { scene: ['b'] }, dynamic_options_sync: { scene: false } };
    const list = data => <MemoryRouter><OutputCardsList {...props} {...data} config={scene_config} controls={controls} onRegisterOutputOptions={vi.fn()}/></MemoryRouter>;
    const data = batches(4);
    const { container, rerender } = renderWithProviders(list(data));
    await waitFor(() => expect(screen.getAllByRole('combobox')).toHaveLength(2));
    const [select] = screen.getAllByRole('combobox');
    fireEvent.change(select, { target: { value: 'a' } });
    rerender(list({ ...data, new_batch: { ...data.new_batch, filtered: { outputs: [3, 2, 1, 0] } } }));
    // both that were first, below, and both that are now
    await waitFor(() => expect(screen.getAllByRole('combobox')).toHaveLength(4));
    expect(within(cards(container)[3]).getByRole('combobox')).toBe(select);
    expect(select).toHaveValue('a');
  });

  it('keeps the cards people used when they sort the runs, fold their section or filter them', async () => {
    two_scenes();
    const controls = { ...props.controls, dynamic_options: { scene: ['b'] }, dynamic_options_sync: { scene: false } };
    const list = data => <MemoryRouter><OutputCardsList {...props} {...data} config={scene_config} controls={controls} onRegisterOutputOptions={vi.fn()}/></MemoryRouter>;
    const data = batches(4);
    const sections = [{ key: 'attention:improved', label: 'Improved', kind: 'improved', ids: [2, 0] }, { key: 'attention:same', label: 'Same metrics', kind: 'same', ids: [1, 3] }];
    const { container, rerender } = renderWithProviders(list({ ...data, sections }));
    await waitFor(() => expect(screen.getAllByRole('combobox')).toHaveLength(2));
    const [select] = screen.getAllByRole('combobox');
    fireEvent.change(select, { target: { value: 'a' } });
    const card = select.closest('[data-run]');
    const ids = () => [...container.querySelectorAll('.output-card[data-run]')].map(card => card.dataset.outputId);
    expect(ids()).toEqual(['2', '0']);

    // sorted: no sections
    rerender(list({ ...data, new_batch: { ...data.new_batch, filtered: { outputs: [3, 1, 0, 2] } } }));
    expect(ids()).toEqual(['3', '1', '0', '2']);
    expect(card).toContainElement(select);
    expect(select).toHaveValue('a');
    rerender(list({ ...data, sections }));
    expect(ids()).toEqual(['2', '0']);

    // put away, nobody finds it: the keyboard, screen readers, what looks for its run on the page
    fireEvent.click(screen.getByRole('button', { name: /^Improved/ }));
    expect(ids()).toEqual([]);
    expect(card).toHaveAttribute('inert');
    fireEvent.click(screen.getByRole('button', { name: /^Improved/ }));
    expect(ids()).toEqual(['2', '0']);
    expect(card).not.toHaveAttribute('inert');

    // left out by a filter, and by one that leaves none
    for (const outputs of [[0], []]) {
      rerender(list({ ...data, sections: null, new_batch: { ...data.new_batch, filtered: { outputs } } }));
      expect(ids()).toEqual(outputs.map(String));
    }
    rerender(list({ ...data, sections }));
    expect(ids()).toEqual(['2', '0']);
    expect(screen.getAllByRole('combobox')[0]).toBe(select);
    expect(select).toHaveValue('a');

    // another batch: gone
    rerender(list({ ...data, new_batch: { outputs: { 9: make_output(9) }, filtered: { outputs: [9] } } }));
    expect(ids()).toEqual(['9']);
    expect(card).not.toBeInTheDocument();
  });

  it("gives the cards' header its actions, each named, and leaves the run's time, storage and date to its menu", async () => {
    const outputs = { 1: make_output(1, { configurations: ['base'], metrics: { compute_time: 125 }, data: { storage: 15_000 } }) };
    render_list({ ...props, new_batch: { outputs, filtered: { outputs: [1] } }, ref_batch: { outputs: {} } });
    act(() => mockAllIsIntersecting(true));
    // the viewers have their own full screen: the card has none
    expect(screen.queryByLabelText('Full screen')).toBeNull();
    expect(screen.getByLabelText('Open the output directory')).toBeInTheDocument();
    expect(screen.getByLabelText('Copy the path of the output directory')).toBeInTheDocument();
    for (const fact of ['2min5s', '15.0 kB']) expect(screen.queryByText(fact)).toBeNull();
    fireEvent.click(screen.getByLabelText('Run actions'));
    expect(await screen.findByText('Input path')).toBeInTheDocument();
    expect(screen.getByText('Redo')).toBeInTheDocument();
    for (const fact of ['2min5s', '15.0 kB']) expect(screen.getByText(fact)).toBeInTheDocument();
  });

  it('shows the run info in the cards\' menus too, like in the logs', async () => {
    render_list({ ...props, ...batches(1) });
    act(() => mockAllIsIntersecting(true));
    expect(screen.getByText('input_0').closest('.bp6-heading')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Run actions'));
    expect(await screen.findByText('Input path')).toBeInTheDocument();
    expect(screen.getByText('Trends')).toBeInTheDocument();
  });

  it('renders the cards of big batches incrementally, as users scroll', async () => {
    const { container } = render_list({ ...props, ...batches(450) });
    expect(cards(container)).toHaveLength(300);
    act(() => mockAllIsIntersecting(true));
    await waitFor(() => expect(cards(container)).toHaveLength(450));
    expect(screen.queryByText(/Show all/)).toBeNull();
  }, 30_000);

  it('can show all the cards of big batches at once', () => {
    const { container } = render_list({ ...props, ...batches(450) });
    fireEvent.click(screen.getByText('Show all 450 runs'));
    expect(cards(container)).toHaveLength(450);
    expect(screen.getByText('input_449')).toBeInTheDocument();
  }, 30_000);

  it('fetches each manifest once, even when cards share a reference', async () => {
    render_list({ ...props, ...batches(3) });
    act(() => mockAllIsIntersecting(true));
    const urls = () => fetch.mock.calls.map(([url]) => url);
    await waitFor(() => expect(urls()).toContain('/s/out/2/manifest.outputs.json'));
    expect(urls().filter(url => url === '/s/out/1000/manifest.outputs.json')).toHaveLength(1);
    expect(urls().filter(url => url === '/s/out/0/manifest.outputs.json')).toHaveLength(1);
  });

  it('says when the batch has no runs, or when none matches the filter', () => {
    const empty = { new_batch: { outputs: {}, filtered: { outputs: [] } }, ref_batch: { outputs: {} } };
    const { unmount } = render_list({ ...props, ...empty });
    expect(screen.getByText('No runs in this batch yet')).toBeInTheDocument();
    unmount();

    const { new_batch, ref_batch } = batches(2);
    renderWithProviders(<MemoryRouter initialEntries={['/p/commit/abc?filter=nothing']}>
      <OutputCardsList {...props} ref_batch={ref_batch} new_batch={{ ...new_batch, filtered: { outputs: [] } }}/>
    </MemoryRouter>);
    expect(screen.getByText('No run matches “nothing”')).toBeInTheDocument();
    expect(screen.getByText('Clear the filter')).toBeInTheDocument();
  });

  it("doesn't mutate the batches", () => {
    const { new_batch, ref_batch } = batches(5);
    Object.freeze(new_batch.filtered.outputs);
    Object.values(new_batch.outputs).forEach(Object.freeze);
    render_list({ ...props, new_batch, ref_batch });
    act(() => mockAllIsIntersecting(true));
    expect(screen.getByText('input_4')).toBeInTheDocument();
  });

  const two_scenes = () => fetch.mockImplementation(async () => new Response(JSON.stringify({ 'a/out.bin': { md5: '1' }, 'b/out.bin': { md5: '2' } }), { status: 200 }));
  const scene_config = { outputs: { visualizations: [{ name: 'Out', path: ':scene/out.bin', type: 'unknown/type' }] } };

  it('registers the options of the visualizations, linked by default: values come from the controls panel', async () => {
    two_scenes();
    const onRegisterOutputOptions = vi.fn();
    renderWithProviders(<MemoryRouter><OutputCardsList {...props} {...batches(1)} config={scene_config} onRegisterOutputOptions={onRegisterOutputOptions} /></MemoryRouter>);
    act(() => mockAllIsIntersecting(true));
    await waitFor(() => expect(onRegisterOutputOptions).toHaveBeenCalled());
    const [output_id, options] = onRegisterOutputOptions.mock.calls.at(-1);
    expect(output_id).toBe(0);
    expect(options.scene.values).toEqual(['a', 'b']);
    expect(await screen.findByText(/No viewer for the type/)).toHaveTextContent('unknown/type');
    expect(screen.getByText('a/out.bin')).toBeInTheDocument();
  });

  it('gives the image viewer the references shown together with the one compared: their run and its files', async () => {
    fetch.mockImplementation(async url => String(url).includes('/s/out/3000')
      ? new Response('', { status: 500 })
      : new Response(JSON.stringify({ 'out.png': { md5: String(url) }, 'out.bin': { md5: '1' } }), { status: 200 }));
    const config = { outputs: { visualizations: [{ name: 'Image', path: 'out.png' }, { name: 'Other', path: 'out.bin', type: 'unknown/type' }] } };
    const runs = { 2000: make_output(2000), 3000: make_output(3000) };
    const reference = (number, extra) => ({ id: `proj/${number}/default/`, key: `reference-${number}`, number, label: `ref ${number}`, color: side_color(number), loading: false, match: () => undefined, ...extra });
    const together = [
      reference(2, { match: output => output?.id === 0 ? runs[2000] : undefined }),
      // its files can't be listed
      reference(3, { match: () => runs[3000] }),
      // still loading its runs
      reference(4, { loading: true }),
      // no run matches
      reference(5),
    ];
    const list = <MemoryRouter><OutputCardsList {...props} {...batches(1)} config={config} onRegisterOutputOptions={vi.fn()} /></MemoryRouter>;
    const page = together => <ProvideComparison value={{ labels: test_labels, together }}><TogetherContext.Provider value={together}>{list}</TogetherContext.Provider></ProvideComparison>;
    const { rerender } = renderWithProviders(page(together));
    act(() => mockAllIsIntersecting(true));
    await screen.findByTestId('image-viewer');
    await waitFor(() => expect(image_viewer_props.others[1].manifest).toEqual({}));
    const { others } = image_viewer_props;
    expect(others).toEqual([
      { id: 'proj/2/default/', key: 'reference-2', number: 2, label: 'ref 2', color: together[0].color, output: runs[2000], manifest: { 'manifest.outputs.json': {}, 'out.png': { md5: '/s/out/2000/manifest.outputs.json' }, 'out.bin': { md5: '1' } }, loading: false },
      { id: 'proj/3/default/', key: 'reference-3', number: 3, label: 'ref 3', color: together[1].color, output: runs[3000], manifest: {}, loading: false },
      { id: 'proj/4/default/', key: 'reference-4', number: 4, label: 'ref 4', color: together[2].color, output: undefined, manifest: undefined, loading: true },
      { id: 'proj/5/default/', key: 'reference-5', number: 5, label: 'ref 5', color: together[3].color, output: undefined, manifest: undefined, loading: false },
    ]);
    // the other viewers compare with the reference only
    expect(await screen.findByText(/No viewer for the type/)).toBeInTheDocument();
    // the same while nothing changes, none without ticks
    rerender(page(together));
    expect(image_viewer_props.others).toBe(others);
    rerender(page([]));
    await waitFor(() => expect(image_viewer_props.others).toEqual([]));
    const none = image_viewer_props.others;
    rerender(<ProvideComparison value={{ labels: test_labels }}>{list}</ProvideComparison>);
    expect(image_viewer_props.others).toBe(none);
  });

  it("links to the input's Trends from the run's menu, from 3 days before the commit", async () => {
    const history_link = async () => {
      fireEvent.click(screen.getAllByLabelText('Run actions')[0]);
      return new URL((await screen.findByTitle("See this input's results over time")).closest('a').href, 'http://localhost');
    };
    // Trends shows the last 3 days by default: an older commit wouldn't be in it
    const { unmount } = render_list({ ...props, ...batches(1), new_commit: { id: 'abc', branch: 'main', authored_datetime: '2020-01-10T10:00:00Z' } });
    act(() => mockAllIsIntersecting(true));
    // the input's path is not a link anymore
    expect(screen.getByText('input_0').closest('a')).toBeNull();
    const link = await history_link();
    expect(link.pathname).toBe('/proj/trends/main');
    expect(link.searchParams.get('from')).toBe('2020-01-07');
    expect(link.searchParams.get('filter')).toBe('input_0');
    unmount();
    // recent commits are in the default dates
    render_list({ ...props, ...batches(1), new_commit: { id: 'abc', branch: 'main', authored_datetime: new Date().toISOString() } });
    act(() => mockAllIsIntersecting(true));
    expect((await history_link()).searchParams.get('from')).toBeNull();
  });

  it('draws the visualizations of projects that use their old name, detailed_views', async () => {
    fetch.mockImplementation(async () => new Response(JSON.stringify({ 'out.bin': { md5: '1' } }), { status: 200 }));
    const config = { outputs: { detailed_views: [{ name: 'Out', path: 'out.bin', type: 'unknown/type' }] } };
    renderWithProviders(<MemoryRouter><OutputCardsList {...props} {...batches(1)} config={config} onRegisterOutputOptions={vi.fn()} /></MemoryRouter>);
    act(() => mockAllIsIntersecting(true));
    expect(await screen.findByText(/No viewer for the type/)).toHaveTextContent('unknown/type');
  });

  it("says when the run doesn't have the value selected for all outputs, and shows the closest", async () => {
    fetch.mockImplementation(async () => new Response(JSON.stringify({ '1/out.bin': {}, '2/out.bin': {}, '10/out.bin': {} }), { status: 200 }));
    const config = { outputs: { visualizations: [{ name: 'Out', path: ':frame/out.bin', type: 'unknown/type' }] } };
    const controls = { ...props.controls, dynamic_options: { frame: ['8'] } };
    renderWithProviders(<MemoryRouter><OutputCardsList {...props} {...batches(1)} config={config} controls={controls} onRegisterOutputOptions={vi.fn()} /></MemoryRouter>);
    act(() => mockAllIsIntersecting(true));
    expect(await screen.findByText(/isn't in this run, showing/)).toHaveTextContent("Frame 8 isn't in this run, showing 10");
    expect(screen.getByText('10/out.bin')).toBeInTheDocument();
  });

  it('linked options can be changed from any card, for all of them, or unlinked', async () => {
    two_scenes();
    const controls = { ...props.controls, dynamic_options: { scene: ['b'], other: ['1'] } };
    const onToggleDynamicOptionSync = vi.fn();
    const onControlsChange = vi.fn();
    renderWithProviders(<MemoryRouter><OutputCardsList {...props} {...batches(2)} config={scene_config} controls={controls} onControlsChange={onControlsChange} onRegisterOutputOptions={vi.fn()} onToggleDynamicOptionSync={onToggleDynamicOptionSync} /></MemoryRouter>);
    act(() => mockAllIsIntersecting(true));
    await waitFor(() => expect(screen.getAllByRole('combobox', { name: 'Scene' })).toHaveLength(2));
    const [select] = screen.getAllByRole('combobox', { name: 'Scene' });
    expect(select).toHaveValue('b');
    expect(select).toBeEnabled();
    fireEvent.change(select, { target: { value: 'a' } });
    // the other options stay as they are, and it's still linked
    expect(onControlsChange).toHaveBeenCalledWith({ dynamic_options: { scene: ['a'], other: ['1'] } });
    expect(onToggleDynamicOptionSync).not.toHaveBeenCalled();
    const [link] = screen.getAllByRole('button', { name: 'Same for all runs' });
    expect(link).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(link);
    expect(onToggleDynamicOptionSync).toHaveBeenCalledWith('scene');
  });

  it('unlinked options have a control in each card, starting from the linked value', async () => {
    two_scenes();
    const controls = { ...props.controls, dynamic_options: { scene: ['b'] }, dynamic_options_sync: { scene: false } };
    const onToggleDynamicOptionSync = vi.fn();
    renderWithProviders(<MemoryRouter><OutputCardsList {...props} {...batches(1)} config={scene_config} controls={controls} onRegisterOutputOptions={vi.fn()} onToggleDynamicOptionSync={onToggleDynamicOptionSync} /></MemoryRouter>);
    act(() => mockAllIsIntersecting(true));
    const select = await screen.findByRole('combobox');
    expect(select).toHaveValue('b');
    fireEvent.change(select, { target: { value: 'a' } });
    expect(select).toHaveValue('a');
    fireEvent.click(screen.getByText('Same for all runs'));
    expect(onToggleDynamicOptionSync).toHaveBeenCalledWith('scene');
  });

  it('titles what it shows by itself for runs created from code: "Logged media"', async () => {
    vi.stubGlobal('fetch', vi.fn(async url => String(url?.url ?? url).includes('media.jsonl')
      ? new Response('')
      : new Response(JSON.stringify({ 'media.jsonl': { st_size: 0, md5: 'x' } }), { status: 200 })));
    const outputs = { 1: make_output(1, { data: { sdk: { script: 'train.py' } } }) };
    render_list({ ...props, new_batch: { outputs, filtered: { outputs: [1] } }, ref_batch: { outputs: {} } });
    act(() => mockAllIsIntersecting(true));
    expect(await screen.findByRole('heading', { name: 'Logged media' })).toBeInTheDocument();
    // under it, what the run logged, muted
    expect(await screen.findByText("The run logged no media")).toBeInTheDocument();
  });
});
