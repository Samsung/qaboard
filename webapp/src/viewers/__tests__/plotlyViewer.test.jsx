/**
 * The Plotly viewer: plots overlaid on their reference's (side_by_side: false) are named and colored like the sides compared.
 * Run with: cd webapp && npm test -- plotlyViewer
 */
import { screen } from '@testing-library/react';

import PlotlyViewer from '../plotly';
import { side_color } from '../../sideColors';
import { renderWithProviders } from '../../test-utils';

// Plotly doesn't run in jsdom: we only check what would be plotted
const layouts = vi.hoisted(() => []);
vi.mock('../../components/Plot', () => ({
  default: ({ data, layout }) => {
    layouts.push(layout);
    return <div data-testid="plot" data-traces={data.map(t => `${t.name} ${t.line?.color}`).join(',')}/>;
  },
  relayoutPlotLikeUsers: vi.fn(),
}));

const figure = { data: [{ type: 'scatter', name: 'p99', x: [1], y: [2] }], layout: {} };

beforeEach(() => {
  layouts.length = 0;
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(figure), { headers: { 'Content-Type': 'application/json' } })));
});
afterEach(() => vi.unstubAllGlobals());

const render = props => renderWithProviders(<PlotlyViewer path="plot.plotly.json" side_by_side={false} output_new={{ output_dir_url: '/s/new' }} output_ref={{ output_dir_url: '/s/ref' }} {...props}/>);


describe('PlotlyViewer', () => {
  it("overlays the reference in its color, with the page's names", async () => {
    render();
    expect(await screen.findByTestId('plot')).toHaveAttribute('data-traces', 'reference | p99 #9752fedd,new | p99 #2d72d2dd');
  });

  it('uses the names and colors of what the commit page compares', async () => {
    render({ labels: { new: 'ISP v2', reference: 'v1.4', colors: { new: side_color(0), reference: side_color(2) } } });
    expect(await screen.findByTestId('plot')).toHaveAttribute('data-traces', 'v1.4 | p99 #cf0494dd,ISP v2 | p99 #2d72d2dd');
  });

  it("keeps users' zoom while it shows the same file: each figure has its own layout, Plotly writes the zoom in it", async () => {
    render({ side_by_side: true });
    expect(await screen.findAllByTestId('plot')).toHaveLength(2);
    const [new_, ref] = layouts.slice(-2);
    expect(new_.uirevision).toBe('/s/new/plot.plotly.json');
    expect(ref.uirevision).toBe('/s/ref/plot.plotly.json');
    expect(new_.xaxis).not.toBe(ref.xaxis);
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
});
