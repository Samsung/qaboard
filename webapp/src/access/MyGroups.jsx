// The user's groups, and reading them again from the directory (LDAP) or the IdP, without signing out and in
// (backend/access/refresh.py). The server already does it when it refuses them, at most every few minutes: refusals
// say what it found ({groups: {refreshed, throttled, sources, groups, refreshed_at, errors}}), and people who were
// just added to a group can ask again here.
import { useState } from "react";
import { queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, Intent, Tag } from "@blueprintjs/core";

import { http, errorMessage } from "../api/http";
import { Time } from "../settings/format";


// {groups: [{id, name, source: rule|manual}], sources: ["LDAP", ...], refreshed_at}
export const myGroupsQuery = queryOptions({
  queryKey: ['user', 'groups'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/user/groups', { signal })).data,
  staleTime: 30 * 1000,
});

// => the answer, with `refresh`: what changed. New groups can open pages: everything is fetched again
export const refreshMyGroups = async queryClient => {
  const { data } = await http.post('/api/v1/user/groups/refresh');
  queryClient.setQueryData(myGroupsQuery.queryKey, data);
  if (data?.refresh?.changed)
    queryClient.invalidateQueries();
  return data;
};

const list = names => names.join(', ');
const sourcesLabel = sources => sources?.length ? sources.join(' and ') : 'your sign-in';

// "Read again": one sentence on what happened, under the button
const describe = data => {
  const refresh = data?.refresh ?? {};
  const said = [];
  if (refresh.added?.length) said.push(`You joined ${list(refresh.added)}.`);
  if (refresh.removed?.length) said.push(`You left ${list(refresh.removed)}.`);
  if (!said.length) said.push(refresh.refreshed ? "Nothing changed." : "We couldn't read them.");
  if (refresh.errors?.length) said.push(`${refresh.errors.join('; ')}.`);
  return said.join(' ');
};

export const RefreshGroupsButton = ({ onDone, ...props }) => {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const refresh = () => {
    setBusy(true);
    refreshMyGroups(queryClient)
      .then(data => { setResult({ intent: Intent.SUCCESS, message: describe(data) }); onDone?.(data); })
      .catch(error => setResult({ intent: Intent.DANGER, message: errorMessage(error) }))
      .finally(() => setBusy(false));
  };
  return <span style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'center', gap: 4 }}>
    <Button icon="refresh" loading={busy} onClick={refresh} text="Read my groups again" {...props}/>
    {result && <span role="status" className={result.intent === Intent.DANGER ? Classes.INTENT_DANGER : Classes.TEXT_MUTED} style={{ fontSize: 12 }}>
      {result.message}
    </span>}
  </span>;
};


// In refusals: what the server read when it refused, and a way to ask again
export const RefusalGroups = ({ groups }) => {
  if (!groups) return null;
  const sources = sourcesLabel(groups.sources);
  const yours = groups.groups?.length ? <>you're in {list(groups.groups)}</> : <>you're in no QA-Board group</>;
  return <div data-testid="refusal-groups" style={{ marginTop: 12 }}>
    <p className={Classes.TEXT_MUTED} style={{ marginBottom: 8 }}>
      {groups.refreshed
        ? <>We read your groups from {sources} again just now: {yours}.</>
        : groups.refreshed_at
          ? <>We read your groups from {sources} <Time iso={groups.refreshed_at}/>: {yours}.</>
          : <>We couldn't read your groups from {sources}.</>}
      {groups.errors?.length > 0 && <> ({groups.errors.join('; ')}.)</>}
      {' '}If you were just added to a group, it can take a few minutes to reach the directory.
    </p>
    {!groups.refreshed && <RefreshGroupsButton size="small"/>}
  </div>;
};


// Settings → Profile
export const MyGroups = () => {
  const { data, isPending, error } = useQuery(myGroupsQuery);
  if (isPending) return <span className={Classes.TEXT_MUTED}>Loading…</span>;
  if (error) return <span className={Classes.INTENT_DANGER}>{errorMessage(error)}</span>;
  const groups = data?.groups ?? [];
  const sources = data?.sources ?? [];
  return <div aria-label="Your groups">
    {groups.length
      ? <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 4 }}>
          {groups.map(group => <Tag key={group.id} minimal title={group.source === 'manual' ? "Added by an admin" : "From a rule: your directory groups, sign-in or email"}>{group.name}</Tag>)}
        </span>
      : <span className={Classes.TEXT_MUTED}>None</span>}
    {sources.length > 0 && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 6, display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', gap: 8 }}>
      <span>From {sourcesLabel(sources)}, read <Time iso={data.refreshed_at} never="never"/>. Just added to a group?</span>
      <RefreshGroupsButton size="small" variant="minimal"/>
    </div>}
  </div>;
};
