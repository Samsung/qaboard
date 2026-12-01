// Loading and error states, the same on every page:
// - a page or a view with nothing else on it: <ViewLoading>, <ViewError> (Blueprint's NonIdealState: icon, title, Retry)
// - a section inside a page, next to other content: <Loading>, <QueryError> (a small spinner, a callout)
// - inside a viewer's card: viewers/ViewerStates.jsx, the same small spinner, at the viewer's height
// - while a page's code downloads: EmptyLoading.jsx (nothing for 400 ms, then a spinner)
// Spinners say what loads ("Loading the tokens"). Retry shows only when retrying can help (not on 4xx answers).
import { Button, Callout, Classes, Intent, NonIdealState, Spinner, SpinnerSize } from "@blueprintjs/core";

import { errorMessage, errorTitle, isRetryable } from "../api/http";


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

export const ViewLoading = ({ label }) => <NonIdealState
  icon={<Spinner size={SpinnerSize.STANDARD} aria-label={label}/>}
  title={<span aria-hidden="true">{label}…</span>}
/>;

// `action`: shown when Retry isn't, e.g. a link back to the list. `children`: more after the error's message.
export const ViewError = ({ error, refetch, what, title, icon = "error", action, children }) => <NonIdealState
  icon={icon}
  title={title ?? errorTitle(error, what)}
  description={<>
    <p style={{ overflowWrap: 'anywhere' }}>{errorMessage(error)}</p>
    {children}
  </>}
  action={retryButton(error, refetch) ?? action}
/>;
