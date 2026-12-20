/**
 * The loading and error states shared by every page.
 * Run with: cd webapp && npm test -- components/__tests__/states
 */
import { fireEvent, render, screen } from '@testing-library/react';

import { MemoryRouter } from 'react-router';

import { CannotShow, Loading, NonIdealState, QueryError, ViewError, ViewLoading } from '../states';
import { Callout, Heading, HeadingLevel } from '../headings';


const failed = (status, data = {}) => ({ response: { status, statusText: '', data } });

describe('QueryError', () => {
  it('offers to retry server errors', () => {
    const refetch = vi.fn();
    render(<QueryError error={failed(502, { error: 'Bad gateway' })} refetch={refetch} what="your tokens"/>);
    expect(screen.getByText('Could not load your tokens')).toBeInTheDocument();
    expect(screen.getByText('Bad gateway')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Retry'));
    expect(refetch).toHaveBeenCalled();
  });

  it("doesn't offer to retry what won't change, and says what happened", () => {
    const { rerender } = render(<QueryError error={failed(404, { error: 'No such project' })} refetch={() => {}} what="the gate's rules"/>);
    expect(screen.getByText("Could not find the gate's rules")).toBeInTheDocument();
    expect(screen.queryByText('Retry')).not.toBeInTheDocument();
    rerender(<QueryError error={failed(403, { reason: 'forbidden_project' })} refetch={() => {}} what="the project's audit log"/>);
    expect(screen.getByText("You don't have access to the project's audit log")).toBeInTheDocument();
    expect(screen.getByText("You don't have access to this project.")).toBeInTheDocument();
    expect(screen.queryByText('Retry')).not.toBeInTheDocument();
  });

  it('offers to retry rate limits and network failures', () => {
    const { rerender } = render(<QueryError error={failed(429)} refetch={() => {}} what="the exports"/>);
    expect(screen.getByText('Retry')).toBeInTheDocument();
    rerender(<QueryError error={new TypeError('Failed to fetch')} refetch={() => {}} what="the exports"/>);
    expect(screen.getByText('Retry')).toBeInTheDocument();
  });
});


describe('Loading', () => {
  it('says what loads, once for screen readers', () => {
    render(<Loading label="Loading your tokens"/>);
    expect(screen.getByLabelText('Loading your tokens')).toBeInTheDocument();
    expect(screen.getByText('Loading your tokens…')).toHaveAttribute('aria-hidden', 'true');
  });

  it('says it for a whole view too', () => {
    render(<ViewLoading label="Loading the commits"/>);
    expect(screen.getByLabelText('Loading the commits')).toBeInTheDocument();
    expect(screen.getByText('Loading the commits…')).toBeInTheDocument();
    // not a heading: screen readers read it from the spinner
    expect(screen.queryByRole('heading')).not.toBeInTheDocument();
  });
});

// One h1 per page, then levels by structure: the titles of states and callouts are headings at the level where they
// are, as big as Blueprint's (an h4, an h5)
describe('heading levels', () => {
  it('gives the titles of states and callouts the level where they are, and their size', () => {
    render(<>
      <NonIdealState title="No runs" description="Nothing yet."/>
      <HeadingLevel>
        <Callout title="Tuning needs artifacts">Build them first.</Callout>
        <ViewError error={failed(500)} what="the runs"/>
      </HeadingLevel>
      <HeadingLevel level={1}><CannotShow status={404} kind="milestone"/></HeadingLevel>
    </>);
    const state = screen.getByRole('heading', { name: 'No runs', level: 2 });
    expect(state).toHaveClass('bp6-heading', 'qa-h4');
    expect(state.parentElement).toHaveClass('bp6-non-ideal-state-text');
    expect(screen.getByText('Nothing yet.').parentElement).toBe(state.parentElement);
    expect(screen.getByRole('heading', { name: 'Tuning needs artifacts', level: 3 })).toHaveClass('qa-h5');
    expect(screen.getByRole('heading', { name: 'Could not load the runs', level: 3 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Could not find the milestone', level: 1 })).toBeInTheDocument();
  });

  it('takes a level, and a size only when it differs', () => {
    render(<>
      <Heading>Section</Heading>
      <Heading level={3} look={3}>Subsection</Heading>
      <NonIdealState level={4} title="Empty"/>
    </>);
    expect(screen.getByRole('heading', { name: 'Section', level: 2 })).toHaveClass('bp6-heading');
    expect(screen.getByRole('heading', { name: 'Subsection', level: 3 }).className).toBe('bp6-heading');
    expect(screen.getByRole('heading', { name: 'Empty', level: 4 }).className).toBe('bp6-heading');
  });
});

describe('ViewError', () => {
  it('offers to retry server errors, else the action given', () => {
    const refetch = vi.fn();
    const { rerender } = render(<ViewError error={failed(502, { error: 'Bad gateway' })} refetch={refetch} what="the commits" action={<a href="/x">Back</a>}/>);
    expect(screen.getByText('Could not load the commits')).toBeInTheDocument();
    expect(screen.getByText('Bad gateway')).toBeInTheDocument();
    expect(screen.queryByText('Back')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Retry'));
    expect(refetch).toHaveBeenCalled();
    rerender(<ViewError error={failed(404, { error: 'No such branch' })} refetch={refetch} what="the commits" action={<a href="/x">Back</a>}/>);
    expect(screen.getByText('Could not find the commits')).toBeInTheDocument();
    expect(screen.queryByText('Retry')).not.toBeInTheDocument();
    expect(screen.getByText('Back')).toBeInTheDocument();
  });
});

describe('CannotShow', () => {
  const show = props => render(<MemoryRouter><CannotShow kind="job" name="#12" list={{ to: '/admin/storage', text: 'All jobs' }} {...props}/></MemoryRouter>);

  it("says what wasn't found, and where to find the others", () => {
    show({ error: failed(404, { error: 'No such job' }), refetch: () => {} });
    expect(screen.getByText('Could not find the job #12')).toBeInTheDocument();
    expect(screen.getByText('It may have been deleted, or the link is wrong.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'All jobs' })).toHaveAttribute('href', '/admin/storage');
    expect(screen.queryByText('Retry')).not.toBeInTheDocument();
  });

  it('takes a hint for what to do, and a status for links that point to nothing', () => {
    show({ status: 404, hint: 'Job links look like /admin/storage/jobs/12.' });
    expect(screen.getByText('Could not find the job #12')).toBeInTheDocument();
    expect(screen.getByText('Job links look like /admin/storage/jobs/12.')).toBeInTheDocument();
  });

  it('says who to ask for access, unless the server says', () => {
    const { unmount } = show({ error: failed(403), ask: "the project's owners", refetch: () => {} });
    expect(screen.getByText("You don't have access to the job #12")).toBeInTheDocument();
    expect(screen.getByText("Ask the project's owners for access.")).toBeInTheDocument();
    expect(screen.queryByText('Retry')).not.toBeInTheDocument();
    unmount();
    show({ error: failed(403, { reason: 'missing_role', required: 'developer', project: 'isp' }), ask: "the project's owners" });
    expect(screen.getByText('You need the developer role on isp. Ask an owner, or request access.')).toBeInTheDocument();
  });

  it('shows the error of failures, and offers to retry them', () => {
    const refetch = vi.fn();
    show({ error: failed(502, { error: 'Bad gateway' }), refetch });
    expect(screen.getByText('Could not load the job #12')).toBeInTheDocument();
    expect(screen.getByText('Bad gateway')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Retry'));
    expect(refetch).toHaveBeenCalled();
    expect(screen.getByRole('link', { name: 'All jobs' })).toBeInTheDocument();
  });

  it('reads errors kept as text, and lists that open in place', () => {
    const open = vi.fn();
    render(<MemoryRouter><CannotShow error="404 Sorry, we could not find it" kind="commit" list={{ onClick: open, text: 'All commits' }}/></MemoryRouter>);
    expect(screen.getByText('Could not find the commit')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'All commits' }));
    expect(open).toHaveBeenCalled();
  });
});
