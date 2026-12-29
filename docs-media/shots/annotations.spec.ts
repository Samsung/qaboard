// Annotations, collections of regions, and layers in the image viewer (docs-media/shots.yaml: their entries say
// `needs: docs-media/demo/annotated_photos.py`), on the detector's project (examples/detection-eval).
//
// The snapshot has none: docs-media/demo/annotated_photos.py creates the photos, what three people marked on them, a
// collection of regions and the detector's runs before these shots, and deletes them after, for the same reasons as
// runs.spec.ts's trainings. SHOTS_ANNOTATED_PHOTOS=skip leaves them as they are (a server they were created on by hand).
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { test } from '@playwright/test';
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
  alt: 'The Inputs page of the detector on five street photos: a night boulevard, hikers, a crossing, taxis and bikes. A blue '
    + 'badge on each says how many annotations it has. On the left, the Annotations filters: labels/road-users, noise/flat-areas, '
    + 'noise/texture and review/missed, then labels like person and bicycle, with their counts.',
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
  alt: 'A photo of a crossing in the Inputs viewer. Green boxes mark the cyclists, their bicycles and two people waiting. Two larger '
    + 'orange boxes are around the second cyclist, selected, and the people waiting. The panel lists the sets with who made them, and '
    + 'the selected region: its rectangle, the label cyclist, and why it is there: the int8 model misses this cyclist.',
  caption: 'Each region has a label, and says what to look at. Each set has its color, and who made it.',
  viewport: { width: 1440, height: 900 },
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
  url: d => d.url(DE, 'collections/street/missed'),
  alt: 'The page of the collection street/missed, version 1: four tiles, each a region cut out of its photo, tagged with its labels: '
    + 'cyclist, pedestrians and sign, hiker and backpack, parked cars at night.',
  caption: 'A collection of regions: each tile shows its region, with the labels it had when it was saved.',
  viewport: { width: 1280, height: 720 },
  actions: async ui => {
    await ui.page.locator('.qa-input-tile').nth(3).waitFor();
    await ui.cursor.moveTo({ x: 1270, y: 710 });
    await ui.settle();
  },
});

// crossing.jpg's card, its image opened from the logged media
const card = (page: Page) => page.locator('[data-shot="output-card"]').first();
const openViewer = async (ui: Ui): Promise<Locator> => {
  await ui.click(card(ui.page).getByRole('button', { name: /^Open/ }).first());
  const image = card(ui.page).locator('.qa-media-viewer').first();
  await image.waitFor();
  await ui.settle();
  return image;
};
const layers = (scope: Page | Locator) => scope.getByRole('button', { name: /^Layers/ }).first();

shot('commit/image-layers', {
  project: DE,
  url: d => batchUrl(d, 'street', 'crossing'),
  alt: 'The crossing, in the int8 model\'s run and the release\'s. Solid boxes: what the int8 model found, dashed: the release\'s, dotted '
    + 'green: the labels. The first cyclist has all three. The second cyclist has the release\'s dashed box and the labels only, and the '
    + 'two people waiting have the labels, with one dashed box between them.',
  caption: 'What the new model found, what the release found, and the labels, on the same image: the int8 model misses the second cyclist.',
  viewport: { width: 1440, height: 1000 },
  actions: async ui => {
    const image = await openViewer(ui);
    await ui.click(layers(image));
    await ui.page.getByRole('checkbox', { name: /labels\/road-users/ }).check({ force: true });
    await ui.press('Escape');
    await ui.cursor.moveTo({ x: 1430, y: 990 });
    await ui.settle();
  },
  target: page => card(page).locator('.qa-media-viewer').first(),
});

shot('commit/image-layers-menu', {
  project: DE,
  url: d => batchUrl(d, 'street', 'crossing'),
  alt: 'The Layers menu open over the crossing. Ticked: the boxes of the new run and of its reference, and noise/ with its two sets. Not '
    + 'ticked: labels/road-users and review/missed. Each has its color, who made it and how many regions it has here.',
  caption: 'Layers lists everything this image can show. Ticking noise/ shows both of its sets.',
  viewport: { width: 1440, height: 1000 },
  actions: async ui => {
    const image = await openViewer(ui);
    await ui.click(layers(image));
    await ui.page.getByRole('checkbox', { name: /noise\/$/ }).check({ force: true });
    await ui.cursor.moveTo({ x: 1430, y: 990 });
    await ui.settle();
  },
  target: page => card(page).locator('.qa-media-viewer').first(),
});

shot('commit/region-runs', {
  project: DE,
  url: d => batchUrl(d, 'street-regions', 'crossing'),
  alt: 'Two run cards named after their region: street/crossing.jpg · cyclist, and · pedestrians, sign. Each shows its region cut out of the '
    + 'photo, with the boxes the int8 model found next to the release\'s: the cyclist and both people are found.',
  caption: 'One run per region, named after its labels. On its own region, each person is found.',
  viewport: { width: 1280, height: 1400 },
  actions: async ui => {
    await card(ui.page).waitFor();
    await ui.cursor.moveTo({ x: 1270, y: 1390 });
    await ui.settle();
  },
  target: page => [page.locator('[data-shot="output-card"]').nth(0), page.locator('[data-shot="output-card"]').nth(1)],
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
    await dialog.getByRole('switch', { name: 'Save the exported files as a collection' }).check({ force: true });
    await dialog.getByLabel('Collection name').fill('street/regions-int8');
    await blur(page);
    await ui.cursor.moveTo({ x: 1430, y: 1090 });
    await ui.settle();
  },
  target: page => [page.locator('.bp6-dialog', { hasText: 'Export files' })],
  padding: 8,
});
