// Smoke tests: the production build, served by `vite preview`, with a mocked API.
// npm run build && npm run e2e
// Performance benchmark (e2e/perf/): npm run build && npm run bench
//   BENCH_BUILD_DIR=path/to/other/build compares with another build
// E2E_BROWSERS=firefox,webkit runs them in other browsers (chromium, firefox, webkit, or `all`): they need Playwright's
//   builds of these browsers. tests/realworld/browsers/run.sh runs them in Playwright's image, that has all three
// Docs stand-ins (e2e/standins/, pictures for the docs without the demo stack): see docs-media/standins/README.md
// E2E_PORT=4273 serves the build on another port: a server already on the port is reused (except in CI)
import { defineConfig, devices } from '@playwright/test';

const port = Number(process.env.E2E_PORT || 4173);

// They run the suite in up to twice Chromium's time
const slower = { timeout: 60_000, expect: { timeout: 10_000 } };
const browsers = {
  chromium: { use: {
    ...devices['Desktop Chrome'],
    // To use a browser that's already installed instead of `npx playwright install chromium`
    launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined },
  } },
  firefox: { use: devices['Desktop Firefox'], ...slower },
  // Playwright's build of Safari's engine: not Safari (other codecs, GPU and system controls)
  webkit: { use: devices['Desktop Safari'], ...slower },
};
const wanted = process.env.E2E_BROWSERS || 'chromium';
const names = wanted === 'all' ? Object.keys(browsers) : wanted.split(',').map(name => name.trim()).filter(Boolean);
const unknown = names.filter(name => !Object.hasOwn(browsers, name));
if (unknown.length || !names.length)
  throw new Error(`E2E_BROWSERS: expected ${Object.keys(browsers).join(', ')} or all, not "${wanted}"`);

export default defineConfig({
  testDir: './e2e',
  testMatch: process.env.BENCH ? '**/*.bench.js' : process.env.STANDINS ? '**/*.standin.js' : '**/*.spec.js',
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['junit', { outputFile: 'e2e-junit.xml' }]] : 'list',
  use: {
    baseURL: `http://localhost:${port}`,
    // traces snapshot the page at each action: with big pages, that's most of what the benchmark would measure
    trace: process.env.BENCH ? 'off' : 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: names.map(name => ({ name, ...browsers[name] })),
  webServer: {
    command: `npx vite preview --port ${port} --strictPort${process.env.BENCH_BUILD_DIR ? ` --outDir ${process.env.BENCH_BUILD_DIR}` : ''}`,
    url: `http://localhost:${port}`,
    reuseExistingServer: !process.env.CI,
  },
});
