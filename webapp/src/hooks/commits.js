// @ts-check
// Commits from the server, and loading early what a link leads to
import { useEffect, useMemo, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { projectQuery, commitQuery, commitSummaryQuery, findCachedCommit, invalidateCommit } from "../api/queries";
import { errorMessage } from "../api/http";

/** @import { RefObject } from "react" */
/** @import { ListedCommit, LoadingCommit, RequestError } from "../api/types" */
/** @typedef {string | null | undefined} Text */

// e.g. "404 Sorry, we could not find..."
/** @type {(error: RequestError | null | undefined) => string | undefined} */
export const commit_error = error => {
  if (!error) return undefined;
  const { status, data } = error.response ?? {};
  return data?.error ? `${status} ${data.error}` : errorMessage(error);
};

// A commit and its batches. Without an id: the latest commit on the branch (by default the project's reference branch).
// While it loads, we show what we know about it from lists of commits.
// When disabled, we show the commit from the list we're given: it's fresher than what we may have cached.
// Returns undefined when there is nothing to show, null when id is '' (meaning: nothing selected).
/**
 * @param {{ project: Text, id?: string, branch?: string, enabled?: boolean, placeholder?: ListedCommit }} commit
 * @returns {LoadingCommit | null | undefined}
 */
export function useCommit({ project, id, branch, enabled = true, placeholder }) {
  const queryClient = useQueryClient();
  const query = useQuery({
    ...commitQuery({ project, id, branch }),
    enabled: enabled && !!project && id !== '',
    // (its summary: another reference of the page, that people now compare with)
    placeholderData: () => placeholder ?? findCachedCommit(queryClient, project, id) ?? (id ? queryClient.getQueryData(commitSummaryQuery({ project, id }).queryKey) : undefined),
  });
  const { data, isPlaceholderData, error, isFetched } = query;
  const is_loaded = isFetched && !isPlaceholderData;
  const error_str = commit_error(error);
  return useMemo(() => {
    if (id === '') return null;
    if (!enabled) return placeholder && { ...placeholder, is_loaded: false };
    if (data) return { ...data, is_loaded, error: error_str };
    if (error_str) return { id, batches: {}, is_loaded, error: error_str };
    if (project) return { id, batches: {}, is_loaded: false };
    return undefined;
  }, [id, data, is_loaded, error_str, enabled, project, placeholder]);
}

// Hovering an element, or focusing one of its links, for a moment starts loading what the page it leads to needs.
// Returns the props to put on the element.
/** @param {() => void} prefetch */
function useHoverPrefetch(prefetch) {
  /** @type {RefObject<number | null>} */
  const timer = useRef(null);
  const cancel = () => clearTimeout(/** @type {number} */ (timer.current));
  useEffect(() => cancel, []);
  const start = () => {
    cancel();
    timer.current = setTimeout(prefetch, 150);
  };
  return { onMouseEnter: start, onFocus: start, onMouseLeave: cancel };
}

// A commit's page: the commit with its outputs, and the reference it's compared to by default
/**
 * @param {Text} project
 * @param {Text} commit_id
 */
export function usePrefetchCommitPage(project, commit_id) {
  const queryClient = useQueryClient();
  return useHoverPrefetch(() => {
    if (!project || !commit_id) return;
    queryClient.prefetchQuery(commitQuery({ project, id: commit_id }));
    queryClient.prefetchQuery(commitQuery({ project }));
  });
}

// A project's page: its lists of commits wait for the project's metrics (see useCommitsListState)
/** @param {Text} project */
export function usePrefetchProject(project) {
  const queryClient = useQueryClient();
  return useHoverPrefetch(() => {
    if (project) queryClient.prefetchQuery(projectQuery(project));
  });
}

// To refresh a commit after acting on it: refresh(project, id)
export function useRefreshCommit() {
  const queryClient = useQueryClient();
  /** @type {(project: Text, id: Text) => Promise<void[]>} */
  return (project, id) => invalidateCommit(queryClient, project, id);
}
