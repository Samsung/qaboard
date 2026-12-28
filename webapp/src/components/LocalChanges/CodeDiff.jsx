// Code changes as text, read in place: the files of a patch with a few lines of each, or what differs between two runs' code.
// Without Monaco, so that pages show them at once. The lines are untrusted: text, never HTML.
import { useQuery } from "@tanstack/react-query";
import { Button, Classes, Intent, Spinner, Tag } from "@blueprintjs/core";

import { Callout } from "../headings";
import { changes_sentence, max_compared, patchQuery, status_label } from "./localChanges";
import { by_relevance, compare_patches, edited_part, excerpt, file_blocks, parse_patch } from "./patch";
import styles from "./CodeDiff.module.css";

// Patches read without asking: larger ones wait for a click
export const max_automatic = 256 * 1024;
const everything = { max_files: Infinity, per_file: 2000, lines: 5000 };

const signs = { same: ' ', removed: '−', added: '+' };
const spoken = { removed: 'removed: ', added: 'added: ' };

// A line edited: only what changed in it is darker, when most of it stayed
const Edited = ({ text, other }) => {
  const { start, end } = edited_part(text, other);
  const kept = start + end;
  if (kept < text.length * 0.3 || kept === 0) return text;
  return <>{text.slice(0, start)}<mark className={styles.edited}>{text.slice(start, text.length - end)}</mark>{text.slice(text.length - end)}</>;
};

// The line a removed line became, and the reverse: when as many are removed as added after them
const counterparts = rows => {
  const others = new Map();
  let i = 0;
  while (i < rows.length) {
    let removed = i;
    while (removed < rows.length && rows[removed].op === 'removed') removed++;
    let added = removed;
    while (added < rows.length && rows[added].op === 'added') added++;
    if (removed - i > 0 && removed - i === added - removed)
      for (let k = 0; k < removed - i; k++) {
        others.set(i + k, rows[removed + k].text);
        others.set(removed + k, rows[i + k].text);
      }
    i = Math.max(added, i + 1);
  }
  return others;
};

const Block = ({ rows }) => {
  const others = counterparts(rows);
  return <div className={styles.block}>
    {rows.map((row, i) => <div key={i} className={`${styles.row} ${styles[row.op]}`}>
      <span className={styles.number} aria-hidden="true">{row.new ?? row.old}</span>
      <span className={styles.sign} aria-hidden="true">{signs[row.op]}</span>
      {spoken[row.op] && <span className="qa-sr-only">{spoken[row.op]}</span>}
      <span className={styles.text}>{others.has(i) ? <Edited text={row.text} other={others.get(i)}/> : row.text || ' '}</span>
    </div>)}
  </div>;
};
// oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- people scroll long lines with the keyboard too
const Blocks = ({ blocks }) => <div className={styles.code} role="group" tabIndex={0} aria-label="Changed lines">{blocks.map((rows, i) => <Block key={i} rows={rows}/>)}</div>;

export const Counts = ({ file }) => file.binary ? <span className={Classes.TEXT_MUTED}>binary</span> : <span className={styles.counts}>
  {file.added > 0 && <span className={styles.plus}>+{file.added}</span>}
  {file.added > 0 && file.deleted > 0 && ' '}
  {file.deleted > 0 && <span className={styles.minus}>−{file.deleted}</span>}
</span>;

const notes = { only_a: a => `changed only in ${a}`, only_b: (_, b) => `changed only in ${b}` };
const FileHeader = ({ file, names }) => {
  const note = names ? notes[file.change]?.(names.reference, names.new) : null;
  const label = names ? null : { A: 'new', New: 'new', D: 'deleted' }[status_label(file.status)];
  return <div className={styles.file}>
    <code className={styles.path} title={file.path}>{file.path}</code>
    <Counts file={file}/>
    {label && <Tag minimal>{label}</Tag>}
    {note && <span className={Classes.TEXT_MUTED}>{note}</span>}
  </div>;
};

// Files only named: "Also changed: README.md (documentation) +3, uv.lock (lock file) +120 −4, and 3 more"
const max_named = 6;
const Named = ({ files, title }) => files.length > 0 && <p className={styles.named}>
  {title}{' '}
  {files.slice(0, max_named).map((file, i) => <span key={file.path}>
    {i > 0 && ', '}<code>{file.path}</code>{file.kind.name && file.kind.name !== 'binary' && ` (${file.kind.name})`} <Counts file={file}/>
  </span>)}
  {files.length > max_named && `, and ${files.length - max_named} more`}
</p>;

// "train.py +3 −1, model.py +2, and 3 more": in a line, the files that matter first
export const ChangedFiles = ({ changes, script, max = 3 }) => {
  const files = by_relevance((Array.isArray(changes.files) ? changes.files : []).filter(file => typeof file?.path === 'string'), { script });
  const total = Math.max(files.length, Number(changes.files_total) || 0);
  if (files.length === 0) return changes_sentence(changes);
  return <>
    {files.slice(0, max).map((file, i) => <span key={file.path}>{i > 0 && ', '}<code title={file.path}>{file.path.split('/').pop()}</code> <Counts file={file}/></span>)}
    {total > max && `, and ${total - max} more`}
  </>;
};

const Excerpt = ({ files, limits, names, title, onMore }) => {
  const { shown, others } = excerpt(files, limits);
  return <>
    {shown.map(file => <section key={file.path} aria-label={file.path} className={styles.section}>
      <FileHeader file={file} names={names}/>
      <Blocks blocks={file.blocks}/>
      {file.hidden > 0 && (onMore
        ? <Button size="small" variant="minimal" icon="more" text={`${file.hidden} more changed line${file.hidden === 1 ? '' : 's'}`} aria-label={`${file.hidden} more changed lines in ${file.path}`} onClick={onMore}/>
        : <p className={styles.named}>and {file.hidden} more changed lines</p>)}
    </section>)}
    <Named files={others} title={shown.length > 0 ? (names ? 'Also differ:' : 'Also changed:') : title}/>
  </>;
};

// The files a run says it changed, when their lines aren't there (or aren't read yet)
const Listed = ({ changes, script, children }) => {
  const files = (Array.isArray(changes.files) ? changes.files : []).filter(file => typeof file?.path === 'string');
  return <>
    <Named files={by_relevance(files, { script })} title="Changed:"/>
    {children}
  </>;
};

// What a run changed since its commit. changes: its local changes; url: its patch's, null when it isn't saved.
// onMore: shows all of it
export const ChangedCode = ({ changes, url, script, limits, onMore }) => {
  const query = useQuery(patchQuery(url, max_automatic));
  if (!url || query.isError || query.data?.too_large)
    return <Listed changes={changes} script={script}>
      {url && query.data?.too_large && onMore && <Button size="small" icon="code" text="Show the code" onClick={onMore}/>}
    </Listed>;
  if (query.isPending) return <Loading/>;
  const files = by_relevance(parse_patch(query.data.text), { script }).map(file => ({ ...file, blocks: file_blocks(file) }));
  return <Excerpt files={files} limits={limits} title="Changed:" onMore={onMore}/>;
};
// about the height of a short change
const Loading = () => <div className={styles.loading}><Spinner size={16}/></div>;

// What differs from the reference's code to this one's: "what did I change between these two experiments?"
// url_ref, url: their patches, null for a run without local changes. names: { reference, new }. all: every line, for dialogs
export const ComparedCode = ({ url_ref, url, same_commit, names, script, limits, all = false, onMore }) => {
  const limit = all ? max_compared : max_automatic;
  const query_ref = useQuery(patchQuery(url_ref, limit));
  const query = useQuery(patchQuery(url, limit));
  const sides = [url_ref && query_ref, url && query].filter(Boolean);
  if (sides.some(side => side.isError))
    return <Callout compact intent={Intent.WARNING} icon="error">Could not load both runs' code changes: their files may have been deleted.</Callout>;
  if (sides.some(side => side.isPending)) return <Loading/>;
  if (sides.some(side => side.data.too_large))
    return onMore
      ? <Button size="small" icon="code" text="Show the differences" onClick={onMore}/>
      : <Callout compact icon="info-sign">The changes are too large to compare here: download the patches.</Callout>;
  const { files, same } = compare_patches(parse_patch(url_ref && query_ref.data.text), parse_patch(url && query.data.text), { same_commit, script });
  const together = files.filter(file => !file.separate);
  // from other versions of the file: what each changed, in dialogs; elsewhere only their names
  const separate = files.filter(file => file.separate);
  return <>
    {!same_commit && <p className={styles.named}>
      They ran different commits: what changed between the commits isn't here, only what wasn't committed.
    </p>}
    {files.length > 0 && <p className={styles.legend}>
      <span className={styles.minus}>− {names.reference}</span> <span className={styles.plus}>+ {names.new}</span>
    </p>}
    <Excerpt files={together} limits={all ? everything : limits} names={names} title="Differ:" onMore={onMore}/>
    {all ? separate.map(file => <section key={file.path} aria-label={file.path} className={styles.section}>
      <FileHeader file={file} names={names}/>
      {file.change === 'both' && <p className={styles.named}>It started from another version in each: what {names.reference} changed, then what {names.new} changed.</p>}
      {file.blocks_a.length > 0 && <Blocks blocks={file.blocks_a}/>}
      {file.blocks_b.length > 0 && <Blocks blocks={file.blocks_b}/>}
    </section>) : <Named files={separate} title="Changed from other versions of the file:"/>}
    {files.length === 0 && <p className={styles.named}>What was saved of their changes is the same.</p>}
    {same.length > 0 && <p className={styles.named}>
      Changed in the same way in both: {same.slice(0, max_named).map((path, i) => <span key={path}>{i > 0 && ', '}<code>{path}</code></span>)}{same.length > max_named && `, and ${same.length - max_named} more`}
    </p>}
  </>;
};
