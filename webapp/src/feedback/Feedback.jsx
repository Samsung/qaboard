// Feedback: a small button at the bottom right of the pages opens a form whose message goes to the server's admins
// (POST /api/v1/feedback, backend/backend/feedback.py; the notifications email it to them by default).
// Also opened from the cheat sheet and the command palette (useFeedback().open), the ways left to people who hide the button.
//
// People do us a favor when they write: the form asks little, guides the message (what happened vs. what they
// expected; the problem behind an idea), sends the page's details they'd otherwise have to describe and shows them
// first, keeps their draft when they close it, and thanks them.
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Card, Checkbox, Classes, Icon, Intent, SegmentedControl, TextArea } from "@blueprintjs/core";
import styled from "styled-components";

import { userQuery, siteConfigQuery, logged_out_user, default_site_config } from "../api/queries";
import { http, errorMessage } from "../api/http";
import { track } from "../telemetry/analytics";
import { history } from "../routing/router";
import { toaster } from "../toaster";
import { usePrefsStore } from "../stores/prefs";
import { requestLogin } from "../components/authentication/login";
import { pageContext, feedbackBody } from "./context";
import { listenToErrors } from "./recentErrors";
import { Callout } from "../components/headings";

export const FeedbackContext = createContext({ open: () => {}, isOpen: false, offered: false });
export const useFeedback = () => useContext(FeedbackContext);

// as backend/backend/feedback.py MAX_MESSAGE
export const MAX_MESSAGE = 5000;

export const kinds = {
  problem: {
    label: 'Problem', icon: 'issue',
    placeholder: "What did you do, what did you expect, and what happened instead?",
    hint: "The steps to see it again help the most. We add a link to this page.",
  },
  idea: {
    label: 'Idea', icon: 'lightbulb',
    placeholder: "What would you like to do, and why?",
    hint: "What you're trying to get done helps more than how: there may be a better way.",
  },
  other: {
    label: 'Other', icon: 'chat',
    placeholder: "A question, something you like, anything.",
    hint: "Praise is feedback too: it tells us what to keep.",
  },
};

// The draft outlives the form, closed by mistake or to look at the page: until it's sent, in this tab
const DRAFT_KEY = 'qaboard.feedback.draft';
const readDraft = () => {
  try {
    const draft = JSON.parse(sessionStorage.getItem(DRAFT_KEY) ?? 'null');
    return draft && typeof draft.message === 'string' ? { kind: kinds[draft.kind] ? draft.kind : 'problem', message: draft.message } : null;
  } catch {
    return null;
  }
};
const saveDraft = draft => {
  try {
    if (draft?.message?.trim()) sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    else sessionStorage.removeItem(DRAFT_KEY);
  } catch {
    // no storage (private browsing...): the draft lives as long as the page
  }
};

// Fixed bars at the bottom of pages leave room for the button: padding-right: var(--qa-feedback-room, 0px)
const ROOM = '64px';

// In development, React Query's devtools have their button there (App.jsx): ours, and the form, go above it
const bottom = import.meta.env.DEV && import.meta.env.MODE !== 'test' ? 64 : 16;

const Launcher = styled.button`
  position: fixed;
  right: 16px;
  bottom: ${bottom}px;
  /* above the pages, below Blueprint's overlays (20) and toasts */
  z-index: 19;
  display: inline-flex;
  align-items: center;
  gap: 0;
  height: 40px;
  min-width: 40px;
  padding: 0 11px;
  border-radius: 20px;
  border: 1px solid var(--qa-border);
  background: var(--qa-surface);
  color: var(--qa-text-secondary);
  box-shadow: 0 2px 8px rgba(17, 20, 24, 0.15);
  cursor: pointer;
  opacity: 0.85;
  transition: opacity 120ms, color 120ms, box-shadow 120ms, gap 160ms ease-out;
  .qa-feedback-label {
    max-width: 0;
    overflow: hidden;
    white-space: nowrap;
    font-size: 13px;
    transition: max-width 160ms ease-out;
  }
  &:hover, &:focus-visible {
    opacity: 1;
    gap: 6px;
    color: var(--qa-intent-primary);
    box-shadow: 0 4px 14px rgba(17, 20, 24, 0.22);
    .qa-feedback-label { max-width: 90px; }
  }
  &:focus-visible { outline: 2px solid var(--qa-intent-primary); outline-offset: 2px; }
  @media print { display: none; }
  @media (prefers-reduced-motion: reduce) { transition: none; .qa-feedback-label { transition: none; } }
`;

const Panel = styled(Card)`
  position: fixed;
  right: 16px;
  bottom: ${bottom}px;
  z-index: 19;
  width: min(400px, calc(100vw - 32px));
  max-height: calc(100vh - ${bottom + 16}px);
  overflow: auto;
  padding: 16px 18px 12px !important;
  @media print { display: none; }
  .qa-feedback-head { display: flex; align-items: flex-start; gap: 8px; }
  .qa-feedback-head h3 { margin: 0; font-size: 16px; font-weight: 600; flex: 1; }
  .qa-feedback-lead { margin: 4px 0 12px; color: var(--qa-text-secondary); }
  .qa-feedback-kinds { margin-bottom: 10px; }
  textarea { width: 100%; min-height: 120px; resize: vertical; }
  .qa-feedback-hint { display: flex; justify-content: space-between; gap: 8px; margin: 4px 0 10px; font-size: 12px; color: var(--qa-text-muted); }
  .qa-feedback-count[data-near="true"] { color: var(--qa-text-danger); }
  .${Classes.CONTROL} { margin-bottom: 6px; }
  .qa-feedback-details { margin: 2px 0 8px 26px; padding: 6px 8px; font-size: 12px; background: var(--qa-surface-alt); border-radius: 4px; }
  .qa-feedback-details dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 2px 10px; margin: 0; }
  .qa-feedback-details dt { color: var(--qa-text-muted); }
  .qa-feedback-details dd { margin: 0; overflow-wrap: anywhere; }
  .qa-feedback-details ul { margin: 0; padding-left: 16px; }
  .qa-feedback-actions { display: flex; align-items: center; gap: 8px; margin-top: 12px; }
  .qa-feedback-actions .qa-feedback-send { margin-left: auto; }
  .qa-feedback-hide { font-size: 12px; color: var(--qa-text-muted) !important; }
  .qa-feedback-thanks { text-align: center; padding: 12px 6px 4px; }
  .qa-feedback-thanks h3 { margin: 10px 0 6px; font-size: 18px; }
  .qa-feedback-thanks p { color: var(--qa-text-secondary); }
`;

const is_mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');

const Details = ({ page_context }) => {
  const { page, project, context } = page_context;
  const rows = [
    ['Page', page],
    ['Project', project],
    ['Version', context.version],
    ['Window', context.viewport],
    ['Theme', context.theme],
    ['Browser', 'Its name and version'],
  ].filter(([, value]) => value);
  return <div className="qa-feedback-details" data-testid="feedback-details">
    <dl>
      {rows.map(([label, value]) => <FragmentRow key={label} label={label} value={value}/>)}
      {context.errors?.length > 0 && <>
        <dt>Errors</dt>
        <dd><ul>{context.errors.map(error => <li key={`${error.at}${error.message}`}>{error.message}</li>)}</ul></dd>
      </>}
    </dl>
  </div>;
};
const FragmentRow = ({ label, value }) => <><dt>{label}</dt><dd>{value}</dd></>;

const Thanks = ({ sent, app_name, onAnother, onClose }) => <div className="qa-feedback-thanks" role="status">
  <Icon icon="heart" size={28} intent={Intent.SUCCESS}/>
  <h3>Thank you!</h3>
  <p>
    Your {sent.kind === 'problem' ? 'report' : sent.kind === 'idea' ? 'idea' : 'message'} is with the admins of {app_name}
    {sent.contact ? <>: they may email you about it.</> : '.'}
  </p>
  <p>{sent.kind === 'problem' ? "Reports like yours are how bugs get fixed." : `Messages like yours shape what ${app_name} becomes.`}</p>
  <div className="qa-feedback-actions" style={{ justifyContent: 'center' }}>
    <Button variant="minimal" text="Send more" onClick={onAnother}/>
    <Button intent={Intent.PRIMARY} text="Close" onClick={onClose} autoFocus/>
  </div>
</div>;


const FeedbackPanel = ({ onClose, user, config, initial_kind }) => {
  const app_name = config.app_name || 'QA-Board';
  const [draft] = useState(readDraft);
  const [kind, setKind] = useState(initial_kind ?? draft?.kind ?? 'problem');
  const [message, setMessage] = useState(draft?.message ?? '');
  const [contact, setContact] = useState(true);
  const [include_page, setIncludePage] = useState(true);
  const [show_details, setShowDetails] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const [sent, setSent] = useState(null);
  // the page when the form opened: what people are telling us about
  const [page_context] = useState(() => pageContext());
  const button_shown = usePrefsStore(state => state.feedbackButton !== false);
  const setFeedbackButton = usePrefsStore(state => state.setFeedbackButton);
  const text_ref = useRef(null);
  const title_id = useId();

  useEffect(() => { saveDraft(sent ? null : { kind, message }); }, [kind, message, sent]);
  useEffect(() => { if (!sent) text_ref.current?.focus(); }, [sent]);
  useEffect(() => {
    const onKeyDown = event => { if (event.key === 'Escape' && !event.defaultPrevented) onClose(); };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const too_long = message.length > MAX_MESSAGE;
  const can_send = !!message.trim() && !too_long && !sending;
  const send = async () => {
    if (!can_send) return;
    setSending(true);
    setError(null);
    try {
      const { data } = await http.post('/api/v1/feedback', feedbackBody({ kind, message, contact: contact && !!user.email, include_page, page_context }));
      setSent({ kind, contact: !!data?.contact });
      setMessage('');
      track('feedback_sent', { kind, include_page, length: message.trim().length, errors: page_context.context.errors?.length ?? 0 });
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSending(false);
    }
  };

  const hide_button = () => {
    setFeedbackButton(false);
    onClose();
    toaster.show({
      icon: 'eye-off',
      message: <>The Feedback button is hidden. Send feedback from the cheat sheet (<kbd className={Classes.KEY}>?</kbd>) or <kbd className={Classes.KEY}>{is_mac ? '⌘' : 'Ctrl'} K</kbd>. Show it again in Settings → Preferences.</>,
      action: { text: 'Undo', onClick: () => setFeedbackButton(true) },
    }, 'feedback-button-hidden');
  };

  const close = <Button variant="minimal" size="small" icon="cross" aria-label="Close" onClick={onClose}/>;

  if (!user.is_logged)
    return <Panel elevation={4} role="dialog" aria-labelledby={title_id} data-testid="feedback-panel">
      <div className="qa-feedback-head"><h3 id={title_id}>Send feedback</h3>{close}</div>
      <p className="qa-feedback-lead">Sign in to tell the admins of {app_name} what works, what doesn't, and what you'd like.</p>
      <div className="qa-feedback-actions">
        {config.support_url && <a href={config.support_url} target="_blank" rel="noopener noreferrer">Other ways to reach us</a>}
        <Button className="qa-feedback-send" intent={Intent.PRIMARY} icon="log-in" text="Sign in" onClick={() => { onClose(); requestLogin(); }}/>
      </div>
    </Panel>;

  if (sent)
    return <Panel elevation={4} role="dialog" aria-labelledby={title_id} data-testid="feedback-panel">
      <div className="qa-feedback-head"><h3 id={title_id} className={Classes.TEXT_MUTED} style={{ fontSize: 13, fontWeight: 400 }}>Feedback sent</h3>{close}</div>
      <Thanks sent={sent} app_name={app_name} onAnother={() => setSent(null)} onClose={onClose}/>
    </Panel>;

  const { hint, placeholder } = kinds[kind];
  const errors = page_context.context.errors?.length ?? 0;
  return <Panel elevation={4} role="dialog" aria-labelledby={title_id} data-testid="feedback-panel">
    <div className="qa-feedback-head"><h3 id={title_id}>Send feedback</h3>{close}</div>
    <p className="qa-feedback-lead">Something broken, confusing or missing? Your message goes straight to the admins of {app_name}.</p>
    <SegmentedControl
      className="qa-feedback-kinds"
      aria-label="What it is about"
      fill
      size="small"
      options={Object.entries(kinds).map(([value, { label, icon }]) => ({ value, label, icon }))}
      value={kind}
      onValueChange={setKind}
    />
    <TextArea
      inputRef={text_ref}
      aria-label="Your message"
      placeholder={placeholder}
      value={message}
      onChange={event => setMessage(event.target.value)}
      onKeyDown={event => {
        if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
          event.preventDefault();
          send();
        }
      }}
      intent={too_long ? Intent.DANGER : Intent.NONE}
      data-testid="feedback-message"
    />
    <div className="qa-feedback-hint">
      <span>{hint}</span>
      {message.length > MAX_MESSAGE * 0.8 && <span className="qa-feedback-count" data-near={too_long}>{message.length}/{MAX_MESSAGE}</span>}
    </div>
    <Checkbox checked={include_page} onChange={event => setIncludePage(event.target.checked)}>
      Include this page's details{errors > 0 && ` and its ${errors === 1 ? 'error' : `${errors} errors`}`}{' '}
      <Button variant="minimal" size="small" text={show_details ? 'Hide' : 'See what'} onClick={event => { event.preventDefault(); setShowDetails(shown => !shown); }} style={{ verticalAlign: 'baseline', minHeight: 0, padding: '0 4px' }}/>
    </Checkbox>
    {show_details && <Details page_context={page_context}/>}
    {user.email
      ? <Checkbox checked={contact} onChange={event => setContact(event.target.checked)} label={`The admins can email me about it at ${user.email}`}/>
      : <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '4px 0 0' }}>
          To get an answer, <a href="/settings/profile" onClick={event => { event.preventDefault(); onClose(); history.push('/settings/profile'); }}>add your email</a> to your profile.
        </p>}
    {error && <Callout intent={Intent.DANGER} compact style={{ marginTop: 10 }}>{error} Your message is kept: try again.</Callout>}
    <div className="qa-feedback-actions">
      {button_shown && <Button variant="minimal" size="small" text="Hide this button" onClick={hide_button} className="qa-feedback-hide"/>}
      <Button
        className="qa-feedback-send"
        intent={Intent.PRIMARY}
        icon="send-message"
        text="Send"
        title={`${is_mac ? '⌘' : 'Ctrl'}+Enter`}
        disabled={!can_send}
        loading={sending}
        onClick={send}
        data-testid="feedback-send"
      />
    </div>
  </Panel>;
};


export const FeedbackProvider = ({ children }) => {
  const [state, setState] = useState({ isOpen: false, kind: null });
  const { data: user = logged_out_user } = useQuery(userQuery);
  const { data: config = default_site_config } = useQuery(siteConfigQuery);
  const button_pref = usePrefsStore(state => state.feedbackButton !== false);
  // for people who can send it; the others still find it in the cheat sheet and the command palette
  const show_button = button_pref && !!user.is_logged && !config.setup_required;

  const open = useCallback((via = 'button', kind = null) => {
    setState({ isOpen: true, kind });
    track('feedback_open', { via });
  }, []);
  const close = useCallback(() => setState({ isOpen: false, kind: null }), []);
  useEffect(() => listenToErrors(), []);
  useEffect(() => {
    const root = document.documentElement.style;
    if (show_button) root.setProperty('--qa-feedback-room', ROOM);
    else root.removeProperty('--qa-feedback-room');
    return () => root.removeProperty('--qa-feedback-room');
  }, [show_button]);

  // `offered`: the pages show a button. A page can have its own and hide ours (simulation/RunHeader.jsx)
  const value = useMemo(() => ({ open, isOpen: state.isOpen, offered: show_button }), [open, state.isOpen, show_button]);
  return <FeedbackContext.Provider value={value}>
    {children}
    {state.isOpen
      ? <FeedbackPanel onClose={close} user={user} config={config} initial_kind={state.kind}/>
      : show_button && <Launcher type="button" onClick={() => open('button')} aria-label="Send feedback" title="Send feedback to the admins" data-testid="feedback-button">
          <Icon icon="chat" size={16}/>
          <span className="qa-feedback-label">Feedback</span>
        </Launcher>}
  </FeedbackContext.Provider>;
};
