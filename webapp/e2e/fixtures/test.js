// Playwright's `test` and `expect`, for every spec: what makes them run in the three browsers (E2E_BROWSERS).
import { test as base } from '@playwright/test';

// - requests and files that the next page stopped: for WebKit, our own server's requests fail "due to access control checks"
// - a ResizeObserver whose work goes on in the next frame, as the standard asks
const NOT_ERRORS = {
  firefox: /^Unable to preload CSS for /,
  webkit: / due to access control checks\.$|^(TypeError: )?Importing a module script failed\.$|^ResizeObserver loop completed with undelivered notifications\.$/,
};

export const test = base.extend({
  // Firefox (159 and 162) crashes when both the page's world and Playwright's own read an element's `ariaLabelledByElements`,
  // as axe and the locators by role do. The app never reads it, so people don't meet the crash. Without it in the page's
  // world, they read the attribute. See tests/realworld/browsers/FACTS.md
  context: async ({ context, browserName }, provide) => {
    if (browserName === 'firefox') await context.addInitScript(() => { delete Element.prototype.ariaLabelledByElements; });
    await provide(context);
  },

  // What Firefox and WebKit call errors, and Chromium doesn't tell pages or Playwright about
  page: async ({ page, browserName }, provide) => {
    if (NOT_ERRORS[browserName]) {
      const on = page.on.bind(page);
      const skip = text => NOT_ERRORS[browserName].test(text);
      page.on = (event, listener) => on(event, event === 'pageerror' ? error => skip(error.message) || listener(error)
        : event === 'console' ? message => skip(message.text()) || listener(message) : listener);
    }
    await provide(page);
  },

  // The key of the editor's shortcuts. Playwright's WebKit says it's Safari on a Mac, whatever it runs on
  mod: async ({ browserName }, provide) => provide(browserName === 'webkit' ? 'Meta' : 'ControlOrMeta'),
});

export const { expect } = base;
