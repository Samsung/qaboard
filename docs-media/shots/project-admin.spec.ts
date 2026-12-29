// A project's Admin pages other than Access (docs-media/shots.yaml: project-admin/*): the Quality tab.
//
// The snapshot has no project rules: before the shot, the admin (Adaeze) saves rules for the inference gateway, one of
// them only for `qa batch capacity`, and makes a commit that loosens its own rules fail. They're removed afterwards.
import { test } from '@playwright/test';
import { shot } from './lib';
import { demo } from './lib/demo';
import { ADMIN, apiAs, setProjectGate } from './demoState';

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

shot('project-admin/gate', {
  project: 'serving-latency',
  login: ADMIN,
  url: d => `${d.baseUrl}/${GATEWAY}/admin/gate`,
  alt: 'The Quality tab of kitefin/inference-gateway: its metrics with their latest values, targets and rules, the rules of the '
    + 'reference\'s qaboard.yaml, then the project rules: p99 10% for every run, throughput 5% only for qa batch capacity, '
    + 'and "Fail the gate" when a commit loosens its rules.',
  caption: 'What the project measures, and what blocks a change. Owners add rules that every commit is held to, whatever its qaboard.yaml says, here one only for the capacity batch.',
  // the whole page: the crop stops at the window's bottom, and the project rules are under the 15 metrics
  viewport: { width: 1440, height: 2700 },
  actions: async ui => {
    await ui.page.getByRole('table', { name: 'Metrics' }).waitFor();
    await ui.page.getByRole('heading', { name: 'Project rules' }).waitFor();
    await ui.cursor.moveTo({ x: 1420, y: 1580 });
    await ui.settle();
  },
  // down to the Save button: "Last changed by" under it has the server's date, the time of the capture
  target: page => [page.getByRole('heading', { name: 'Quality', exact: true }), page.getByRole('button', { name: 'Save', exact: true })],
  padding: 16,
  // the padding reaches the top of that line
  mask: page => [page.getByText('Last changed by'), page.getByText(/^The latest results of/)],
});
