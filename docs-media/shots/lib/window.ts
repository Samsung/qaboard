// A browser in a window with a real device scale factor of 2, on a display of its own (Xvfb), for `window: true` shots.
//
// Playwright's captures emulate the scale: canvases sized by devicePixelContentBoxSize get the size in CSS pixels, and
// the Rerun viewer draws its UI twice too big. In a window, the scale is the browser's own.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { chromium, test, type Browser } from '@playwright/test';

// Above the page: the window's tabs and address bar. The page can be a bit taller than the viewport asked for
const BROWSER_BARS = 100;

/** The number of a new X display, e.g. ":99", and how to stop it */
async function startDisplay(width: number, height: number) {
  // -displayfd: Xvfb picks a free display, and writes its number once it's ready
  const xvfb = spawn('Xvfb', ['-displayfd', '1', '-nolisten', 'tcp', '-screen', '0', `${width}x${height}x24`], { stdio: ['ignore', 'pipe', 'ignore'] });
  const display = await Promise.race([
    once(xvfb.stdout, 'data').then(([data]) => `:${String(data).trim()}`),
    once(xvfb, 'error').then(([error]) => Promise.reject(new Error(`[shots] window: true needs Xvfb (apt-get install xvfb): ${error.message}`))),
    once(xvfb, 'exit').then(([code]) => Promise.reject(new Error(`[shots] Xvfb exited with the code ${code}`))),
  ]);
  return { display, stop: () => xvfb.kill() };
}

export async function openWindow({ width, height }: { width: number; height: number }): Promise<{ browser: Browser; close: () => Promise<void> }> {
  const { display, stop } = await startDisplay(2 * width, 2 * (height + BROWSER_BARS));
  const { launchOptions = {} } = test.info().project.use;
  try {
    const browser = await chromium.launch({
      ...launchOptions,
      headless: false,
      args: [
        ...(launchOptions.args ?? []).filter(arg => arg !== '--disable-gpu'),
        '--force-device-scale-factor=2', `--window-size=${width},${height + BROWSER_BARS}`, '--window-position=0,0',
        // WebGL on the CPU
        '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist',
      ],
      env: { ...process.env, ...launchOptions.env, DISPLAY: display } as Record<string, string>,
    });
    return { browser, close: async () => { await browser.close(); stop(); } };
  } catch (error) {
    stop();
    throw error;
  }
}
