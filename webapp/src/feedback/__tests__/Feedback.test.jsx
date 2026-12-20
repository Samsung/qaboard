/**
 * The Feedback button and its form: what it sends to the admins (POST /api/v1/feedback), the page's details people
 * see first, the draft kept when they close it, the thanks, and hiding the button.
 * Run with: cd webapp && npm test -- Feedback
 */
import { act, fireEvent, screen, waitFor } from '@testing-library/react';

import { FeedbackProvider, useFeedback, MAX_MESSAGE } from '../Feedback';
import { feedbackBody, pageContext } from '../context';
import { rememberError, recentErrors } from '../recentErrors';
import { renderWithProviders } from '../../test-utils';
import { usePrefsStore } from '../../stores/prefs';

const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: 'alice@example.com', is_admin: false };
const visitor = { is_logged: false, user_id: null, user_name: null, full_name: null, email: null, is_admin: false };

const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
let fetchMock;
const sent = () => fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/v1/feedback')).map(([, init]) => JSON.parse(init.body));

beforeEach(() => {
  fetchMock = vi.fn(async () => json({ sent: true, contact: true }));
  vi.stubGlobal('fetch', fetchMock);
  usePrefsStore.setState({ feedbackButton: true });
  sessionStorage.clear();
  window.history.replaceState(null, '', '/isp/denoiser/commit/abc123?filter=night&token=s3cret');
});
afterEach(() => {
  vi.unstubAllGlobals();
  usePrefsStore.setState({ feedbackButton: true });
});

const OpenFrom = ({ via }) => {
  const { open } = useFeedback();
  return <button onClick={() => open(via)}>open from {via}</button>;
};

const renderFeedback = ({ user = alice, children = null } = {}) =>
  renderWithProviders(<FeedbackProvider>{children}</FeedbackProvider>, { user, siteConfig: { app_name: 'QA-Board' } });


test('the button opens the form, which sends the message with the page it is about', async () => {
  renderFeedback();
  fireEvent.click(screen.getByTestId('feedback-button'));
  // the button makes way for the form
  expect(screen.queryByTestId('feedback-button')).toBeNull();
  const message = screen.getByTestId('feedback-message');
  expect(message).toHaveFocus();
  expect(screen.getByTestId('feedback-send')).toBeDisabled();
  fireEvent.change(message, { target: { value: '  The Metrics diff is empty with a milestone  ' } });
  fireEvent.click(screen.getByTestId('feedback-send'));
  expect(await screen.findByText('Thank you!')).toBeInTheDocument();
  expect(screen.getByText(/they may email you about it/)).toBeInTheDocument();
  const [body] = sent();
  expect(body).toMatchObject({ kind: 'problem', message: 'The Metrics diff is empty with a milestone', contact: true, project: 'isp/denoiser' });
  // no secrets from the link
  expect(body.page).toBe('/isp/denoiser/commit/abc123?filter=night&token=[Filtered]');
  expect(body.context.viewport).toMatch(/^\d+×\d+/);
});

test('people see the details sent, and can leave them and their email out', async () => {
  rememberError('GET /api/v1/commits: 500 Internal Server Error');
  renderFeedback();
  fireEvent.click(screen.getByTestId('feedback-button'));
  expect(screen.getByText(/Include this page's details and its error/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('See what'));
  const details = screen.getByTestId('feedback-details');
  expect(details).toHaveTextContent('isp/denoiser');
  expect(details).toHaveTextContent('GET /api/v1/commits: 500');
  fireEvent.click(screen.getByLabelText(/Include this page's details/));
  fireEvent.click(screen.getByLabelText('The admins can email me about it at alice@example.com'));
  fireEvent.click(screen.getByText('Idea'));
  fireEvent.change(screen.getByTestId('feedback-message'), { target: { value: 'Compare 3 batches side by side' } });
  fireEvent.keyDown(screen.getByTestId('feedback-message'), { key: 'Enter', ctrlKey: true });
  await screen.findByText('Thank you!');
  expect(sent()).toEqual([{ kind: 'idea', message: 'Compare 3 batches side by side', contact: false }]);
});

test('the draft is kept when people close the form, and when sending fails', async () => {
  renderFeedback();
  fireEvent.click(screen.getByTestId('feedback-button'));
  fireEvent.click(screen.getByText('Other'));
  fireEvent.change(screen.getByTestId('feedback-message'), { target: { value: 'Love the flame graphs' } });
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.queryByTestId('feedback-panel')).toBeNull();
  fireEvent.click(screen.getByTestId('feedback-button'));
  expect(screen.getByTestId('feedback-message')).toHaveValue('Love the flame graphs');
  expect(screen.getByRole('radio', { name: /Other/ })).toBeChecked();

  fetchMock.mockImplementationOnce(async () => json({ error: "Wait a bit before you send more." }, 429));
  fireEvent.click(screen.getByTestId('feedback-send'));
  expect(await screen.findByText(/Wait a bit before you send more. Your message is kept/)).toBeInTheDocument();
  expect(screen.getByTestId('feedback-message')).toHaveValue('Love the flame graphs');
  fireEvent.click(screen.getByTestId('feedback-send'));
  await screen.findByText('Thank you!');
  // sent: the next form starts empty
  fireEvent.click(screen.getByText('Send more'));
  expect(screen.getByTestId('feedback-message')).toHaveValue('');
});

test('long messages are refused before they are sent', () => {
  renderFeedback();
  fireEvent.click(screen.getByTestId('feedback-button'));
  fireEvent.change(screen.getByTestId('feedback-message'), { target: { value: 'x'.repeat(MAX_MESSAGE + 1) } });
  expect(screen.getByText(`${MAX_MESSAGE + 1}/${MAX_MESSAGE}`)).toBeInTheDocument();
  expect(screen.getByTestId('feedback-send')).toBeDisabled();
});

test('people can hide the button, and still send feedback from elsewhere', async () => {
  renderFeedback({ children: <OpenFrom via="cheat-sheet"/> });
  expect(document.documentElement.style.getPropertyValue('--qa-feedback-room')).toBe('64px');
  fireEvent.click(screen.getByTestId('feedback-button'));
  fireEvent.click(screen.getByText('Hide this button'));
  expect(usePrefsStore.getState().feedbackButton).toBe(false);
  expect(screen.queryByTestId('feedback-button')).toBeNull();
  // bars at the bottom of pages take back the room
  expect(document.documentElement.style.getPropertyValue('--qa-feedback-room')).toBe('');
  fireEvent.click(screen.getByText('open from cheat-sheet'));
  expect(screen.getByTestId('feedback-panel')).toBeInTheDocument();
  expect(screen.queryByText('Hide this button')).toBeNull();
});

test('visitors who are signed out see no button, and are asked to sign in', () => {
  renderFeedback({ user: visitor, children: <OpenFrom via="command-palette"/> });
  expect(screen.queryByTestId('feedback-button')).toBeNull();
  fireEvent.click(screen.getByText('open from command-palette'));
  expect(screen.getByText(/Sign in to tell the admins of QA-Board/)).toBeInTheDocument();
  expect(screen.queryByTestId('feedback-message')).toBeNull();
});

test('people without an email are told how to get an answer', () => {
  renderFeedback({ user: { ...alice, email: null } });
  fireEvent.click(screen.getByTestId('feedback-button'));
  expect(screen.getByText('add your email')).toBeInTheDocument();
  expect(screen.queryByLabelText(/can email me/)).toBeNull();
});


describe('the page context', () => {
  test('errors are remembered once each, the latest last, without secrets', () => {
    for (let i = 0; i < 7; i++) rememberError(`Error ${i}`);
    rememberError('Error 3');
    rememberError('GET /api/v1/x?token=abc 502');
    rememberError('GET /api/v1/x?token=def 502');
    expect(recentErrors().map(e => e.message)).toEqual(['Error 4', 'Error 5', 'Error 6', 'Error 3', 'GET /api/v1/x?token=[Filtered] 502']);
  });

  test('app pages have no project, and people can leave the page out', () => {
    const settings = pageContext({ location: { pathname: '/settings/tokens', search: '', hash: '' }, version: 'v1.2' });
    expect(settings).toMatchObject({ page: '/settings/tokens', project: null, context: { version: 'v1.2' } });
    const page_context = pageContext();
    expect(feedbackBody({ kind: 'other', message: ' hi ', contact: true, include_page: false, page_context })).toEqual({ kind: 'other', message: 'hi', contact: true });
    expect(feedbackBody({ kind: 'other', message: 'hi', contact: true, include_page: true, page_context })).toMatchObject({ project: 'isp/denoiser' });
  });
});

test('failed requests are remembered for feedback', async () => {
  const { http } = await import('../../api/http');
  fetchMock.mockImplementationOnce(async () => new Response('oops', { status: 503, statusText: 'Service Unavailable' }));
  await act(async () => { await http.get('/api/v1/commits').catch(() => {}); });
  await waitFor(() => expect(recentErrors().at(-1).message).toBe('GET /api/v1/commits: 503 Service Unavailable'));
});
