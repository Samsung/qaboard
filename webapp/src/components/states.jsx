// Loading and error states, the same on every page:
// - a page or a view with nothing else on it: <ViewLoading>, <ViewError> (Blueprint's NonIdealState: icon, title, Retry)
// - a section inside a page, next to other content: <Loading>, <QueryError> (a small spinner, a callout)
// - inside a viewer's card: viewers/ViewerStates.jsx, the same small spinner, at the viewer's height
// - while a page's code downloads: EmptyLoading.jsx (nothing for 400 ms, then a spinner)
// - the one thing a page is about can't be shown (a job, a group, a collection...): <CannotShow>, which says why
// Spinners say what loads ("Loading the tokens"). Retry shows only when retrying can help (not on 4xx answers).
import { AnchorButton, Button, Classes, Intent, NonIdealState as BlueprintNonIdealState, Spinner, SpinnerSize, Utils } from "@blueprintjs/core";

import { useLinkClickHandler } from "../routing/router";
import { errorMessage, errorStatus, errorTitle, isRetryable } from "../api/http";
import { Callout, Heading } from "./headings";


// Blueprint's NonIdealState, its title a heading at the level where it is (Blueprint's is always an h4), the same size.
// `level` sets it. The same DOM as Blueprint's: its text, then the action, then children.
export const NonIdealState = ({ title, description, action, children, level, ...props }) => <BlueprintNonIdealState {...props}>
  {(title || description) && <div className={Classes.NON_IDEAL_STATE_TEXT}>
    {title && <Heading level={level} look={4}>{title}</Heading>}
    {description && Utils.ensureElement(description, "div")}
  </div>}
  {action}
  {children}
</BlueprintNonIdealState>;

const retryButton = (error, refetch) => refetch && isRetryable(error)
  ? <Button icon="refresh" text="Retry" onClick={() => refetch()}/>
  : null;

// `label`: what loads, e.g. "Loading the tokens"; screen readers read it once, from the spinner
export const Loading = ({ label }) => <div
  aria-busy="true"
  style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8, padding: 40 }}
>
  <Spinner size={SpinnerSize.SMALL} aria-label={label}/>
  {label && <span className={Classes.TEXT_MUTED} aria-hidden="true">{label}…</span>}
</div>;

export const QueryError = ({ error, refetch, what, compact }) => <Callout
  intent={Intent.DANGER}
  title={errorTitle(error, what)}
  compact={compact}
  role="alert"
>
  <p style={{ overflowWrap: 'anywhere' }}>{errorMessage(error)}</p>
  {retryButton(error, refetch)}
</Callout>;

// The label isn't a heading: screen readers read it from the spinner
export const ViewLoading = ({ label }) => <BlueprintNonIdealState icon={<Spinner size={SpinnerSize.STANDARD} aria-label={label}/>}>
  <div className={Classes.NON_IDEAL_STATE_TEXT}>
    <div className={`${Classes.HEADING} qa-h4`} aria-hidden="true">{label}…</div>
  </div>
</BlueprintNonIdealState>;

// `action`: shown when Retry isn't, e.g. a link back to the list. `children`: more after the error's message.
// `level`: of its title, else the level of a heading where it is (components/headings.jsx).
export const ViewError = ({ error, refetch, what, title, icon = "error", action, level, children }) => <NonIdealState
  level={level}
  icon={icon}
  title={title ?? errorTitle(error, what)}
  description={<>
    <p style={{ overflowWrap: 'anywhere' }}>{errorMessage(error)}</p>
    {children}
  </>}
  action={retryButton(error, refetch) ?? action}
/>;


// What an empty or blocked state keeps out of its headline (the server's raw answer, paths, HTTP codes), collapsed:
// what admins need to fix it, not what people read first
export const Details = ({ children, summary = "Details" }) => <details style={{ marginTop: 8, textAlign: 'left', maxWidth: 560 }}>
  <summary className={Classes.TEXT_MUTED} style={{ cursor: 'pointer', fontSize: 12 }}>{summary}</summary>
  <div style={{ marginTop: 6, overflowWrap: 'anywhere' }}>{children}</div>
</details>;


// A button that opens a page of the app, as a link: users can open it in a new tab
export const LinkButton = ({ to, ...props }) => {
  const onClick = useLinkClickHandler(to);
  return <AnchorButton href={to} onClick={onClick} {...props}/>;
};

// The server's own explanation, if it gave one, not only its status ("403 FORBIDDEN")
const explanation = error => {
  const message = errorMessage(error);
  return message && !/^[1-5]\d\d\b/.test(message) ? message : null;
};

// The one thing a page is about can't be shown. The same wording everywhere, by the server's answer:
// - 404 "Could not find the job #12": it may have been deleted, or the link is wrong (or `hint`)
// - 403 "You don't have access to the job #12": the server's reason, else who to ask (`ask`: "the project's owners")
// - else "Could not load the job #12": the error, and Retry when retrying can help
// `kind` and `name` say which ("job", "#12"). `list`, where to find the others, is the one action: {to, text} or
// {onClick, text}. `actions`: buttons before it. `status` replaces the error's, e.g. 404 for links to nothing.
export const CannotShow = ({ error, status: given_status, kind, name, list, ask, hint, refetch, actions, level }) => {
  const status = given_status ?? errorStatus(error);
  const what = name ? `the ${kind} ${name}` : `the ${kind}`;
  let icon, description;
  if (status === 404) {
    icon = 'search';
    description = hint ?? 'It may have been deleted, or the link is wrong.';
  } else if (status === 401 || status === 403) {
    icon = 'lock';
    description = explanation(error) ?? (status === 401 ? 'Sign in, then open the link again.' : `Ask ${ask ?? 'an admin'} for access.`);
  } else {
    icon = 'error';
    description = errorMessage(error) || hint;
  }
  const retry = status !== 404 && status !== 401 && status !== 403 && refetch && isRetryable(error)
    ? <Button icon="refresh" intent={Intent.PRIMARY} text="Retry" onClick={() => refetch()}/>
    : null;
  const list_button = !list ? null : list.to
    ? <LinkButton to={list.to} role="link" icon="arrow-left" text={list.text}/>
    : <Button icon="arrow-left" text={list.text} onClick={list.onClick}/>;
  return <NonIdealState
    level={level}
    icon={icon}
    title={<span style={{ overflowWrap: 'anywhere' }}>{errorTitle(status ? { response: { status } } : error, what)}</span>}
    description={description && <p style={{ overflowWrap: 'anywhere', maxWidth: 520 }}>{description}</p>}
    action={(retry || actions || list_button) && <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 8 }}>
      {retry}
      {actions}
      {list_button}
    </div>}
  />;
};
