/**
 * Tests for the tuning form.
 * Run with: cd webapp && npm test -- tuning
 */
import { screen, fireEvent, waitFor, act, within } from '@testing-library/react';

import { TuningForm, branch_matches, suggest_label, unused_label } from '../forms';
import { renderWithProviders } from '../../../test-utils';
import { usePrefsStore } from '../../../stores/prefs';
import { userQuery } from '../../../api/queries';
import { toaster } from '../../../toaster';

vi.mock('../../MonacoEditor', () => ({
  default: ({ value, onChange, name }) => <textarea data-testid={name} value={value} onChange={e => onChange(e.target.value)}/>,
}));

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));

describe('tuning form helpers', () => {
  it('matches branches with globs and the subproject', () => {
    expect(branch_matches('develop', ['develop', '*/*{subproject.name}*'], 'isp/denoise')).toBe(true);
    expect(branch_matches('alice/denoise-v2', ['develop', '*/*{subproject.name}*'], 'isp/denoise')).toBe(true);
    expect(branch_matches('alice/demosaic', ['develop', '*/*{subproject.name}*'], 'isp/denoise')).toBe(false);
    expect(branch_matches('denoise', ['*/*{subproject.name}*'], 'isp/denoise')).toBe(false);
    expect(branch_matches('release/isp/denoise', ['release/{subproject}'], 'isp/denoise')).toBe(true);
    // regex characters are literals
    expect(branch_matches('v1x2', ['v1.2'])).toBe(false);
    expect(branch_matches('v1.2', ['v?.?'])).toBe(true);
  });
});


const config = { runners: { lsf: { user: 'runner' } }, inputs: {} };
const metrics = { default_metric: 'loss', main_metrics: ['loss'], available_metrics: { loss: { target: 1 } } };
const commit = { id: 'abcdef12', branch: 'master' };

describe('TuningForm', () => {
  afterEach(() => vi.restoreAllMocks());

  it('lets people send a batch to an agent where the server runs batches too', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly', parameter_search: '{"a": [1, 2]}', values_mode: 'text' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/agents?'))
        return json({ enabled: true, exclusive: false, agents: [{ name: 'korea', online: true }, { name: 'india', online: false }], requests: [] });
      if (url.startsWith('/api/v1/tests/group?'))
        return json(url.includes('run_on=') ? { tests: [], unlisted: true } : { tests: [{ input_path: 'a.jpg', configurations: [] }] });
      return json({});
    });
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{ usr: 'usr.yaml' }}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    const select = await screen.findByLabelText('Run on');
    expect([...select.options].map(option => option.textContent)).toEqual(["QA-Board's runner", 'Any agent of the project', 'Agent korea', 'Agent india (not running)']);
    // by default the server runs it: nothing is sent about who
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/tests/group?project=proj&name=nightly&commit=abcdef12');
    fireEvent.change(select, { target: { value: 'agent:korea' } });
    expect(usePrefsStore.getState().tuning.proj.run_on).toBe('agent:korea');
    await waitFor(() => expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/tests/group?project=proj&name=nightly&commit=abcdef12&run_on=agent%3Akorea'));
    await waitFor(() => expect(fetch.mock.calls.some(([url, init]) => url.startsWith('/api/v1/commit/abcdef12/batch/check') && JSON.parse(init.body).run_on === 'agent:korea')).toBe(true));
  });

  it("doesn't bring up artifacts, or the reference, when nothing is wrong with them", async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.raw' }] })
      : json({ errors: [], warnings: [] }));
    const { container } = renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url.startsWith('/api/v1/commit/abcdef12/batch/check'))).toBe(true));
    expect(await screen.findByRole('button', { name: 'Start 1 run' })).toBeInTheDocument();
    expect(container).not.toHaveTextContent(/artifact|reference/i);
    expect(fetch.mock.calls.some(([url]) => url.includes('/artifacts/'))).toBe(false);
  });

  it('remembers the form, counts runs and starts experiments', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly', parameter_search: '{"a": [1, 2]}', values_mode: 'text' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.jpg', configurations: ['base'] }, { input_path: 'b.jpg', configurations: ['base'] }] })
      : json({}));
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{ usr: 'usr.yaml' }}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    expect(screen.getByDisplayValue('exp')).toBeInTheDocument();
    expect(await screen.findByText(/^4 runs$/)).toBeInTheDocument();
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/tests/group?project=proj&name=nightly&commit=abcdef12');

    fireEvent.change(screen.getByPlaceholderText('my-tuning-experiment'), { target: { value: 'my exp' } });
    expect(usePrefsStore.getState().tuning.proj.experiment_name).toBe('my-exp');
    fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"a": [1, 2, 3]}' } });
    expect(await screen.findByText(/^6 runs$/)).toBeInTheDocument();

    fireEvent.click(screen.getByText('Start 6 runs'));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj')).toBe(true));
    // the toast says when the experiment started (the toaster is mocked in setupTests.js)
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Started my-exp' }), 'tuning-my-exp'));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj');
    expect(JSON.parse(init.body)).toMatchObject({
      batch_label: 'my-exp',
      selected_group: 'nightly',
      user: 'alice',
      overwrite: true,
      tuning_search: { search_type: 'grid', parameter_search: { a: [1, 2, 3] } },
    });
  });

  it('runs the batches of an earlier batch as they ran, until users drop them', async () => {
    const files = [{ path: 'batches.night.yaml', content: 'nightly: {inputs: [a.jpg]}\n' }];
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'night-again', selected_group: 'nightly', batches_snapshot: { from: 'night', files, names: ['nightly'] } });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.jpg', configurations: [] }] })
      : json({}));
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    expect(screen.getByText('The batches as they ran in night')).toBeInTheDocument();
    // the tests are listed from them too
    await waitFor(() => expect(JSON.parse(fetch.mock.calls.find(([url]) => url.startsWith('/api/v1/tests/group?'))[1].body).batches_files).toEqual(files));
    fireEvent.click(await screen.findByText('Start 1 run'));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj')).toBe(true));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj');
    expect(JSON.parse(init.body).batches_files).toEqual(files);
    fireEvent.click(screen.getByText('Use the batches as defined now'));
    expect(usePrefsStore.getState().tuning.proj.batches_snapshot).toBeNull();
    expect(screen.queryByText('The batches as they ran in night')).toBeNull();
  });

  it('asks for an email when the batch ends, if the server can send them', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.jpg', configurations: ['base'] }] })
      : url.startsWith('/api/v1/commit/abcdef12/batch?') ? json({ notification: { channel: 'email', recipient: 'alice@example.com' } }) : json({}));
    const { unmount } = renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    // emails are not configured
    expect(screen.queryByTestId('tuning-email-note')).not.toBeInTheDocument();
    unmount();

    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: { email_notifications: true } },
    );
    expect(screen.getByTestId('tuning-email-note')).toHaveTextContent('QA-Board will email you when the last run ends.');
    fireEvent.click(await screen.findByText('Start 1 run'));
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: 'Started exp. QA-Board will email alice@example.com when it ends.' }), 'tuning-exp'));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj');
    expect(JSON.parse(init.body).notify).toBe('email');
  });

  it('runs as the logged-in user, even when they are known after the form showed', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    const local_config = { project: { reference_branch: 'main' }, runners: { local: {} }, inputs: {} };
    const { queryClient } = renderWithProviders(
      <TuningForm project="proj" config={local_config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: false, user_name: null }, siteConfig: {} },
    );
    expect(screen.getByText('Sign in first')).toBeInTheDocument();
    act(() => queryClient.setQueryData(userQuery.queryKey, { is_logged: true, user_name: 'arjun' }));
    await waitFor(() => expect(screen.queryByText('Sign in first')).not.toBeInTheDocument());
    expect(screen.getByText(/Choose the tests to run/)).toBeInTheDocument();
  });

  it('says why the batch has no tests, with the name sent encoded', async () => {
    usePrefsStore.getState().updateTuning('kitefin/detector', { selected_group: 'nightly+fs' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({
      tests: [],
      definitions: [],
      warnings: ['Not in this commit\'s artifacts (/mnt/a): qa/tests/x.yaml. Run `qa save-artifacts` on this commit.'],
    }));
    renderWithProviders(
      <TuningForm project="kitefin/detector" config={config} metrics={metrics} commit={{ id: 'abc123' }} available_tests_files={{ gr: 'extra-batches', usr: 'arjun' }}/>,
      { user: { is_logged: true, user_name: 'arjun' }, siteConfig: {} },
    );
    expect(await screen.findByText('Why the batch has no tests')).toBeInTheDocument();
    expect(screen.getByText('qa save-artifacts').tagName).toBe('CODE');
    const [url, init] = fetch.mock.calls.find(([url]) => url.startsWith('/api/v1/tests/group?'));
    expect(url).toBe('/api/v1/tests/group?project=kitefin%2Fdetector&name=nightly%2Bfs&commit=abc123');
    expect(JSON.parse(init.body)).toEqual({ groups: ['extra-batches', 'arjun'] });
  });

  it("doesn't count or start the previous selection's runs while the new one's tests load", async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly', parameter_search: '{"a": [1, 2]}', values_mode: 'text' });
    let answer_smoke;
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/tests/group?') && url.includes('name=smoke'))
        return new Promise(resolve => { answer_smoke = resolve; });
      return url.startsWith('/api/v1/tests/group?')
        ? json({ tests: [{ input_path: 'a.jpg', configurations: ['base'] }, { input_path: 'b.jpg', configurations: ['base'] }] })
        : json({});
    });
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    expect(await screen.findByText('Start 4 runs')).toBeEnabled();

    act(() => usePrefsStore.getState().updateTuning('proj', { selected_group: 'smoke' }));
    // at once, not only when we ask for its tests, once people stop choosing
    expect(answer_smoke).toBe(undefined);
    expect(screen.getByText('Counting the runs…')).toBeInTheDocument();
    expect(screen.getByText('Counting the tests…')).toBeInTheDocument();
    expect(screen.getByTestId('tuning-start')).toHaveTextContent('Start runs');
    expect(screen.getByTestId('tuning-start')).toBeDisabled();

    await waitFor(() => expect(answer_smoke).toBeDefined());
    expect(screen.getByTestId('tuning-start')).toBeDisabled();
    await act(async () => answer_smoke(new Response(JSON.stringify({ tests: [{ input_path: 'a.jpg', configurations: ['base'] }] }), { headers: { 'Content-Type': 'application/json' } })));
    expect(await screen.findByText('Start 2 runs')).toBeEnabled();
  });

  it("lets users start batches whose tests the server can't list without running the project's code", async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly', parameter_search: '{"a": [1, 2]}', values_mode: 'text' });
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [], unlisted: true, definitions: [], warnings: ['This project lists its inputs with its own `iter_inputs`'] })
      : json({}));
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    expect(await screen.findByText('Check the batch files')).toBeInTheDocument();
    expect(screen.queryByText('Why the batch has no tests')).toBeNull();
    expect(screen.queryByText(/The batch has no tests/)).toBeNull();
    expect(screen.getByTestId('tuning-start')).toBeEnabled();
    fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"a": [1, ' } });
    await waitFor(() => expect(screen.getByTestId('tuning-start')).toBeDisabled());
  });

  it('runs code that returns the values to try: its result, its errors, and its result in the table', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly', values_mode: 'text' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.jpg', configurations: ['base'] }] })
      : json({}));
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    // the example is kept as written (it used to be converted like pasted registers)
    fireEvent.click(screen.getByText('A function'));
    const editor = screen.getByTestId('editor-tuning-set');
    expect(editor.value).toContain('linspace(0, 1, 5)');
    expect(await screen.findByTestId('tuning-code-result')).toHaveTextContent('The code returns 30 combinations.');
    expect(screen.getByTestId('tuning-code-preview')).toHaveTextContent('"my_block.strength": [0, 0.25, 0.5, 0.75, 1]');
    expect(await screen.findByText('Start 30 runs')).toBeInTheDocument();

    // a list of parameter sets
    fireEvent.change(editor, { target: { value: 'return range(1, 4).map(i => ({low: i, high: [i * 10, i * 20]}))' } });
    expect(await screen.findByTestId('tuning-code-result')).toHaveTextContent('The code returns 3 parameter sets, 6 combinations.');

    // an error: where, and why Start can't
    fireEvent.change(editor, { target: { value: 'const a = 1\nreturn {x: [a, missing]}' } });
    expect(await screen.findByTestId('tuning-code-error')).toHaveTextContent('Line 2: ReferenceError: missing is not defined');
    expect(screen.getByTestId('tuning-start')).toBeDisabled();
    expect(screen.getByText(/Fix the values to try first: ReferenceError/)).toBeInTheDocument();

    // what it returns, sent as the parameters, with the code to start from this batch again
    const code = 'return {threshold: linspace(0.1, 0.2, 3)}';
    fireEvent.change(editor, { target: { value: code } });
    fireEvent.click(await screen.findByText('Start 3 runs'));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj')).toBe(true));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj');
    expect(JSON.parse(init.body)).toMatchObject({ parameter_search_text: code, tuning_search: { parameter_search: { threshold: [0.1, 0.15, 0.2] } } });

    // its result in the table, and back
    fireEvent.click(screen.getByText('Edit the result in the table'));
    expect(usePrefsStore.getState().tuning.proj.parameter_search).toBe('{\n  "threshold": [0.1, 0.15, 0.2]\n}');
    expect(screen.getByTestId('parameters-table')).toBeInTheDocument();
    const toast = toaster.show.mock.calls.find(([, key]) => key === 'tuning-code-to-table')[0];
    act(() => toast.action.onClick());
    expect(usePrefsStore.getState().tuning.proj.parameter_search).toBe(code);
  });

  it('links to the docs of the site', () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    renderWithProviders(<TuningForm project="proj" config={{ inputs: {} }} metrics={metrics} commit={commit} available_tests_files={{}}/>, { siteConfig: { docs_root: '/qa/' } });
    expect(screen.getByText('Choose where runs execute').closest('a')).toHaveAttribute('href', '/qa/docs/runners');
  });

  it('lists the batches to choose from, and runs several together', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp' });
    const batches = [
      { name: 'smoke', kind: 'batch', files: ['qa/batches.yaml'], sources: ['commit'], inputs: 2 },
      { name: 'mine', kind: 'batch', files: ['alice.yml'], sources: ['qaboard'], inputs: 1 },
      { name: 'nightly', kind: 'alias', batches: ['night-1', 'night-2'] },
    ];
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/tests/batches?')) return json({ batches, files: [], warnings: [] });
      if (url.startsWith('/api/v1/tests/group?')) {
        const names = new URL(url, 'http://qa').searchParams;
        const n = [...names.getAll('name'), ...names.getAll('name[]')].length;
        return json({ tests: Array.from({ length: n }, (_, i) => ({ input_path: `${i}.jpg`, configurations: ['base'] })) });
      }
      return json({});
    });
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{ gr: 'extra-batches', usr: 'alice' }}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    // the field lists them when people look for a batch: grouped by who can change them, with what they hold
    const search = screen.getByLabelText('Find a batch, or type a name');
    fireEvent.focus(search);
    const smoke = await screen.findByTestId('batch-smoke');
    expect(smoke).toHaveTextContent('2 inputs');
    expect(screen.getByTestId('batch-nightly')).toHaveTextContent('2 batches');
    expect(screen.getByText('Yours')).toBeInTheDocument();
    expect(screen.getByText('From the code')).toBeInTheDocument();
    expect(fetch.mock.calls.find(([url]) => url.startsWith('/api/v1/tests/batches?'))[0]).toBe('/api/v1/tests/batches?project=proj&commit=abcdef12');

    fireEvent.click(smoke);
    expect(usePrefsStore.getState().tuning.proj.selected_group).toBe('smoke');
    expect(await screen.findByText('1 test')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('batch-nightly'));
    expect(usePrefsStore.getState().tuning.proj.selected_group).toBe('smoke, nightly');
    expect(await screen.findByText('2 tests')).toBeInTheDocument();
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/tests/group?project=proj&name%5B%5D=smoke&name%5B%5D=nightly&commit=abcdef12');

    // a pattern, or a name the list doesn't have
    fireEvent.change(search, { target: { value: 'night-*' } });
    expect(screen.getByTestId('batch-use-typed')).toHaveTextContent('0 batches match');
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(usePrefsStore.getState().tuning.proj.selected_group).toBe('smoke, nightly, night-*');
    expect(screen.getByTestId('batch-chip-night-*')).toBeInTheDocument();

    fireEvent.click(await screen.findByText('Start 3 runs'));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj')).toBe(true));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj');
    // several batches: a list, like `qa batch a b`
    expect(JSON.parse(init.body)).toMatchObject({ selected_group: ['smoke', 'nightly', 'night-*'] });
  });

  describe('what asking the project costs', () => {
    // Asking what a batch runs, and the parameters it describes, runs the project's own code: minutes on real projects
    const params_calls = fetch => fetch.mock.calls.filter(([url]) => url.startsWith('/api/v1/tests/params?'));
    const params_bodies = fetch => params_calls(fetch).map(([, init]) => JSON.parse(init.body));
    afterEach(() => {
      vi.useRealTimers();
      vi.restoreAllMocks();
    });

    it('counts every value on every test, also of parameters only some tests have', async () => {
      usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'night_tests', parameter_search: '{"sigma": [10, 30]}' });
      vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
        ? json({ tests: [{ input_path: 'a.jpg', configurations: ['day'] }, { input_path: 'a.jpg', configurations: ['night'] }] })
        : json({ version: 1, available: true, warnings: [], configurations: [
          { configs: ['day'], tests: 1, params: [{ key: 'gain', type: 'Real', value: 1 }] },
          { configs: ['night'], tests: 1, params: [{ key: 'gain', type: 'Real', value: 1 }, { key: 'sigma', type: 'Real', value: 20 }] },
        ] }));
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      expect(await screen.findByTestId('parameters-partial', {}, { timeout: 3000 })).toHaveTextContent('Only in 1 test of 2 (night)');
      expect(screen.getByText('Start 4 runs')).toBeInTheDocument();
    });

    it('asks the project for its parameters once people stop choosing batches', async () => {
      usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp' });
      vi.useFakeTimers();
      const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
        ? json({ tests: [{ input_path: 'a.jpg', configurations: [] }] })
        : json({ version: 1, available: true, warnings: [], configurations: [] }));
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      // typing a name, each keystroke choosing the name as it reads so far
      const name = 'night_tests';
      for (let i = 1; i <= name.length; i++)
        await act(async () => usePrefsStore.getState().updateTuning('proj', { selected_group: name.slice(0, i) }));
      expect(params_calls(fetch)).toEqual([]);
      await act(async () => vi.advanceTimersByTime(500));
      expect(params_calls(fetch)).toHaveLength(1);
      expect(params_calls(fetch)[0][0]).toBe('/api/v1/tests/params?project=proj&name=night_tests&commit=abcdef12');
    });

    it('asks the project once more when a structural parameter changes, and not again', async () => {
      // what the project describes: another version of a block, then another block becomes structural. The second
      // answer implies changes the first one didn't, so following answers would ask for each other, forever.
      const answer = (changes = {}) => ({
        version: 1, available: true, warnings: [],
        configurations: [{ configs: ['base.yaml'], tests: 2, params: [
          { key: 'denoise.__Version__', type: 'Categorical', value: changes['denoise.__Version__'] ?? '1.1.0', categories: ['1.1.0', '1.2.0'], structural: true },
          ...(changes['denoise.__Version__'] && !changes['chroma.sigma'] ? [{ key: 'chroma.sigma', type: 'Real', value: 20, structural: true }] : []),
        ] }],
      });
      usePrefsStore.getState().updateTuning('proj', {
        experiment_name: 'exp', selected_group: 'nightly', values_mode: 'text',
        parameter_search: '{"denoise.strength": [0.2, 0.4]}',
      });
      const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
        if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }, { input_path: 'b.jpg', configurations: [] }] });
        if (url.startsWith('/api/v1/tests/params?')) return json(answer(JSON.parse(init.body).changes));
        return json({ errors: [], warnings: [] });
      });
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      // nothing structural to tell it yet
      await waitFor(() => expect(params_calls(fetch)).toHaveLength(1));
      expect(params_bodies(fetch)[0].changes).toEqual({});

      // the person gives the block's version: the project describes its parameters again, once
      fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"denoise.__Version__": ["1.2.0"], "chroma.sigma": [20]}' } });
      await waitFor(() => expect(params_calls(fetch)).toHaveLength(2));
      expect(params_bodies(fetch)[1].changes).toEqual({ 'denoise.__Version__': '1.2.0' });
      // that answer makes another block structural: asking for it would have the two answers ask for each other
      await act(async () => new Promise(resolve => setTimeout(resolve, 300)));
      expect(params_calls(fetch)).toHaveLength(2);
    });

    it('counts the parameters the project describes, as numbers', async () => {
      // one parameter is "1 parameter": a pre-formatted count ('1', with its thousands separator) never reads as one
      const answer = (count, cached, computed_at) => ({
        version: 1, available: true, warnings: [], cached, computed_at,
        configurations: [{ configs: ['base.yaml'], tests: 1, params:
          Array.from({ length: count }, (_, index) => ({ key: `p${index}`, type: 'Real', value: 1 })) }],
      });
      usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
      const fresh = new Date().toISOString();
      vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
        if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }] });
        if (url.startsWith('/api/v1/tests/params?')) return json(answer(url.includes('name=day') ? 1234 : 1, true, fresh));
        return json({ errors: [], warnings: [] });
      });
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      const status = await screen.findByTestId('tuning-params-status');
      await waitFor(() => expect(status).toHaveTextContent('1 parameter'));
      expect(status).not.toHaveTextContent('1 parameters');
      // a big project still gets its thousands separator
      await act(async () => usePrefsStore.getState().updateTuning('proj', { selected_group: 'day' }));
      await waitFor(() => expect(screen.getByTestId('tuning-params-status')).toHaveTextContent('1,234 parameters'));
    });

    const described_by = params => vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
      if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }] });
      if (url.startsWith('/api/v1/tests/params?')) return params(url, init);
      return json({ errors: [], warnings: [] });
    });
    const render_form = () => renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    const one_param = { version: 1, available: true, warnings: [], configurations: [
      { configs: [{ retry: 3 }, 'configs/base.yaml'], tests: 2, params: [{ key: 'denoise.strength', type: 'Real', value: 1 }] }] };

    it.each([
      ['described 3 hours ago', -3 * 3600],
      // "described 0 seconds ago" says nothing, and a server's clock may be ahead of this browser's
      ['just described', -5],
      ['just described', 3 * 3600],
    ])('tells what the parameters are for on a click: %s (%i s)', async (when, seconds) => {
      usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
      described_by(() => json({ ...one_param, cached: true, computed_at: new Date(Date.now() + seconds * 1000).toISOString() }));
      render_form();
      fireEvent.click(await screen.findByTestId('tuning-params-count'));
      expect(await screen.findByText(text => text.includes(when))).toBeInTheDocument();
      const configuration = screen.getByTestId('tuning-params-configuration');
      expect(configuration).toHaveTextContent('2 tests');
      expect(configuration).toHaveTextContent('configs/base.yaml');
      expect(configuration).toHaveTextContent('retry = 3');
    });

    it('asks again while an agent reads the parameters, and says who', async () => {
      usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
      const waiting = pending => json({ version: 1, available: false, configurations: [], warnings: [], pending }, 202);
      const answers = [
        () => waiting({ by: 'agent', status: 'waiting', agent: null }),
        () => waiting({ by: 'agent', status: 'running', agent: 'korea' }),
      ];
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const fetch = described_by(() => (answers.shift() ?? (() => json(one_param)))());
      render_form();
      const status = await screen.findByTestId('tuning-params-status');
      await waitFor(() => expect(status).toHaveTextContent('Waiting for an agent of the project'));
      await act(async () => vi.advanceTimersByTime(2100));
      await waitFor(() => expect(screen.getByTestId('tuning-params-status')).toHaveTextContent('The agent korea is reading'));
      await act(async () => vi.advanceTimersByTime(3100));
      await waitFor(() => expect(screen.getByTestId('tuning-params-count')).toHaveTextContent('1 parameter'));
      // answered: not asked anymore
      await act(async () => vi.advanceTimersByTime(60 * 1000));
      expect(params_calls(fetch)).toHaveLength(3);
    });

    it("says why the server can't describe them", async () => {
      usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
      described_by(() => json({ version: 1, available: false, configurations: [], warnings: ["This server doesn't run projects' code"] }));
      render_form();
      await waitFor(() => expect(screen.getByTestId('tuning-params-status')).toHaveTextContent("This server doesn't run projects' code"));
    });

    it('describes the parameters again after a structural value the project fails on', async () => {
      const version = { key: 'denoise.__Version__', type: 'Categorical', value: '1.1.0', categories: ['1.1.0', '1.2.0'], structural: true };
      const answer = { version: 1, available: true, warnings: [], configurations: [{ configs: ['base.yaml'], tests: 1, params: [version] }] };
      usePrefsStore.getState().updateTuning('proj', {
        experiment_name: 'exp', selected_group: 'nightly', values_mode: 'text', parameter_search: '{"denoise.__Version__": ["1.2.0"]}',
      });
      let fails = true;
      const fetch = described_by((url, init) => fails && JSON.parse(init.body).changes['denoise.__Version__']
        ? json({ error: 'KeyError: 1.2.0' }, 400) : json(answer));
      render_form();
      const status = () => screen.getByTestId('tuning-params-status');
      await waitFor(() => expect(status()).toHaveTextContent('KeyError: 1.2.0'));
      expect(params_calls(fetch)).toHaveLength(2);

      // another value: from the answer we had, without asking the question that failed again
      fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"denoise.__Version__": ["1.1.0", "1.2.0"]}' } });
      await waitFor(() => expect(screen.getByTestId('tuning-params-count')).toHaveTextContent('1 parameter'));
      expect(params_calls(fetch)).toHaveLength(2);

      // the same values, once the project is fixed
      fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"denoise.__Version__": ["1.2.0"]}' } });
      await waitFor(() => expect(status()).toHaveTextContent('KeyError: 1.2.0'));
      fails = false;
      const asked = params_calls(fetch).length;
      fireEvent.click(within(status()).getByText('Try again'));
      await waitFor(() => expect(screen.getByTestId('tuning-params-count')).toHaveTextContent('1 parameter'));
      await act(async () => new Promise(resolve => setTimeout(resolve, 300)));
      expect(params_calls(fetch)).toHaveLength(asked + 1);
    });

    it("doesn't send the previous batch's structural changes to the next one", async () => {
      // nightly: giving a block's version makes another block structural (the loop the guard exists for).
      // smoke: that block isn't there, a different one is structural: its answer must be followed, once.
      const answer = (name, changes = {}) => name === 'smoke'
        ? { version: 1, available: true, warnings: [], configurations: [{ configs: ['smoke.yaml'], tests: 1, params: [
          { key: 'chroma.sigma', type: 'Real', value: 20, structural: true },
          { key: 'denoise.strength', type: 'Real', value: 0.3 },
        ] }] }
        : { version: 1, available: true, warnings: [], configurations: [{ configs: ['base.yaml'], tests: 2, params: [
          { key: 'denoise.__Version__', type: 'Categorical', value: '1.1.0', categories: ['1.1.0', '1.2.0'], structural: true },
          ...(changes['denoise.__Version__'] ? [{ key: 'chroma.sigma', type: 'Real', value: 20, structural: true }] : []),
        ] }] };
      usePrefsStore.getState().updateTuning('proj', {
        experiment_name: 'exp', selected_group: 'nightly', values_mode: 'text',
        parameter_search: '{"denoise.strength": [0.2, 0.4]}',
      });
      const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
        if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }] });
        if (url.startsWith('/api/v1/tests/params?')) {
          const name = new URL(url, 'http://qaboard').searchParams.get('name');
          return json(answer(name, JSON.parse(init.body).changes));
        }
        return json({ errors: [], warnings: [] });
      });
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      await waitFor(() => expect(params_calls(fetch)).toHaveLength(1));
      // the person gives the block's version: one more question, with the change
      fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"denoise.__Version__": ["1.2.0"], "chroma.sigma": [20]}' } });
      await waitFor(() => expect(params_calls(fetch)).toHaveLength(2));
      expect(params_bodies(fetch)[1].changes).toEqual({ 'denoise.__Version__': '1.2.0' });

      // another batch: it's asked without the previous batch's changes, its own structural block is followed
      await act(async () => usePrefsStore.getState().updateTuning('proj', { selected_group: 'smoke' }));
      await waitFor(() => expect(params_calls(fetch)).toHaveLength(4));
      expect(params_bodies(fetch)[2].changes).toEqual({});
      expect(params_bodies(fetch)[3].changes).toEqual({ 'chroma.sigma': 20 });
      // and that answer doesn't ask for anything more
      await act(async () => new Promise(resolve => setTimeout(resolve, 300)));
      expect(params_calls(fetch)).toHaveLength(4);
    });

    it('checks with the previous answer while a structural value is asked, and what code returns', async () => {
      const answer = { version: 1, available: true, warnings: [], configurations: [{ configs: ['base.yaml'], tests: 1, params: [
        { key: 'v', type: 'Categorical', value: '1.1', categories: ['1.1', '1.2'], structural: true }, { key: 'gain', type: 'Real', value: 1, max: 3 }] }] };
      usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly', values_mode: 'text', parameter_search: '{"gain": [99]}' });
      let finish;
      const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((url, init) => {
        if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }] });
        if (url.startsWith('/api/v1/tests/params?')) return JSON.parse(init.body).changes.v ? new Promise(resolve => { finish = () => resolve(json(answer)); }) : json(answer);
        return json({ errors: [], warnings: [] });
      });
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      await waitFor(() => expect(screen.getByTestId('tuning-start')).toBeDisabled());
      expect(await screen.findByText(/gain: 99 is above the maximum, 3/)).toBeInTheDocument();
      // 1.2 is the option "1.2"
      fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"v": [1.2], "gain": [99]}' } });
      await waitFor(() => expect(finish).toBeDefined());
      expect(params_bodies(fetch).at(-1).changes).toEqual({ v: '1.2' });
      expect(screen.getByTestId('tuning-params-status')).toHaveTextContent('Those below are from before v = 1.2');
      expect(screen.getByTestId('tuning-start')).toBeDisabled();
      await act(async () => finish());
      fireEvent.change(screen.getByTestId('editor-tuning-set'), { target: { value: '{"v": [1.2], "gain": [2]}' } });
      await waitFor(() => expect(screen.getByTestId('tuning-start')).toBeEnabled());
      fireEvent.click(screen.getByTestId('tuning-start'));
      await waitFor(() => expect(fetch.mock.calls.some(([url]) => url.includes('/batch?'))).toBe(true));
      const [, init] = fetch.mock.calls.find(([url]) => url.includes('/batch?'));
      expect(JSON.parse(init.body).tuning_search.parameter_search).toEqual({ v: ['1.2'], gain: [2] });
    });

    it("a failed answer for another batch leaves nothing of the previous batch's in the form", async () => {
      // nightly's answer has a structural parameter (following it asks the project again) and a range the value
      // outside of refuses. smoke's answer fails: nightly's catalog must not be shown for smoke — its structural
      // changes must not be sent to it (the server would run smoke's build for minutes for the wrong question),
      // nor its ranges refuse the start.
      const answer = {
        version: 1, available: true, warnings: [],
        configurations: [{ configs: ['base.yaml'], tests: 2, params: [
          { key: 'denoise.__Version__', type: 'Categorical', value: '1.1.0', categories: ['1.1.0', '1.2.0'], structural: true },
          { key: 'denoise.strength', type: 'Real', value: 0.3, min: 0, max: 1 },
        ] }],
      };
      usePrefsStore.getState().updateTuning('proj', {
        experiment_name: 'exp', selected_group: 'nightly', values_mode: 'text',
        parameter_search: '{"denoise.__Version__": ["1.2.0"], "denoise.strength": [5]}',
      });
      const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
        if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }] });
        if (url.startsWith('/api/v1/tests/params?')) {
          if (new URL(url, 'http://qaboard').searchParams.get('name') === 'smoke') return json({ error: 'the project could not describe its parameters' }, 500);
          return json(answer);
        }
        return json({ errors: [], warnings: [] });
      });
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      // nightly: the answer, then the one more question its structural parameter implies
      await waitFor(() => expect(params_calls(fetch)).toHaveLength(2));
      expect(params_bodies(fetch)[1].changes).toEqual({ 'denoise.__Version__': '1.2.0' });
      // and its ranges refuse the value outside of them
      expect(await screen.findByText(/Fix the values the project refuses/)).toBeInTheDocument();

      // another batch, whose answer fails: nothing of nightly's may leak into it
      await act(async () => usePrefsStore.getState().updateTuning('proj', { selected_group: 'smoke' }));
      await waitFor(() => expect(screen.getByTestId('tuning-params-status')).toHaveTextContent("Could not read the project's parameters"));
      await act(async () => new Promise(resolve => setTimeout(resolve, 300)));
      const smoke_calls = params_calls(fetch).filter(([url]) => url.includes('name=smoke'));
      // asked without nightly's changes, and the failure didn't answer it with nightly's catalog (no second request)
      expect(params_bodies(fetch).at(-1).changes).toEqual({});
      expect(smoke_calls).toHaveLength(1);
      // nightly's ranges don't refuse the start either: the form says names are free text
      expect(screen.queryByText(/Fix the values the project refuses/)).not.toBeInTheDocument();
    });

    it("keeps the previous batch's refusals from showing while the next one's answer is on its way", async () => {
      // nightly's answer refuses the value outside of its range. Switching to smoke, whose question the project's
      // code takes minutes to answer, keepPreviousData leaves nightly's answer in `data` while it waits: the form
      // must show it as loading, not refuse the start with nightly's ranges.
      const answer = {
        version: 1, available: true, warnings: [],
        configurations: [{ configs: ['base.yaml'], tests: 2, params: [
          { key: 'denoise.strength', type: 'Real', value: 0.3, min: 0, max: 1 },
        ] }],
      };
      usePrefsStore.getState().updateTuning('proj', {
        experiment_name: 'exp', selected_group: 'nightly', values_mode: 'text',
        parameter_search: '{"denoise.strength": [5]}',
      });
      vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
        if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }] });
        if (url.startsWith('/api/v1/tests/params?')) {
          if (new URL(url, 'http://qaboard').searchParams.get('name') === 'smoke') return new Promise(() => {});
          return json(answer);
        }
        return json({ errors: [], warnings: [] });
      });
      renderWithProviders(
        <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
        { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
      );
      expect(await screen.findByText(/Fix the values the project refuses/)).toBeInTheDocument();

      await act(async () => usePrefsStore.getState().updateTuning('proj', { selected_group: 'smoke' }));
      await waitFor(() => expect(screen.getByTestId('tuning-params-status')).toHaveTextContent("Reading the project's parameters"));
      // smoke's answer is pending: nightly's ranges don't block the start meanwhile (the hint may name another
      // reason while the batch's tests load, but the button must not stay disabled by the refused values of the
      // batch left behind)
      expect(screen.queryByText(/Fix the values the project refuses/)).not.toBeInTheDocument();
      await waitFor(() => expect(screen.getByTestId('tuning-start')).not.toBeDisabled());
    });
  });

  it('edits the values to try in a table, over the text', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.jpg', configurations: ['base'] }, { input_path: 'b.jpg', configurations: ['base'] }] })
      : json({}));
    const known = { ...commit, batches: { default: { outputs: { 1: { extra_parameters: { threshold: 1 } } } } } };
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={known} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    expect(await screen.findByText('2 runs')).toBeInTheDocument();
    expect(screen.getByTestId('parameters-summary')).toHaveTextContent('No tuning');

    fireEvent.click(screen.getByTestId('parameters-add-0'));
    const row = screen.getByTestId('parameters-row-0-0');
    // a row being written is not counted
    expect(row).toHaveTextContent('Not counted without a name');
    expect(usePrefsStore.getState().tuning.proj.parameter_search ?? '').toBe('');
    // names the commit's runs were tuned with are suggested
    expect(document.querySelector('datalist option[value="threshold"]')).not.toBeNull();
    fireEvent.change(within(row).getByLabelText('Parameter name'), { target: { value: 'threshold' } });
    const values = within(row).getByLabelText('Values to try for threshold');
    fireEvent.change(values, { target: { value: '0.1, 0.2, [1, 2], on' } });
    fireEvent.keyDown(values, { key: 'Enter' });
    expect(usePrefsStore.getState().tuning.proj.parameter_search).toBe('{\n  "threshold": [0.1, 0.2, [1, 2], "on"]\n}');
    expect(row).toHaveTextContent('4 values');
    expect(await screen.findByText('8 runs')).toBeInTheDocument();
    expect(screen.getByText('= 2 tests × 4 combinations')).toBeInTheDocument();
    expect(screen.getByText('Start 8 runs')).toBeInTheDocument();

    // evenly spaced values, between the lowest and highest it has
    fireEvent.click(within(row).getByLabelText('Evenly spaced values for threshold'));
    expect(await screen.findByTestId('parameters-range-preview')).toHaveTextContent('0.1, 0.125, 0.15, 0.175, 0.2');
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '0' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '1' } });
    expect(screen.getByTestId('parameters-range-preview')).toHaveTextContent('0, 0.25, 0.5, 0.75, 1');
    fireEvent.click(screen.getByText('Replace its values'));
    expect(usePrefsStore.getState().tuning.proj.parameter_search).toBe('{\n  "threshold": [0, 0.25, 0.5, 0.75, 1]\n}');

    // the text is one click away, and what it says shows in the table
    fireEvent.click(screen.getByText('Text'));
    const editor = screen.getByTestId('editor-tuning-set');
    expect(editor).toHaveValue('{\n  "threshold": [0, 0.25, 0.5, 0.75, 1]\n}');
    fireEvent.change(editor, { target: { value: '[{"low": 1, "high": 2}, {"low": 3, "high": [4, 5]}]' } });
    fireEvent.click(screen.getByText('Table'));
    expect(screen.getByTestId('parameters-set-1')).toHaveTextContent('2 combinations');
    expect(screen.getByTestId('parameters-summary')).toHaveTextContent('Tuning 2 parameters, 3 combinations in 2 sets');

    // code stays text
    act(() => usePrefsStore.getState().updateTuning('proj', { parameter_search: 'return {a: [1, 2]}' }));
    expect(screen.getByTestId('tuning-text-only')).toHaveTextContent('This is code');
    expect(screen.queryByTestId('parameters-table')).not.toBeInTheDocument();
    expect(await screen.findByText('4 runs')).toBeInTheDocument();
    fireEvent.click(screen.getByText('start over with the table'));
    expect(screen.getByTestId('parameters-table')).toBeInTheDocument();
  });

  it('starts from a previous batch, and undoes it', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'draft', selected_group: 'smoke' });
    const history = [
      {
        id: 's2', created_at: '2026-11-10T09:00:00Z', user: 'alice', status: 'done', batch_label: 'sharpen-sweep', commit_id: 'ffff0000', branch: 'feature/sharpen', message: 'Sharpen more',
        request: { batch_label: 'sharpen-sweep', selected_group: 'low-light, hdr', batches: ['low-light', 'hdr'], overwrite: false, tuning_search: { search_type: 'sampler', search_options: { n_iter: 4 }, parameter_search: { radius: [1, 2, 3], amount: [0.5, 1] } } },
      },
      {
        id: 's1', created_at: '2026-11-01T09:00:00Z', user: 'alice', status: 'failed', batch_label: 'big', commit_id: 'abcdef12', branch: 'master',
        request: { batch_label: 'big', selected_group: 'all', overwrite: true, truncated: true, tuning_search: { search_type: 'grid', search_options: {}, parameter_search: null } },
      },
    ];
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tuning/history?') ? json({ history }) : json({ tests: [] }));
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    // asked when the list opens
    expect(fetch.mock.calls.some(([url]) => url.startsWith('/api/v1/tuning/history'))).toBe(false);
    fireEvent.click(screen.getByTestId('tuning-start-from'));
    const entry = await screen.findByTestId('history-s2');
    expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/tuning/history?project=proj&scope=mine');
    expect(entry).toHaveTextContent('low-light, hdr');
    expect(entry).toHaveTextContent('radius, amount: 4 combinations of 6');
    expect(entry).toHaveTextContent('feature/sharpen');
    expect(screen.getByTestId('history-s1')).toHaveTextContent('failed to start');
    expect(screen.getByTestId('history-s1')).toHaveTextContent('this commit');

    fireEvent.click(entry);
    expect(usePrefsStore.getState().tuning.proj).toMatchObject({
      experiment_name: 'sharpen-sweep',
      selected_group: 'low-light, hdr',
      overwrite: false,
      search_type: 'sampler',
      search_options: { n_iter: 4 },
      parameter_search: '{\n  "radius": [1, 2, 3],\n  "amount": [0.5, 1]\n}',
    });
    expect(screen.getByDisplayValue('sharpen-sweep')).toBeInTheDocument();
    const toast = toaster.show.mock.calls.find(([, key]) => key === 'tuning-start-from')[0];
    expect(toast.message).toBe('Filled like sharpen-sweep. Change what you want, then start.');
    act(() => toast.action.onClick());
    expect(usePrefsStore.getState().tuning.proj).toMatchObject({ experiment_name: 'draft', selected_group: 'smoke' });
    expect(usePrefsStore.getState().tuning.proj.parameter_search).toBeUndefined();

    // everyone's batches
    fireEvent.click(screen.getByTestId('tuning-start-from'));
    fireEvent.click(await screen.findByText('Everyone’s'));
    await waitFor(() => expect(fetch.mock.calls.map(([url]) => url)).toContain('/api/v1/tuning/history?project=proj&scope=all'));
  });

  it('says when the label is a batch of the commit, and what happens to its runs', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'sweep', selected_group: 'smoke' });
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [{ input_path: 'a.jpg', configurations: [] }] }));
    const with_batches = { ...commit, batches: { sweep: { label: 'sweep', valid_outputs: 10, failed_outputs: 2, outputs: {} }, 'sweep-2': { label: 'sweep-2', outputs: {} } } };
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={with_batches} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    const callout = screen.getByTestId('tuning-existing-batch');
    expect(callout).toHaveTextContent('sweep already exists on this commit, with 12 runs: the new runs are added to it. Runs it already has run again');
    fireEvent.click(within(callout).getByText("Keep its runs, only start what's missing"));
    expect(usePrefsStore.getState().tuning.proj.overwrite).toBe(false);
    expect(screen.getByTestId('tuning-existing-batch')).toHaveTextContent('Runs it already has are kept: only the missing ones start.');
    fireEvent.click(within(screen.getByTestId('tuning-existing-batch')).getByText(/instead/));
    expect(usePrefsStore.getState().tuning.proj.experiment_name).toBe('sweep-3');
    expect(screen.queryByTestId('tuning-existing-batch')).not.toBeInTheDocument();
  });

  it('suggests a label from what runs', async () => {
    usePrefsStore.getState().updateTuning('proj', { selected_group: 'low light, hdr', parameter_search: '{"denoise.strength": [1, 2]}' });
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>, { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} });
    fireEvent.click(screen.getByTestId('tuning-suggest-label'));
    expect(usePrefsStore.getState().tuning.proj.experiment_name).toBe('tune-strength');
    expect(suggest_label({ selection: ['night-*'], sets: [[]], search_type: 'grid' })).toBe('run-night');
    expect(suggest_label({ selection: ['hdr'], sets: [[]], search_type: 'optimize' })).toBe('auto-tuning-hdr');
    expect(suggest_label({ selection: [], sets: [[]], search_type: 'grid' })).toBe('');
    expect(unused_label('sweep-2', { 'sweep-2': {}, 'sweep-3': {} })).toBe('sweep-4');
  });

  it("warns when the CI doesn't save artifacts for the commit's branch (qaboard.yaml's tuning.branches)", () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    const tuning_config = { ...config, tuning: { branches: ['develop', '*/*{subproject.name}*'] } };
    const git = { path_with_namespace: 'algo/monorepo' };
    const { rerender } = renderWithProviders(
      <TuningForm project="algo/monorepo/isp/denoise" git={git} config={tuning_config} metrics={metrics} commit={{ id: 'abcdef1234', branch: 'alice/fix-demosaic' }} available_tests_files={{}}/>,
      { siteConfig: {} },
    );
    expect(screen.getByText('Tuning may not work')).toBeInTheDocument();
    expect(screen.getByText('*/*denoise*')).toBeInTheDocument();
    expect(screen.getByText('cd isp/denoise')).toBeInTheDocument();
    expect(screen.getByText('git checkout abcdef12')).toBeInTheDocument();

    rerender(<TuningForm project="algo/monorepo/isp/denoise" git={git} config={tuning_config} metrics={metrics} commit={{ id: 'abcdef1234', branch: 'alice/denoise-v2' }} available_tests_files={{}}/>);
    expect(screen.queryByText('Tuning may not work')).not.toBeInTheDocument();
    // by default, any branch
    rerender(<TuningForm project="algo/monorepo/isp/denoise" git={git} config={config} metrics={metrics} commit={{ id: 'abcdef1234', branch: 'alice/fix-demosaic' }} available_tests_files={{}}/>);
    expect(screen.queryByText('Tuning may not work')).not.toBeInTheDocument();
  });

  it("offers the platforms of qaboard.yaml's inputs.platforms", async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.jpg', configurations: ['base'] }] })
      : json({}));
    const platforms_config = { ...config, inputs: { platforms: [{ name: 'linux', label: 'Linux' }, { name: 'android', label: 'Android' }] } };
    renderWithProviders(
      <TuningForm project="proj" config={platforms_config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    fireEvent.click(screen.getByLabelText('Android'));
    expect(usePrefsStore.getState().tuning.proj.platform).toBe('android');
    fireEvent.click(await screen.findByText('Start 1 run'));
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj')).toBe(true));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj');
    expect(JSON.parse(init.body)).toMatchObject({ platform: 'android' });
  });

  it("asks for feedback where the site's users report issues", () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    usePrefsStore.getState().updateTuning('proj', { search_type: 'optimize' });
    const { unmount } = renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>, { siteConfig: { support_url: 'mailto:qa-support@example.com' } });
    expect(screen.getByText('feedback').closest('a')).toHaveAttribute('href', 'mailto:qa-support@example.com');
    unmount();
    // sites without a support page (QABOARD_SUPPORT_URL=""): no feedback link
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>, { siteConfig: { support_url: '' } });
    expect(screen.getByTestId('optimize-after')).toBeInTheDocument();
    expect(screen.queryByText('feedback')).not.toBeInTheDocument();
  });

  it('shows both ways to choose the values, and suggests searching a big grid automatically', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    usePrefsStore.getState().updateTuning('proj', { parameter_search: '{"threshold": [0.1, 0.2, 0.3, 0.4], "size": [3, 5, 7], "mode": ["a"]}' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={{ ...metrics, available_metrics: { loss: { smaller_is_better: true } } }} commit={commit} available_tests_files={{}}/>, { siteConfig: {} });
    expect(screen.getByRole('radio', { name: /Choose the values/ })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: /Search automatically/ })).toHaveAttribute('aria-checked', 'false');
    // 12 combinations: a search would need about as many evaluations, with values in between... only suggested when fewer
    expect(screen.queryByTestId('tuning-suggest-auto')).toBeNull();
    await act(async () => usePrefsStore.getState().updateTuning('proj', { parameter_search: '{"threshold": [0.1, 0.2, 0.3, 0.4, 0.5], "size": [3, 5, 7, 9, 11], "mode": ["a"]}' }));
    expect(screen.getByTestId('tuning-suggest-auto')).toHaveTextContent('25 combinations');
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Search these ranges automatically' })));
    const form = usePrefsStore.getState().tuning.proj;
    expect(form.search_type).toBe('optimize');
    expect(form.parameter_search_auto).toContain('name: threshold');
    expect(form.parameter_search_auto).toContain('loss: min');
    expect(form.parameter_search_auto).toContain('mode: a');
    expect(screen.getByRole('radio', { name: /Search automatically/ })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('optimize-setup')).toBeInTheDocument();
    // back to the values they listed
    await act(async () => fireEvent.click(screen.getByTestId('tuning-mode-manual')));
    expect(usePrefsStore.getState().tuning.proj.search_type).toBe('grid');
  });

  it('says how to get metrics when the runs return none', () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    usePrefsStore.getState().updateTuning('proj', { search_type: 'optimize' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={{ available_metrics: {}, main_metrics: [] }} commit={commit} available_tests_files={{}}/>, { siteConfig: {} });
    expect(screen.getByTestId('optimize-no-metrics')).toHaveTextContent("This commit's runs return no metrics yet");
  });

  it('starts the automated tuning over, with an Undo', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    usePrefsStore.getState().updateTuning('proj', { search_type: 'optimize', optimize_mode: 'yaml', parameter_search_auto: 'my: edits' });
    const { unmount } = renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>, { siteConfig: {} });
    fireEvent.click(screen.getByText('Start over'));
    expect(screen.getByTestId('editor-tuning-auto').value).toContain('search_space: []');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    // also once people left the form
    unmount();
    vi.mocked(toaster.show).mock.lastCall[0].action.onClick();
    expect(usePrefsStore.getState().tuning.proj.parameter_search_auto).toBe('my: edits');
  });

  it('builds the automated tuning step by step, and starts it once it is complete', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'tune', selected_group: 'nightly', search_type: 'optimize' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(url => url.startsWith('/api/v1/tests/group?')
      ? json({ tests: [{ input_path: 'a.jpg', configurations: [] }, { input_path: 'b.jpg', configurations: [] }] })
      : json({ errors: [], warnings: [] }));
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    // the template improves the default metric, and needs parameters: each step's letter turns into a tick once done
    const step = letter => screen.getByTestId(`optimize-step-${letter}`);
    expect(step('a')).toHaveAttribute('data-done', 'false');
    expect(step('b')).toHaveAttribute('data-done', 'true');
    expect(step('c')).toHaveAttribute('data-done', 'true');
    expect(screen.getByTestId('tuning-start')).toBeDisabled();
    fireEvent.click(screen.getByTestId('add-parameter'));
    fireEvent.change(screen.getByLabelText('Parameter name'), { target: { value: 'threshold' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '0.5' } });
    expect(step('a')).toHaveAttribute('data-done', 'true');
    // two tests per evaluation, counted in the budget and in the bar, like a grid's runs
    await waitFor(() => expect(screen.getByTestId('optimize-runs')).toHaveTextContent('That is 60 runs: 30 evaluations × 2 tests.'));
    expect(screen.getByTestId('tuning-total')).toHaveTextContent('Up to 60 runs = 30 evaluations × 2 tests');
    const start = screen.getByTestId('tuning-start');
    expect(start).toHaveTextContent('Start automated tuning');
    expect(start).toBeEnabled();
    fireEvent.click(start);
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj')).toBe(true));
    const [, init] = fetch.mock.calls.find(([url]) => url === '/api/v1/commit/abcdef12/batch?project=proj');
    const body = JSON.parse(init.body);
    expect(body.tuning_search.search_type).toBe('optimize');
    expect(body.tuning_search.parameter_search).toContain('name: threshold');
    expect(body.tuning_search.parameter_search).toContain('high: 0.5');
  });

  it("asks which way is better for metrics nothing declared, and writes it in the YAML", () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    usePrefsStore.getState().updateTuning('proj', { search_type: 'optimize', parameter_search_auto: 'evaluations: 20\nobjective:\n  psnr: {}\nsearch_space:\n  - Real: {name: x, low: 0, high: 1}\n' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>, { siteConfig: {} });
    expect(screen.getByText(/Say whether higher or lower values of psnr are better/)).toBeInTheDocument();
    fireEvent.click(within(screen.getByTestId('objective-psnr')).getByText('Higher is better'));
    expect(usePrefsStore.getState().tuning.proj.parameter_search_auto).toContain('psnr: max');
    expect(screen.queryByText(/Say whether higher or lower values of psnr are better/)).not.toBeInTheDocument();
  });

  it('offers the metrics the runs returned, and any other', () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    const with_runs = { ...commit, batches: { ci: { label: 'ci', outputs: { 1: { metrics: { psnr: 31.2 } } } } } };
    usePrefsStore.getState().updateTuning('proj', { search_type: 'optimize', parameter_search_auto: 'evaluations: 20\nobjective:\n  loss: min\nsearch_space:\n  - Real: {name: x, low: 0, high: 1}\n' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={with_runs} available_tests_files={{}}/>, { siteConfig: {} });
    fireEvent.change(screen.getByLabelText('Add a metric'), { target: { value: 'psnr' } });
    expect(usePrefsStore.getState().tuning.proj.parameter_search_auto).toContain('psnr: {}');
    fireEvent.change(screen.getByLabelText('Add a metric'), { target: { value: '\u0000other' } });
    fireEvent.change(screen.getByLabelText("The metric's key"), { target: { value: 'ssim' } });
    fireEvent.click(screen.getByText('Add'));
    expect(usePrefsStore.getState().tuning.proj.parameter_search_auto).toContain('ssim: {}');
  });

  it('continues an automated tuning that has the same label, only with a bigger budget', () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    const tuned = { ...commit, batches: { 'tune': { label: 'tune', data: { optimization: true, iteration: 20, evaluations_completed: 20, evaluations_failed: 0, optimization_config: { config: { evaluations: 20 } } } } } };
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'tune', selected_group: 'nightly', search_type: 'optimize', parameter_search_auto: 'evaluations: 20\nobjective:\n  loss: {}\nsearch_space:\n  - Real: {name: x, low: 0, high: 1}\n' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={tuned} available_tests_files={{}}/>, { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} });
    expect(screen.getByTestId('optimize-continuing')).toHaveTextContent('continues it');
    expect(screen.getByTestId('tuning-start')).toBeDisabled();
    fireEvent.click(screen.getByText('Use 30'));
    expect(usePrefsStore.getState().tuning.proj.parameter_search_auto).toContain('evaluations: 30');
    expect(screen.getByTestId('optimize-continuing')).toHaveTextContent('It runs 10 more evaluations');
  });

  it("offers the parameters the commit's runs were tuned with, with the range they tried", () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    const tuned = { ...commit, batches: { sweep: { label: 'sweep', outputs: {
      1: { extra_parameters: { strength: 0.2, mode: 'fast' } },
      2: { extra_parameters: { strength: 0.8, mode: 'slow' } },
    } } } };
    usePrefsStore.getState().updateTuning('proj', { search_type: 'optimize' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={tuned} available_tests_files={{}}/>, { siteConfig: {} });
    const suggestions = screen.getByTestId('optimize-suggestions');
    fireEvent.click(within(suggestions).getByRole('button', { name: 'strength' }));
    const yaml = usePrefsStore.getState().tuning.proj.parameter_search_auto;
    expect(yaml).toContain('name: strength');
    expect(yaml).toContain('low: 0.2');
    expect(yaml).toContain('high: 0.8');
    // once added, it's no longer offered
    expect(within(screen.getByTestId('optimize-suggestions')).queryByRole('button', { name: 'strength' })).toBeNull();
    expect(screen.getByTestId('optimize-step-a')).toHaveAttribute('data-done', 'true');
  });

  it('asks for the weights of the metrics only when there are several', () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ tests: [] }));
    usePrefsStore.getState().updateTuning('proj', { search_type: 'optimize', parameter_search_auto: 'evaluations: 20\nobjective:\n  loss: min\nsearch_space:\n  - Real: {name: x, low: 0, high: 1}\n' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>, { siteConfig: {} });
    expect(screen.queryByLabelText('Weight of loss')).toBeNull();
    act(() => usePrefsStore.getState().updateTuning('proj', { parameter_search_auto: 'evaluations: 20\nobjective:\n  loss: min\n  runtime: min\nsearch_space:\n  - Real: {name: x, low: 0, high: 1}\n' }));
    expect(screen.getByLabelText('Weight of loss')).toBeInTheDocument();
    expect(screen.getByLabelText('Weight of runtime')).toBeInTheDocument();
  });

  it("doesn't start an automated tuning without tests", () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({ errors: [], warnings: [] }));
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'tune', search_type: 'optimize', parameter_search_auto: 'evaluations: 20\nobjective:\n  loss: min\nsearch_space:\n  - Real: {name: x, low: 0, high: 1}\n' });
    renderWithProviders(<TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>, { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} });
    expect(screen.getByTestId('tuning-start')).toBeDisabled();
    expect(screen.getByTestId('tuning-bar')).toHaveTextContent('Choose the tests to run, in step 1');
  });
});


describe('TuningForm checks', () => {
  afterEach(() => vi.restoreAllMocks());

  it('asks logged-out users to log in, without requests that need a login', async () => {
    vi.useFakeTimers();
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' });
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(() => json({}));
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: false }, siteConfig: {} },
    );
    expect(screen.getByTestId('tuning-login')).toBeInTheDocument();
    expect(screen.getByTestId('tuning-start')).toBeDisabled();
    // the checks wait for users to stop typing
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(fetch.mock.calls.filter(([url]) => url.includes('/tests/group') || url.includes('/batch/check'))).toEqual([]);
  });

  it('shows what the server says would fail, and blocks Send', async () => {
    usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly', parameter_search: '{"a": [1, 2]}' });
    vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [{ input_path: 'a.jpg', configurations: [] }] });
      if (url.startsWith('/api/v1/commit/abcdef12/batch/check')) return json({ errors: ['Unknown batch: nightly.'], warnings: ['The artifacts are missing.'] });
      return json({});
    });
    renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user: { is_logged: true, user_name: 'alice' }, siteConfig: {} },
    );
    expect(await screen.findByText('Unknown batch: nightly.')).toBeInTheDocument();
    expect(screen.getByText('The artifacts are missing.')).toBeInTheDocument();
    expect(screen.getByTestId('tuning-start')).toBeDisabled();
  });

  describe('where nothing runs batches from here', () => {
    const refusal = "This QA-Board server doesn't start batches itself. A machine of your team can...";
    const server = (agents, checked = { errors: [refusal], warnings: [], runner_problems: [refusal] }) => vi.spyOn(globalThis, 'fetch').mockImplementation(url => {
      if (url.startsWith('/api/v1/agents?')) return json({ enabled: true, exclusive: true, agents, requests: [] });
      if (url.startsWith('/api/v1/project?')) return json({ git: { web_url: 'https://github.com/acme/app', default_branch: 'master' } });
      if (url.startsWith('/api/v1/tests/group?')) return json({ tests: [], unlisted: true });
      if (url.startsWith('/api/v1/commit/abcdef12/batch/check')) return json(checked);
      return json({});
    });
    const show = (user = { is_logged: true, user_name: 'alice' }) => renderWithProviders(
      <TuningForm project="proj" config={config} metrics={metrics} commit={commit} available_tests_files={{}}/>,
      { user, siteConfig: { batches: { start: 'no_runner', redo: 'no_runner' }, server_actions: { batches: false } } },
    );
    beforeEach(() => usePrefsStore.getState().updateTuning('proj', { experiment_name: 'exp', selected_group: 'nightly' }));

    it('says why, what to do and how servers run batches, and keeps the form to prepare one', async () => {
      server([]);
      show();
      const callout = await screen.findByTestId('batches-unavailable');
      expect(callout).toHaveTextContent("This QA-Board server doesn't start batches itself, and no agent runs this project's.");
      expect(within(callout).getByTestId('agent-command')).toHaveTextContent("qa agent run --repos 'github.com/acme/app'");
      expect(within(callout).getByText('Access page')).toHaveAttribute('href', '/proj/access');
      expect(within(callout).getByText('How to set up an agent')).toHaveAttribute('href', '/docs/backend-admin/agents');
      expect(within(callout).getByText('Runners')).toHaveAttribute('href', '/docs/backend-admin/runners');
      expect(callout).toHaveTextContent("Ask the server's administrators to choose where it runs batches.");
      // only admins get their setting
      expect(within(callout).queryByText(/Admin → Settings/)).toBeNull();
      expect(screen.getByTestId('tuning-start')).toBeDisabled();
      expect(screen.getByTestId('tuning-bar')).toHaveTextContent("doesn't start batches itself");
      // the server's refusal isn't said twice
      await waitFor(() => expect(fetch.mock.calls.some(([url]) => url.startsWith('/api/v1/commit/abcdef12/batch/check'))).toBe(true));
      expect(screen.queryByTestId('tuning-check-errors')).toBeNull();
      // the form still works, to prepare the batch
      fireEvent.change(screen.getByPlaceholderText('my-tuning-experiment'), { target: { value: 'other' } });
      expect(usePrefsStore.getState().tuning.proj.experiment_name).toBe('other');
    });

    it("links admins to the server's setting", async () => {
      server([]);
      show({ is_logged: true, user_name: 'root', is_admin: true });
      const callout = await screen.findByTestId('batches-unavailable');
      expect(within(callout).getByText(/QABOARD_TUNING_RUNNER in Admin/)).toHaveAttribute('href', '/admin/settings?q=QABOARD_TUNING_RUNNER');
    });

    it("waits for the project's agent to run", async () => {
      server([{ name: 'runner', online: false, seen_at: null }]);
      show();
      const callout = await screen.findByTestId('batches-unavailable');
      expect(callout).toHaveTextContent("The project's agents run its batches, and none is running now (runner).");
      expect(callout).toHaveTextContent('Start the agent where it runs');
      expect(screen.getByTestId('tuning-start')).toBeDisabled();
    });

    it('lets people start what an agent runs, and says when it may refuse the branch', async () => {
      server([{ name: 'runner', online: true, refs: ['release/*'] }], { errors: [], warnings: ['An agent of the project runs it (runner).'], runner_problems: [] });
      show();
      expect(await screen.findByTestId('batches-branch-note')).toHaveTextContent('This commit is on master');
      expect(screen.queryByTestId('batches-unavailable')).toBeNull();
      expect(await screen.findByText('An agent of the project runs it (runner).')).toBeInTheDocument();
      await waitFor(() => expect(screen.getByTestId('tuning-start')).toBeEnabled());
    });
  });
});
