/**
 * Touch screens: one finger scrolls the page, two move and zoom the images (OpenSeadragon's cooperative gestures).
 * Run with: cd webapp && npm test -- image-viewer/__tests__/touch
 */
import { Comparison, touchFirst } from '../comparison';

// OpenSeadragon doesn't draw in jsdom: a viewer that records its options, handlers and cooperative mode
const viewers = vi.hoisted(() => []);
vi.mock('openseadragon', () => ({
  default: options => {
    const handlers = {};
    const view = { zoom: 1 };
    const viewer = {
      options,
      handlers,
      view,
      cooperative: options.cooperativeGestures,
      addHandler: (event, handler) => { handlers[event] = handler; },
      setCooperativeGestures: enabled => { viewer.cooperative = enabled; },
      destroy: () => {},
      viewport: {
        resize: () => {},
        getHomeBounds: () => ({ x: 0, y: 0, width: 1, height: 1 }),
        getCenter: () => ({ x: 0.5, y: 0.5 }),
        getZoom: () => view.zoom,
        getHomeZoom: () => 1,
      },
    };
    viewers.push(viewer);
    return viewer;
  },
}));

afterEach(() => {
  viewers.length = 0;
  vi.unstubAllGlobals();
});

const coarse = matches => vi.stubGlobal('matchMedia', query => ({ matches: matches && query.includes('pointer: coarse'), media: query }));

describe('touch screens', () => {
  it('are the screens without hover, with a coarse pointer', () => {
    coarse(true);
    expect(touchFirst()).toBe(true);
    coarse(false);
    expect(touchFirst()).toBe(false);
  });

  it('get viewers where one finger scrolls the page, also those attached later; not in full screen', () => {
    const comparison = new Comparison();
    comparison.attach('a', document.createElement('div'));
    expect(viewers[0].cooperative).toBe(false);
    comparison.setCooperativeGestures(true);
    expect(viewers[0].cooperative).toBe(true);
    comparison.attach('b', document.createElement('div'));
    expect(viewers[1].options.cooperativeGestures).toBe(true);
    comparison.setCooperativeGestures(false);
    expect(viewers.map(viewer => viewer.cooperative)).toEqual([false, false]);
  });

  it('say two fingers move the image when it is zoomed in, not to people scrolling past it whole', () => {
    const comparison = new Comparison();
    comparison.attach('a', document.createElement('div'));
    const [viewer] = viewers;
    const whole = { message: 'default', preventDefaultAction: false };
    viewer.handlers['canvas-cooperative-gesture'](whole);
    expect(whole.preventDefaultAction).toBe(true);
    viewer.view.zoom = 3;
    const zoomed = { message: 'default', preventDefaultAction: false };
    viewer.handlers['canvas-cooperative-gesture'](zoomed);
    expect(zoomed).toEqual({ message: 'Use two fingers to move the image', preventDefaultAction: false });
  });
});

describe('tiles', () => {
  it("always go on whole pixels: no lines where an image's PNG tiles meet", async () => {
    const { default: OpenSeadragon } = await vi.importActual('openseadragon');
    new Comparison().attach('a', document.createElement('div'));
    expect(viewers[0].options.subPixelRoundingForTransparency).toBe(OpenSeadragon.SUBPIXEL_ROUNDING_OCCURRENCES.ALWAYS);
  });
});
