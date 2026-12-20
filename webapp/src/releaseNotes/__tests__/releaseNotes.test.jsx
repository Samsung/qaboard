/**
 * Tests for the "What's new" release notes.
 * Run with: cd webapp && npm test -- releaseNotes
 */
import fs from 'fs';
import path from 'path';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { IconNames } from '@blueprintjs/icons';

import bundle from 'virtual:release-notes';
import bundle_html from 'virtual:release-notes-html';
import {
  LAST_SEEN_KEY,
  firstVisitBaseline,
  popupNotes,
  unseenNotes,
  periodEnd,
  isPreview,
  lastSeenSlug,
  resolveLink,
  searchNotes,
  renderHtml,
} from '../logic';
import { ReleaseNotesProvider, WhatsNewButton } from '../ReleaseNotes';
import { renderWithProviders } from '../../test-utils';


const note = (slug, date, extra = {}) => ({
  slug, date, title: slug, period: slug, version: null, description: `About ${slug}`,
  highlights: [], html: '', ...extra,
});
const notes = [note('2026-10', '2026-10-01'), note('2026-09', '2026-09-30'), note('2026-q2', '2026-06-30')];
const now = new Date('2026-10-05T12:00:00Z');


describe('which notes are new', () => {
  test('period ends', () => {
    expect(periodEnd(note('2026-02', '2026-02-03'))).toBe('2026-02-28');
    expect(periodEnd(note('2024-02', '2024-02-03'))).toBe('2024-02-29');
    expect(periodEnd(note('2026-q3', '2026-07-01'))).toBe('2026-09-30');
    expect(periodEnd(note('2026-q4', '2026-07-01'))).toBe('2026-12-31');
    expect(periodEnd(note('2019', '2019-05-01'))).toBe('2019-12-31');
    expect(periodEnd({ ...note('x', '2026-05-01'), period: 'whatever' })).toBe('2026-05-01');
  });
  test('the current period is a preview, until its last day included', () => {
    expect(isPreview(notes[0], now)).toBe(true);
    expect(isPreview(notes[0], new Date('2026-10-31T12:00:00Z'))).toBe(true);
    expect(isPreview(notes[0], new Date('2026-11-01T12:00:00Z'))).toBe(false);
    expect(isPreview(notes[1], now)).toBe(false);
  });
  test('without a last seen period, finished notes are unseen but only the recent ones pop up', () => {
    expect(unseenNotes(notes, null, now).map(n => n.slug)).toEqual(['2026-09', '2026-q2']);
    expect(popupNotes(notes, null, now).map(n => n.slug)).toEqual(['2026-09']);
  });
  test('the current period pops up once it is over, with the changes added meanwhile', () => {
    // read in October: September is remembered, not the October preview
    expect(lastSeenSlug(notes, now)).toBe('2026-09');
    expect(popupNotes(notes, '2026-09', now)).toEqual([]);
    const november = new Date('2026-11-02T12:00:00Z');
    expect(popupNotes(notes, '2026-09', november).map(n => n.slug)).toEqual(['2026-10']);
    expect(lastSeenSlug(notes, november)).toBe('2026-10');
    // editing or re-dating a finished note doesn't notify again
    expect(popupNotes([note('2026-10', '2026-11-20'), ...notes.slice(1)], '2026-10', november)).toEqual([]);
  });
  test('on a first visit, what is published counts as seen', () => {
    window.localStorage.clear();
    expect(firstVisitBaseline(notes, null, now)).toBe('2026-09');
    expect(window.localStorage.getItem(LAST_SEEN_KEY)).toBe('2026-09');
    expect(popupNotes(notes, '2026-09', new Date('2026-11-02T12:00:00Z')).map(n => n.slug)).toEqual(['2026-10']);
    // returning visitors keep theirs
    expect(firstVisitBaseline(notes, '2026-q2', now)).toBe('2026-q2');
    // nothing finished yet: nothing to remember
    window.localStorage.clear();
    expect(firstVisitBaseline(notes.slice(0, 1), null, now)).toBe(null);
    expect(window.localStorage.getItem(LAST_SEEN_KEY)).toBe(null);
  });
  test('dates stored by older versions are still understood', () => {
    // the October note was seen mid-October: it pops up again once October is over
    expect(popupNotes(notes, '2026-10-01', now)).toEqual([]);
    expect(popupNotes(notes, '2026-10-01', new Date('2026-11-02T12:00:00Z')).map(n => n.slug)).toEqual(['2026-10']);
    expect(popupNotes(notes, '2026-09-29', now).map(n => n.slug)).toEqual(['2026-09']);
  });
});


describe('links', () => {
  test('docs links use docs_root', () => {
    expect(resolveLink('/docs/user-guide/overview', 'https://example.com/qaboard/')).toBe('https://example.com/qaboard/docs/user-guide/overview');
    expect(resolveLink('/docs/x', '/')).toBe('/docs/x');
  });
  test('release notes links open the panel, full URLs are kept', () => {
    expect(resolveLink('/release-notes/2026-10', '/')).toBe('#whats-new');
    expect(resolveLink('https://github.com', '/')).toBe('https://github.com');
  });
  test('links open in a new tab, except links to release notes', () => {
    const html = renderHtml('<p><a href="/docs/faq">faq</a> <a href="/release-notes/2026-10">oct</a></p>', '/');
    expect(html).toBe('<p><a href="/docs/faq" target="_blank" rel="noopener noreferrer">faq</a> <a href="#whats-new">oct</a></p>');
  });
});


describe('search', () => {
  const searchable = [
    note('a', '2026-01-01', { html: '<li>Added a <code>dask</code> runner</li>' }),
    note('b', '2026-02-01', { highlights: [{ title: 'Faster image viewer', description: 'Sync zoom', audience: 'admins' }] }),
  ];
  const slugs = (query, ns = searchable) => searchNotes(ns, query).map(n => n.slug);

  test('matches every word, in any field', () => {
    expect(searchNotes(searchable, '')).toBe(searchable);
    expect(slugs('DASK runner')).toEqual(['a']);
    expect(slugs('zoom admins')).toEqual(['b']);
    expect(slugs('zoom dask')).toEqual([]);
    expect(slugs('About')).toEqual(['a', 'b']);
  });

  const html = [
    '<h2>Web app</h2>',
    '<h3>Comparing images</h3>',
    '<ul>\n<li>Wipe between the sides</li>\n<li>Pixel values, as for videos</li>\n</ul>',
    '<h3>Logs</h3>',
    '<ul>\n<li>Search in logs</li>\n<li>Logs of image servers</li>\n</ul>',
    '<h2>Fixes</h2>',
    '<ul>\n<li>Videos play on Safari</li>\n<li>Plots &lt;b&gt;<ul>\n<li>Axis labels</li>\n<li>Video frame plots</li>\n</ul></li>\n</ul>',
  ].join('\n');
  const big = note('2026-10', '2026-10-01', {
    title: 'October 2026', version: '1.1.1',
    highlights: [
      { title: 'A new image viewer', description: 'Compare images', audience: 'users' },
      { title: 'Dark theme', description: 'Switch to `dark`', audience: 'users' },
      { title: 'Deploy safely', description: 'Roll back', audience: 'admins' },
    ],
    html,
  });
  const result = query => searchNotes([big], query)[0];
  const items = query => [...new DOMParser().parseFromString(result(query).html, 'text/html').querySelectorAll('h2, h3, li')]
    .map(el => `${el.nodeName}:${[...el.childNodes].filter(c => c.nodeName !== 'UL').map(c => c.textContent).join('').trim()}`);

  test('keeps only the matching highlights and bullets, with their headings', () => {
    expect(result('image').highlights.map(h => h.title)).toEqual(['A new image viewer']);
    // the bullets under "Comparing images" match through their heading
    expect(items('image')).toEqual([
      'H2:Web app', 'H3:Comparing images', 'LI:Wipe between the sides', 'LI:Pixel values, as for videos',
      'H3:Logs', 'LI:Logs of image servers',
    ]);
    expect(result('video').highlights).toEqual([]);
    expect(items('video')).toEqual([
      'H2:Web app', 'H3:Comparing images', 'LI:Pixel values, as for videos',
      'H2:Fixes', 'LI:Videos play on Safari', 'LI:Plots <b>', 'LI:Video frame plots',
    ]);
  });

  test('words can match the bullet and its context', () => {
    expect(items('fixes safari')).toEqual(['H2:Fixes', 'LI:Videos play on Safari']);
    expect(items('plots axis')).toEqual(['H2:Fixes', 'LI:Plots <b>', 'LI:Axis labels']);
    expect(result('plots axis').html).toContain('<li>Plots &lt;b&gt;<ul>\n<li>Axis labels</li>\n</ul></li>');
    expect(items('logs search')).toEqual(['H2:Web app', 'H3:Logs', 'LI:Search in logs']);
    expect(result('admins').highlights.map(h => h.title)).toEqual(['Deploy safely']);
    expect(result('admins').html).toBe('');
  });

  test('a query matching the note itself keeps all of it', () => {
    expect(result('october')).toBe(big);
    expect(result('1.1.1')).toBe(big);
    // and the note's words narrow down the others
    expect(items('october safari')).toEqual(['H2:Fixes', 'LI:Videos play on Safari']);
  });

  test('a note matching only by its description is kept, without its details', () => {
    expect(result('about')).toMatchObject({ highlights: [], html: '' });
    expect(result('nothing like this')).toBeUndefined();
  });
});


describe('the bundle', () => {
  // vite bundles website/release-notes/*.md (see webapp/releaseNotes.js)
  const notes_dir = path.join(import.meta.dirname, '../../../../website/release-notes');
  const sources = fs.readdirSync(notes_dir).filter(f => f.endsWith('.md') && !f.startsWith('_'));

  test('has every published note of website/release-notes/', () => {
    const published = sources.filter(f => !/^draft:\s*true/m.test(fs.readFileSync(path.join(notes_dir, f), 'utf-8')));
    expect(published.length).toBeGreaterThan(0);
    expect(bundle.notes.length).toBe(published.length);
  });

  test('uses valid icons and audiences', () => {
    const icons = new Set(Object.values(IconNames));
    for (const n of bundle.notes)
      for (const h of n.highlights) {
        expect([n.slug, h.title, icons.has(h.icon || 'star')]).toEqual([n.slug, h.title, true]);
        expect(['users', 'project-integration', 'admins', undefined]).toContain(h.audience);
      }
  });

  test('has the changes of every note apart, without raw HTML (it is escaped)', () => {
    expect(bundle.notes.filter(n => 'html' in n)).toEqual([]);
    expect(Object.keys(bundle_html).sort()).toEqual(bundle.notes.map(n => n.slug).sort());
    for (const [slug, html] of Object.entries(bundle_html))
      expect([slug, /<(script|iframe|style|img)\b|\son\w+=|javascript:/i.test(html)]).toEqual([slug, false]);
  });

  test('is sorted newest first', () => {
    const dates = bundle.notes.map(n => n.date);
    expect(dates).toEqual([...dates].sort().reverse());
  });
});


describe('the What\'s new popup', () => {
  // last month: finished, and recent enough to pop up
  const d = new Date();
  const lastMonth = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 0));
  const slug = lastMonth.toISOString().slice(0, 7);
  const recent = note(slug, lastMonth.toISOString().slice(0, 10), {
    title: 'Last month',
    highlights: [{ title: 'Flying cars', description: 'They fly.', audience: 'users', icon: 'airplane', link: '/docs/faq' }],
    html: '<h2>Web app</h2><ul><li>Added flying cars</li></ul>',
  });
  const signed_in = { is_logged: true, user_name: 'ada' };
  // users who came before: they saw an older period
  const returning = () => window.localStorage.setItem(LAST_SEEN_KEY, '2000-01');
  const renderApp = ({ user = signed_in } = {}) => renderWithProviders(
    <ReleaseNotesProvider load={() => Promise.resolve([recent])} popupDelay={0}>
      <WhatsNewButton />
    </ReleaseNotesProvider>,
    { siteConfig: { docs_root: '/' }, user }
  );
  beforeEach(() => { window.localStorage.clear(); window.history.pushState({}, '', '/'); });

  test('does not open on a first visit, and remembers what was already published', async () => {
    renderApp();
    await waitFor(() => expect(window.localStorage.getItem(LAST_SEEN_KEY)).toBe(slug));
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(screen.queryByText('Flying cars')).not.toBeInTheDocument();
    expect(screen.queryByTestId('whats-new-unread')).not.toBeInTheDocument();
  });

  test('does not open for signed-out visitors', async () => {
    returning();
    renderApp({ user: { is_logged: false } });
    expect(await screen.findByTestId('whats-new-unread')).toBeInTheDocument();
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(screen.queryByText('Flying cars')).not.toBeInTheDocument();
  });

  test.each(['/oauth/consent', '/device', '/login'])('does not open on %s', async pathname => {
    returning();
    window.history.pushState({}, '', `${pathname}?client_id=x`);
    renderApp();
    expect(await screen.findByTestId('whats-new-unread')).toBeInTheDocument();
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(screen.queryByText('Flying cars')).not.toBeInTheDocument();
  });

  test('opens once for new notes, then the button reopens them', async () => {
    returning();
    renderApp();
    expect(await screen.findByText('Flying cars')).toBeInTheDocument();
    expect(screen.getByTestId('whats-new-unread')).toBeInTheDocument();
    expect(screen.getByText('Learn more').closest('a')).toHaveAttribute('href', '/docs/faq');

    fireEvent.click(screen.getByText('Got it'));
    expect(window.localStorage.getItem(LAST_SEEN_KEY)).toBe(slug);
    await waitFor(() => expect(screen.queryByTestId('whats-new-unread')).not.toBeInTheDocument());

    fireEvent.click(screen.getByLabelText("What's new"));
    expect(await screen.findByPlaceholderText(/search the release notes/i)).toBeInTheDocument();
    expect(screen.getByText('Added flying cars')).toBeInTheDocument();
  });

  test('the panel search shows only the matching highlights and changes', async () => {
    window.localStorage.setItem(LAST_SEEN_KEY, slug);
    const boats = { ...recent, html: '<h2>Web app</h2><ul><li>Added flying cars</li><li>Added boats</li></ul><h2>Fixes</h2><ul><li>Cars park</li></ul>' };
    renderWithProviders(
      <ReleaseNotesProvider load={() => Promise.resolve([boats])} popupDelay={0}>
        <WhatsNewButton />
      </ReleaseNotesProvider>,
      { siteConfig: { docs_root: '/' }, user: signed_in }
    );
    await new Promise(resolve => setTimeout(resolve, 20));
    fireEvent.click(screen.getByLabelText("What's new"));
    fireEvent.change(await screen.findByPlaceholderText(/search the release notes/i), { target: { value: 'boat' } });
    expect(screen.getByText('Added boats')).toBeInTheDocument();
    expect(screen.queryByText('Added flying cars')).not.toBeInTheDocument();
    expect(screen.queryByText('Flying cars')).not.toBeInTheDocument();
    expect(screen.queryByText('Fixes')).not.toBeInTheDocument();
  });

  test('does not open when the popup is turned off (in development)', async () => {
    returning();
    renderWithProviders(
      <ReleaseNotesProvider load={() => Promise.resolve([recent])} popupDelay={0} autoPopup={false}>
        <WhatsNewButton />
      </ReleaseNotesProvider>,
      { siteConfig: { docs_root: '/' }, user: signed_in }
    );
    expect(await screen.findByTestId('whats-new-unread')).toBeInTheDocument();
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(screen.queryByText('Flying cars')).not.toBeInTheDocument();
  });

  test('does not open for notes already seen', async () => {
    window.localStorage.setItem(LAST_SEEN_KEY, slug);
    renderApp();
    // let the notes load
    await waitFor(() => expect(screen.getByLabelText("What's new")).toBeInTheDocument());
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(screen.queryByText('Flying cars')).not.toBeInTheDocument();
    expect(screen.queryByTestId('whats-new-unread')).not.toBeInTheDocument();
  });

  test('the panel loads the notes\' changes when it opens', async () => {
    window.localStorage.setItem(LAST_SEEN_KEY, '2999-01');
    // a note with sections
    const latest = bundle.notes.find(note => bundle_html[note.slug].includes('<h2'));
    const section = new DOMParser().parseFromString(bundle_html[latest.slug], 'text/html').querySelector('h2').textContent;
    renderWithProviders(
      <ReleaseNotesProvider load={() => Promise.resolve([latest])} popupDelay={0}>
        <WhatsNewButton />
      </ReleaseNotesProvider>,
      { siteConfig: { docs_root: '/' }, user: signed_in }
    );
    await new Promise(resolve => setTimeout(resolve, 20));
    fireEvent.click(screen.getByLabelText("What's new"));
    expect(await screen.findByRole('heading', { name: section })).toBeInTheDocument();
  });

  test('opens on any page, and navigating afterwards does not reopen it', async () => {
    returning();
    window.history.pushState({}, '', '/some/project/commit/abc');
    const { rerender } = renderApp();
    expect(await screen.findByText('Flying cars')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Got it'));
    await waitFor(() => expect(screen.queryByText('Flying cars')).not.toBeInTheDocument());
    window.history.pushState({}, '', '/other/project');
    rerender(
      <ReleaseNotesProvider load={() => Promise.resolve([recent])} popupDelay={0}>
        <WhatsNewButton />
      </ReleaseNotesProvider>
    );
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(screen.queryByText('Flying cars')).not.toBeInTheDocument();
  });

  test('does not pop up the current period, but shows it in the panel as in progress', async () => {
    const current = note(new Date().toISOString().slice(0, 7), new Date().toISOString().slice(0, 10), {
      highlights: [{ title: 'Hover boards', description: 'Soon.', audience: 'users', icon: 'airplane' }],
    });
    renderWithProviders(
      <ReleaseNotesProvider load={() => Promise.resolve([current])} popupDelay={0}>
        <WhatsNewButton />
      </ReleaseNotesProvider>,
      { siteConfig: { docs_root: '/' }, user: signed_in }
    );
    await new Promise(resolve => setTimeout(resolve, 20));
    expect(screen.queryByText('Hover boards')).not.toBeInTheDocument();
    expect(screen.queryByTestId('whats-new-unread')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("What's new"));
    expect(await screen.findByText('Hover boards')).toBeInTheDocument();
    expect(screen.getByText('In progress')).toBeInTheDocument();
    // seeing the preview doesn't count as seeing the period
    expect(window.localStorage.getItem(LAST_SEEN_KEY)).toBe(null);
  });
});
