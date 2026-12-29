// @ts-check
import { DateTime } from 'luxon';

// The UI is in English: so are its dates, relative ("3 days ago") and absolute ("Dec 10, 2026, 3:04 PM"), and its
// numbers ("12,345"). Luxon's toLocaleString/toRelative and JavaScript's toLocaleString/toLocaleDateString would write
// them in the browser's locale ("il y a 3 jours", "10 déc. 2026", "12 345"). Use these, or pass LOCALE ('en' in the
// standalone viewers, which don't import the app); never DateTime's toRelative/toRelativeCalendar, nor
// toLocaleString() without a locale. Luxon's toFormat('LLL d') is already English.
export const LOCALE = 'en';

/** @import { ToRelativeCalendarOptions, ToRelativeOptions } from "luxon" */
/** @type {(date: DateTime, options?: ToRelativeOptions) => string | null} */
export const toRelative = (date, options) => date.toRelative({ ...options, locale: LOCALE });
/** @type {(date: DateTime, options?: ToRelativeCalendarOptions) => string | null} */
export const toRelativeCalendar = (date, options) => date.toRelativeCalendar({ ...options, locale: LOCALE });

// A Luxon DateTime as a preset of DateTime (DATETIME_MED: "Dec 10, 2026, 3:04 PM", DATE_MED: "Dec 10, 2026"...)
/** @type {(date: DateTime, format?: Intl.DateTimeFormatOptions) => string} */
export const formatDateTime = (date, format = DateTime.DATETIME_MED) => date.toLocaleString(format, { locale: LOCALE });

// A JavaScript Date, with Intl's options: { month: 'short', day: 'numeric' } is "Dec 10"
/** @type {(date: Date, options?: Intl.DateTimeFormatOptions) => string} */
export const formatJSDate = (date, options) => date.toLocaleDateString(LOCALE, options);
// A JavaScript Date with its time: "12/10/2026, 3:04:05 PM"
/** @type {(date: Date, options?: Intl.DateTimeFormatOptions) => string} */
export const formatJSDateTime = (date, options) => date.toLocaleString(LOCALE, options);

// "3 days ago" (style 'short': "3 days ago", "2 hr. ago") for a date of the server, in UTC; null without one
/** @type {(iso: string | null | undefined, style?: 'long' | 'short') => string | null} */
export const time_ago = (iso, style = 'long') => iso ? toRelative(DateTime.fromISO(iso, { zone: 'utc' }), { style }) : null;
