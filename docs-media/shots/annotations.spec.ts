// Annotations, collections of regions, and layers in the image viewer (docs-media/shots.yaml: their entries say
// `needs: docs-media/demo/annotated_photos.py`), on the detector's project (examples/detection-eval).
//
// The snapshot has none: docs-media/demo/annotated_photos.py creates the photos, what three people marked on them, a
// collection of regions and the detector's runs before these shots, and deletes them after, for the same reasons as
// runs.spec.ts's trainings. SHOTS_ANNOTATED_PHOTOS=skip leaves them as they are (a server they were created on by hand).
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { expect, test } from '@playwright/test';
import { shot, type Demo, type Locator, type Page, type Ui } from './lib';

const DE = 'detection-eval';
const REPO = path.resolve(import.meta.dirname, '..', '..');
// the first int8 model against the fp32 release
const NEW = 'int8-minmax', RELEASE = 'kd-1-2';

const annotatedPhotos = (command: 'create' | 'delete') => {
  if (process.env.SHOTS_ANNOTATED_PHOTOS === 'skip') return;
  execFileSync('uv', ['run', '-q', path.join(REPO, 'docs-media', 'demo', 'annotated_photos.py'), command], {
    stdio: 'inherit', timeout: 900_000,   // the first time: PyTorch, to export the model
  });
};
test.beforeAll(() => {
  test.setTimeout(900_000);
  annotatedPhotos('create');
});
test.afterAll(() => annotatedPhotos('delete'));

const batchUrl = (d: Demo, batch: string, filter?: string) => d.commitUrl(DE, NEW, { reference: RELEASE, view: 'output-list', batch, batch_ref: batch, filter });
const viewer = (page: Page) => page.getByRole('dialog', { name: /crossing\.jpg/ });
const panel = (page: Page) => viewer(page).getByRole('region', { name: 'Annotations' });
const blur = (page: Page) => page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

// the first visit's steps on collections, that would push the grid down
async function hideGuide(ui: Ui) {
  const guide = ui.page.getByRole('button', { name: 'Hide how collections work' });
  if (await guide.waitFor({ timeout: 3_000 }).then(() => true, () => false)) await ui.click(guide);
}

shot('inputs/annotated-inputs', {
  project: DE,
  url: d => d.url(DE, 'inputs', { search: 'street/' }),
  alt: 'The Inputs page of the detector on five photos: a night boulevard, hikers, a crossing, taxis and bikes. A blue badge on each says '
    + 'how many annotations it has. On the left, the Annotations filters: four sets, then labels like person and bicycle, with counts.',
  caption: 'Tiles say how many regions people marked, and the filters list the sets and their labels.',
  viewport: { width: 1280, height: 860 },
  actions: async ui => {
    await ui.page.locator('.qa-input-tile').first().waitFor();
    await hideGuide(ui);
    await blur(ui.page);
    await ui.cursor.moveTo({ x: 1270, y: 850 });
    await ui.settle();
  },
});

// crossing.jpg in the Inputs viewer, Arjun's region on the second cyclist selected
shot('inputs/annotate', {
  project: DE,
  url: d => d.url(DE, 'inputs', { search: 'street/' }),
  alt: 'A crossing in the Inputs viewer. Green boxes: the labels, on cyclists and people. Orange: two regions to review, the second '
    + 'cyclist\'s selected. The panel has its rectangle, label, description (the int8 model misses this cyclist) and color, and the sets '
    + 'with who made them.',
  caption: 'Each region has a label, and says what to look at. Each set has its color, and who made it.',
  viewport: { width: 1440, height: 900 },
  scale: 1.5,   // photos are heavy: at 2, over the budget of a still
  actions: async ui => {
    const { page } = ui;
    await page.locator('.qa-input-tile', { hasText: 'crossing.jpg' }).dblclick();
    await panel(page).getByRole('checkbox', { name: 'Show noise/flat-areas' }).waitFor();
    // the camera team's sets off: the labels, and what to review
    for (const set of ['noise/flat-areas', 'noise/texture'])
      await panel(page).getByRole('checkbox', { name: `Show ${set}` }).uncheck({ force: true });
    await ui.click(panel(page).getByRole('button', { name: /^cyclist/ }).first());
    await panel(page).getByRole('region', { name: 'Selected annotation' }).waitFor();
    await blur(page);
    await ui.cursor.moveTo({ x: 10, y: 890 });
    await ui.settle();
  },
});

shot('inputs/collection-of-regions', {
  project: DE,
  // the collection's address has its id: from the list
  url: d => d.url(DE, 'collections'),
  alt: 'The page of the collection street/missed, version 1: four tiles, each a region cut out of its photo, tagged with its labels: '
    + 'cyclist, pedestrians and sign, hiker and backpack, parked cars at night.',
  caption: 'A collection of regions: each tile shows its region, with the labels it had when it was saved.',
  viewport: { width: 1280, height: 720 },
  actions: async ui => {
    await ui.click(ui.page.locator('main').getByRole('link', { name: /street\/missed|^missed/ }).first());
    await ui.page.locator('.qa-input-tile').nth(3).waitFor();
    await ui.cursor.moveTo({ x: 1270, y: 710 });
    await ui.settle();
  },
});

// crossing.jpg's card, its image opened from the logged media
const card = (page: Page) => page.locator('.output-card.bp6-card').first();
const openViewer = async (ui: Ui): Promise<Locator> => {
  await ui.click(card(ui.page).getByRole('button', { name: /^Open photo\.jpg/ }).first());
  const image = card(ui.page).locator('.qa-media-viewer').first();
  await image.waitFor();
  await ui.settle();
  return image;
};
// The menu, from the default: what people tick is saved with their account, by the shot before too
const openLayers = async (ui: Ui, image: Locator) => {
  await ui.click(image.getByRole('button', { name: /^Layers/ }).first());
  const menu = image.getByRole('group', { name: 'Layers', exact: true });
  const reset = menu.getByRole('menuitem', { name: 'Back to the default' });
  if (await reset.isVisible()) await ui.click(reset);
  await ui.settle();
  if (!await menu.isVisible()) await ui.click(image.getByRole('button', { name: /^Layers/ }).first());
  return menu;
};

shot('commit/image-layers', {
  project: DE,
  url: d => batchUrl(d, 'street', 'crossing'),
  alt: 'The crossing, with the int8 model\'s boxes solid, the release\'s dashed, and the labels dotted, in green. The first cyclist has all '
    + 'three. The second has only the release\'s box and the labels; the two people waiting, the labels and one dashed box between them.',
  caption: 'What the new model found, what the release found, and the labels, on the same image: the int8 model misses the second cyclist.',
  viewport: { width: 1440, height: 1000 },
  scale: 1.5,
  actions: async ui => {
    const image = await openViewer(ui);
    const menu = await openLayers(ui, image);
    await menu.getByRole('checkbox', { name: /^labels\/road-users/ }).check({ force: true });
    await ui.press('Escape');
    await blur(ui.page);
    await ui.cursor.moveTo({ x: 1430, y: 990 });
    await ui.settle();
  },
  target: page => card(page).locator('.qa-media-viewer .qiv').first(),
  padding: 4,
});

shot('commit/image-layers-menu', {
  project: DE,
  url: d => batchUrl(d, 'street', 'crossing'),
  alt: 'The Layers menu open over the crossing. Ticked: the boxes of new and of its reference, and noise/ with its two sets. Not ticked: '
    + 'labels/road-users and review/missed. Each has a line of its color, who made it and how many regions it has.',
  caption: 'Layers lists everything this image can show. Ticking noise/ shows both of its sets.',
  viewport: { width: 1440, height: 1000 },
  scale: 1.5,
  actions: async ui => {
    const image = await openViewer(ui);
    const menu = await openLayers(ui, image);
    await menu.getByRole('checkbox', { name: 'noise/', exact: true }).check({ force: true });
    await blur(ui.page);
    await ui.cursor.moveTo({ x: 1430, y: 990 });
    await ui.settle();
  },
  target: page => card(page).locator('.qa-media-viewer .qiv').first(),
  padding: 4,
});

shot('commit/region-runs', {
  project: DE,
  url: d => batchUrl(d, 'street-regions', 'crossing'),
  alt: 'The card of the run on a region of street/crossing.jpg, named after its label, cyclist: recall 100%. The region, cut out of the '
    + 'photo, with the int8 model\'s boxes next to the release\'s: both find the person, the bicycle and the bag.',
  caption: 'One run per region, named after its labels. On its own region, both models find the cyclist.',
  viewport: { width: 1280, height: 1100 },
  actions: async ui => {
    await card(ui.page).waitFor();
    // from the default layers too: "4 sets of annotations", none of them on
    const sets = card(ui.page).getByRole('button', { name: /sets? of annotations/ }).first();
    await ui.click(sets);
    const reset = ui.page.getByRole('menuitem', { name: 'Back to the default' });
    if (await reset.waitFor({ timeout: 3_000 }).then(() => true, () => false)) await ui.click(reset);
    await ui.click(sets);
    await ui.page.getByRole('group', { name: 'Layers', exact: true }).waitFor({ state: 'hidden' });
    await ui.cursor.moveTo({ x: 1270, y: 1090 });
    await ui.settle();
    // the button gets the focus back once the menu is closed
    await blur(ui.page);
  },
  target: page => page.locator('.output-card.bp6-card', { hasText: 'cyclist' }).first(),
  padding: 0,
});

shot('commit/export-collection', {
  project: DE,
  url: d => batchUrl(d, 'street-regions'),
  alt: 'The Export dialog with "Save the exported files as a collection" on: the name street/regions-int8, notes that say the commit, the '
    + 'batch and the pattern of the files, who sees it, and the preview of the files.',
  caption: 'The collection\'s notes already say where the files come from.',
  viewport: { width: 1440, height: 1100 },
  actions: async ui => {
    const { page } = ui;
    await ui.click(page.getByRole('button', { name: 'Export files', exact: true }));
    const dialog = page.locator('.bp6-dialog', { hasText: 'Export files' });
    await dialog.getByRole('list', { name: 'Exported files' }).waitFor();
    await dialog.getByRole('textbox').first().fill('photo.jpg');
    const save = dialog.getByRole('switch', { name: 'Save the exported files as a collection' });
    // the files are copied as Arjun: the server reads the accounts (compose.demo.yml) in the background, the first time it needs them
    await expect(async () => {
      await save.uncheck({ force: true });
      await save.check({ force: true });
      await expect(dialog.getByRole('list', { name: 'Exported files' })).toContainText('.jpg', { timeout: 5_000 });
      await expect(dialog.getByText(/doesn't know their Unix account/)).toHaveCount(0, { timeout: 1_000 });
    }).toPass({ timeout: 80_000 });
    await dialog.getByLabel('Collection name').fill('street/regions-int8');
    await blur(page);
    // the collection's part of the dialog, under its fold
    await dialog.getByLabel(/^Notes/).scrollIntoViewIfNeeded();
    await ui.cursor.moveTo({ x: 1430, y: 1090 });
    await ui.settle();
  },
  target: page => [page.locator('.bp6-dialog', { hasText: 'Export files' })],
  padding: 8,
});
