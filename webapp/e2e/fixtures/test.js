// Playwright's `test` and `expect`, for every spec: what makes them run in the three browsers (E2E_BROWSERS).
import { test as base } from '@playwright/test';

export const test = base.extend({
  // Firefox (159 and 162) crashes when both the page's world and Playwright's own read an element's `ariaLabelledByElements`,
  // as axe and the locators by role do. The app never reads it, so people don't meet the crash. Without it in the page's
  // world, they read the attribute. See realworld/browsers/FACTS.md
  context: async ({ context, browserName }, provide) => {
    if (browserName === 'firefox') await context.addInitScript(() => { delete Element.prototype.ariaLabelledByElements; });
    await provide(context);
  },

  // What WebKit calls errors, and other browsers don't: requests that the next page stopped ("... due to access control
  // checks", for our own server)
  page: async ({ page, browserName }, provide) => {
    if (browserName === 'webkit') {
      const on = page.on.bind(page);
      const stopped = text => text.endsWith(' due to access control checks.');
      page.on = (event, listener) => on(event, event === 'pageerror' ? error => stopped(error.message) || listener(error)
        : event === 'console' ? message => stopped(message.text()) || listener(message) : listener);
    }
    await provide(page);
  },

  // The key of the editor's shortcuts. Playwright's WebKit says it's Safari on a Mac, whatever it runs on
  mod: async ({ browserName }, provide) => provide(browserName === 'webkit' ? 'Meta' : 'ControlOrMeta'),
});

export const { expect } = base;
