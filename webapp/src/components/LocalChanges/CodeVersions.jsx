// The versions of the code several runs ran, as a table: the files (those that differ first), and in each version what it
// changed in them. Two versions below, line by line.
import { useState } from "react";
import { useQueries } from "@tanstack/react-query";
import { Checkbox, Classes, HTMLSelect, HTMLTable } from "@blueprintjs/core";

import { ComparedCode, Counts, max_automatic } from "./CodeDiff";
import { compare_code, is_dirty, patchQuery, patch_url } from "./localChanges";
import { by_relevance, parse_patch } from "./patch";

// more columns don't fit, and each reads a patch
export const max_versions = 8;

// What each version did to each file: { files: [{ path, kind, cells: [file | null], differs }], from the most relevant.
// versions: [[files of its patch]]. Files have the same contents when git gives them the same id
export const versions_table = (versions, { script, same_commit = true } = {}) => {
  const by_path = new Map();
  versions.forEach((files, i) => files.forEach(file => {
    if (!by_path.has(file.path)) by_path.set(file.path, Array(versions.length).fill(null));
    by_path.get(file.path)[i] = file;
  }));
  const rows = [...by_path].map(([path, cells]) => {
    // on several commits, a file that isn't changed isn't known to be the same
    const ids = new Set(cells.map(file => file ? file.new?.slice(0, 7) : 'unchanged'));
    return { path, cells, ids: [...ids].filter(id => id !== 'unchanged'), differs: ids.size > 1 || (!same_commit && cells.includes(null)) };
  });
  const ranked = by_relevance(rows.map(row => {
    const changed = row.cells.filter(Boolean);
    return { ...changed[0], ...row, added: Math.max(...changed.map(f => f.added)), deleted: Math.max(...changed.map(f => f.deleted)) };
  }), { script });
  return [...ranked.filter(row => row.differs), ...ranked.filter(row => !row.differs)];
};

const describe = version => version.name ?? `version ${version.letter}`;

// versions: [{ key, letter, name, output, changes, kind }]: those with changes, and those without
export const CodeVersions = ({ versions: all_versions }) => {
  const versions = all_versions.slice(0, max_versions);
  const urls = versions.map(({ output, changes }) => is_dirty(changes) === true ? patch_url(output, changes) : null);
  const queries = useQueries({ queries: urls.map(url => patchQuery(url, max_automatic)) });
  const [pair, setPair] = useState([versions[0]?.key, versions[1]?.key]);
  const [only_different, setOnlyDifferent] = useState(true);
  if (versions.length < 2) return null;
  const loading = queries.some((query, i) => urls[i] && query.isPending);
  const read = versions.map((version, i) => version.kind === 'clean' ? [] : typeof queries[i].data?.text === 'string' ? parse_patch(queries[i].data.text) : null);
  const known = versions.map((version, i) => ({ ...version, files: read[i] })).filter(version => version.files !== null);
  const script = versions[0].output.data?.sdk?.script;
  const same_commit = new Set(known.map(version => version.changes.head)).size <= 1;
  const rows = versions_table(known.map(version => version.files), { script, same_commit });
  const shown = only_different ? rows.filter(row => row.differs) : rows;
  const nb_same = rows.length - rows.filter(row => row.differs).length;

  const find = key => versions.find(version => version.key === key);
  const from = find(pair[0]) ?? versions[0];
  const to = find(pair[1]) ?? versions[1];
  const { status, ...compared } = compare_code(to.output, from.output);
  const names = { reference: describe(from), new: describe(to) };
  const picker = (value, i, label) => <HTMLSelect aria-label={label} value={value.key} onChange={event => setPair(pair.with(i, event.target.value))}
    options={versions.map(version => ({ value: version.key, label: describe(version) }))}/>;

  return <>
    {!loading && known.length > 1 && rows.length > 0 && <div className="local-changes-table-wrapper" style={{ marginBottom: 12 }}>
      <HTMLTable compact striped aria-label="What each version changed">
        <thead><tr><th>File</th>{known.map(version => <th key={version.key}>{version.name ?? version.letter}</th>)}</tr></thead>
        <tbody>
          {shown.map(row => <tr key={row.path}>
            <td><code>{row.path}</code>{row.kind.name && row.kind.name !== 'binary' && <span className={Classes.TEXT_MUTED}> {row.kind.name}</span>}</td>
            {row.cells.map((file, i) => <td key={known[i].key} style={{ whiteSpace: 'nowrap' }}>
              {file ? <Counts file={file}/> : <span className={Classes.TEXT_MUTED} title={same_commit ? 'As in the commit' : 'As in its commit'}>—</span>}
              {/* two edits of as many lines aren't the same edit */}
              {file && row.ids.length > 1 && <sup title="Edits with the same number are the same" style={{ marginLeft: 3 }}>{row.ids.indexOf(file.new?.slice(0, 7)) + 1}</sup>}
            </td>)}
          </tr>)}
        </tbody>
      </HTMLTable>
      {nb_same > 0 && <Checkbox checked={!only_different} onChange={() => setOnlyDifferent(!only_different)} style={{ margin: '4px 0 0' }}
        label={`Also the ${nb_same} file${nb_same === 1 ? '' : 's'} changed in the same way in all`}/>}
    </div>}
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginBottom: 8 }}>
      <strong>What changed</strong> from {picker(from, 0, 'From')} to {picker(to, 1, 'To')}
    </div>
    {from === to || status === 'same' ? <p className={Classes.TEXT_MUTED}>It is the same code.</p>
      : status === 'comparable' ? <ComparedCode key={`${from.key} ${to.key}`} all {...compared} names={names} script={script}/>
      : <p className={Classes.TEXT_MUTED}>They can't be compared: we don't have the code of one of them.</p>}
  </>;
};
