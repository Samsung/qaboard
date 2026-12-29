// The view options of the commit page: the dynamic options shared by the output cards, and the panel docked on the right
import { act, fireEvent, screen } from '@testing-library/react';
import { renderWithProviders as render } from '../../test-utils';

import ViewOptionsPanel from '../ViewOptionsPanel';
import { rail_width, useSidePanelExpanded } from '../../components/SidePanel';
import { RunsLayoutContext } from '../../layouts/layout';
import { usePrefsStore } from '../../stores/prefs';
import { configureOption } from '../../utils/dynamicOptions';
import { narrow_window_query, phone_window_query } from '../../narrowWindow';

// The panel starts collapsed on narrow screens like jsdom's: most tests look at its content
const window_width = window.innerWidth;
const resize = width => act(() => {
  window.innerWidth = width;
  window.dispatchEvent(new Event('resize'));
});
// the page's content area, where the panel makes room for itself
let content_area;
beforeEach(() => {
  localStorage.setItem('controls-panel-expanded', 'true');
  content_area = document.body.appendChild(document.createElement('div'));
  content_area.className = 'qa-content-area';
});
afterEach(() => {
  localStorage.clear();
  window.innerWidth = window_width;
  content_area.remove();
});

const frame = configureOption({ name: 'frame', views: ['Out'], paths: [':frame/out.png'] }, ['1', '2', '10']);
const camera = configureOption({ name: 'camera', views: ['Out'], paths: [':camera/out.png'] }, ['left', 'right']);

// like the commit page, which owns whether the panel is open
const Panel = props => {
  const [expanded, setExpanded] = useSidePanelExpanded();
  return <ViewOptionsPanel expanded={expanded} setExpanded={setExpanded} {...props} />;
};
const panel_props = (controls, props = {}) => ({
  controls: { show: {}, dynamic_options: {}, dynamic_options_sync: {}, ...controls },
  visualizations: [{ name: 'Out', path: ':frame/out.png' }],
  controls_extra: [],
  selected_views: ['visualizations'],
  new_batch: { used_metrics: [] },
  onToggle: () => () => {},
  onToggleShow: () => () => {},
  dynamic_options: { frame, camera },
  ...props,
});
const panel = (controls, props = {}) => render(<Panel {...panel_props(controls, props)} />, { container: content_area.appendChild(document.createElement('div')) });

test("until users pick a value, options say that each run shows its own default", () => {
  const onUpdateDynamicOption = vi.fn();
  panel({}, { onUpdateDynamicOption });
  expect(screen.getByText('Files to show')).toBeInTheDocument();
  const frame_select = screen.getByRole('combobox', { name: 'Frame' });
  // numbers: each run's last, else each run's first
  expect(frame_select).toHaveDisplayValue("Each run's last (default)");
  expect(screen.getByRole('combobox', { name: 'Camera' })).toHaveDisplayValue("Each run's first (default)");
  // the same value for all runs, unless users choose it per run
  screen.getAllByRole('checkbox', { name: 'Per run' }).forEach(per_run => expect(per_run).not.toBeChecked());
  expect(screen.queryByRole('button', { name: 'Reset Frame' })).not.toBeInTheDocument();
  fireEvent.change(frame_select, { target: { value: '2' } });
  expect(onUpdateDynamicOption).toHaveBeenCalledWith('frame', '2');
});

describe("an option shows with the visualizations that use it", () => {
  const visualizations = [{ name: 'Out', path: ':frame/out.png' }, { name: 'Histogram', path: 'histogram.png' }];
  const outputs_with = view => ({ 1: { id: 1, configurations: [{ view }] }, 2: { id: 2, configurations: [{ view }] } });
  const shows_frame = () => screen.queryByRole('combobox', { name: 'Frame' }) !== null;
  const props = { visualizations, dynamic_options: { frame } };

  test("not when they're hidden, and it comes back with its value", () => {
    const { unmount } = panel({ show: { Out: false }, dynamic_options: { frame: ['2'] } }, props);
    expect(shows_frame()).toBe(false);
    expect(screen.queryByText('Files to show')).not.toBeInTheDocument();
    unmount();
    panel({ show: { Out: true }, dynamic_options: { frame: ['2'] } }, props);
    expect(screen.getByRole('combobox', { name: 'Frame' })).toHaveValue('2');
  });

  test("not when no run shows them, as their own view says", () => {
    const new_batch = { used_metrics: [], outputs: outputs_with({ show: ['Histogram'] }) };
    const { unmount } = panel({}, { ...props, new_batch });
    expect(shows_frame()).toBe(false);
    unmount();
    // without the runs' own views, they show it
    panel({ run_views: false }, { ...props, new_batch });
    expect(shows_frame()).toBe(true);
  });

  test("when a run asks for one that the others hide", () => {
    const hidden = [{ ...visualizations[0], default_hidden: true }, visualizations[1]];
    const outputs = { ...outputs_with({ show: ['Out'] }), 3: { id: 3, configurations: [] } };
    const { unmount } = panel({}, { ...props, visualizations: hidden, new_batch: { used_metrics: [], outputs } });
    expect(shows_frame()).toBe(true);
    unmount();
    panel({}, { ...props, visualizations: hidden, new_batch: { used_metrics: [], outputs: { 3: outputs[3] } } });
    expect(shows_frame()).toBe(false);
  });
});

test('a picked value can be reset to the default', () => {
  const onResetDynamicOption = vi.fn();
  panel({ dynamic_options: { frame: ['2'] } }, { onResetDynamicOption });
  const frame_select = screen.getByRole('combobox', { name: 'Frame' });
  expect(frame_select).toHaveValue('2');
  fireEvent.click(screen.getByRole('button', { name: 'Reset Frame' }));
  expect(onResetDynamicOption).toHaveBeenCalledWith('frame');
  // choosing the default in the select does the same
  fireEvent.change(frame_select, { target: { value: '' } });
  expect(onResetDynamicOption).toHaveBeenCalledTimes(2);
});

test('sliders sit at the end of the default until users pick a value', () => {
  const stage = configureOption({ name: 'stage', views: ['Out'], paths: [':stage/out.png'] }, ['1', '2', '3']);
  panel({}, { dynamic_options: { stage } });
  const handle = screen.getByRole('slider', { name: 'Stage' });
  expect(handle).toHaveAttribute('aria-valuenow', '3');
  expect(handle).toHaveAttribute('aria-valuetext', "Each run's last");
  expect(screen.getByText("Default: each run's last")).toBeInTheDocument();
});

test('says when the selected value is not in the runs', () => {
  panel({ dynamic_options: { frame: ['8'] } });
  expect(screen.getByRole('combobox', { name: 'Frame' })).toHaveValue('10');
  expect(screen.getByText('No run has', { exact: false })).toBeInTheDocument();
});

test('says when the batch has no runs, without visualization toggles', () => {
  panel({}, { new_batch: { used_metrics: new Set(), outputs: {} } });
  expect(screen.getByText('No runs yet')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Visualizations' })).not.toBeInTheDocument();
});

describe("hiding the Metrics table's reference", () => {
  const props = { selected_views: ['metrics-table'], new_batch: { used_metrics: new Set(['loss']), metrics_with_refs: new Set(['loss']), outputs: { 1: { id: 1 } } } };
  // the last section starts folded
  const hide_switch = () => {
    fireEvent.click(screen.getByRole('button', { name: 'Display' }));
    return screen.queryByRole('checkbox', { name: 'Hide the reference' });
  };

  test('is a display option of the table, in the controls that links keep', () => {
    const onUpdateControls = vi.fn();
    const { unmount } = panel({}, { ...props, onUpdateControls });
    const hide = hide_switch();
    expect(hide).not.toBeChecked();
    fireEvent.click(hide);
    expect(onUpdateControls).toHaveBeenCalledWith({ hide_reference: true });
    unmount();
    panel({ hide_reference: true }, { ...props, onUpdateControls });
    fireEvent.click(hide_switch());
    expect(onUpdateControls).toHaveBeenLastCalledWith({ hide_reference: undefined });
  });

  test("isn't offered in other views, or without a reference to hide", () => {
    const { unmount } = panel({}, { ...props, selected_views: ['metrics-diff'] });
    expect(hide_switch()).toBeNull();
    unmount();
    panel({}, { ...props, new_batch: { ...props.new_batch, metrics_with_refs: new Set() } });
    expect(hide_switch()).toBeNull();
  });
});

test('sections tell whether they are expanded', () => {
  panel({});
  const section = screen.getByRole('button', { name: 'Files to show' });
  expect(section).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(section);
  expect(section).toHaveAttribute('aria-expanded', 'false');
});

test("images are compared from above them, not from the panel: it has their contact sheet, and no cards' density", () => {
  panel({ image_mode: 'wipe' });
  expect(screen.getByRole('checkbox', { name: /Images as a contact sheet/ })).toBeInTheDocument();
  expect(screen.queryByRole('combobox', { name: 'Compare images' })).not.toBeInTheDocument();
  expect(screen.queryByRole('radiogroup', { name: 'Run cards density' })).not.toBeInTheDocument();
});

test('the contact sheet is the Sheet layout; tiles and rows, which show covers, have no switch for it', () => {
  const { unmount } = panel({});
  fireEvent.click(screen.getByRole('checkbox', { name: /Images as a contact sheet/ }));
  expect(usePrefsStore.getState().runsLayout).toBe('sheet');
  expect(screen.getByRole('checkbox', { name: /Images as a contact sheet/ })).toBeChecked();
  fireEvent.click(screen.getByRole('checkbox', { name: /Images as a contact sheet/ }));
  expect(usePrefsStore.getState().runsLayout).toBe('cards');
  unmount();
  render(<RunsLayoutContext value="tiles"><Panel {...panel_props({})} /></RunsLayoutContext>);
  expect(screen.queryByRole('checkbox', { name: /Images as a contact sheet/ })).not.toBeInTheDocument();
});

test("plots: on the same axes or side by side, for all those of the project", () => {
  const { unmount } = panel({}, { project: 'group/repo' });
  expect(screen.queryByRole('radiogroup', { name: 'Plots: overlay or side by side' })).not.toBeInTheDocument();
  unmount();
  usePrefsStore.getState().setPlotView('group/repo', 'Loss', 'overlay');
  panel({}, { project: 'group/repo', visualizations: [{ name: 'Loss', path: 'loss.plotly.json' }] });
  expect(screen.getByRole('radio', { name: 'Auto' })).toBeChecked();
  fireEvent.click(screen.getByRole('radio', { name: 'Side by side' }));
  // it replaces the choices made plot by plot
  expect(usePrefsStore.getState().plotViews).toEqual({ 'group/repo': { '*': 'side-by-side' } });
  fireEvent.click(screen.getByRole('radio', { name: 'Auto' }));
  expect(usePrefsStore.getState().plotViews).toEqual({ 'group/repo': {} });
});

test('options chosen per run are set in each run card', () => {
  const onToggleDynamicOptionSync = vi.fn();
  panel({ dynamic_options_sync: { frame: false } }, { onToggleDynamicOptionSync });
  expect(screen.getByText("Chosen in each run's card")).toBeInTheDocument();
  expect(screen.queryByRole('combobox', { name: 'Frame' })).not.toBeInTheDocument();
  const [frame_per_run] = screen.getAllByRole('checkbox', { name: 'Per run' });
  expect(frame_per_run).toBeChecked();
  fireEvent.click(frame_per_run);
  expect(onToggleDynamicOptionSync).toHaveBeenCalledWith('frame');
});


describe('the docked panel', () => {
  const space = () => content_area.style.getPropertyValue('--qa-side-panel-space');

  test('starts open when the content area has room for it, else collapsed to a rail', () => {
    localStorage.clear();
    resize(1920);
    const { unmount } = panel({});
    expect(screen.getByRole('button', { name: 'Collapse the view options' })).toBeInTheDocument();
    // the content area makes room for it
    expect(space()).toBe('300px');
    unmount();
    expect(space()).toBe('');

    resize(1440);
    panel({});
    expect(screen.getByRole('button', { name: 'Show the view options' })).toBeInTheDocument();
    expect(space()).toBe(`${rail_width}px`);
  });

  test('o shows or hides it, unless typing', () => {
    resize(1920);
    panel({});
    fireEvent.keyDown(document.body, { key: 'o' });
    expect(screen.getByRole('button', { name: 'Show the view options' })).toBeInTheDocument();
    expect(localStorage.getItem('controls-panel-expanded')).toBe('false');
    // with a modifier, or while typing, it's not for us
    fireEvent.keyDown(document.body, { key: 'o', ctrlKey: true });
    const input = document.createElement('input');
    document.body.appendChild(input);
    fireEvent.keyDown(input, { key: 'o' });
    input.remove();
    expect(screen.getByRole('button', { name: 'Show the view options' })).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: 'o' });
    expect(screen.getByRole('button', { name: 'Collapse the view options' })).toBeInTheDocument();
    expect(localStorage.getItem('controls-panel-expanded')).toBe('true');
  });

  test('collapsed, its rail says what each section is set to, and opens one', () => {
    localStorage.setItem('controls-panel-expanded', 'false');
    panel({ dynamic_options: { frame: ['2'] } });
    const files = screen.getByRole('button', { name: "Files to show: Frame 2, Camera each run's first (changed)" });
    // a dot on the sections that differ from the defaults
    expect(screen.getByTestId('changed-dynamic_options')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Visuals (Visualizations): 1 of 1 shown' })).toBeInTheDocument();
    expect(screen.queryByTestId('changed-visualizations')).not.toBeInTheDocument();
    fireEvent.click(files);
    const section = screen.getByRole('button', { name: 'Files to show' });
    expect(section).toHaveAttribute('aria-expanded', 'true');
    expect(section).toHaveFocus();
  });

  test('counts what differs from the defaults, and resets it', () => {
    const onResetControls = vi.fn();
    panel({ dynamic_options: { frame: ['2'] } }, { has_changes: true, onResetControls });
    expect(screen.getByLabelText('1 changed from the defaults')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    expect(onResetControls).toHaveBeenCalled();
  });

  test('remembers its width, resized from its left edge', () => {
    localStorage.setItem('view-options-width', '400');
    resize(1920);
    panel({});
    const aside = screen.getByRole('complementary', { name: 'View options' });
    expect(aside).toHaveStyle({ width: '400px' });
    const handle = screen.getByRole('separator', { name: 'Resize the view options' });
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(aside).toHaveStyle({ width: '416px' });
    expect(localStorage.getItem('view-options-width')).toBe('416');
    expect(space()).toBe('416px');
    // within limits
    fireEvent.keyDown(handle, { key: 'Home' });
    expect(handle).toHaveAttribute('aria-valuenow', '480');
    fireEvent.doubleClick(handle);
    expect(localStorage.getItem('view-options-width')).toBe('300');
  });

  test('dragged, the content area makes room for it once let go', () => {
    resize(1920);
    panel({});
    const aside = screen.getByRole('complementary', { name: 'View options' });
    const handle = screen.getByRole('separator', { name: 'Resize the view options' });
    fireEvent.pointerDown(handle, { button: 0, clientX: 1000 });
    fireEvent.pointerMove(handle, { clientX: 950 });
    expect(aside).toHaveStyle({ width: '350px' });
    expect(space()).toBe('300px');
    fireEvent.pointerMove(handle, { clientX: 900 });
    fireEvent.pointerUp(handle, { clientX: 900 });
    expect(aside).toHaveStyle({ width: '400px' });
    expect(space()).toBe('400px');
    expect(localStorage.getItem('view-options-width')).toBe('400');
  });

  test('covers narrow content areas instead of narrowing them, and Esc closes it then', () => {
    resize(1100);
    panel({});
    expect(space()).toBe(`${rail_width}px`);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Show the view options' })).toBeInTheDocument();
  });

  test('brings a section into view when asked', () => {
    resize(1920);
    const { rerender } = panel({});
    fireEvent.click(screen.getByRole('button', { name: 'Files to show' }));
    expect(screen.getByRole('button', { name: 'Files to show' })).toHaveAttribute('aria-expanded', 'false');
    rerender(<Panel {...panel_props({}, { revealSection: { id: 'dynamic_options' } })} />);
    const section = screen.getByRole('button', { name: 'Files to show' });
    expect(section).toHaveAttribute('aria-expanded', 'true');
    expect(section).toHaveFocus();
  });

  test('wide enough, Esc leaves it open', () => {
    resize(1920);
    panel({});
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Collapse the view options' })).toBeInTheDocument();
  });
});

test("the output files' options are in the panel, and open there from the output files view", () => {
  const onToggleFileOption = vi.fn(() => () => {});
  const props = panel_props({}, { selected_views: ['output-files'], new_batch: { used_metrics: [], outputs: { 1: {} } }, onToggleFileOption });
  const { rerender } = render(<Panel {...props} file_options={{ show_all_files: false, expand_all: true }} />);
  expect(screen.getByText('Output files')).toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: /Expand all folders/ })).toBeChecked();
  fireEvent.click(screen.getByRole('checkbox', { name: /Color-blind friendly/ }));
  expect(onToggleFileOption).toHaveBeenCalledWith('color_blind_friendly');

  // collapsed, the output files view opens it
  const section = () => screen.getByRole('button', { name: 'Output files' });
  fireEvent.click(section());
  expect(section()).toHaveAttribute('aria-expanded', 'false');
  rerender(<Panel {...props} file_options={{ expand_all: true }} revealSection={{ id: 'files' }} />);
  expect(section()).toHaveAttribute('aria-expanded', 'true');
});

test("when runs ask for their own view, a switch turns it off, and visualizations say how many runs ask for them", () => {
  const onUpdateControls = vi.fn();
  const outputs = {
    1: { id: 1, configurations: ['base', { view: { show: ['Histogram'] } }] },
    2: { id: 2, configurations: ['base'] },
  };
  const visualizations = [{ name: 'Out', path: 'out.png' }, { name: 'Histogram', path: 'hist.plotly.json', default_hidden: true }];
  const { unmount } = panel({ show: { Histogram: false } }, { new_batch: { used_metrics: [], outputs }, visualizations, dynamic_options: {}, onUpdateControls });
  const own_view = screen.getByRole('checkbox', { name: /Each test's own view/ });
  expect(own_view).toBeChecked();
  // the project hides it by default, a run shows it
  expect(screen.getByRole('checkbox', { name: /Histogram/ })).not.toBeChecked();
  expect(screen.getByText('1 run')).toBeInTheDocument();
  fireEvent.click(own_view);
  expect(onUpdateControls).toHaveBeenCalledWith({ run_views: false });
  unmount();

  panel({ show: { Histogram: false }, run_views: false }, { new_batch: { used_metrics: [], outputs }, visualizations, dynamic_options: {} });
  expect(screen.getByRole('checkbox', { name: /Each test's own view/ })).not.toBeChecked();
  expect(screen.queryByText('1 run')).not.toBeInTheDocument();
});

test("what the app shows by itself for runs started from code is listed first, so that people can hide it", () => {
  const onToggleShow = vi.fn(() => () => {});
  const outputs = { 1: { id: 1, data: { sdk: {} } } };
  const props = { new_batch: { used_metrics: [], outputs }, dynamic_options: {}, onToggleShow, automatic_views: ['Logged series', 'Logged media'] };
  const { unmount } = panel({}, props);
  const switches = screen.getAllByRole('checkbox').map(element => element.closest('label').textContent);
  expect(switches.slice(0, 3)).toEqual(['Logged serieslogged', 'Logged medialogged', 'Out']);
  expect(screen.getByRole('checkbox', { name: /Logged series/ })).toBeChecked();
  expect(screen.getByText('3 of 3 shown')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: /Logged series/ }));
  expect(onToggleShow).toHaveBeenCalledWith('Logged series');
  unmount();

  panel({ show: { 'Logged series': false } }, props);
  expect(screen.getByRole('checkbox', { name: /Logged series/ })).not.toBeChecked();
  expect(screen.getByText('2 of 3 shown')).toBeInTheDocument();
});

describe("people order the visualizations", () => {
  const visualizations = ['Out', 'Histogram', 'Depth'].map(name => ({ name, path: `${name}.png` }));
  const props = { project: 'group/repo', visualizations, dynamic_options: {}, automatic_views: ['Logged series'] };
  const listed = () => screen.getAllByRole('button', { name: /^Move / }).map(handle => handle.getAttribute('aria-label').replace('Move ', ''));
  const handle = name => screen.getByRole('button', { name: `Move ${name}` });
  const saved = () => usePrefsStore.getState().visualizationsOrder;

  test('with the arrow keys, for the project, until they go back to the default', () => {
    panel({}, props);
    expect(listed()).toEqual(['Logged series', 'Out', 'Histogram', 'Depth']);
    expect(screen.queryByRole('button', { name: 'Default order' })).not.toBeInTheDocument();
    // nowhere to go
    fireEvent.keyDown(handle('Depth'), { key: 'ArrowDown' });
    expect(saved()).toEqual({});
    fireEvent.keyDown(handle('Depth'), { key: 'ArrowUp' });
    expect(listed()).toEqual(['Logged series', 'Out', 'Depth', 'Histogram']);
    expect(saved()).toEqual({ 'group/repo': ['Logged series', 'Out', 'Depth', 'Histogram'] });
    fireEvent.click(screen.getByRole('button', { name: 'Default order' }));
    expect(listed()).toEqual(['Logged series', 'Out', 'Histogram', 'Depth']);
    expect(saved()).toEqual({});
  });

  test('dragged, a row takes the place of the one it is dropped on', () => {
    panel({}, props);
    const row = name => handle(name).closest('li');
    const drag = (name, target) => {
      fireEvent.dragStart(row(name));
      fireEvent.dragOver(row(target));
      fireEvent.drop(row(target));
      fireEvent.dragEnd(row(name));
    };
    drag('Depth', 'Logged series');
    expect(listed()).toEqual(['Depth', 'Logged series', 'Out', 'Histogram']);
    drag('Logged series', 'Histogram');
    expect(listed()).toEqual(['Depth', 'Out', 'Histogram', 'Logged series']);
    // something else dropped there, e.g. a file
    fireEvent.drop(row('Out'));
    expect(listed()).toEqual(['Depth', 'Out', 'Histogram', 'Logged series']);
  });

  test('nothing to move with only one', () => {
    panel({}, { ...props, visualizations: [visualizations[0]], automatic_views: [] });
    expect(screen.queryByRole('button', { name: /^Move / })).not.toBeInTheDocument();
  });
});

test("without runs that ask for their own view, there is no switch for it", () => {
  panel({}, { new_batch: { used_metrics: [], outputs: { 1: { id: 1, configurations: ['base', { roi: [{ x: 0, y: 0, w: 1, h: 1 }] }] } } } });
  expect(screen.queryByText(/Each test's own view/)).not.toBeInTheDocument();
});

describe('adding a visualization', () => {
  const runs = { 1: { id: 1, output_dir_url: '/s/out/1' }, 2: { id: 2, output_dir_url: '/s/out/2' } };
  const new_batch = { used_metrics: [], outputs: runs, filtered: { outputs: ['1', '2'] } };
  const with_files = (props = {}) => {
    const onUpdateControls = vi.fn();
    const result = panel({}, { new_batch, onUpdateControls, ...props });
    act(() => {
      result.queryClient.setQueryData(['manifest', '/s/out/1/manifest.outputs.json'], { '000/depth.png': {}, '001/depth.png': {}, 'log.txt': {} });
      result.queryClient.setQueryData(['manifest', '/s/out/2/manifest.outputs.json'], { '000/depth.png': {} });
    });
    return onUpdateControls;
  };

  test('typed: previews what the path shows in the runs, then adds it', async () => {
    const onUpdateControls = with_files();
    fireEvent.change(screen.getByRole('textbox', { name: 'Path of the files to show' }), { target: { value: ':frame/depth.png' } });
    expect(await screen.findByText(/Shows 2 files in 2 of the 2 runs checked/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(onUpdateControls).toHaveBeenCalledWith({ added: [{ name: 'Depth', path: ':frame/depth.png', added: true }] });
  });

  test('suggested from the runs files', async () => {
    const onUpdateControls = with_files();
    fireEvent.click(await screen.findByRole('button', { name: 'Add :frame/depth.png' }));
    expect(onUpdateControls).toHaveBeenCalledWith({ added: [{ name: 'Depth', path: ':frame/depth.png', added: true }] });
  });

  test('added ones can be removed, and copied for qaboard.yaml', () => {
    const added = [{ name: 'Depth', path: ':frame/depth.png', added: true }];
    const onUpdateControls = with_files({
      controls: { show: {}, dynamic_options: {}, dynamic_options_sync: {}, added },
      visualizations: [{ name: 'Out', path: ':frame/out.png' }, ...added],
    });
    expect(screen.getByRole('button', { name: 'Copy for qaboard.yaml' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove Depth' }));
    expect(onUpdateControls).toHaveBeenCalledWith({ added: undefined });
  });
});

test("the options of what the app shows by itself are listed, e.g. the frames of a run's images", () => {
  const step = configureOption({ name: 'frame', views: ['Frame'], paths: ['results/frame_:frame.png'] }, ['1', '2', '3']);
  const props = { visualizations: [], dynamic_options: { frame: step }, automatic_views: ['Frame'] };
  const { unmount } = panel({}, props);
  expect(screen.getByRole('slider', { name: 'Frame' })).toBeInTheDocument();
  unmount();
  // hidden, its options are too
  panel({ show: { Frame: false } }, props);
  expect(screen.queryByRole('slider', { name: 'Frame' })).not.toBeInTheDocument();
});

// Phones: no rail, a floating button opens the panel as a sheet from the bottom, over the page
describe('on phones', () => {
  let matchMedia;
  beforeEach(() => {
    matchMedia = window.matchMedia;
    window.matchMedia = query => ({ matches: query === phone_window_query || query === narrow_window_query, media: query, addEventListener: () => {}, removeEventListener: () => {} });
    resize(390);
  });
  afterEach(() => { window.matchMedia = matchMedia; });
  const style = name => content_area.style.getPropertyValue(name);

  test('a floating button opens the options in a sheet, which a tap outside closes; the results keep the width', () => {
    // opened on a wider screen, it still starts closed
    panel({ dynamic_options: { frame: ['2'] } });
    expect(style('--qa-side-panel-space')).toBe('0px');
    // room at the bottom for the button
    expect(style('--qa-side-panel-bottom-space')).toBe('72px');
    expect(screen.queryByText('Files to show')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Show the view options \(\d+ changed from the defaults\)$/ }));
    expect(screen.getByText('Files to show')).toBeInTheDocument();
    expect(screen.getByRole('complementary', { name: 'View options' })).toHaveAttribute('data-sheet');
    expect(screen.queryByRole('separator', { name: 'Resize the view options' })).not.toBeInTheDocument();
    // not remembered: it covers the page
    expect(localStorage.getItem('controls-panel-expanded')).toBe('true');
    fireEvent.click(document.querySelector('[data-sheet]').previousElementSibling);
    expect(screen.queryByText('Files to show')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Show the view options/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Close the view options' }));
    expect(screen.getByRole('button', { name: /^Show the view options/ })).toBeInTheDocument();
    expect(localStorage.getItem('controls-panel-expanded')).toBe('true');
  });
});
