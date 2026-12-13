// Relative dates ("3 days ago", "yesterday") are words in the UI's sentences, which are in English: Luxon would write
// them in the browser's locale ("il y a 3 jours"). Use these, never DateTime's toRelative/toRelativeCalendar.
// Absolute dates (toLocaleString) keep the browser's locale and its formats.
export const toRelative = (date, options) => date.toRelative({ ...options, locale: 'en' });
export const toRelativeCalendar = (date, options) => date.toRelativeCalendar({ ...options, locale: 'en' });
