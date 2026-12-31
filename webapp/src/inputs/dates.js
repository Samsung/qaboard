// The Inputs page's date filters: when inputs were recorded, and when their file was last modified
// (backend/backend/inputs/dates.py). In the URL and the API, a range of days, both included:
//   ?recorded=2025-03-01..2025-03-31   ?modified=2025-03-01.. (since)   ..2025-03-31 (until)   2025-03-01 (that day)
// The recording date is what the clock said there, without a time zone. Inputs that don't say when they were recorded
// have the date their file was created, else their first run's: in the viewer's time zone, like modification times.
import { DateTime } from "luxon";
import { formatDateTime, toRelative } from "../utils/dates";

export const date_kinds = [
  { kind: 'recorded', label: 'Recorded', words: 'recorded', title: 'When it was recorded: from its metadata, or what the camera wrote in the image (EXIF). Else when its file was created, else its first run' },
  { kind: 'modified', label: 'Modified', words: 'modified', title: 'When its file was last modified. Copies often keep this date' },
];

const day_format = /^\d{4}-\d{2}-\d{2}$/;
const clean_day = day => day_format.test(day) && DateTime.fromISO(day).isValid ? day : null;
export const to_day = date => date ? DateTime.fromJSDate(date).toISODate() : null;
export const today = () => DateTime.now().toISODate();
export const from_day = day => day ? DateTime.fromISO(day).toJSDate() : null;

// "2025-03-01..2025-03-31" => {from, to}, days or null; null when it's not a range
export const parse_days = value => {
  if (typeof value !== 'string' || !value) return null;
  const [first, last, ...rest] = value.split('..');
  const range = { from: clean_day(first), to: clean_day(last ?? first) };
  if (rest.length || (first && !range.from) || (last && !range.to) || (!range.from && !range.to)) return null;
  return range.from && range.to && range.from > range.to ? { from: range.to, to: range.from } : range;
};
// ...and back: '' without a filter
export const stringify_days = ({ from, to } = {}) => !from && !to ? '' : from === to ? from : `${from ?? ''}..${to ?? ''}`;
export const clean_days = value => stringify_days(parse_days(value) ?? {});

const day_words = (day, options) => DateTime.fromISO(day).toLocaleString(options, { locale: 'en-US' });
const with_year = { month: 'short', day: 'numeric', year: 'numeric' };
// "Mar 1 – 31, 2025", "March 2025", "2025", "since Mar 1, 2025", "Mar 1, 2025"
export const describe_days = value => {
  const range = parse_days(value);
  if (!range) return '';
  const { from, to } = range;
  if (!to) return `since ${day_words(from, with_year)}`;
  if (!from) return `until ${day_words(to, with_year)}`;
  if (from === to) return day_words(from, with_year);
  const start = DateTime.fromISO(from), end = DateTime.fromISO(to);
  const whole = unit => start.startOf(unit).toISODate() === from && start.endOf(unit).toISODate() === to;
  if (whole('year')) return String(start.year);
  if (whole('month')) return day_words(from, { month: 'long', year: 'numeric' });
  if (start.hasSame(end, 'month')) return `${day_words(from, { month: 'short', day: 'numeric' })} – ${end.day}, ${end.year}`;
  return `${day_words(from, start.year === end.year ? { month: 'short', day: 'numeric' } : with_year)} – ${day_words(to, with_year)}`;
};

// The bars of the timeline: days, weeks, months, quarters or years, the finest that gives at most `max_bars`
const units = ['day', 'week', 'month', 'quarter', 'year'];
export const max_bars = 40;
// [[day, count]] => {unit, bars: [{from, to, count}]}, the empty ones too: the axis is time
export const timeline = days => {
  if (!days?.length) return { unit: 'day', bars: [] };
  const first = DateTime.fromISO(days[0][0]), last = DateTime.fromISO(days[days.length - 1][0]);
  const unit = units.find(u => last.startOf(u).diff(first.startOf(u), `${u}s`).get(`${u}s`) < max_bars) ?? 'year';
  const bars = [];
  const by_start = new Map();
  for (let start = first.startOf(unit); start <= last; start = start.plus({ [`${unit}s`]: 1 })) {
    const bar = { from: start.toISODate(), to: start.endOf(unit).toISODate(), count: 0 };
    bars.push(bar);
    by_start.set(bar.from, bar);
  }
  for (const [day, count] of days) by_start.get(DateTime.fromISO(day).startOf(unit).toISODate()).count += count;
  return { unit, bars };
};

// The slider under the timeline: its handles are on the bars' edges, 0 (before the first) to bars.length (after the last).
// [start, end] of a range of days, the bars it touches; without a range, all
export const slider_of = (bars, range) => {
  const first = range?.from ? bars.findIndex(bar => bar.to >= range.from) : 0;
  const last = range?.to ? bars.findLastIndex(bar => bar.from <= range.to) : bars.length - 1;
  return [first < 0 ? bars.length : first, last + 1];
};
// ...and back, once people moved a handle: {from, to}, at least a bar. A handle at an end is no limit there. The one
// they didn't move keeps its exact day (a range from the calendar can start in the middle of a bar)
export const slid_days = (bars, [start, end], range) => {
  if (start === end) [start, end] = end < bars.length ? [start, end + 1] : [start - 1, end];
  const [was_start, was_end] = slider_of(bars, range);
  return {
    from: range && start === was_start ? range.from : start === 0 ? null : bars[start].from,
    to: range && end === was_end ? range.to : end === bars.length ? null : bars[end - 1].to,
  };
};

// The shortcuts next to the calendar: [{label, from, to}], days
export const date_shortcuts = (now = DateTime.now()) => {
  const today = now.startOf('day');
  const range = (label, from, to = today) => ({ label, from: from.toISODate(), to: to.toISODate() });
  const year_ago = today.minus({ years: 1 });
  return [
    range('Today', today),
    range('Past week', today.minus({ weeks: 1 })),
    range('Past month', today.minus({ months: 1 })),
    range('Past 3 months', today.minus({ months: 3 })),
    range('Past year', year_ago),
    // people remember about when: a month on each side
    range('About a year ago', year_ago.minus({ months: 1 }), year_ago.plus({ months: 1 })),
    range(String(today.year - 1), year_ago.startOf('year'), year_ago.endOf('year')),
  ];
};

// The kind of date shown first: the one filtered, else when they were recorded
export const default_kind = filters => filters.modified && !filters.recorded ? 'modified' : 'recorded';

// What the recording dates that are estimates come from, in words: "26 dated by their file, 4 by their first run"
export const describe_estimated = ({ file = 0, run = 0 } = {}) => [
  file > 0 && `${file.toLocaleString('en')} dated by ${file === 1 ? 'its' : 'their'} file`,
  run > 0 && `${run.toLocaleString('en')} ${file > 0 ? '' : 'dated '}by ${run === 1 ? 'its' : 'their'} first run`,
].filter(Boolean).join(', ');

// An input's recording date, like the server's filter: {date, from: 'recorded' | 'file' | 'run'}, null without any
export const recorded_of = input => {
  if (input?.recorded_at) return { date: input.recorded_at, from: 'recorded' };
  if (input?.file_created_at) return { date: input.file_created_at, from: 'file' };
  return input?.first_run_at ? { date: input.first_run_at, from: 'run' } : null;
};

// The viewer's time zone, for the days of the files' and runs' dates. Undefined (UTC) when the browser doesn't know
export const time_zone = () => {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return zone && !/^Etc\/|^UTC$/.test(zone) ? zone : undefined;
};

// The server's dates: "3 days ago", and "Dec 10, 2026, 3:04 PM"; '' without one
export const relative = date => date ? toRelative(DateTime.fromISO(date)) : '';
export const full_date = date => date ? formatDateTime(DateTime.fromISO(date), DateTime.DATETIME_MED) : '';
