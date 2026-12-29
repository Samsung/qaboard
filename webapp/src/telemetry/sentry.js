// The parts of Sentry we use. telemetry/analytics.js imports this module dynamically, when the server configures Sentry:
// it's ~150kB that other sites don't download. Session replays are in their own chunk, see telemetry/sentryReplay.js
// oxlint-disable-next-line import/named -- @sentry/react re-exports them from @sentry/browser, oxlint doesn't follow
export { init, addIntegration, browserTracingIntegration, captureException, captureFeedback, setUser } from "@sentry/react";
