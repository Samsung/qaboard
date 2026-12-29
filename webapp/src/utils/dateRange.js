// @ts-check
// The dates of lists of commits: in the URL (days, or "30d" ago), and as people type them
import { DateTime } from "luxon";

import { LOCALE } from "./dates";

const day = /^\d{4}-\d{2}-\d{2}$/;

// 30d, 6w, 3m, 1y: days, weeks, months or years ago, for links that people open much later: a README's, a dashboard's
const ago = /^(\d{1,4})([dwmy])$/;
/** @type {Record<string, string>} */
const ago_units = { d: 'days', w: 'weeks', m: 'months', y: 'years' };
/** @type {(value: string | null | undefined) => DateTime | null} */
export const date_from_query = value => {
  if (day.test(value ?? '')) return DateTime.fromISO(/** @type {string} */ (value));
  const [, count, unit] = String(value ?? '').match(ago) ?? [];
  return count ? DateTime.now().minus({ [ago_units[unit]]: Number(count) }) : null;
};

// The commits we show are in this date range: ?from=YYYY-MM-DD&to=YYYY-MM-DD, or ?from=6w. By default the last 3 days
/** @type {(query: Record<string, any>) => [Date, Date]} */
export const date_range_from_query = query => {
  const from = date_from_query(query.from) ?? DateTime.now().minus({ days: 3 });
  const to = date_from_query(query.to) ?? DateTime.now();
  return [from.startOf('day').toJSDate(), to.endOf('day').toJSDate()];
};

/** @type {(date: Date) => string | null} */
export const to_day = date => DateTime.fromJSDate(date).toISODate();

// The date pickers' dates: in English like the rest of the UI, with the month's name so that 5 Dec and May 12 can't be
// mixed up ("Dec 5, 2026"). Other locales for the tests of what people type: "5 déc. 2026", "2026年12月5日".
/** @type {Intl.DateTimeFormatOptions} */
const date_format = { day: 'numeric', month: 'short', year: 'numeric' };
/** @type {(date: Date | null | undefined, locale?: string) => string} */
export const format_local_date = (date, locale = LOCALE) => date == null ? '' : date.toLocaleDateString(locale, date_format);

// The month (1-12) whose name, short or long, in English or in the browser's language, is in `text`, e.g. "Dec",
// "déc." or "December"
/** @type {(text: string, locale: string | undefined) => number | null} */
const month_named = (text, locale) => {
  const lower = text.toLocaleLowerCase(locale);
  /** @type {{ name: string, month: number } | null} */
  let found = null;
  for (const [names, month] of /** @type {Array<[string | undefined, 'short' | 'long']>} */ ([LOCALE, locale].flatMap(l => [[l, 'short'], [l, 'long']]))) {
    // as written in a date: some languages decline months ("5 июня")
    const format = new Intl.DateTimeFormat(names, { ...date_format, month });
    for (let index = 0; index < 12; index++) {
      const name = (format.formatToParts(new Date(2026, index, 15)).find(part => part.type === 'month')?.value ?? '')
        .toLocaleLowerCase(names).replace(/\.$/, '');
      // the longest name that matches: "juin" over "jui"
      if (name && lower.includes(name) && (!found || name.length > found.name.length)) found = { name, month: index + 1 };
    }
  }
  return found?.month ?? null;
};

// What users type in the date pickers, as format_local_date or toLocaleDateString() write it (Dec 5, 2026, 9/17/2026,
// 17/09/2026, 17.9.2026...), or YYYY-MM-DD: local midnight. `new Date(str)` only reads the US order, and reads
// 06/09/2026 as June 9 everywhere. null when it's not a date.
/** @type {(str: string | null | undefined, locale?: string) => Date | null} */
export const parse_local_date = (str, locale) => {
  const text = (str ?? '').trim();
  if (day.test(text)) {
    const date = DateTime.fromISO(text);
    return date.isValid ? date.toJSDate() : null;
  }
  const numbers = text.match(/\d+/g);
  try {
    // a month's name, a day and a year
    if (numbers?.length === 2) {
      const month = month_named(text, locale);
      if (!month) return null;
      const [first, second] = numbers;
      const [year, day_of_month] = first.length > 2 ? [first, second] : [second, first];
      const date = DateTime.fromObject({ year: Number(year), month, day: Number(day_of_month) });
      return date.isValid ? date.toJSDate() : null;
    }
    if (!numbers || numbers.length !== 3) return null;
    const order = new Intl.DateTimeFormat(locale).formatToParts(new Date(2026, 10, 24))
      .map(part => part.type).filter(type => type === 'day' || type === 'month' || type === 'year');
    if (order.length !== 3) return null;
    const parts = Object.fromEntries(order.map((type, index) => [type, Number(numbers[index])]));
    const date = DateTime.fromObject(parts);
    return date.isValid ? date.toJSDate() : null;
  } catch {
    return null;
  }
};
