// A project's Admin pages other than Access (docs-media/shots.yaml: project-admin/*): the Quality tab, and the audit log.
//
// The snapshot has no project rules: before the shot, the admin (Adaeze) saves rules for the inference gateway, one of
// them only for `qa batch capacity`, and makes a commit that loosens its own rules fail. They're removed afterwards.
import { test } from '@playwright/test';
import { shot, type Demo, type Page, type Ui } from './lib';
import { demo } from './lib/demo';
import { ADMIN, apiAs, denyRequests, removeMembers, requestAccess, setMembers, setProjectGate } from './demoState';

const GATEWAY = 'kitefin/inference-gateway';
const RULES = {
  rules: [
    { metric: 'latency_p99', max_regression: '10%' },
    { metric: 'throughput', max_regression: '5%', batch: 'capacity' },
  ],
  max_failed_runs: 0, max_missed_runs: 0, require_bit_accuracy: false, on_looser_rules: 'fail', expect_batches: ['ci'],
};

async function withAdmin(change: (api: Awaited<ReturnType<typeof apiAs>>) => Promise<void>) {
  const admin = await apiAs(demo(), ADMIN);
  try {
    await change(admin);
  } finally {
    await admin.dispose();
  }
}

test.beforeEach(() => withAdmin(admin => setProjectGate(admin, GATEWAY, RULES)));
test.afterAll(() => withAdmin(admin => setProjectGate(admin, GATEWAY, null)));

const adminPage = (d: Demo) => `${d.baseUrl}/${GATEWAY}/admin/gate`;
const loaded = async (ui: Ui) => {
  await ui.page.getByRole('table', { name: 'Metrics' }).waitFor();
  await ui.page.getByRole('heading', { name: 'Project rules' }).waitFor();
  await ui.cursor.moveTo({ x: 1420, y: 1580 });
  await ui.settle();
};
// The whole page: a crop stops at the window's bottom, and the project rules are under the 15 metrics
const viewport = { width: 1440, height: 2700 };

// The page's first half, then the second
shot('project-admin/metrics', {
  project: 'serving-latency',
  login: ADMIN,
  url: adminPage,
  alt: 'The Quality tab of kitefin/inference-gateway: the table of its metrics. Five have a star, Latency p99 first. Each has which way is '
    + 'better, a tolerance and how much it usually moves by, its latest value on main, its target, and the rules that block a change.',
  caption: 'What the project measures, how main does, and what blocks a change. Metrics with a star come first on every page.',
  viewport,
  actions: loaded,
  target: page => [page.getByRole('heading', { name: 'Quality', exact: true }), page.getByRole('button', { name: 'Save the metrics' })],
  padding: 16,
  mask: page => [page.getByText(/^The latest results of/)],
});

shot('project-admin/gate', {
  project: 'serving-latency',
  login: ADMIN,
  url: adminPage,
  alt: 'The gate\'s rules in the Quality tab of kitefin/inference-gateway: those of the reference\'s qaboard.yaml, then the project rules: '
    + 'p99 10% for every run, throughput 5% only for qa batch capacity, no failed run, and "Fail the gate" when a commit loosens its rules.',
  caption: 'Owners add rules that every commit is held to, whatever its qaboard.yaml says, here one only for the capacity batch.',
  viewport,
  actions: loaded,
  // down to the Save button: "Last changed by" under it has the server's date, the time of the capture
  target: page => [page.getByRole('heading', { name: 'Rules in qaboard.yaml' }), page.getByRole('button', { name: 'Save', exact: true })],
  padding: 16,
  // the padding reaches the top of that line
  mask: page => [page.getByText('Last changed by')],
});

// The audit log of the camera ISP: what the admin and its people do here, always in the same order, so that the newest
// events are the same in each capture. Undone afterwards (which adds events, older than those of the next capture)
test.describe('the audit log', () => {
  const ISP = 'kitefin/camera-isp';
  const undo = async () => withAdmin(async admin => {
    await denyRequests(admin, ISP, ['tobias']);
    await setProjectGate(admin, ISP, null);
    await removeMembers(admin, ISP, ['ines', 'mira']);
  });
  test.beforeAll(async () => {
    await undo();
    await withAdmin(async admin => {
      await setMembers(admin, ISP, { ines: 'owner', mira: 'developer' });
      await setProjectGate(admin, ISP, { ...RULES, rules: [{ metric: 'psnr', max_regression: '1%' }] });
    });
    await requestAccess(demo(), 'tobias', ISP, 'owner', 'I look after the project while Ines is away');
  });
  test.afterAll(undo);

  const events = (page: Page) => page.getByRole('region', { name: 'Project audit log' }).getByRole('listitem');
  shot('project-admin/audit-log', {
    project: 'image-quality',
    login: 'ines',
    url: d => `${d.baseUrl}/${ISP}/admin/audit`,
    alt: 'The audit log of kitefin/camera-isp: filters by category, action, person, target and dates, then the events, the latest '
      + 'first. Tobias asked for access, Adaeze changed the project\'s settings, with each old and new value, and gave two roles.',
    caption: 'Who changed what in the project, the latest first. Details says the rest: who got which role.',
    viewport: { width: 1440, height: 1100 },
    actions: async ui => {
      await events(ui.page).nth(3).waitFor();
      await ui.cursor.moveTo({ x: 1420, y: 1080 });
      await ui.settle();
    },
    // four events, without the start of the next one
    target: async page => {
      const [top, last] = [await page.getByRole('region', { name: 'Project audit log' }).getByLabel('Category').boundingBox(), await events(page).nth(3).boundingBox()];
      if (!top || !last) throw new Error('[project-admin.spec] the audit log has no box');
      return { x: last.x - 16, y: top.y - 16, width: last.width + 32, height: last.y + last.height - top.y + 16 };
    },
    padding: 0,
    // the server's clock: the time of the capture
    mask: page => [page.getByRole('region', { name: 'Project audit log' }).locator('.when')],
  });
});
