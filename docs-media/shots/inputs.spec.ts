// The Inputs page (docs-media/shots.yaml: inputs/*), on the camera ISP project (examples/image-quality): its charts and
// photos, with the metadata its entrypoint sends (inputs/photos/*.metadata.yaml, the charts' from qa/make_charts.py).
import { shot, type Page } from './lib';

const IQ = 'image-quality';
const tile = (page: Page) => page.locator('.qa-input-tile');

// The photos only, the test charts left out from the scene key: the metadata sidebar with its values and counts, the
// lux histogram on a log scale, and the grid
shot('inputs/metadata-filters', {
  project: IQ,
  url: d => d.url(IQ, 'inputs'),
  alt: 'The Inputs page of the camera ISP: the folder tree, then the metadata keys scene, location, light and lux, '
    + 'test chart left out of scene, a histogram of lux on a log scale; the grid shows the 8 photos that match, '
    + 'from a night street to a backlit window.',
  caption: 'Filter inputs by what runs said about them: values to tick or leave out, ranges for numbers.',
  // denser than the default: the 8 photos fill the grid's rows
  viewport: { width: 1280, height: 760 },
  actions: async ui => {
    const { page } = ui;
    await tile(page).first().waitFor();
    // the first visit's three steps, on a project without collections yet: shown once the collections are loaded
    const guide = page.getByRole('button', { name: 'Hide how collections work' });
    if (await guide.waitFor({ timeout: 5_000 }).then(() => true, () => false)) await ui.click(guide);
    await ui.click(page.getByRole('button', { name: 'Leave out scene test chart' }));
    await page.getByText(/inputs match/).waitFor();
    // no focus ring left on the button
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await ui.cursor.moveTo({ x: 1430, y: 890 });
    await ui.settle();
  },
});
