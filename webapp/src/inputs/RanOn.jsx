// The collection a batch's runs ran on, and its version: `street-release@3`, linked, and "latest: @4" when it isn't the latest.
// Runs say it themselves (data.collection, collection_version, collection_id), as it was when they started.
import { useQuery } from "@tanstack/react-query";
import { Icon, MenuDivider, MenuItem, Tag } from "@blueprintjs/core";

import { Link, history } from "../routing/router";
import { collection_path, collectionsQuery, parse_ref } from "./api";

// Of runs, each once, the most used first: [{ id, name, version, ref, count }]
export const collections_of = outputs => {
  const found = new Map();
  for (const { data } of outputs) {
    const ref = parse_ref(typeof data?.collection === 'string' ? data.collection : '');
    const version = data?.collection_version ?? ref?.version;
    if (!ref || !Number.isInteger(version)) continue;
    const key = `${data.collection_id ?? ref.name}@${version}`;
    const entry = found.get(key) ?? { id: data.collection_id, name: ref.name, version, ref: `${ref.name}@${version}`, count: 0 };
    found.set(key, { ...entry, count: entry.count + 1 });
  }
  return [...found.values()].sort((a, b) => b.count - a.count);
};

// ...with `latest`, its last version when it's a later one, and `path`, its page. Without the collection (deleted, someone's own): the name
const useCollections = (outputs, project) => {
  const used = collections_of(outputs);
  const { data } = useQuery({ ...collectionsQuery(project), enabled: !!project && used.length > 0 });
  return used.map(collection => {
    const now = data?.collections.find(({ id, public_id }) => collection.id !== undefined && collection.id !== null && [String(id), public_id].includes(String(collection.id)));
    return { ...collection, latest: now?.latest_version > collection.version ? now.latest_version : null, path: now && collection_path(project, now, collection.version) };
  });
};

const title_of = ({ ref, latest, count }, total) => [
  `${count === total ? 'It' : `${count} of ${total} runs`} ran on the collection ${ref}`,
  latest && `The latest version is @${latest}: numbers on two versions are about different inputs`,
].filter(Boolean).join('.\n');

// In a batch's row of the commit page's header
const MAX_NAMED = 2;
export const RanOnTags = ({ batch, project }) => {
  const outputs = Object.values(batch?.outputs ?? {});
  const collections = useCollections(outputs, project);
  if (collections.length === 0) return null;
  return <span className="qa-ran-on">
    {collections.slice(0, MAX_NAMED).map(collection => {
      const tag = <Tag minimal icon={<Icon icon="layers" size={12}/>} intent={collection.latest ? 'warning' : undefined} interactive={!!collection.path} htmlTitle={title_of(collection, outputs.length)}>
        <span className="qa-ran-on-name">{collection.name}</span>@{collection.version}{collection.latest && ` · latest: @${collection.latest}`}
      </Tag>;
      return collection.path ? <Link key={collection.ref} to={collection.path}>{tag}</Link> : <span key={collection.ref}>{tag}</span>;
    })}
    {collections.length > MAX_NAMED && <Tag minimal htmlTitle={collections.slice(MAX_NAMED).map(collection => collection.ref).join('\n')}>+{collections.length - MAX_NAMED}</Tag>}
  </span>;
};

// In a run's menu
export const RanOnMenuItem = ({ output, project }) => {
  const [collection] = useCollections([output], project);
  if (!collection) return null;
  return <>
    <MenuDivider title="Collection"/>
    <MenuItem icon="layers" text={collection.ref} label={collection.latest ? `latest: @${collection.latest}` : undefined} href={collection.path} htmlTitle={title_of(collection, 1)} onClick={event => {
      if (!collection.path || event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      history.push(collection.path);
    }}/>
  </>;
};
