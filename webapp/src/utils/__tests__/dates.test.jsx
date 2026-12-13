import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cwd } from 'node:process';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { DateTime, Settings } from 'luxon';
import { toRelative, toRelativeCalendar, formatDateTime, formatJSDate, formatJSDateTime } from '../dates';
import { LastActivity } from '../../explore/ExplorePage';
import { format_local_date, parse_local_date } from '../../selection';
import { formatDate } from '../../settings/format';
import { formatAbsoluteTime, formatRelativeTime } from '../../files/logic';

// A French browser: Luxon's default locale and JavaScript's (toLocaleString without a locale) are the browser's
const french_browser = () => {
  const locale = Settings.defaultLocale;
  Settings.defaultLocale = 'fr';
  const french = (prototype, method) => {
    const original = prototype[method];
    vi.spyOn(prototype, method).mockImplementation(function (locales, options) { return original.call(this, locales ?? 'fr-FR', options); });
  };
  french(Date.prototype, 'toLocaleString');
  french(Date.prototype, 'toLocaleDateString');
  french(Number.prototype, 'toLocaleString');
  vi.stubGlobal('navigator', { ...navigator, language: 'fr-FR', languages: ['fr-FR', 'fr'] });
  return () => { Settings.defaultLocale = locale; vi.restoreAllMocks(); vi.unstubAllGlobals(); };
};

describe('dates in a French browser', () => {
  let restore;
  beforeEach(() => { restore = french_browser(); });
  afterEach(() => restore());

  it('are French without our helpers: the test browser is French', () => {
    expect(DateTime.fromISO('2026-03-05').toLocaleString(DateTime.DATE_FULL)).toBe('5 mars 2026');
    expect(new Date(2026, 11, 10).toLocaleDateString(undefined, { month: 'short' })).toBe('déc.');
    expect((12345).toLocaleString()).toMatch(/^12\s345$/);
  });

  it('are in English, like the sentences around them', () => {
    const date = DateTime.now().minus({ days: 23 });
    expect(toRelative(date)).toBe('23 days ago');
    expect(toRelative(date, { style: 'short' })).toBe('23 days ago');
    expect(toRelativeCalendar(DateTime.now().minus({ days: 1 }), { unit: 'days' })).toBe('yesterday');
    expect(toRelative(DateTime.now().minus({ hours: 2 }), { locale: 'fr' })).toBe('2 hours ago');
  });

  it('write absolute dates in English too', () => {
    const date = DateTime.fromISO('2026-03-05T15:04:00');
    expect(formatDateTime(date, DateTime.DATE_FULL)).toBe('March 5, 2026');
    expect(formatDateTime(date)).toBe('Mar 5, 2026, 3:04 PM');
    expect(formatJSDate(new Date(2026, 11, 10), { month: 'short', day: 'numeric' })).toBe('Dec 10');
    expect(formatJSDateTime(new Date(2026, 11, 10, 15, 4), { dateStyle: 'medium', timeStyle: 'short' })).toBe('Dec 10, 2026, 3:04 PM');
    expect(formatDate('2026-03-05T12:00:00Z')).toMatch(/^Mar [45], 2026$/);
  });

  it("write the commits list's date range in English, and read what French people type", () => {
    expect(format_local_date(new Date(2026, 11, 10))).toBe('Dec 10, 2026');
    const day = date => [date.getFullYear(), date.getMonth() + 1, date.getDate()];
    expect(day(parse_local_date('Dec 10, 2026', 'fr-FR'))).toEqual([2026, 12, 10]);
    expect(day(parse_local_date('10 déc. 2026', 'fr-FR'))).toEqual([2026, 12, 10]);
    expect(day(parse_local_date('10/12/2026', 'fr-FR'))).toEqual([2026, 12, 10]);
  });

  it("write the file browser's dates in English", () => {
    const mtime = new Date(2025, 11, 10, 15, 4, 5).getTime() / 1000;
    expect(formatRelativeTime(mtime, new Date(2026, 11, 13).getTime() / 1000)).toBe('Dec 10, 2025');
    expect(formatAbsoluteTime(mtime)).toBe('12/10/2025, 3:04:05 PM');
  });

  it("say when a project was last used in English", () => {
    render(<LastActivity activity={{ kind: 'human', date: DateTime.utc().minus({ days: 23 }).toISO() }} />);
    expect(screen.getByText('last used 23 days ago')).toBeInTheDocument();
  });
});

// DateTime's own toRelative/toRelativeCalendar and toLocaleString, and JavaScript's toLocaleString/toLocaleDateString
// without a locale, write the browser's locale: the app uses ../dates, or passes 'en'
describe('the app writes dates and numbers in English', () => {
  const src = resolve(cwd(), 'src');
  const files = readdirSync(src, { recursive: true })
    .filter(f => /\.(jsx?|tsx?)$/.test(f) && !/__tests__/.test(f) && f !== 'utils/dates.js');
  const offenders = pattern => files.filter(f => pattern.test(readFileSync(resolve(src, f), 'utf-8')));

  it('relative dates only with utils/dates', () => {
    expect(offenders(/\.toRelative(Calendar)?\(/)).toEqual([]);
  });

  it('absolute dates and numbers with a locale', () => {
    expect(offenders(/\.toLocale(Date|Time)?String\((\)|undefined|DateTime\.)/)).toEqual([]);
  });
});
