// What feedback says about the page it was sent from, so that people don't have to: the page (without secrets in its
// link), its project, the version, the window, and the last errors it saw. The server keeps the fields it knows
// (backend/backend/feedback.py), and records the browser itself. People see it all before they send, and can leave it out.
import { scrubUrl } from "./errors";
import { current_project } from "../routing/route_paths";
import { recentErrors } from "./recentErrors";

// The page, as a path on this server: what the admins open from the email
export const pageOf = (location = window.location) => scrubUrl(`${location.pathname}${location.search}${location.hash}`);

const theme_of = () => document.documentElement.classList.contains('bp6-dark') || document.body.classList.contains('bp6-dark') ? 'dark' : 'light';

// {page, project, context}: what the form shows, and sends unless people leave it out
export const pageContext = ({ location = window.location, version = import.meta.env.QABOARD_RELEASE } = {}) => {
  const ratio = window.devicePixelRatio && window.devicePixelRatio !== 1 ? ` @${Math.round(window.devicePixelRatio * 100) / 100}x` : '';
  let timezone;
  try {
    timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    timezone = undefined;
  }
  const context = {
    title: document.title || undefined,
    version: version || undefined,
    viewport: `${window.innerWidth}×${window.innerHeight}${ratio}`,
    theme: theme_of(),
    timezone,
    language: navigator.language || undefined,
    errors: recentErrors().length ? recentErrors() : undefined,
  };
  return {
    page: pageOf(location),
    project: current_project(location.pathname),
    context: Object.fromEntries(Object.entries(context).filter(([, value]) => value !== undefined)),
  };
};

// What the server gets
export const feedbackBody = ({ kind, message, contact, include_page, page_context }) => ({
  kind,
  message: message.trim(),
  contact,
  ...(include_page ? page_context : {}),
});
