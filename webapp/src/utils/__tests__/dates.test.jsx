import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cwd } from 'node:process';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { DateTime, Settings } from 'luxon';
import { toRelative, toRelativeCalendar } from '../dates';
import { LastActivity } from '../../explore/ExplorePage';

// Luxon's default locale is the browser's: a French browser
describe('relative dates in a French browser', () => {
  let locale;
  beforeEach(() => { locale = Settings.defaultLocale; Settings.defaultLocale = 'fr'; });
  afterEach(() => { Settings.defaultLocale = locale; });

  it('are in English, like the sentences around them', () => {
    const date = DateTime.now().minus({ days: 23 });
    expect(toRelative(date)).toBe('23 days ago');
    expect(toRelative(date, { style: 'short' })).toBe('23 days ago');
    expect(toRelativeCalendar(DateTime.now().minus({ days: 1 }), { unit: 'days' })).toBe('yesterday');
    expect(toRelative(DateTime.now().minus({ hours: 2 }), { locale: 'fr' })).toBe('2 hours ago');
  });

  it('keep absolute dates in the browser’s locale', () => {
    expect(DateTime.fromISO('2026-03-05').toLocaleString(DateTime.DATE_FULL)).toBe('5 mars 2026');
  });

  it("say when a project was last used in English", () => {
    render(<LastActivity activity={{ kind: 'human', date: DateTime.utc().minus({ days: 23 }).toISO() }} />);
    expect(screen.getByText('last used 23 days ago')).toBeInTheDocument();
  });
});

// DateTime's own toRelative/toRelativeCalendar write the browser's locale: the app uses ../dates
it('the app writes relative dates only with utils/dates', () => {
  const src = resolve(cwd(), 'src');
  const offenders = readdirSync(src, { recursive: true })
    .filter(f => /\.(jsx?|tsx?)$/.test(f) && !/__tests__/.test(f) && f !== 'utils/dates.js')
    .filter(f => /\.toRelative(Calendar)?\(/.test(readFileSync(resolve(src, f), 'utf-8')));
  expect(offenders).toEqual([]);
});
