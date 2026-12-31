/**
 * The Plotly viewer: which files it compares, what users can choose, and the figures' width. How figures are merged: ../plotly/__tests__
 * Run with: cd webapp && npm test -- plotlyViewer
 */
import { act, fireEvent, screen } from '@testing-library/react';

import PlotlyViewer from '../plotly';
import { side_color } from '../../design/sideColors';
import { copyWithToast } from '../../utils/clipboard';
import { usePrefsStore } from '../../stores/prefs';
import { renderWithProviders } from '../../test-utils';

// Plotly doesn't run in jsdom: we only check what would be plotted
const layouts = vi.hoisted(() => []);
const last_props = vi.hoisted(() => ({}));
vi.mock('../../components/Plot', () => ({
  usePreloadPlotly: () => {},
  default: props => {
    layouts.push(props.layout);
    Object.assign(last_props, props);
    return <div data-testid="plot" data-traces={props.data.map(t => `${t.name} ${t.line?.color} ${t.line?.dash ?? 'solid'}`).join(',')}/>;
  },
  relayoutPlotLikeUsers: vi.fn(),
  restylePlotLikeUsers: vi.fn(),
  hoverPlot: vi.fn(),
  unhoverPlot: vi.fn(),
  downloadPlot: vi.fn(),
}));
vi.mock('../../utils/clipboard', () => ({ copyWithToast: vi.fn() }));

const figure = { data: [{ type: 'scatter', name: 'p99', x: [1], y: [2] }], layout: {} };

beforeEach(() => {
  layouts.length = 0;
  // the references' are slower
  vi.stubGlobal('fetch', vi.fn(async url => new Response(JSON.stringify({ ...figure, data: figure.data.map(t => ({ ...t, y: [String(url).includes('/new/') ? 2 : 3] })) }), { headers: { 'Content-Type': 'application/json' } })));
});
afterEach(() => vi.unstubAllGlobals());

const render = props => renderWithProviders(<PlotlyViewer path="plot.plotly.json" side_by_side={false} output_new={{ output_dir_url: '/s/new' }} output_ref={{ output_dir_url: '/s/ref' }} {...props}/>);


describe('PlotlyViewer', () => {
  it("by default, draws the reference dashed on the same axes, in its color, with the page's names", async () => {
    render({ side_by_side: undefined });
    expect(await screen.findByTestId('plot')).toHaveAttribute('data-traces', expect.stringMatching(/^reference · p99 #\w{6} dash,p99 #2d72d2 solid$/));
    expect(screen.getByRole('button', { name: 'reference', pressed: true })).toBeInTheDocument();
  });

  it('uses the names and colors of what the commit page compares', async () => {
    render({ labels: { new: 'ISP v2', reference: 'v1.4', colors: { new: side_color(0), reference: side_color(2) } } });
    expect(await screen.findByTestId('plot')).toHaveAttribute('data-traces', expect.stringMatching(/^v1\.4 · p99 #(d|c)\w{5} dash,p99 #2d72d2 solid$/));
  });

  it('draws all the references shown together, and says which have no such plot', async () => {
    const other = (id, label, files) => ({ id, key: id, label, color: side_color(2), output: { output_dir_url: `/s/${id}` }, manifest: files });
    render({ others: [other(7, 'v1.3', { 'plot.plotly.json': {} }), other(8, 'v1.2', {})] });
    const traces = (await screen.findByTestId('plot')).getAttribute('data-traces').split(',');
    expect(traces.map(trace => trace.split(' #')[0])).toEqual(['v1.3 · p99', 'reference · p99', 'p99']);
    expect(traces.map(trace => trace.split(' ').at(-1))).toEqual(['dot', 'dash', 'solid']);
    expect(screen.getByText('No such plot for v1.2.')).toBeInTheDocument();
  });

  it('people hide a result by its name above the plot', async () => {
    render();
    await screen.findByTestId('plot');
    fireEvent.click(screen.getByRole('button', { name: 'reference' }));
    expect(screen.getByTestId('plot').getAttribute('data-traces')).toBe('p99 #2d72d2 solid');
    // the last one stays
    expect(screen.getByRole('button', { name: 'new' })).toBeDisabled();
  });

  it('people choose side by side: remembered for the plot, with what to write in qaboard.yaml', async () => {
    const props = { project: 'group/repo', name: 'Latency', config: { outputs: { visualizations: [{ name: 'Latency', path: 'plot.plotly.json' }] } } };
    const { unmount } = render(props);
    await screen.findByTestId('plot');
    expect(screen.queryByRole('button', { name: 'Save for everyone' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: 'Side by side' }));
    expect(screen.getAllByTestId('plot')).toHaveLength(2);
    expect(usePrefsStore.getState().plotViews).toEqual({ 'group/repo': { Latency: 'side-by-side' } });

    fireEvent.click(screen.getByRole('button', { name: 'Save for everyone' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Copy for qaboard.yaml' }));
    expect(copyWithToast).toHaveBeenCalledWith(expect.stringContaining('side_by_side: true'), expect.anything());

    // for the other runs too, but not for the other plots
    unmount();
    const { unmount: unmount_same } = render(props);
    expect(await screen.findAllByTestId('plot')).toHaveLength(2);
    // back to the default: nothing to remember
    fireEvent.click(screen.getByRole('radio', { name: 'Overlay' }));
    expect(screen.getAllByTestId('plot')).toHaveLength(1);
    expect(usePrefsStore.getState().plotViews).toEqual({ 'group/repo': {} });
    unmount_same();
  });

  it("a choice for all the project's plots, that a plot's own replaces", async () => {
    usePrefsStore.getState().setPlotView('group/repo', '*', 'side-by-side');
    render({ project: 'group/repo', name: 'Latency' });
    expect(await screen.findAllByTestId('plot')).toHaveLength(2);
    fireEvent.click(screen.getByRole('radio', { name: 'Overlay' }));
    expect(screen.getAllByTestId('plot')).toHaveLength(1);
    expect(usePrefsStore.getState().plotViews['group/repo']).toEqual({ '*': 'side-by-side', Latency: 'overlay' });
  });

  it("shows the figures side by side when Plotly can't draw them on the same axes", async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    render();
    await screen.findByTestId('plot');
    act(() => last_props.onError(new Error('Plotly')));
    expect(screen.getAllByTestId('plot')).toHaveLength(2);
    expect(screen.getByRole('radio', { name: 'Overlay' })).toBeDisabled();
    error.mockRestore();
  });

  it("keeps users' zoom while it shows the same file: each figure has its own layout, Plotly writes the zoom in it", async () => {
    render({ side_by_side: true });
    expect(await screen.findAllByTestId('plot')).toHaveLength(2);
    const [new_, ref] = layouts.slice(-2);
    expect(new_.uirevision).toBe('/s/new/plot.plotly.json');
    expect(ref.uirevision).toBe('/s/ref/plot.plotly.json');
    expect(new_.xaxis).not.toBe(ref.xaxis);
  });

  it.each([['100%', 1000], ['50%', 500], ['600px', 600], [600, 600], ['auto', 840]])('draws figures of the width %s in a card of 1000px as %ipx', async (width, expected) => {
    const room = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1000);
    try {
      render({ style: { width } });
      await screen.findByTestId('plot');
      expect(layouts.at(-1).width).toBe(expected);
    } finally {
      room.mockRestore();
    }
  });

  it("on phones, draws figures no wider than the page, whatever width the configuration gives", async () => {
    vi.stubGlobal('innerWidth', 412);
    render({ style: { width: '1180px' } });
    await screen.findByTestId('plot');
    expect(layouts.at(-1).width).toBe(364);
  });

  it("on phones, draws figures no wider than the page, whatever width the figure gives", async () => {
    vi.stubGlobal('innerWidth', 412);
    figure.layout = { width: 1000 };
    try {
      render({ path: 'wide.plotly.json' });
      await screen.findByTestId('plot');
      expect(layouts.at(-1).width).toBe(364);
    } finally {
      figure.layout = {};
    }
  });

  it("on phones, shows the new run's and the reference's figures at full width, one under the other", async () => {
    vi.stubGlobal('innerWidth', 412);
    render({ side_by_side: true, style: { width: '1180px' } });
    expect(await screen.findAllByTestId('plot')).toHaveLength(2);
    expect(layouts.slice(-2).map(layout => layout.width)).toEqual([364, 364]);
  });

  it("by default, shows figures saved as HTML like before QABOARD_SANDBOX_HTML: in our origin, scripts on", () => {
    render({ path: 'plot.plotly.html' });
    for (const side of ['new', 'reference'])
      expect(screen.getByTitle(side)).not.toHaveAttribute('sandbox');
  });

  it("shares the card's width between figures saved as HTML, up to the configured width", () => {
    render({ path: 'plot.plotly.html', style: { width: '840px' } });
    for (const side of ['new', 'reference']) {
      const frame = screen.getByTitle(side);
      // a fixed width would grow the card to fit both figures at full width, wider than the page
      expect(frame).not.toHaveAttribute('width');
      expect(frame.style.maxWidth).toBe('840px');
      expect(frame.style.minWidth).toBe('0px');
    }
  });

  it("with sandbox_html, runs figures saved as HTML sandboxed, outside of the app's origin", () => {
    renderWithProviders(<PlotlyViewer path="plot.plotly.html" output_new={{ output_dir_url: '/s/new' }} output_ref={{ output_dir_url: '/s/ref' }}/>, { siteConfig: { sandbox_html: true } });
    for (const side of ['new', 'reference']) {
      const sandbox = screen.getByTitle(side).getAttribute('sandbox').split(' ');
      expect(sandbox).toContain('allow-scripts');
      expect(sandbox).not.toContain('allow-same-origin');
    }
  });

  describe('plots by frame of a video', () => {
    const by_frame = { data: [{ type: 'scatter', x: [1200, 1201], y: [1, 2] }], layout: { xaxis: { title: { text: 'Frame' } } } };
    const click = x => act(() => last_props.onClick({ points: [{ x, fullData: { type: 'scatter' } }] }));
    const with_video = { new: { 'camera.mp4': {} } };
    beforeEach(() => {
      delete last_props.onClick;
      fetch.mockImplementation(async () => new Response(JSON.stringify(by_frame), { headers: { 'Content-Type': 'application/json' } }));
    });

    it('a click goes to the frame in the videos of the run, and the plot marks it', async () => {
      const onControlsChange = vi.fn();
      render({ output_new: { id: 1, output_dir_url: '/s/new' }, manifests: with_video, onControlsChange, moment: { run: 1, frame: 1200 } });
      expect(await screen.findByText(/Click a point to show its frame in the video/)).toBeInTheDocument();
      expect(layouts.at(-1).shapes).toEqual([expect.objectContaining({ xref: 'x', x0: 1200, x1: 1200 })]);
      click(1201);
      expect(onControlsChange).toHaveBeenCalledWith({ moment: { run: 1, frame: 1201 } });
    });

    it('nothing changes without a video', async () => {
      render({ output_new: { id: 1, output_dir_url: '/s/new' }, manifests: { new: { 'a.gif': {} } }, onControlsChange: vi.fn() });
      await screen.findByTestId('plot');
      expect(last_props.onClick).toBeUndefined();
      expect(screen.queryByText(/Click a point/)).toBeNull();
    });

    it("doesn't mark the frame of another run", async () => {
      render({ output_new: { id: 1, output_dir_url: '/s/new' }, manifests: with_video, onControlsChange: vi.fn(), moment: { run: 2, frame: 1200 } });
      await screen.findByText(/Click a point/);
      expect(layouts.at(-1).shapes ?? []).toEqual([]);
    });
  });
});
