/**
 * Tests comparing a run's logs with its references' (RunLogs.jsx, LogDiff.jsx, logText.js).
 * Run with: cd webapp && npm test -- comparedLogs
 */
import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import { setupIntersectionMocking, resetIntersectionMocking } from 'react-intersection-observer/test-utils';

import { renderWithProviders } from '../../../test-utils';
import { SidesContext } from '../../../comparison/useComparison';
import { shown_sides } from '../../../comparison/sides';
import { side_color } from '../../../design/sideColors';
import { RunLogs } from '../RunLogs';
import { hideTimestamps, plainLog } from '../logText';

vi.mock('../../MonacoEditor', () => ({
  preloadMonaco: () => {},
  MonacoDiffEditor: ({ original, value }) => <pre data-testid="diff">{original} ➡️ {value}</pre>,
}));


const run = (id, extra = {}) => ({
  id, output_type: 'slam', platform: 'linux', configurations: ['base'], extra_parameters: {}, data: {}, metrics: {},
  is_failed: false, is_pending: false, is_running: false, output_dir_url: `/s/out/${id}`,
  test_input_database: '/db', test_input_path: 'a.mp4', test_input_metadata: {}, ...extra,
});
const develop = { id: 'develop', index: 0, label: 'develop', color: side_color(1) };
const other = (key, index, found) => ({ key, id: key, index, label: key, color: side_color(index + 1), find: () => found });
const sides_of = (reference = develop, together = []) => shown_sides({ new_side: { label: 'new', color: side_color(0) }, reference, together });

let files;
beforeEach(() => {
  setupIntersectionMocking(vi.fn);
  files = {
    '/s/out/7/log.txt': '10:00:01 start\n10:00:02 loss 0.5\n',
    '/s/out/8/log.txt': '11:30:00 start\n11:30:09 loss 0.7\n',
    '/s/out/9/log.txt': '12:00:00 start\n12:00:01 loss 0.5\n',
  };
  vi.stubGlobal('fetch', vi.fn(async url => {
    if (!(url in files)) return new Response('Not Found', { status: 404 });
    const bytes = new TextEncoder().encode(files[url]);
    return new Response(bytes, { status: 206, headers: { 'Content-Range': `bytes 0-${bytes.byteLength - 1}/${bytes.byteLength}` } });
  }));
});
afterEach(() => {
  resetIntersectionMocking();
  vi.unstubAllGlobals();
});

const page = ({ sides = sides_of(), output = run(7), output_ref = run(8) } = {}) => <SidesContext value={sides}>
  <RunLogs id={7} output={output} output_ref={output_ref} project="p" commit={{ id: 'abc' }} expanded onToggle={() => {}}/>
</SidesContext>;
const renderRun = props => renderWithProviders(page(props), { siteConfig: {} });
const whose = () => screen.getByRole('radiogroup', { name: 'Whose logs' });
const shown_log = () => screen.getByLabelText('Download').getAttribute('href');


describe("a run's logs next to its references'", () => {
  it("opens on the new run's, and asks for nothing of the reference's until people do", async () => {
    renderRun();
    expect(await screen.findByText(/loss 0\.5/)).toBeInTheDocument();
    expect(within(whose()).getByRole('radio', { name: 'new' })).toBeChecked();
    expect(shown_log()).toBe('/s/out/7/log.txt');
    expect(fetch.mock.calls.filter(([url]) => url.startsWith('/s/out/8'))).toEqual([]);

    fireEvent.click(within(whose()).getByRole('radio', { name: 'develop' }));
    expect(await screen.findByText(/loss 0\.7/)).toBeInTheDocument();
    expect(shown_log()).toBe('/s/out/8/log.txt');
  });

  it("shows the diff with the reference's, without the times; closing it goes back to the new run's", async () => {
    renderRun();
    fireEvent.click(screen.getByRole('button', { name: 'Diff with develop' }));
    expect(await screen.findByTestId('diff')).toHaveTextContent('‹time› start ‹time› loss 0.7 ➡️ ‹time› start ‹time› loss 0.5');
    fireEvent.click(screen.getByLabelText('Ignore timestamps'));
    expect(screen.getByTestId('diff')).toHaveTextContent('11:30:00 start');
    fireEvent.click(screen.getByRole('button', { name: 'Diff with develop' }));
    expect(screen.queryByTestId('diff')).toBeNull();
    expect(shown_log()).toBe('/s/out/7/log.txt');
  });

  it('says when only the times differ, and when a log is missing', async () => {
    files['/s/out/8/log.txt'] = files['/s/out/9/log.txt'];
    const { unmount } = renderRun();
    fireEvent.click(screen.getByRole('button', { name: 'Diff with develop' }));
    expect(await screen.findByText('Same log, except the times')).toBeInTheDocument();
    expect(screen.queryByTestId('diff')).toBeNull();
    unmount();

    delete files['/s/out/8/log.txt'];
    renderRun();
    fireEvent.click(screen.getByRole('button', { name: 'Diff with develop' }));
    expect(await screen.findByText("No log.txt in develop's run")).toBeInTheDocument();
  });

  it('has every reference shown: those without a run are listed, disabled', async () => {
    const together = [other('v2', 1, { output: run(9, { is_failed: true }), mismatch: { configurations: ['x'] } }), other('v1', 2, { output: undefined, mismatch: null })];
    renderRun({ sides: sides_of(develop, together) });
    expect(within(whose()).getAllByRole('radio').map(radio => radio.textContent)).toEqual(['new', 'develop', 'v2', 'v1']);
    expect(within(whose()).getByRole('radio', { name: 'v1' })).toBeDisabled();
    fireEvent.click(within(whose()).getByRole('radio', { name: 'v2' }));
    await waitFor(() => expect(shown_log()).toBe('/s/out/9/log.txt'));
    expect(screen.getByText('≠ config')).toBeInTheDocument();
    // the diff is with the reference picked
    fireEvent.click(screen.getByRole('button', { name: 'Diff with v2' }));
    expect(await screen.findByText('Same log, except the times')).toBeInTheDocument();
    // new: out of the diff
    fireEvent.click(within(whose()).getByRole('radio', { name: 'new' }));
    expect(screen.queryByTestId('log-diff')).toBeNull();
  });

  it('follows the reference compared when the one picked goes away (r)', async () => {
    const { rerender } = renderRun();
    fireEvent.click(within(whose()).getByRole('radio', { name: 'develop' }));
    rerender(page({ sides: sides_of({ ...develop, id: 'v2', label: 'v2' }), output_ref: run(9) }));
    expect(within(whose()).getByRole('radio', { name: 'v2' })).toBeChecked();
    await waitFor(() => expect(shown_log()).toBe('/s/out/9/log.txt'));
  });

  it('has no diff without a run to compare, or with itself', () => {
    const { rerender } = renderRun({ output_ref: null });
    expect(within(whose()).getByRole('radio', { name: 'develop' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: /^Diff with/ })).toBeNull();
    rerender(page({ output_ref: run(7) }));
    expect(screen.queryByRole('button', { name: /^Diff with/ })).toBeNull();
  });
});


describe('logs as text', () => {
  it('are what a terminal shows', () => {
    expect(plainLog('\u001b[31mred\u001b[0m\n 1%\r 50%\r100%\nend')).toBe('red\n100%\nend');
  });

  it('hide dates with a time and times of day', () => {
    for (const time of ['2026-10-10T10:00:00.123Z', '2026-10-10 10:00:00,123', '2026-10-10 10:00:00+02:00', '2026/10/10 10:00', '10:00:00', '10:00:00.5', 'Sat Oct 10 10:00:00 2026', 'Oct 10 10:00:00'])
      expect([time, hideTimestamps(`[${time}] INFO start`)]).toEqual([time, '[‹time›] INFO start']);
  });

  it('keep what may be a real difference: dates alone, durations, versions, ratios', () => {
    for (const text of ['scenes/2026-10-10/a.png', 'took 12.5 ms', 'took 3min 2s', 'v1.10.2', 'ratio 16:09', 'aa:10:00:00:0f:22', '2026-10-10 12 files'])
      expect(hideTimestamps(text)).toBe(text);
  });
});
