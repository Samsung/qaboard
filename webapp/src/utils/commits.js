// @ts-check
// What commits are called: their message, branch and short id, also for runs sent from outside a git repository
// Runs outside a git repository are attached to a commit of their own, "<local:user>" (qaboard/config.py)
/**
 * @param {unknown} id
 * @returns {id is `<${string}`}
 */
export const is_placeholder_commit = id => typeof id === 'string' && id.startsWith('<');
// Whose runs they are: "alice" for "<local:alice>", null for git commits
/** @type {(id: unknown) => string | null} */
export const placeholder_user = id => is_placeholder_commit(id) ? (id.match(/^<local:(.+)>$/)?.[1] ?? null) : null;
// What the web app calls them, instead of a commit's message: it has no message, author or branch of its own
/** @type {(id: unknown) => string} */
export const placeholder_title = id => {
  const user = placeholder_user(id);
  return user ? `Runs from ${user}'s machine` : 'Runs outside git';
};
// The tooltip that says what they are
export const placeholder_hint = "Runs sent with qaboard.start_run() or qa upload from outside a git repository. They are grouped by who sent them, with no commit to compare with: pass commit= (qa upload --commit) to attach runs to one."

// A commit's message as shown: whose runs for the placeholder commit, nothing for the "<NA>" the server stores when it
// doesn't know it. For commits from any endpoint (normalize_commit does it for the commits' endpoints)
/** @type {(commit?: { id?: string, message?: string | null } | null) => string} */
export const commit_message = commit => is_placeholder_commit(commit?.id) ? placeholder_title(commit.id)
  : commit?.message === '<NA>' ? '' : (commit?.message ?? '');
// Its branch as shown: none for runs outside git, whose "branch" is the placeholder too
/** @type {(commit?: { branch?: string | null } | null) => string | null} */
export const commit_branch = commit => is_placeholder_commit(commit?.branch) ? null : (commit?.branch ?? null);

// A commit's short id, or what we call the placeholder commit of runs outside git
/** @type {(project: string | null | undefined, id: string) => string} */
export const shortId = (project, id) => {
  return is_placeholder_commit(id) ? placeholder_title(id) : id.substring(0, 8);
};
